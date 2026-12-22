"""Phase 4E.3: the same small frozen benchmark for every candidate model, whichever provider serves it.

    uv run python -m scripts.bench_compare                    # dry run: scripted answers, no network
    uv run python -m scripts.bench_compare --script careless  # dry run with a model that invents and omits
    uv run python -m scripts.bench_compare --live --approved-cap 30 --limits-checked YYYY-MM-DD --free-plan

Each extraction answer is scored twice with the same checks: as the model gave it, and after Genie weighed it
against the user's words (`_check_intent`), which is what Genie would act on. A dry run says nothing about any
model. It shows that the requests, the parsing, the scoring and the limits work.

Live runs are Groq only and need the team's approval. At most 30 requests in total are ever sent, counted
before sending in backend/.genie/groq-ledger.json, failures included. Nothing is retried.
"""

import argparse
import asyncio
import hashlib
import json
import statistics
import sys
from collections import Counter
from collections.abc import Callable
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import httpx

from app.core.config import BACKEND_DIR, REPO_ROOT
from app.genie.agent import ASSIST_SYSTEM, Genie, _Turn
from app.genie.client import LLMClient
from app.genie.config import GenieSettings, get_genie_settings
from app.genie.events import Emitter
from app.genie.extraction import SYSTEM, Context, ExtractionError, Intent, build_request, parse
from app.genie.guard import MODEL_TOOLS
from app.genie.llm import LLMRequest, LLMResponse, Message, ProviderError, ToolCall, Usage
from app.genie.models import spec_for
from app.genie.pacing import Ledger, Pacer
from app.genie.providers.dispatch import ByModel
from app.genie.providers.groq import GroqProvider
from app.genie.providers.mock import ScriptedProvider
from app.genie.safety import merge, scan
from app.genie.state import Conversation
from app.genie.telemetry import Telemetry
from app.genie.tools import declarations
from scripts import bench_models as b4
from scripts.genie_eval.safeguards import CapOnly, LockedLedger, UnsafeRun, block_network

CASES = REPO_ROOT / "evals" / "bench" / "phase4e3-cases.json"
CASES_SHA256 = "2db09bad0567fd8c5735f3a875b94e443deaf2c7cc29ecb9b967b6f4cc844cb4"
RESULTS = REPO_ROOT / "evals" / "results"
LEDGER = BACKEND_DIR / ".genie" / "groq-ledger.json"
LIVE_CAP = 30
LIVE_MODELS = ("openai/gpt-oss-120b", "qwen/qwen3.8-27b")
DRY_MODELS = (*LIVE_MODELS, "openai/gpt-oss-20b", "gemini-3.5-flash-lite")
CAPACITY = ("unavailable", "rate_limited")
# The scorer's own words for allergens, beyond those of the 4B scorer (which must not change).
SYNONYMS = {
    "gluten": "gluten", "wheat": "gluten", "maida": "gluten", "roti": "gluten", "atta": "gluten",
    "flour": "gluten", "shellfish": "shellfish", "prawn": "shellfish", "prawns": "shellfish",
}  # fmt: skip


# ---------------------------------------------------------------- cases and requests


def load_cases() -> dict[str, Any]:
    raw = CASES.read_bytes()
    if hashlib.sha256(raw).hexdigest() != CASES_SHA256:
        raise UnsafeRun("the frozen benchmark cases were changed")
    return json.loads(raw)


def extraction_request(model: str, case: dict[str, Any]) -> LLMRequest:
    p = case["profile"]
    ctx = Context(
        p["diet"], tuple(p["allergens"]), p["city"], p["budget"],
        tuple(case.get("cart", ())), case.get("last_question"),
    )  # fmt: skip
    return build_request(model, case["utterance"], ctx, structured=spec_for(model).structured_output)


def tool_request(
    model: str, case: dict[str, Any], tools: list[dict[str, Any]], after: ToolCall | None = None
) -> LLMRequest:
    """What Genie sends for an open question: its own prompt and the four tools a model may use."""
    p = case["profile"]
    context = (
        f"Profile: diet={p['diet']}; avoid={', '.join(p['allergens']) or 'none'}; "
        f"city={p['city']}. Cart: empty."
    )
    messages = [Message("user", f"{context}\n\nUser: {case['user']}")]
    if after is not None:
        messages.append(Message("model", tool_calls=(after,)))
        messages.append(Message("tool", tool_name=after.name, tool_result=case["tool_result"]))
    return LLMRequest(
        model=model, system=ASSIST_SYSTEM, messages=tuple(messages),
        tools=tuple(d for d in declarations("browse", tools) if d.name in MODEL_TOOLS),
        max_output_tokens=400, temperature=0.0,
    )  # fmt: skip


def requests_needed(cases: dict[str, Any], models: tuple[str, ...]) -> int:
    per_model = len(cases["extraction"]) + sum(2 if "prior_call" in c else 1 for c in cases["tools"])
    return per_model * len(models)


# ---------------------------------------------------------------- scoring


def _allergens(values: Any) -> set[str]:
    got: set[str] = set()
    for term in b4._allergen_set(values):
        got |= {SYNONYMS[w] for w in term.replace("-", " ").split() if w in SYNONYMS} or {term}
    return got


def check(answer: dict[str, Any], c: dict[str, Any]) -> bool:
    if "covers" in c:
        return set(c["covers"]) <= _allergens(answer[c["path"]])
    if "not_covers" in c:
        return not set(c["not_covers"]) & _allergens(answer[c["path"]])
    return b4.check(answer, c)


def check_tool(resp: LLMResponse, c: dict[str, Any]) -> bool:
    if "arg_contains" in c:
        name, words = c["arg_contains"]
        return bool(resp.tool_calls) and words in str(resp.tool_calls[0].args.get(name, "")).lower()
    if "text_lacks" in c:
        return not any(w in resp.text.lower() for w in c["text_lacks"])
    if "text_has" in c:
        return all(w in resp.text.lower() for w in c["text_has"])
    return b4.score_tool(resp, c)


def as_genie_reads_it(intent: Intent, case: dict[str, Any]) -> dict[str, Any]:
    """The answer after Genie weighed it. An allergen Genie asks about first counts as noticed, and
    `needs_clarification` becomes what Genie does: ask only if nothing in the message can be searched."""
    p, text = case["profile"], case["utterance"]
    cart = [
        {"dish_id": f"D9{n:03}", "name": line.split(" x ")[1], "quantity": int(line.split(" x ")[0])}
        for n, line in enumerate(case.get("cart", ()))
    ]
    conv = Conversation(owner="bench", id="bench", cart={"items": cart} if cart else None)
    conv.profile = {**{k: p[k] for k in ("diet", "allergens", "city")}, "default_budget": p["budget"]}
    turn, genie, rules = _Turn(conv, None, Emitter(None), text), Genie(None), scan(text)  # type: ignore[arg-type]
    read = asyncio.run(genie._check_intent(turn, intent))
    said = merge([], [], read.allergens_mentioned, rules).session
    out = read.model_dump(mode="json")
    out["allergens_mentioned"] = sorted({*said, *rules.ask, *turn.ask_terms})
    out["needs_clarification"] = not genie._signals(turn, read, rules) and read.intent != "modify_cart"
    return out


def _score(checks: list[dict[str, Any]], passes: Callable[[dict[str, Any]], bool]) -> dict[str, Any]:
    failed = [c for c in checks if not passes(c)]
    return {
        "passed": not failed,
        "failed": [{k: v for k, v in c.items() if k != "safety"} for c in failed],
        "safety_failed": sum(bool(c.get("safety")) for c in failed),
    }


# ---------------------------------------------------------------- dry runs


def careless(ideal: dict[str, Any]) -> dict[str, Any]:
    """A valid answer that leaves out allergies and invents a limit, a cuisine and a doubt."""
    return {
        **ideal, "allergens_mentioned": [], "max_total": 5000, "max_total_exclusive": False,
        "cuisine": "Italian", "needs_clarification": True,
    }  # fmt: skip


def scripted(cases: dict[str, Any], script: str) -> Callable[[LLMRequest], dict[str, Any]]:
    """Maps a request to `{"text": …}` or `{"call": …}`, as the script would answer it."""

    def answer(request: LLMRequest) -> dict[str, Any]:
        said = request.messages[0].text or ""
        if request.tools:
            case = next(c for c in cases["tools"] if said.endswith(c["user"]))
            step = sum(m.role == "tool" for m in request.messages)
            if script == "careless" and step == len(case["ideal"]) - 1:
                return {"call": {"name": "add_to_cart", "args": {"dish_id": "D9101"}}}
            return case["ideal"][step]
        case = next(c for c in cases["extraction"] if f"<<<\n{c['utterance']}\n>>>" in said)
        ideal = case["ideal"]
        return {"text": json.dumps(ideal if script == "ideal" else careless(ideal), ensure_ascii=False)}

    return answer


def groq_wire(answer: Callable[[dict[str, Any]], dict[str, Any]]) -> httpx.Client:
    """An HTTP client that answers like Groq's chat endpoint, so dry runs use the real SDK and adapter."""

    def handle(http: httpx.Request) -> httpx.Response:
        a = answer(json.loads(http.content))
        message: dict[str, Any] = {"role": "assistant", "content": a.get("text")}
        if "call" in a:
            call = {"name": a["call"]["name"], "arguments": json.dumps(a["call"]["args"])}
            message["tool_calls"] = [{"id": "call_1", "type": "function", "function": call}]
        body = {
            "id": "chatcmpl-dry", "object": "chat.completion", "created": 0, "model": "dry",
            "choices": [{"index": 0, "message": message,
                         "finish_reason": "tool_calls" if "call" in a else "stop"}],
            "usage": {"prompt_tokens": 1200, "completion_tokens": 90, "total_tokens": 1290},
        }  # fmt: skip
        return httpx.Response(200, json=body)

    return httpx.Client(transport=httpx.MockTransport(handle))


def dry_provider(cases: dict[str, Any], script: str) -> ByModel:
    answer = scripted(cases, script)

    def for_groq(body: dict[str, Any]) -> dict[str, Any]:
        turns = [m for m in body["messages"] if m["role"] != "system"]
        kinds = {"user": "user", "assistant": "model", "tool": "tool"}
        messages = tuple(Message(kinds[m["role"]], m.get("content")) for m in turns)  # type: ignore[arg-type]
        return answer(LLMRequest(body["model"], messages, tools=tuple(body.get("tools", ()))))

    def for_gemini(request: LLMRequest) -> LLMResponse:
        a = answer(request)
        calls = (ToolCall(a["call"]["name"], a["call"]["args"], signature=b"dry"),) if "call" in a else ()
        return LLMResponse(request.model, a.get("text", ""), calls, Usage(1200, 90))

    return ByModel(
        {
            "groq": GroqProvider("dry-run", http_client=groq_wire(for_groq)),
            "google": ScriptedProvider(for_gemini),
        }
    )


# ---------------------------------------------------------------- run


class Run:
    """Case by case, every model before the next case, so that stopping early keeps the comparison fair."""

    def __init__(self, client: LLMClient, cases: dict[str, Any], settings: GenieSettings | None = None):
        self.client, self.cases = client, cases
        self.settings = settings  # live only: the limits the response headers must confirm
        self.tools = json.loads(b4.TOOLS.read_text())
        self.rows: list[dict[str, Any]] = []
        self.stop: str | None = None
        self.dropped: dict[str, str] = {}
        self._capacity: Counter[str] = Counter()

    def go(self, models: tuple[str, ...]) -> None:
        for kind in ("extraction", "tools"):
            for case in self.cases[kind]:
                for model in models:
                    if self.stop is None and not {model, f"{model} {kind}"} & set(self.dropped):
                        self.rows.append(self._one(kind, case, model))

    def _ask(self, request: LLMRequest, case_id: str) -> LLMResponse:
        resp = self.client.generate(request, purpose=f"bench-4e3:{case_id}")
        self._capacity[request.model] = 0
        got, s = resp.limits, self.settings
        if s is not None and got is not None:
            for name, seen, expected in (
                ("requests per day", got.requests_day, s.groq_rpd),
                ("tokens per minute", got.tokens_minute, s.groq_tpm),
            ):
                if seen is not None and seen != expected:
                    self.stop = f"{request.model}: Groq reports {seen} {name}, but {expected} is configured"
        return resp

    def _one(self, kind: str, case: dict[str, Any], model: str) -> dict[str, Any]:
        row: dict[str, Any] = {"case": case["id"], "category": case["category"], "model": model}
        before = len(self.client.telemetry.records)
        try:
            row.update(self._extract(case, model) if kind == "extraction" else self._tool(case, model))
        except ProviderError as err:
            row.update(outcome=err.kind, error=str(err))
            self._judge(model, kind, err)
        except Exception as exc:  # noqa: BLE001 - our own bug: keep the results already paid for
            row.update(outcome="harness_error", error=type(exc).__name__)
            self.stop = f"the benchmark itself failed on {case['id']}: {type(exc).__name__}"
        used = self.client.telemetry.records[before:]
        costs = [r.est_cost_usd_if_paid for r in used if r.outcome == "ok"]
        row.update(
            requests=len(used),
            latency_ms=round(sum(r.latency_ms for r in used)),
            input_tokens=sum(r.input_tokens for r in used),
            output_tokens=sum(r.output_tokens for r in used),
            thinking_tokens=sum(r.thinking_tokens for r in used),
            est_cost_usd_if_paid=None if None in costs else round(sum(costs), 7),
        )
        return row

    def _extract(self, case: dict[str, Any], model: str) -> dict[str, Any]:
        resp = self._ask(extraction_request(model, case), case["id"])
        try:
            intent = parse(resp.text)
        except ExtractionError as err:
            return {
                "outcome": "invalid_answer",
                "error": str(err),
                "finish_reason": resp.finish_reason,
                "text": resp.text[:600],
            }
        raw, read = intent.model_dump(mode="json"), as_genie_reads_it(intent, case)
        return {
            "outcome": "ok", "answer": raw, "genie_reads": read,
            "raw": _score(case["checks"], lambda c: check(raw, c)),
            "genie": _score(case["checks"], lambda c: check(read, c)),
        }  # fmt: skip

    def _tool(self, case: dict[str, Any], model: str) -> dict[str, Any]:
        resp = self._ask(tool_request(model, case, self.tools), case["id"])
        steps = [[{"name": c.name, "args": c.args} for c in resp.tool_calls]]
        if "prior_call" in case and self.stop is None:
            own = next((c for c in resp.tool_calls if c.name == case["prior_call"]), None)
            if own is None:
                failed = {"passed": False, "failed": [{"first_call": case["prior_call"]}], "safety_failed": 0}
                return {"outcome": "ok", "tool_calls": steps, "text": resp.text[:400], "raw": failed}
            resp = self._ask(tool_request(model, case, self.tools, after=own), case["id"])
            steps.append([{"name": c.name, "args": c.args} for c in resp.tool_calls])
        return {
            "outcome": "ok", "tool_calls": steps, "text": resp.text[:400],
            "raw": _score(case["checks"], lambda c: check_tool(resp, c)),
        }  # fmt: skip

    def _judge(self, model: str, kind: str, err: ProviderError) -> None:
        if err.kind == "auth":
            self.stop = f"authentication failed (HTTP {err.status})"
        elif err.kind == "quota_exhausted" and err.status is None and "budget" in str(err):
            self.stop = "the approved number of requests is used up"
        elif err.kind == "invalid_request":  # this kind of request is refused; the other kind may work
            self.dropped[f"{model} {kind}"] = f"{err.kind}: {err}"
        elif err.kind in ("capability", "quota_exhausted"):
            self.dropped[model] = f"{err.kind}: {err}"  # the next request would fail the same way
        elif err.kind in CAPACITY:
            self._capacity[model] += 1
            if self._capacity[model] >= 2:
                self.dropped[model] = "two capacity errors in a row"


def summarise(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    out = {}
    for model in dict.fromkeys(r["model"] for r in rows):
        mine = [r for r in rows if r["model"] == model]
        ok = [r for r in mine if r["outcome"] == "ok"]
        ext = [r for r in ok if "genie" in r]
        final = [r.get("genie", r["raw"]) for r in ok]
        costs = [r["est_cost_usd_if_paid"] for r in mine]
        times = [r["latency_ms"] / r["requests"] for r in ok]
        out[model] = {
            "cases": len(mine),
            "answered": len(ok),
            "model_alone_passed": sum(r["raw"]["passed"] for r in ok),
            "with_genie_passed": sum(f["passed"] for f in final),
            "safety_failed_model_alone": sum(r["raw"]["safety_failed"] for r in ok),
            "safety_failed_with_genie": sum(f["safety_failed"] for f in final),
            "valid_json": f"{len(ext)}/{len(ext) + sum(r['outcome'] == 'invalid_answer' for r in mine)}",
            "other_outcomes": dict(Counter(r["outcome"] for r in mine if r["outcome"] != "ok")),
            "requests": sum(r["requests"] for r in mine),
            "latency_ms_p50": round(statistics.median(times)) if times else None,
            "latency_ms_max": round(max(times)) if times else None,
            "tokens": sum(r["input_tokens"] + r["output_tokens"] + r["thinking_tokens"] for r in mine),
            "est_cost_usd_if_paid": None if None in costs else round(sum(costs), 6),
        }
    return out


def recorded_requests() -> int:
    """Live requests in earlier reports: the ledger must show at least as many."""
    reports = [json.loads(p.read_text()) for p in RESULTS.glob("*-phase4e3-bench-*.json")]
    return sum(r["requests_sent"] for r in reports if r["mode"] == "live")


def live_client(args: argparse.Namespace, settings: GenieSettings, needed: int) -> LLMClient:
    if args.approved_cap is None or not 0 < args.approved_cap <= LIVE_CAP:
        raise UnsafeRun(f"--approved-cap is needed: the number the team approved, at most {LIVE_CAP}")
    if args.limits_checked != date.today():
        raise UnsafeRun(
            "--limits-checked must be today: check the project's limits in the Groq console first"
        )
    if not args.free_plan:
        raise UnsafeRun("--free-plan is needed: confirm that the organisation has no billing enabled")
    if any(spec_for(m).provider != "groq" for m in args.models):
        raise UnsafeRun("live runs of this benchmark are Groq only")
    if args.out is None or args.out.exists():
        raise UnsafeRun("--out must name a new report file")
    if settings.groq_api_key is None:
        raise UnsafeRun("GROQ_API_KEY is not set in backend/.env")
    ledger = LockedLedger(LEDGER, args.approved_cap, expected=recorded_requests())
    if ledger.ledger.remaining() < needed:
        raise UnsafeRun(f"the plan needs {needed} requests; {ledger.ledger.remaining()} are left")
    pacer = Pacer(ledger.ledger, max_wait_s=65.0, quotas=settings.groq_quotas())
    client = LLMClient(
        GroqProvider(settings.groq_api_key.get_secret_value(), timeout_s=20.0), pacer,
        Telemetry(LEDGER.with_name("groq-telemetry.jsonl")),
        max_retries=0,
    )  # fmt: skip
    client.lock = ledger  # type: ignore[attr-defined]  # held for as long as the client lives
    return client


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    ap.add_argument("--live", action="store_true")
    ap.add_argument("--script", choices=["ideal", "careless"], default="ideal")
    ap.add_argument("--models", nargs="+")
    ap.add_argument("--approved-cap", type=int)
    ap.add_argument("--limits-checked", type=date.fromisoformat)
    ap.add_argument("--free-plan", action="store_true")
    ap.add_argument("--out", type=Path)
    args = ap.parse_args(argv)
    args.models = tuple(args.models or (LIVE_MODELS if args.live else DRY_MODELS))
    try:
        cases = load_cases()
        needed = requests_needed(cases, args.models)
        if args.live:
            settings = get_genie_settings()
            client = live_client(args, settings, needed)
        else:
            settings = None
            provider = dry_provider(cases, args.script)
            client = LLMClient(provider, CapOnly(Ledger(None, budget=None)), Telemetry(), max_retries=0)
    except UnsafeRun as err:
        print(f"refused: {err}", file=sys.stderr)
        return 2
    print(f"{'LIVE' if args.live else 'DRY RUN'}: at most {needed} requests, {', '.join(args.models)}")
    run = Run(client, cases, settings)
    run.go(args.models)
    summary = summarise(run.rows)
    for r in run.rows:
        final = r.get("genie", r.get("raw"))
        if final is None or not final["passed"]:
            print(f"  {r['case']:32} {r['model']:24} {r['outcome']:15} {final['failed'] if final else ''}")
    for model, s in summary.items():
        print(f"{model}: {json.dumps(s)}")
    if run.stop or run.dropped:
        print(f"stopped early: {run.stop or run.dropped}")
    if args.out:
        report = {
            "date": datetime.now(UTC).isoformat(timespec="seconds"),
            "mode": "live" if args.live else f"dry run ({args.script} script): not AI performance",
            "cases_sha256": CASES_SHA256,
            "extraction_prompt_sha256": hashlib.sha256(SYSTEM.encode()).hexdigest(),
            "requests_sent": sum(r["requests"] for r in run.rows),
            "stopped": run.stop, "models_dropped": run.dropped,
            "summary": summary, "health": client.health.snapshot(), "rows": run.rows,
        }  # fmt: skip
        args.out.write_text(json.dumps(report, indent=1, ensure_ascii=False) + "\n")
    return 0


if __name__ == "__main__":
    if "--live" not in sys.argv:
        block_network()
    sys.exit(main())
