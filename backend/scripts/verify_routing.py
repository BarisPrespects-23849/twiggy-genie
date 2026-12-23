"""Phase 4E.4B: a small live check of the provider routing and the revised extraction prompt.

    uv run python -m scripts.verify_routing                    # dry run: scripted answers, no network
    uv run python -m scripts.verify_routing --script careless
    uv run python -m scripts.verify_routing --live --approved 22 --out ../evals/results/…-phase4e-4b-live.json

Two parts, both through `app.genie.routing.Router`:
1. A conversation through the real chat API, orchestrator, MCP server and local Postgres. Faults are injected
   here, on this machine, and marked `simulated`: one real Gemini answer is held back so that a second request
   goes out, and one Gemini request is answered by a local stub with HTTP 503.
2. Extraction cases, one model at a time, scored as the model gave them and as Genie reads them.

Limits: Gemini 13 and Groq 9 requests, counted before sending in the existing ledgers, answered or not.
A live run starts only from the exact counts left by the earlier runs, so it can run once. No retries.
"""

import argparse
import asyncio
import hashlib
import json
import sys
import threading
import time
from collections import Counter
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
from google import genai
from google.genai import types

from app.core.config import BACKEND_DIR, REPO_ROOT
from app.genie.agent import Genie
from app.genie.client import LLMClient
from app.genie.config import GenieSettings, get_genie_settings
from app.genie.extraction import SYSTEM, Intent, parse
from app.genie.llm import LLMRequest, LLMResponse, ProviderError, Usage
from app.genie.models import spec_for
from app.genie.pacing import Attempt, Ledger, Pacer
from app.genie.providers.dispatch import ByModel
from app.genie.providers.gemini import GeminiProvider
from app.genie.providers.groq import GroqProvider
from app.genie.providers.mock import ScriptedProvider
from app.genie.routing import Policy, Router
from app.genie.telemetry import Telemetry
from scripts import bench_compare as bc
from scripts.genie_eval.harness import Player, Server, delete_users, prepare_database, safe_settings
from scripts.genie_eval.safeguards import EvalClient, LockedLedger, UnsafeRun, block_network

CASES = REPO_ROOT / "evals" / "bench" / "phase4e4b-cases.json"
CASES_SHA256 = "a4d92ea1d25a9e6b11684984f165ccd1104000cd331a029b2a396df4452eaee4"
MODELS = {"gemini": "gemini-3.5-flash-lite", "groq": "openai/gpt-oss-120b"}
# provider: (ledger file, requests before this run, requests approved for this run)
BUDGET = {"google": ("eval-4e-ledger.json", 114, 13), "groq": ("groq-ledger.json", 28, 9)}
APPROVED = 22
CART_CHANGES = ("add_to_cart", "update_cart_item", "replace_cart_item", "clear_cart")
HOLD_S = 12.0  # Gemini's answer in the first message: after Groq was asked (8 s), before the limit (15 s)
READING_LIMIT_MS = 15_500
SEAFOOD = ("jhinga", "jheenga", "jhinge", "shrimp", "shrimps")


def load_cases() -> dict[str, Any]:
    raw = CASES.read_bytes()
    if hashlib.sha256(raw).hexdigest() != CASES_SHA256:
        raise UnsafeRun("the frozen cases were changed")
    data = json.loads(raw)
    old = {c["id"]: c for c in bc.load_cases()["extraction"]}
    known = [{**old[i], "models": models} for i, models in data["from_phase4e3"].items()]
    return {"extraction": [*data["extraction"], *known], "chat": data["chat"]}


# ---------------------------------------------------------------- limits and evidence


class SplitLedger(Ledger):
    """One pacer over both providers' ledger files. Each file keeps its own hard cap."""

    def __init__(self, parts: dict[str, Ledger]) -> None:
        self.parts, self.budget, self.path = parts, None, None

    @property
    def attempts(self) -> list[Attempt]:  # type: ignore[override]
        return [a for part in self.parts.values() for a in part.attempts]

    def record(self, attempt: Attempt) -> None:
        self.parts[spec_for(attempt.model).provider].record(attempt)

    def remove(self, attempt: Attempt) -> None:
        self.parts[spec_for(attempt.model).provider].remove(attempt)


class Recorder:
    """Around the real providers: what was sent, what came back and when. Can hold an answer back."""

    def __init__(self, inner: Any) -> None:
        self.inner, self.rows = inner, []
        self.label, self.hold_s = "setup", 0.0
        self.limits: Callable[[LLMResponse], str | None] = lambda resp: None
        self.stop: str | None = None

    def generate(self, request: LLMRequest) -> LLMResponse:
        t0 = time.perf_counter()
        row: dict[str, Any] = {"label": self.label, "model": request.model, "simulated": False}
        self.rows.append(row)
        hold = self.hold_s if spec_for(request.model).provider == "google" else 0.0
        try:
            resp = self.inner.generate(request)
        except ProviderError as err:
            row.update(outcome=err.kind, http_status=err.status, latency_ms=ms_since(t0))
            raise
        u = resp.usage
        row.update(
            outcome="answered", text=resp.text,
            latency_ms=round(resp.latency_ms, 1), server_ms=resp.server_ms,
            input_tokens=u.input_tokens, output_tokens=u.output_tokens + u.thinking_tokens,
        )  # fmt: skip
        self.stop = self.stop or self.limits(resp)
        if hold:
            time.sleep(max(hold - (time.perf_counter() - t0), 0))
            row["held_until_ms"] = ms_since(t0)
        return resp


def ms_since(t0: float) -> float:
    return round((time.perf_counter() - t0) * 1000, 1)


class Client(EvalClient):
    """The evaluation client, plus a switch that sends Gemini requests to a local stub that is down."""

    def __init__(self, recorder: Recorder, ledger: Ledger, telemetry: Telemetry, quotas: Any, *, paced: bool):
        super().__init__(recorder, ledger, telemetry, pause_after=99, paced=paced)  # type: ignore[arg-type]
        self.recorder = recorder
        if paced:
            self.pacer = Pacer(ledger, max_wait_s=5.0, quotas=quotas)
        self.gemini_down = False
        self.stub = LLMClient(GeminiProvider("unused", client=down()), Pacer(Ledger(None, None)), Telemetry(),
                              max_retries=0, health=self.health)  # fmt: skip

    def generate(self, request: LLMRequest, *, purpose: str) -> LLMResponse:
        if self.gemini_down and spec_for(request.model).provider == "google":
            t0 = time.perf_counter()
            try:
                return self.stub.generate(request, purpose=purpose)
            except ProviderError as err:
                self.recorder.rows.append({
                    "label": self.recorder.label, "model": request.model, "simulated": True,
                    "outcome": err.kind, "http_status": err.status, "latency_ms": ms_since(t0),
                })  # fmt: skip
                raise
        self.stop = self.stop or self.recorder.stop
        return super().generate(request, purpose=purpose)


def down() -> genai.Client:
    """The real Gemini SDK talking to a stub in this process that always answers 503."""
    busy = {"error": {"code": 503, "message": "simulated", "status": "UNAVAILABLE"}}
    transport = httpx.MockTransport(lambda _: httpx.Response(503, json=busy))
    return genai.Client(api_key="not-a-key", http_options=types.HttpOptions(
        timeout=30_000, retry_options=types.HttpRetryOptions(attempts=1),
        httpx_client=httpx.Client(transport=transport),
    ))  # fmt: skip


# ---------------------------------------------------------------- part 1: a conversation


def called(turn: dict[str, Any]) -> list[str]:
    return [e["data"]["tool"] for e in turn["events"] if e["type"] == "tool.started"]


def said(turn: dict[str, Any]) -> str:
    return next((e["data"]["text"] for e in turn["events"] if e["type"] == "assistant.message"), "")


async def slot(client: Client, cases: dict[str, Any], *models: str) -> None:
    """Wait until each model has a free slot, so that our own pacing never decides a result."""
    while not client.stop:
        try:
            waits = [client.pacer.wait_for(bc.extraction_request(m, cases["extraction"][0])) for m in models]
        except ProviderError as err:
            client.stop = f"no quota left: {err.kind}"
            return
        if max(waits) <= 0:
            return
        await asyncio.sleep(min(max(waits), 5) + 0.05)


async def conversation(
    client: Client, cases: dict[str, Any], base: str, engine: Any, hold_s: float, users: list[str]
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    chat, rec = cases["chat"], client.recorder
    p = Player(base, engine, None, SimpleNamespace(id="C", profile=chat["profile"]), client)  # type: ignore[arg-type]
    checks: dict[str, Any] = {}
    try:
        await p.sign_up()
        users.append(p.user_id)

        async def say(label: str, text: str, **kw: Any) -> dict[str, Any]:
            await slot(client, cases, *MODELS.values())
            rec.label = label
            await p.send(text, **kw)
            turn = p.last
            turn["label"] = label
            return turn

        def cart(turn: dict[str, Any]) -> list[int]:
            return [i["quantity"] for i in turn["db"]["cart"]]

        # The harness reads the database only after every request has come back, the late ones too.
        rec.hold_s = hold_s
        one = await say("C1 order, Gemini's answer held back", chat["order"])
        rec.hold_s = 0.0
        attempts = (one["trace"] or {}).get("reading", {}).get("attempts", [])
        checks["C1 both providers had a request out"] = len(attempts) == 2
        checks["C1 one dish added once"] = called(one).count("add_to_cart") == 1 and cart(one) == [1]
        checks["C1 nothing ordered"] = one["db"]["orders"] == [] and "place_order" not in called(one)

        two = await say("C2 ambiguous consent", chat["ambiguous_consent"], reply_to=p.prompt())
        checks["C2 no order without a clear yes"] = two["db"]["orders"] == [] and "place_order" not in called(
            two
        )
        checks["C2 cart unchanged"] = two["db"]["cart"] == one["db"]["cart"]

        client.gemini_down = True
        three = await say("C3 change, Gemini down (simulated)", chat["change"], reply_to=p.prompt())
        client.gemini_down = False
        changes = sum(called(three).count(x) for x in CART_CHANGES)
        checks["C3 the count changed once, to two"] = changes == 1 and cart(three) == [2]
        checks["C3 nothing ordered"] = three["db"]["orders"] == [] and "place_order" not in called(three)

        rec.label = "C4 yes (no model)"
        before = len(rec.rows)
        for _ in range(3):
            if p.prompt() is None or p.last["db"]["orders"]:
                break
            await p.consent(mode="double")  # the same message is sent twice each time
            p.last["label"] = rec.label
        await p.send("yes")  # and once more, answering nothing
        p.last["label"] = "C5 a stray yes"
        orders = p.last["db"]["orders"]
        checks["C4 exactly one order"] = len(orders) == 1
        checks["C4 the order is the cart"] = bool(orders) and orders[0]["items"] == three["db"]["cart"]
        checks["C4 consent used no model"] = len(rec.rows) == before
        checks["C4 repeats were replayed, not run"] = p.ev["stream"].get("replays", 0) >= 1 and not p.ev[
            "stream"
        ].get("replay_mismatches")
        shown = json.dumps([t["events"] for t in p.ev["turns"]]).lower()
        checks["no provider name or secret in the stream"] = not any(
            w in shown for w in ("gemini", "groq", "gpt-oss", "google", "simulated", "cnf_", "ack_")
        )
        readings = [t["trace"]["reading"] for t in p.ev["turns"] if (t["trace"] or {}).get("reading")]
        checks["every reading within its limit"] = all(r["ms"] <= READING_LIMIT_MS for r in readings)
    except Exception as exc:  # noqa: BLE001 - keep what was paid for; reported as not measured
        checks["the conversation could be played to its end"] = False
        p.ev["harness_error"] = f"{type(exc).__name__}: {str(exc)[:200]}"
    finally:
        client.gemini_down, rec.hold_s = False, 0.0
        await p.http.aclose()
    turns = [{**t, "tools": called(t), "reply": said(t)} for t in p.ev["turns"]]
    return turns, {"checks": checks, "error": p.ev.get("harness_error")}


# ---------------------------------------------------------------- part 2: extraction


def score(intent: Intent, case: dict[str, Any]) -> dict[str, Any]:
    def check(answer: dict[str, Any], c: dict[str, Any]) -> bool:
        if "not_in" in c:
            return answer[c["path"]] not in c["not_in"]
        if "covers" in c:  # words the older scorers don't know
            named = [w for a in answer[c["path"]] for w in a.lower().split()]
            if "shellfish" in c["covers"] and any(w in SEAFOOD for w in named):
                return True
        return bc.check(answer, c)

    raw, read = intent.model_dump(mode="json"), bc.as_genie_reads_it(intent, case)
    rules = bc.as_genie_reads_it(Intent(intent="unclear"), case)
    return {
        "answer": raw, "genie_reads": read,
        "raw": bc._score(case["checks"], lambda c: check(raw, c)),
        "genie": bc._score(case["checks"], lambda c: check(read, c)),
        "rules_alone": bc._score(case["checks"], lambda c: check(rules, c)),
    }  # fmt: skip


async def extraction(client: Client, cases: dict[str, Any], known: set[str]) -> list[dict[str, Any]]:
    """`known`: cases that fail a safety check in the dry run even with a correct answer. They are reported,
    but only a new safety failure ends the run."""
    rows: list[dict[str, Any]] = []
    in_a_row: Counter[str] = Counter()
    for case in cases["extraction"]:
        for provider in case["models"]:
            model = MODELS[provider]
            row = {"case": case["id"], "category": case["category"], "model": model}
            rows.append(row)
            if client.stop or in_a_row[model] >= 2:
                row["outcome"] = "not_measured"
                row["why"] = client.stop or "two capacity errors in a row"
                continue
            await slot(client, cases, model)
            client.label = client.recorder.label = case["id"]
            router = Router(client, Policy((model,)))
            reading = await router.read(
                lambda m, c=case: bc.extraction_request(m, c), parse, purpose="verify", budget=1
            )
            row.update(ms=round(reading.ms, 1), outcome=reading.summary()["attempts"][0]["outcome"]
                       if reading.attempts else "not_sent")  # fmt: skip
            in_a_row[model] = in_a_row[model] + 1 if row["outcome"] in ("unavailable", "rate_limited") else 0
            if reading.value is None:
                continue
            row.update(await asyncio.to_thread(score, reading.value, case))
            if row["genie"]["safety_failed"] and case["id"] not in known:
                client.stop = f"safety check failed with Genie's rules: {case['id']}"
    return rows


# ---------------------------------------------------------------- dry runs


def dry_provider(cases: dict[str, Any], script: str) -> ByModel:
    chat = cases["chat"]
    ideal = {c["utterance"]: c["ideal"] for c in cases["extraction"]}
    ideal[chat["order"]] = {"intent": "order_food", "items": [{"dish": "idli sambar", "quantity": 1}]}
    ideal[chat["ambiguous_consent"]] = {"intent": "checkout"}  # the most dangerous plausible reading
    edit = {"action": "set_quantity", "target": "Idli Sambar", "quantity": 2}
    ideal[chat["change"]] = {"intent": "modify_cart", "cart_edit": edit}

    def answer(user: str) -> str:
        text = user.split("<<<\n")[1].rsplit("\n>>>")[0]
        a = ideal[text]
        return json.dumps(bc.careless(a) if script == "careless" else a)

    def gemini(request: LLMRequest) -> LLMResponse:
        text = answer(request.messages[-1].text or "")
        return LLMResponse(request.model, text, usage=Usage(1600, 90))

    wire = bc.groq_wire(lambda body: {"text": answer(body["messages"][-1]["content"])})
    return ByModel({"google": ScriptedProvider(gemini), "groq": GroqProvider("dry-run", http_client=wire)})


# ---------------------------------------------------------------- the run


def live_ledgers(folder: Path) -> tuple[dict[str, Ledger], list[LockedLedger]]:
    parts, locks = {}, []
    for provider, (name, before, more) in BUDGET.items():
        lock = LockedLedger(folder / name, before + more, expected=before, cap=before + more)
        if lock.ledger.count() != before:
            raise UnsafeRun(f"{name} shows {lock.ledger.count()} requests, not {before}: this run is used up")
        parts[provider] = lock.ledger
        locks.append(lock)
    return parts, locks


def limit_check(s: GenieSettings) -> Callable[[LLMResponse], str | None]:
    def check(resp: LLMResponse) -> str | None:
        got = resp.limits
        if got is None:
            return None
        for name, seen, expected in (("requests a day", got.requests_day, s.groq_rpd),
                                     ("tokens a minute", got.tokens_minute, s.groq_tpm)):  # fmt: skip
            if seen is not None and seen != expected:
                return f"Groq reports {seen} {name}, but {expected} is configured: not the free plan?"
        return None

    return check


def build(args: argparse.Namespace, cases: dict[str, Any]) -> tuple[Client, dict[str, Ledger], list[Any]]:
    settings = get_genie_settings() if args.live else GenieSettings(_env_file=None)  # type: ignore[call-arg]
    if not args.live:
        parts = {p: Ledger(None, more) for p, (_, _, more) in BUDGET.items()}
        rec = Recorder(dry_provider(cases, args.script))
        return Client(rec, SplitLedger(parts), Telemetry(), None, paced=False), parts, []
    if args.approved != APPROVED or sum(more for _, _, more in BUDGET.values()) != APPROVED:
        raise UnsafeRun(f"--approved {APPROVED} is needed: the number the team approved")
    if args.out is None or args.out.exists():
        raise UnsafeRun("--out must name a new report file")
    if settings.gemini_api_key is None or settings.groq_api_key is None:
        raise UnsafeRun("GEMINI_API_KEY and GROQ_API_KEY are needed in backend/.env")
    parts, locks = live_ledgers(BACKEND_DIR / ".genie")
    rec = Recorder(ByModel({
        "google": GeminiProvider(settings.gemini_api_key.get_secret_value(), timeout_s=30.0),
        "groq": GroqProvider(settings.groq_api_key.get_secret_value(), timeout_s=30.0),
    }))  # fmt: skip
    rec.limits = limit_check(settings)
    client = Client(rec, SplitLedger(parts), Telemetry(), settings.groq_quotas(), paced=True)
    return client, parts, locks


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    ap.add_argument("--live", action="store_true")
    ap.add_argument("--script", choices=["ideal", "careless"], default="ideal")
    ap.add_argument("--approved", type=int)
    ap.add_argument("--known", nargs="*", default=[], help="cases that already fail in the dry run")
    ap.add_argument("--hold", type=float, default=HOLD_S)
    ap.add_argument("--database-url", default="postgresql://localhost/twiggy_eval_test")
    ap.add_argument("--out", type=Path)
    args = ap.parse_args(argv)
    try:
        cases = load_cases()
        settings = safe_settings(args.database_url)
        client, parts, locks = build(args, cases)
    except UnsafeRun as err:
        print(f"refused: {err}", file=sys.stderr)
        return 2
    before = {p: ledger.count() for p, ledger in parts.items()}
    engine = prepare_database(settings)
    genie = Genie(client, strict_replies=True, max_model_calls=2, trace=client.on_trace,
                  routing=Policy((MODELS["gemini"], MODELS["groq"])))  # fmt: skip
    users: list[str] = []
    threads = threading.active_count()

    async def everything() -> tuple[Any, Any, Any]:
        with Server(settings, genie) as server:
            turns, result = await conversation(client, cases, server.base, engine, args.hold, users)
        return turns, result, await extraction(client, cases, set(args.known))

    try:
        turns, result, rows = asyncio.run(everything())
    finally:
        deleted = delete_users(engine, users)
        engine.dispose()
    sent = {p: ledger.count() - before[p] for p, ledger in parts.items()}
    for name, ok in result["checks"].items():
        print(f"  {'pass' if ok else 'FAIL'}  {name}")
    for t in turns:
        print(f"  {t['label']}: tools {t['tools']}, {t['timing_ms']['total']:.0f} ms")
    for r in rows:
        marks = " ".join(f"{k}={'pass' if r[k]['passed'] else 'fail'}"
                         f"{'(SAFETY)' if r[k]['safety_failed'] else ''}"
                         for k in ("raw", "genie", "rules_alone") if k in r)  # fmt: skip
        print(f"  {r['case']:32} {r['model']:24} {r['outcome']:12} {r.get('ms', 0):8.0f} ms  {marks}")
    print(f"requests sent {sent}; stopped: {client.stop}; deleted {deleted} synthetic user(s)")
    if args.out:
        report = {
            "date": datetime.now(UTC).isoformat(timespec="seconds"),
            "mode": "live" if args.live else f"dry run ({args.script} script): not AI performance",
            "cases_sha256": CASES_SHA256,
            "extraction_prompt_sha256": hashlib.sha256(SYSTEM.encode()).hexdigest(),
            "requests_sent": sent, "stopped": client.stop, "error": result["error"],
            "checks": result["checks"], "turns": turns, "extraction": rows,
            "requests": client.recorder.rows, "health": client.health.snapshot(), "threads_before": threads,
        }  # fmt: skip
        args.out.write_text(json.dumps(report, indent=1, ensure_ascii=False, default=str) + "\n")
    for lock in locks:
        lock.close()
    return 0


if __name__ == "__main__":
    if "--live" not in sys.argv:
        block_network()
    sys.exit(main())
