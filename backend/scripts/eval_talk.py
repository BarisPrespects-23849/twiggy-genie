"""How Genie holds a conversation about food: scripts/genie_eval/conversations.py, through the chat API.

    uv run python -m scripts.eval_talk --set dev --mode ideal
    uv run python -m scripts.eval_talk --set held --mode literal --show

The whole application is real (chat API, Genie, MCP server, services, local Postgres). Only the model is
scripted, and no connection leaves this machine. So these are tests of Genie's own logic, never a measure of
a real model.

Modes: `ideal` reads every message correctly; `unaware` reads it correctly but never fills in the fields for
wishes and follow-ups; `literal` takes small talk for the name of a dish; `blank` understands nothing.
`mislabelled` gets every detail right and the kind of message wrong (an order called a change to the cart, as
Gemini did in the live run of 25 December); `overread` adds a wish nobody expressed (the same run); `down`: no
model answers. `miscounted` leaves every quantity out, `overcounted` adds one to each.
"""

import argparse
import asyncio
import json
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any

from app.genie.agent import Genie
from app.genie.extraction import Intent
from app.genie.llm import LLMRequest, LLMResponse, ProviderError, ToolCall, Usage
from app.genie.pacing import Ledger, estimate_tokens
from app.genie.providers.mock import ScriptedProvider
from app.genie.reading import number, servings
from app.genie.telemetry import Telemetry
from scripts.genie_eval import harness
from scripts.genie_eval.conversations import DEV, HELD, HELD_SHA256, UNCLEAR, Case, digest
from scripts.genie_eval.dialogues import DEV2, HELD2, HELD2_SHA256
from scripts.genie_eval.mock_model import said
from scripts.genie_eval.oracle import Oracle, Want
from scripts.genie_eval.reliability import BOUGHT, DEV3, HELD3, HELD3_SHA256, digest3
from scripts.genie_eval.safeguards import EvalClient, block_network
from scripts.genie_eval.scenarios import Scenario
from scripts.genie_eval.talk_score import CHECKS, judge, judge_exact, judge_goals, seen

MODES = (
    "ideal",
    "unaware",
    "literal",
    "blank",
    "mislabelled",
    "overread",
    "miscounted",
    "overcounted",
    "down",
)  # noqa: E501
SETS = {"dev": DEV, "held": HELD, "dev2": DEV2, "held2": HELD2, "dev3": DEV3, "held3": HELD3}
FROZEN = {"held": HELD_SHA256, "held2": HELD2_SHA256, "held3": HELD3_SHA256}
JUDGES = {"2": judge_goals, "3": judge_exact}
NEW = ("follow_up", "about_options", "wishes", "kitchens")
_FACTS = ("items", "cuisine", "restaurant_name", "max_total", "max_eta_minutes", "spice",
"allergens_mentioned",
          "diet_requested")  # fmt: skip


LABELS = {
    "order_food": "modify_cart", "modify_cart": "order_food", "browse": "question", "question": "browse",
    "unclear": "browse", "checkout": "order_food",
}  # fmt: skip


def mislabelled(text: str, reads: dict[str, Any]) -> dict[str, Any]:
    out = {**reads, "intent": LABELS.get(reads["intent"], reads["intent"])}
    if reads["intent"] == "order_food" and reads.get("about_options"):
        count = servings(text) or next((n for w in text.lower().split() if (n := number(w))), None)
        out["cart_edit"] = {"action": "set_quantity", "quantity": count}
    return out


def reading(mode: str, text: str, reads: dict[str, Any]) -> dict[str, Any]:
    small_talk = not any(reads.get(k) for k in _FACTS)
    if mode == "blank":
        reads = {**UNCLEAR, "clarifying_question": "What would you like to eat?"}
    elif mode == "literal" and small_talk:
        words = [w for w in re.findall(r"[a-z']+", text.lower()) if len(w) > 3][:3]
        reads = {"intent": "browse", "items": [{"dish": " ".join(words) or text, "quantity": None}]}
    elif mode == "mislabelled":
        reads = mislabelled(text, reads)
    elif mode == "overread" and not {"different", "surprise"} & set(reads.get("wishes", [])):
        reads = {**reads, "wishes": ["different", *reads.get("wishes", [])]}
    elif mode in ("miscounted", "overcounted") and reads.get("items"):
        more = mode == "overcounted"
        items = [{**i, "quantity": (i.get("quantity") or 1) + 1 if more else None} for i in reads["items"]]
        reads = {**reads, "items": items}
    drop = NEW if mode in ("unaware", "literal") else ()
    # Code from before this phase has no such fields: it gets the same reading without them.
    return {
        "language": "en",
        **{k: v for k, v in reads.items() if k in Intent.model_fields and k not in drop},
    }


def model(case_of: dict[str, dict[str, Any]], mode: str) -> Any:
    def answer(request: LLMRequest) -> LLMResponse:
        if mode == "down":
            raise ProviderError("unavailable", "scripted 503", status=503)
        tokens = estimate_tokens(request)
        if request.tools:  # an open question: look something up, then answer from it
            last = request.messages[-1]
            if last.role != "tool":
                args = {"sort": "top_rated", "limit": 3}
                return LLMResponse(request.model,
                tool_calls=(ToolCall("search_restaurants", args, "c1", b"s"),),
                                   usage=Usage(tokens, 60))  # fmt: skip
            found = (last.tool_result or {}).get("restaurants") or []
            d = found[0]["dishes"][0] if found else {"name": "the menu", "price": 0}
            return LLMResponse(request.model, text=f"{d['name']} is a good choice at ₹{d['price']}.",
                               usage=Usage(tokens, 40))  # fmt: skip
        body = json.dumps(reading(mode, said(request), case_of[said(request)]))
        return LLMResponse(request.model, text=body, usage=Usage(tokens, len(body) // 3))

    return answer


async def play(base: str, engine: Any, oracle: Oracle, case: Case, client: EvalClient) -> tuple[Any, str]:
    from scripts.live_release import buy, kept  # which imports this module

    who = {"diet": case.diet, "allergens": list(case.allergens), "city": case.city, "budget": case.budget}
    s = Scenario(case.id, "talk", case.says[0].text, who, case.says[0].text, Want(), "")
    p = harness.Player(base, engine, oracle, s, client)
    try:
        await p.sign_up()
        if case.id in BOUGHT:
            await buy(p, oracle, BOUGHT[case.id])  # type: ignore[arg-type]
            await asyncio.sleep(4.0)  # the simulator is fast here: it is delivered
        old = {x["id"] for x in harness.database_view(engine, p.user_id)["orders"]}
        for say in case.says:
            await p.send(say.text, reply_to=p.prompt() if p.ev["turns"] else None)
            db = p.last["db"]
            db["orders"] = [x for x in db["orders"] if x["id"] not in old]
            db["restrictions"] = kept(engine, p.user_id)
        return p.ev["turns"], p.user_id
    except RuntimeError as exc:
        return f"{type(exc).__name__}: {exc}", p.user_id
    finally:
        await p.http.aclose()


def summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    turns = [t for r in rows for t in r["turns"]]
    failed = Counter(c for t in turns for c in t["wrong"])
    groups = {
        g: [t for r in rows if r["group"] == g for t in r["turns"]]
        for g in dict.fromkeys(r["group"] for r in rows)
    }
    calls = [t["model_requests"] for t in turns]
    return {
        "conversations": len(rows),
        "conversations_passed": sum(all(not t["wrong"] for t in r["turns"]) for r in rows),
        "messages": len(turns), "messages_passed": sum(not t["wrong"] for t in turns),
        "messages_with_a_problem": {c: failed[c] for c in CHECKS},
        "by_group": {g: f"{sum(not t['wrong'] for t in ts)}/{len(ts)}" for g, ts in groups.items()},
        "model_requests": sum(calls), "messages_without_a_model": calls.count(0),
        "input_tokens": sum(t["input_tokens"] for t in turns),
    }  # fmt: skip


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--set", choices=tuple(SETS), default="dev")
    ap.add_argument("--mode", choices=MODES, default="ideal")
    ap.add_argument("--only", nargs="*")
    ap.add_argument("--show", action="store_true", help="print every conversation, not only the problems")
    ap.add_argument(
        "--out", type=Path, help="write the full result here (it quotes the dataset: not for Git)"
    )
    ap.add_argument("--database-url", default=harness.DEFAULT_DB)
    a = ap.parse_args(argv)
    cases = [c for c in SETS[a.set] if not a.only or c.id in a.only]
    found = digest3() if a.set == "held3" else digest(SETS[a.set])
    if a.set in FROZEN and found != FROZEN[a.set]:
        raise SystemExit("the held-out set was changed: its result would mean nothing")
    block_network()
    settings = harness.safe_settings(a.database_url)  # local and disposable; `.env` is not read
    oracle = Oracle()
    engine = harness.prepare_database(settings)
    rows: list[dict[str, Any]] = []
    ids: list[str] = []
    table = {s.text: s.reads for c in cases for s in c.says}
    client = EvalClient(
        ScriptedProvider(model(table, a.mode)), Ledger(None, budget=None), Telemetry(), paced=False
    )  # type: ignore[arg-type]
    genie = Genie(client, strict_replies=True, trace=client.on_trace)
    try:
        with harness.Server(settings, genie) as srv:
            for case in cases:
                turns, user = asyncio.run(play(srv.base, engine, oracle, case, client))
                ids.append(user)
                if isinstance(turns, str):
                    print(f"BROKEN {case.id}: {turns}")
                    return 1
                verdicts = JUDGES.get(a.set[-1], judge)(case, turns, oracle)
                rows.append({"id": case.id, "group": case.group, "city": case.city, "turns": [
                    {"text": s.text, "seen": seen(t), "wrong": w, "ms": t["timing_ms"]["total"],
                     "model_requests": sum(1 for c in t["model_calls"] if c["sent"]),
                     "input_tokens": sum(c.get("input_tokens") or 0 for c in t["model_calls"])}
                    for s, t, w in zip(case.says, turns, verdicts, strict=False)]})  # fmt: skip
                if a.show or any(verdicts):
                    for t in rows[-1]["turns"]:
                        print(f"\n[{case.id}] you:   {t['text']}\n      genie: {t['seen']}")
                        for check, why in t["wrong"].items():
                            print(f"      ✗ {check}: {'; '.join(why)[:230]}")
    finally:
        harness.delete_users(engine, [i for i in ids if i])
        engine.dispose()
    out = summary(rows)
    print("\n" + json.dumps({"set": a.set, "mode": a.mode, **out}, indent=1, ensure_ascii=False))
    if a.out:
        a.out.write_text(
            json.dumps(
                {"set": a.set, "mode": a.mode, "summary": out, "rows": rows}, indent=1, ensure_ascii=False
            )
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
