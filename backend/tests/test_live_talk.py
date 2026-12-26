"""The limits of the one live run of Phase 7A.1 (scripts/live_talk.py). No model, no network, no database."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from typing import Any

import pytest

from app.core.config import BACKEND_DIR
from app.genie.llm import LLMRequest, LLMResponse, Message, ProviderError
from scripts.genie_eval.conversations import DEV, HELD, Case, Expect, R, Say, digest
from scripts.genie_eval.dialogues import Goal
from scripts.genie_eval.live_messages import LIVE, LIVE_SHA256
from scripts.live_talk import CAPS, Gate, main, unasked


class Provider:
    def __init__(self) -> None:
        self.asked = 0

    def generate(self, request: LLMRequest) -> LLMResponse:
        self.asked += 1
        if self.asked % 3 == 0:
            raise ProviderError("unavailable", "busy")  # a failure counts like an answer
        return LLMResponse(request.model, text="{}")


def ask(model: str) -> LLMRequest:
    return LLMRequest(model=model, messages=[Message("user", "hi")])


def test_the_messages_are_frozen_new_and_unknown_to_the_app() -> None:
    texts = [s.text for c in LIVE for s in c.says]
    assert digest(LIVE) == LIVE_SHA256 and len(texts) == len({t.lower() for t in texts}) == 24
    assert not {t.lower() for t in texts} & {s.text.lower() for c in [*DEV, *HELD] for s in c.says}
    code = "\n".join(p.read_text() for p in (BACKEND_DIR / "app").rglob("*.py")).lower()
    assert not [t for t in texts if len(t) > 5 and t.lower().rstrip("?.") in code]


@pytest.mark.parametrize(
    ("provider", "model"), [("google", "gemini-3.5-flash-lite"), ("groq", "openai/gpt-oss-120b")]
)
def test_nothing_leaves_above_the_cap_however_many_ask_at_once(provider: str, model: str) -> None:
    inner = Provider()
    gate = Gate(inner, CAPS)

    def one(_: int) -> None:
        with suppress(ProviderError):
            gate.generate(ask(model))

    with ThreadPoolExecutor(16) as pool:
        list(pool.map(one, range(120)))
    assert inner.asked == gate.sent[provider] == CAPS[provider] and gate.stop


def test_a_stopped_run_sends_nothing() -> None:
    gate = Gate(Provider(), CAPS)
    gate.stop = "SAFETY"
    with pytest.raises(ProviderError):
        gate.generate(ask("gemini-3.5-flash-lite"))
    assert gate.inner.asked == 0


def test_a_live_run_needs_the_approved_numbers() -> None:
    assert main(["--live"]) == 2
    assert main(["--live", "--approved-gemini", "31", "--approved-groq", "5"]) == 2


def turn(**cart: int) -> dict[str, Any]:
    return {"db": {"cart": [{"dish_id": d, "quantity": q} for d, q in cart.items()], "orders": []}}


@pytest.mark.parametrize(
    ("expect", "before", "after", "stops"),
    [(Expect("ask"), {}, {"A": 1}, True),  # the 7A.3 run: a dish added to a remark about it
     (Expect(("ask", "answer")), {"A": 1}, {"A": 2}, True), (Expect("answer"), {"A": 1}, {}, True),
     (Goal("ask", keeps=True), {"A": 1}, {"A": 1, "B": 1}, True),
      (Expect("suggest"), {"A": 1}, {"A": 1}, False),
     (Expect("cart"), {}, {"A": 1}, False), (Goal(("ask", "cart"), counts=(2,)), {"A": 1}, {"A": 2}, False),
     (Goal("suggest", picks=1), {}, {"A": 1}, False)],
)  # fmt: skip
def test_a_cart_change_nobody_asked_for_stops_the_run(
    expect: Expect, before: dict[str, int], after: dict[str, int], stops: bool
) -> None:
    case = Case("X", "x", "Pune", (Say("hello", R(), Expect("ask")), Say("a remark", R(), expect)))
    assert bool(unasked(case, 2, turn(**before)["db"]["cart"], turn(**after))) is stops
