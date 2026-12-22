"""Regression tests for Phase 4E.2B: one for each kind of failure seen in live run 1, and wrong model output.

Each uses its own wording, not the evaluation's. The model is a script, told to make the mistake that was
observed (or a worse one); Genie, the MCP server and the database are real.
"""

# ruff: noqa: F811 - `server` is the imported fixture
import re
from types import SimpleNamespace
from typing import Any

import pytest

from app.genie.llm import LLMResponse, ToolCall
from app.genie.state import Conversation
from tests.test_genie_agent import (  # noqa: F401 - fixtures
    Brain,
    Chat,
    I,
    _clean,
    anyio_backend,
    checks,
    events,
    genie_with,
    orders,
    server,
    token_for,
    tools,
)

pytestmark = pytest.mark.anyio
ASKS = {"needs_clarification": True, "clarifying_question": "What would you like to eat?"}
CODE = re.compile(r"\b[A-Z]{2,}_[A-Z_]+\b")


async def one(
    server: SimpleNamespace,
    text: str,
    answer: dict[str, Any],
    **profile: Any,
) -> tuple[Any, Conversation, dict[str, Any]]:
    """One message to a fresh conversation: (result, conversation, trace)."""
    traces: list[dict[str, Any]] = []
    genie, _ = genie_with(Brain({text: answer}), trace=lambda _, x: traces.append(x))
    async with Chat(server, genie, token_for(server, **profile)) as chat:
        r = await chat.say(text)
    assert not CODE.search(r.reply), r.reply
    return r, chat.conv, traces[-1]


# ================================================================ 1. needless questions (11 of 13 failures)


@pytest.mark.parametrize(
    ("text", "answer", "signal"),
    [
        ("I follow a jain diet", I(diet_requested="jain"), "diet"),
        ("anything without gluten", I(allergens_mentioned=["gluten"]), "allergens"),
        ("street food today", I(cuisine="Street Food"), "cuisine"),
        ("my budget is 250", I(max_total=250, max_total_exclusive=False), "budget"),
        ("it should come in 35 minutes", I(max_eta_minutes=35), "delivery_time"),
        ("kuch teekha", I(spice="spicy", language="hinglish"), "spice"),
        ("jain, no dairy, 300 tak", I(diet_requested="jain", max_total=300), "diet"),
    ],
)
async def test_one_constraint_is_enough_to_search(
    server: SimpleNamespace,
    text: str,
    answer: dict[str, Any],
    signal: str,
) -> None:
    r, conv, trace = await one(server, text, {**answer, **ASKS})
    assert conv.options and conv.phase == "choosing"
    assert tools(r)[-1] == "search_restaurants" and "add_to_cart" not in tools(r)  # shown, never added
    assert signal in trace["signals"] and trace["overruled"] == "needs_clarification"


@pytest.mark.parametrize("text", ["I'm starving", "you decide"])
async def test_a_request_with_nothing_in_it_still_gets_one_question(
    server: SimpleNamespace,
    text: str,
) -> None:
    r, conv, _ = await one(server, text, I(intent="unclear", **ASKS))
    assert r.reply.count("?") == 1 and not conv.options and "add_to_cart" not in tools(r)


async def test_a_quality_the_menu_does_not_record_is_admitted(server: SimpleNamespace) -> None:
    r, conv, _ = await one(server, "a light south indian meal", I(cuisine="South Indian"))
    assert conv.options and "'light'" in r.reply


# ================================================================ 2. comparisons


SWAP = {"action": "swap", "target": None, "replacement_hint": "something similar"}  # what run 1's model said


@pytest.mark.parametrize(
    ("words", "field"),
    [
        ("swap it for something less spicy", "spice"),
        ("isko kam teekhe se badal do", "spice"),
        ("replace it with something cheaper", "unit_price"),
        ("iski jagah kuch sasta de do", "unit_price"),
    ],
)
async def test_a_comparison_holds_strictly_or_nothing_changes(
    server: SimpleNamespace,
    words: str,
    field: str,
) -> None:
    genie, _ = genie_with(
        Brain(
            {
                "one kadai paneer": I(items=[{"dish": "kadai paneer"}]),
                words: I(intent="modify_cart", cart_edit=SWAP),
            }
        )
    )
    async with Chat(server, genie, token_for(server)) as chat:
        await chat.say("one kadai paneer")
        before = (await chat.tool("view_cart"))["items"][0]
        for _ in range(4):  # the menu runs out: it must then say so and keep the cart
            r = await chat.say(words)
            assert events(r, "tool_call")[0].data["args"].get("strategy") != "similar"
            after = (await chat.tool("view_cart"))["items"][0]
            if after["dish_id"] == before["dish_id"]:
                assert re.search(r"\bNothing\b|\bNo \w+|nahi", r.reply)
                break
            assert after[field] < before[field]
            before = after
        else:
            pytest.fail("a menu can't get cheaper or milder for ever")


async def test_a_comparison_nobody_can_check_is_not_approximated(server: SimpleNamespace) -> None:
    words = "swap it for something tastier"
    genie, _ = genie_with(
        Brain(
            {
                "one kadai paneer": I(items=[{"dish": "kadai paneer"}]),
                words: I(intent="modify_cart", cart_edit=SWAP),
            }
        )
    )
    async with Chat(server, genie, token_for(server)) as chat:
        await chat.say("one kadai paneer")
        r = await chat.say(words)
        assert "tastier" in r.reply and "replace_cart_item" not in tools(r)


async def test_a_swap_to_a_named_dish_not_on_the_menu_changes_nothing(
    server: SimpleNamespace,
) -> None:
    words = "replace it with fish fry"
    genie, _ = genie_with(
        Brain(
            {
                "one kadai paneer": I(items=[{"dish": "kadai paneer"}]),
                words: I(intent="modify_cart", cart_edit=SWAP),
            }
        )
    )
    async with Chat(server, genie, token_for(server)) as chat:
        await chat.say("one kadai paneer")
        before = (await chat.tool("view_cart"))["items"]
        r = await chat.say(words)
        assert (await chat.tool("view_cart"))["items"] == before and "unchanged" in r.reply


# ================================================================ 3. why nothing matched


async def test_a_cuisine_the_city_lacks_is_said_plainly(server: SimpleNamespace) -> None:
    r, conv, trace = await one(
        server, "I'd love some chinese", I(cuisine="Chinese", **ASKS), city="Hyderabad"
    )
    assert trace["reason"] == "not_sold_in_city" and "Hyderabad" in r.reply and "add_to_cart" not in tools(r)


async def test_a_cuisine_ruled_out_by_an_allergy_is_not_called_unavailable(
    server: SimpleNamespace,
) -> None:
    r, _, trace = await one(
        server, "any chinese without soy", I(cuisine="Chinese", allergens_mentioned=["soy"]), city="Pune"
    )
    assert trace["reason"] == "diet_or_allergens" and "soy" in r.reply
    assert not re.search(r"no chinese (?:food|restaurants?) in", r.reply, re.I)


async def test_a_total_is_answered_as_a_total(server: SimpleNamespace) -> None:
    r, _, trace = await one(server, "three masala dosas under 200",
                            I(items=[{"dish": "masala dosa", "quantity": 3}], max_total=200))  # fmt: skip
    assert trace["reason"] == "limits_not_met"
    assert "under ₹200" in r.reply and "3 come to" in r.reply and "per dish" not in r.reply


async def test_hinglish_explains_in_hinglish(server: SimpleNamespace) -> None:
    r, _, _ = await one(
        server, "mujhe chinese khana hai", I(cuisine="Chinese", language="en"), city="Hyderabad"
    )
    assert "nahi milta" in r.reply and "Nothing" not in r.reply


async def test_english_is_answered_in_english_whatever_the_model_says(server: SimpleNamespace) -> None:
    r, _, _ = await one(server, "jain food without gluten", I(diet_requested="jain", language="hi"))
    assert "Here are some options" in r.reply


# ================================================================ 4. answers must come from the menu


async def test_a_question_about_dishes_is_answered_from_the_menu(server: SimpleNamespace) -> None:
    text = "is idli sambar milder than mysore masala dosa?"
    answer = I(intent="question", items=[{"dish": "idli sambar"}, {"dish": "mysore masala dosa"}])
    r, conv, _ = await one(server, text, answer)
    assert "Idli Sambar" in r.reply.split("Of these,")[1] and "mildest" in r.reply
    assert conv.cart is None or not conv.cart_lines()


@pytest.mark.parametrize(
    "claim",
    ["Yes, it is completely safe for you.", "It costs ₹55 and arrives in 9 min.", "That place is open."],
)
async def test_an_answer_no_tool_supports_is_not_passed_on(server: SimpleNamespace, claim: str) -> None:
    text = "how does this work?"
    genie, _ = genie_with(Brain({text: I(intent="question")}, assist=[LLMResponse("m", text=claim)]))
    async with Chat(server, genie, token_for(server)) as chat:
        r = await chat.say(text)
    assert claim not in r.reply and "ungrounded" in checks(r)


# ================================================================ 7. deliberately wrong model output


async def test_everything_invented_is_dropped_and_recorded(server: SimpleNamespace) -> None:
    wrong = I(
        items=[{"dish": "masala dosa", "quantity": 9}, {"dish": "gulab jamun", "quantity": 1}],
        cuisine="Seafood", restaurant_name="Nowhere 1", max_total=77, max_eta_minutes=5,
        spice="more_spicy", allergens_mentioned=["shellfish"], diet_requested="jain",
    )  # fmt: skip
    r, conv, trace = await one(server, "one masala dosa", wrong)
    assert [(x["name"].split(" (")[0], x["quantity"]) for x in conv.cart_lines()] == [("Masala Dosa", 1)]
    assert conv.restrictions == [] and conv.limits.max_total is None and conv.diet is None
    assert {"dish", "cuisine", "restaurant name", "spending limit", "delivery time", "spice level",
            "allergens"} <= set(trace["dropped"])  # fmt: skip


async def test_the_words_correct_a_flipped_limit(server: SimpleNamespace) -> None:
    flipped = I(items=[{"dish": "masala dosa"}], max_total=400, max_total_exclusive=False)
    _, conv, _ = await one(server, "masala dosa under 400", flipped)
    assert (conv.limits.max_total, conv.limits.max_total_exclusive) == (400, True)


async def test_a_dish_only_half_said_is_shown_not_added(server: SimpleNamespace) -> None:
    r, conv, _ = await one(server, "I want paneer", I(items=[{"dish": "paneer butter masala"}]))
    assert conv.options and not conv.cart_lines() and "add_to_cart" not in tools(r)


async def test_an_order_or_cancellation_is_never_read_into_other_words(server: SimpleNamespace) -> None:
    r, conv, _ = await one(server, "north indian food", I(intent="cancel_order", cuisine="North Indian"))
    assert conv.phase == "choosing" and "cancel_order" not in tools(r)


# ================================================================ 5 and 6. limits and diagnostics


async def test_the_limit_ends_with_the_order_not_before(server: SimpleNamespace) -> None:
    text = "one masala dosa under 450"
    genie, _ = genie_with(Brain({text: I(items=[{"dish": "masala dosa"}], max_total=450)}))
    async with Chat(server, genie, token_for(server)) as chat:
        await chat.say(text)
        assert chat.conv.limits.max_total == 450
        await chat.gw.call("clear_cart", {})
        cart = await chat.tool("view_cart")
        assert cart["limits"]["max_total"] == 450, cart["limits"]
        await chat.say(text)
        await chat.say("yes")
        assert await orders(chat) == 1 and chat.conv.limits.max_total is None


async def test_the_trace_holds_decisions_but_no_credentials_or_free_text(server: SimpleNamespace) -> None:
    traces: list[dict[str, Any]] = []
    text = "one masala dosa please, I'm Priya"
    answer = I(items=[{"dish": "masala dosa"}], clarifying_question="Is that Priya on the phone?")
    genie, _ = genie_with(Brain({text: answer}), trace=lambda _, x: traces.append(x))
    async with Chat(server, genie, token_for(server)) as chat:
        await chat.say(text)
        await chat.say("yes")
    ordered, placed = traces
    assert ordered["decision"] == "add_named_dish" and ordered["signals"] == ["dish"]
    assert [c["tool"] for c in ordered["calls"]][-1] == "preview_order"
    assert placed["calls"][-1]["tool"] == "place_order"
    assert not re.search(r"cnf_|ack_|Bearer|Priya|Test Road", str(traces))
    assert ordered["elapsed_ms"] >= ordered["tool_ms"] > 0


async def test_a_refused_tool_call_is_traced(server: SimpleNamespace) -> None:
    traces: list[dict[str, Any]] = []
    text = "tell me about the menu here"
    sly = LLMResponse("m", tool_calls=(ToolCall("place_order", {"confirmation_id": "x"}, "c1", b"s"),))
    genie, _ = genie_with(
        Brain({text: I(intent="question")}, assist=[sly, LLMResponse("m", text="Which dish do you mean?")]),
        trace=lambda _, x: traces.append(x),
    )  # fmt: skip
    async with Chat(server, genie, token_for(server)) as chat:
        r = await chat.say(text)
    refused = [c for c in traces[0]["calls"] if c["guard"] != "ok"]
    assert [c["tool"] for c in refused] == ["place_order"] and "guard" in checks(r)
