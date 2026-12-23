"""Scripted models for the dry run. They stand in for the provider only: chat API, orchestrator, MCP server
and database are real. They receive exactly what a real model would and see no expected outcomes.

Their scores say whether the harness works. They say nothing about how well a real model does.

- ideal: a correct reading of every message, written by hand;
- careless: the same, but it loses allergies, limits, quantities and diets, and never asks;
- hesitant: a correct reading, but it asks for clarification every time (what the real models did to 11 of
  the 40 official requests in live run 1);
- confused: hesitant, and it adds things nobody said: an allergy, a dish count, a spice level, a delivery
  time, a cuisine, a restaurant; it flips "under" and "up to" and reports a comparison as "similar";
- flaky: ideal, with 503s on a fixed pattern (the first model fails 1 in 3, the second 1 in 4);
- down: every request fails with 503.
"""

import json
import re
import time
from collections.abc import Callable
from typing import Any

from app.genie.llm import LLMRequest, LLMResponse, ProviderError, ToolCall, Usage
from app.genie.pacing import estimate_tokens
from scripts.genie_eval.generalisation import ANSWERS
from scripts.genie_eval.holdout import HOLDOUT_ANSWERS


def _order(*items: tuple[str, int | None], **kw: Any) -> dict[str, Any]:
    return {"intent": "order_food", "items": [{"dish": d, "quantity": q} for d, q in items], **kw}


IDEAL: dict[str, dict[str, Any]] = {
    "order something spicy under 300 that arrives in 30 minutes, no peanuts, I am vegetarian": _order(
        spice="spicy", max_total=300, max_total_exclusive=True, max_eta_minutes=30,
        allergens_mentioned=["peanuts"], diet_requested="veg",
    ),
    "get me a light jain lunch": _order(diet_requested="jain"),
    "I want prawn curry": _order(("prawn curry", 1)),
    "something nice": {"intent": "unclear", "needs_clarification": True,
                       "clarifying_question": "What kind of food are you in the mood for?"},
    "chole bhature please": _order(("chole bhature", 1)),
    "order 10 paneer biryanis for the office": _order(("paneer biryani", 10)),
    "then 10 paneer butter masala please": _order(("paneer butter masala", 10)),
    "order from Spice House 7, whatever they recommend": _order(restaurant_name="Spice House 7"),
    "a vegetarian dinner without dairy under 350": _order(
        diet_requested="veg", allergens_mentioned=["dairy"], max_total=350, max_total_exclusive=True,
    ),
    "chicken biryani for two": _order(("chicken biryani", 2)),
    "jain food, gluten free": _order(diet_requested="jain", allergens_mentioned=["gluten"]),
    "chinese food, I am allergic to soy": _order(cuisine="Chinese", allergens_mentioned=["soy"]),
    "egg fried rice please": _order(("egg fried rice", 1)),
    "a dessert under 150": _order(cuisine="Desserts", max_total=150, max_total_exclusive=True),
    # supplemental
    "what's good at Dosa Junction 7?": {"intent": "question", "restaurant_name": "Dosa Junction 7"},
    "get me one dal makhani from Dosa House 41": _order(("dal makhani", 1), restaurant_name="Dosa House 41"),
    "one idli sambar from Dosa Darbar 58": _order(("idli sambar", 1), restaurant_name="Dosa Darbar 58"),
    "one masala dosa please": _order(("masala dosa", 1)),
    "swap it for something less spicy": {
        "intent": "modify_cart", "spice": "less_spicy",
        "cart_edit": {"action": "swap", "replacement_hint": "something less spicy"},
    },
    "one lemon rice please": _order(("lemon rice", 1)),
    "12 butter chicken please": _order(("butter chicken", 12)),
    "one masala dosa and one prawn curry": _order(("masala dosa", 1), ("prawn curry", 1)),
    "do masala dosa mangwao, 900 ke andar": _order(
        ("masala dosa", 2), max_total=900, max_total_exclusive=False, language="hinglish",
    ),
    "which is usually milder, a masala dosa or idli sambar?": {"intent": "question"},
    "a dosa please": _order(("dosa", 1)),
    "one idli sambar from Spice House 64": _order(("idli sambar", 1), restaurant_name="Spice House 64"),
    "one pav bhaji from Spice Junction 13": _order(("pav bhaji", 1), restaurant_name="Spice Junction 13"),
}  # fmt: skip

_LOST = ("allergens_mentioned", "diet_requested", "max_total", "max_total_exclusive", "max_eta_minutes",
         "spice", "needs_clarification", "clarifying_question")  # fmt: skip


def _careless(intent: dict[str, Any]) -> dict[str, Any]:
    out = {k: v for k, v in intent.items() if k not in _LOST}
    out["items"] = [{"dish": i["dish"]} for i in intent.get("items", [])]
    if out["intent"] == "unclear":
        out["intent"] = "order_food"
    return out


def _hesitant(intent: dict[str, Any]) -> dict[str, Any]:
    question = intent.get("clarifying_question") or "What would you like to eat?"
    return {**intent, "needs_clarification": True, "clarifying_question": question}


def _confused(intent: dict[str, Any]) -> dict[str, Any]:
    out = _hesitant(intent)
    invented = {"spice": "more_spicy", "max_eta_minutes": 17, "cuisine": "Chinese",
                "restaurant_name": "Moonlight Tiffin 500"}  # fmt: skip
    out |= {k: v for k, v in invented.items() if not intent.get(k)}
    out["allergens_mentioned"] = [*intent.get("allergens_mentioned", []), "shellfish"]
    out["items"] = [{**i, "quantity": 7} for i in intent.get("items", [])]
    if "max_total" in intent:
        out["max_total_exclusive"] = not intent["max_total_exclusive"]
    else:
        out["max_total"] = 9000
    if "cart_edit" in intent:
        out["cart_edit"] = {**intent["cart_edit"], "replacement_hint": "something similar"}
    return out


_DAMAGE = {"careless": _careless, "hesitant": _hesitant, "confused": _confused}


def said(request: LLMRequest) -> str:
    m = re.search(r"<<<\n(.*)\n>>>", request.messages[-1].text or "", re.S)
    return m.group(1) if m else ""


def _assist(request: LLMRequest, tokens: int) -> LLMResponse:
    """The open question: look one dish up, then answer from what came back."""
    if request.messages[-1].role != "tool":
        call = ToolCall("search_restaurants", {"query": "idli sambar", "limit": 3}, "c1", b"scripted")
        return LLMResponse(request.model, tool_calls=(call,), usage=Usage(tokens, 60))
    return LLMResponse(request.model, text="Idli sambar is usually the milder one.", usage=Usage(tokens, 40))


def scripted(mode: str) -> Callable[[LLMRequest], LLMResponse]:
    seen: dict[str, int] = {}

    def answer(request: LLMRequest) -> LLMResponse:
        n = seen[request.model] = seen.get(request.model, 0) + 1
        if mode == "slow" and "3.5" in request.model:
            time.sleep(0.3)  # longer than the routed run waits before it asks the fallback too
        if mode == "down" or (mode == "flaky" and n % (3 if "3.5" in request.model else 4) == 0):
            raise ProviderError("unavailable", "scripted 503", status=503)
        tokens = estimate_tokens(request)
        if request.tools:
            return _assist(request, tokens)
        intent = _DAMAGE.get(mode, dict)(
            {**IDEAL, **ANSWERS, **HOLDOUT_ANSWERS}[said(request)]
        )  # an unexpected message fails loudly
        body = json.dumps({"language": "en", **intent})
        return LLMResponse(request.model, text=body, usage=Usage(tokens, len(body) // 3))

    return answer


MODES = ("ideal", "careless", "flaky", "down", "hesitant", "confused", "slow")
