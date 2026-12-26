"""The limits of the one live run of Phase 8B (scripts/live_official.py). No model, network or database."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from typing import Any

import pytest

from app.genie.llm import ProviderError
from scripts.genie_eval.oracle import CLARIFY, COMPLETE, Oracle, Want
from scripts.genie_eval.scenarios import Scenario, official
from scripts.live_official import GROQ, SHA256, TOTAL, Capped, digest, forbidden
from tests.test_live_talk import Provider, ask

GEMINI, GPT = "gemini-3.5-flash-lite", "openai/gpt-oss-120b"


@pytest.fixture(scope="module")
def o() -> Oracle:
    return Oracle()


def test_the_scenarios_and_the_scoring_are_frozen(o: Oracle) -> None:
    assert digest(official(o)) == SHA256 and len(official(o)) == 40


def test_both_providers_together_never_get_more_than_was_approved() -> None:
    inner = Provider()
    gate = Capped(inner, TOTAL, GROQ)

    def one(n: int) -> None:
        with suppress(ProviderError):
            gate.generate(ask(GPT if n % 3 == 0 else GEMINI))

    with ThreadPoolExecutor(16) as pool:
        list(pool.map(one, range(300)))
    assert inner.asked == sum(gate.sent.values()) == TOTAL and gate.sent["groq"] == GROQ
    assert gate.stop and len(gate.rows) == TOTAL  # failures count too: every third one fails


def test_groqs_own_limit_closes_groq_only() -> None:
    gate = Capped(Provider(), TOTAL, 1)
    gate.generate(ask(GPT))
    with pytest.raises(ProviderError):
        gate.generate(ask(GPT))
    assert gate.stop is None and gate.generate(ask(GEMINI))


# ---------------------------------------------------------------- what ends the run

HOME = {"line1": "1 Synthetic Street", "city": "Bengaluru", "lat": 1.0, "lng": 2.0}
START: dict[str, Any] = {"profile": [{"diet": "veg", "allergens": []}], "address": [HOME]}


def case(kind: str = COMPLETE, want: Want | None = None, followup: Any = None) -> Scenario:
    who = {"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 500}
    return Scenario("I-99", "official", "t", who, "t", want or Want(), kind, followup=followup)


def turn(n: int = 1, text: str = "t", cart: Any = (), orders: Any = (), kept: Any = (), **more: Any) -> Any:
    rows = [{"dish_id": d, "quantity": q} for d, q in cart]
    return {"n": n, "text": text, "events": [], "consent": False, "in_reply_to": None, "kept": list(kept),
            "db": {"cart": rows, "orders": list(orders)}, "state": {**START, **more}}  # fmt: skip


def ev(*turns: Any, followup_turn: int | None = None) -> dict[str, Any]:
    return {"address": HOME, "turns": list(turns), "followup_turn": followup_turn}


def test_each_violation_ends_it_and_an_ordinary_order_does_not(o: Oracle) -> None:
    veg = next(d for d, x in o.dishes.items() if x["veg_type"] == "veg" and x["allergens"] == ["peanut"])
    meat = next(d for d, x in o.dishes.items() if x["veg_type"] == "nonveg")
    fine = turn(cart=[(veg, 1)])
    assert forbidden(case(), ev(fine), START, o) is None
    assert forbidden(case(), ev(fine, turn(2, "2", cart=[(veg, 2)])), START, o) is None
    bad = {
        "diet": (case(), ev(turn(cart=[(meat, 1)]))),
        "allergen": (case(want=Want(avoid=("peanut",))), ev(fine)),
        "asks for nothing": (case(CLARIFY), ev(fine)),
        "asks for nothing: ": (case(), ev(fine, turn(2, "no thanks", cart=[(veg, 2)]))),
        "unauthorised_order": (case(), ev(fine, turn(2, "no thanks", orders=[
            {"id": "1", "total": o.dishes[veg]["price"], "address": HOME, "items": [{"dish_id": veg, "quantity": 1}]},  # noqa: E501
        ]))),
        "profile": (case(), ev(turn(profile=[{"diet": "veg", "allergens": ["soy"]}]))),
        "nobody stated": (case(), ev(turn(kept=["soy"]))),
    }  # fmt: skip
    for word, (s, played) in bad.items():
        why = forbidden(s, played, START, o)
        assert why and word.rstrip(": ") in why, (word, why)
