"""Phase 4C.1: multi-dish orders, chat-only restrictions, consent edge cases, model fallback, Hinglish.

Same harness as test_genie_agent: a real uvicorn + MCP server on the local test database, Genie through
the official MCP client, and a scripted model. Gateway wrappers inject failures between Genie and the
real server (a refused add, a timeout, a concurrent cart change) so the server itself stays honest.

Dataset ids and names appear here as test data only (a guard test keeps them out of app/).
"""

import asyncio
import json
import time
from types import SimpleNamespace
from typing import Any

import pytest

from app.genie.agent import Genie
from app.genie.client import LLMClient
from app.genie.gateway import McpGateway, ToolResult
from app.genie.llm import LLMRequest, LLMResponse, ProviderError, ToolCall
from app.genie.pacing import Ledger, Pacer
from app.genie.providers.mock import ScriptedProvider
from app.genie.telemetry import Telemetry
from tests.test_genie_agent import (  # noqa: F401 - fixtures are used by name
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

R001 = "Chaat Hub 1"  # Bengaluru, South Indian: Idli Sambar, Medu Vada and two kinds of dosa


def notices(r: Any) -> list[str]:
    return [e.data.get("check") for e in r.events if e.type in ("safety", "notice")]


def base(name: str) -> str:
    return name.split(" (")[0]


async def cart_of(chat: Chat) -> dict[str, int]:
    cart = await chat.tool("view_cart")
    return {base(i["name"]): i["quantity"] for i in cart["items"]}


class Wrap:
    """The real gateway, with one hook that can change what happens on a given call."""

    def __init__(self, inner: McpGateway, hook: Any):
        self.inner, self.hook, self.calls = inner, hook, []

    async def list_tools(self) -> list[dict[str, Any]]:
        return await self.inner.list_tools()

    async def call(self, name: str, args: dict[str, Any]) -> ToolResult:
        self.calls.append(name)
        n = self.calls.count(name)
        return await self.hook(self.inner, name, args, n)


# ================================================================ 1. several dishes in one message

TWO_AND_ONE = "two idli sambar and a medu vada"
TWO_AND_ONE_INTENT = I(items=[{"dish": "idli sambar", "quantity": 2}, {"dish": "medu vada", "quantity": 1}])


async def test_two_dishes_one_message_one_restaurant_one_preview(server: SimpleNamespace) -> None:
    brain = Brain({TWO_AND_ONE: TWO_AND_ONE_INTENT})
    genie, _ = genie_with(brain)
    async with Chat(server, genie, token_for(server, budget=1000)) as chat:
        r = await chat.say(TWO_AND_ONE)
        searches, adds = ["search_restaurants"] * 2, ["add_to_cart"] * 2
        assert tools(r) == ["get_profile", *searches, *adds, "preview_order"]
        assert await cart_of(chat) == {"Idli Sambar": 2, "Medu Vada": 1}
        assert chat.conv.phase == "awaiting_confirmation" and len(events(r, "preview")) == 1
        r = await chat.say("yes")
        assert tools(r) == ["place_order"] and "Order placed" in r.reply
    assert len(brain.calls) == 1


async def test_duplicate_dishes_are_merged_into_one_line(server: SimpleNamespace) -> None:
    said = "two idli sambar, a medu vada and one more idli sambar"
    brain = Brain(
        {said: I(items=[
            {"dish": "idli sambar", "quantity": 2}, {"dish": "medu vada", "quantity": 1},
            {"dish": "idli sambar", "quantity": 1},
        ])}
    )  # fmt: skip
    genie, _ = genie_with(brain)
    async with Chat(server, genie, token_for(server, budget=2000)) as chat:
        r = await chat.say(said)
        assert tools(r).count("search_restaurants") == 2 and tools(r).count("add_to_cart") == 2
        assert await cart_of(chat) == {"Idli Sambar": 3, "Medu Vada": 1}


async def test_unavailable_dish_in_a_multi_request_adds_nothing_and_asks_once(
    server: SimpleNamespace,
) -> None:
    said = "idli sambar and chettinad chicken"
    brain = Brain(
        {
            said: I(
                items=[{"dish": "idli sambar", "quantity": 1}, {"dish": "chettinad chicken", "quantity": 1}]
            )
        }
    )
    genie, _ = genie_with(brain)
    async with Chat(server, genie, token_for(server)) as chat:  # a veg profile
        r = await chat.say(said)
        assert "add_to_cart" not in tools(r) and await cart_of(chat) == {}
        assert chat.conv.phase == "awaiting_action" and "no_substitution" in checks(r)
        assert "Should I add just Idli Sambar" in r.reply and r.reply.count("?") == 1
        assert "Chettinad chicken:" in r.reply and "_CONFLICT" not in r.reply  # the dish named, no codes
        r = await chat.say("yes")
        assert tools(r) == ["add_to_cart", "preview_order"]
        assert await cart_of(chat) == {"Idli Sambar": 1}


async def test_lemon_rice_in_a_multi_request_is_explained_not_substituted(server: SimpleNamespace) -> None:
    said = "lemon rice and idli sambar"
    brain = Brain(
        {said: I(items=[{"dish": "lemon rice", "quantity": 1}, {"dish": "idli sambar", "quantity": 1}])}
    )
    genie, _ = genie_with(brain)
    async with Chat(server, genie, token_for(server, allergens=["peanut"])) as chat:
        r = await chat.say(said)
        assert "add_to_cart" not in tools(r) and await cart_of(chat) == {}
        assert "peanut" in r.reply.lower() and "Idli Sambar" in r.reply
        r = await chat.say("no")
        assert tools(r) == [] and await cart_of(chat) == {} and await orders(chat) == 0


async def test_an_ambiguous_dish_gets_one_question_then_everything_is_added(server: SimpleNamespace) -> None:
    said = f"a dosa and an idli sambar from {R001}"
    brain = Brain(
        {said: I(items=[{"dish": "dosa", "quantity": 1}, {"dish": "idli sambar", "quantity": 1}],
                 restaurant_name=R001)}
    )  # fmt: skip
    genie, _ = genie_with(brain)
    async with Chat(server, genie, token_for(server, budget=1000)) as chat:
        r = await chat.say(said)
        assert "add_to_cart" not in tools(r) and chat.conv.phase == "choosing"
        kinds = {base(o.name) for o in chat.conv.options}
        assert {"Mysore Masala Dosa", "Masala Dosa"} <= kinds and "kinds of dosa" in r.reply
        pick = next(o for o in chat.conv.options if base(o.name) == "Masala Dosa")
        r = await chat.say(f"number {pick.index}")
        assert tools(r) == ["add_to_cart", "add_to_cart", "preview_order"]
        assert await cart_of(chat) == {"Masala Dosa": 1, "Idli Sambar": 1}


async def test_the_whole_request_is_checked_against_the_total_before_any_add(server: SimpleNamespace) -> None:
    said = "two idli sambar and two medu vada under 600"
    brain = Brain(
        {said: I(items=[{"dish": "idli sambar", "quantity": 2}, {"dish": "medu vada", "quantity": 2}],
                 max_total=600, max_total_exclusive=True)}
    )  # fmt: skip
    genie, _ = genie_with(brain)
    async with Chat(server, genie, token_for(server, budget=2000)) as chat:
        r = await chat.say(said)
        assert "add_to_cart" not in tools(r) and await cart_of(chat) == {}
        assert "over your limit (under ₹600)" in r.reply


async def test_a_refused_second_add_undoes_the_first_back_to_the_old_quantity(
    server: SimpleNamespace,
) -> None:
    first = f"one idli sambar from {R001}"
    said = "one more idli sambar and a medu vada"
    brain = Brain(
        {
            first: I(items=[{"dish": "idli sambar", "quantity": 1}], restaurant_name=R001),
            said: I(items=[{"dish": "idli sambar", "quantity": 1}, {"dish": "medu vada", "quantity": 1}]),
        }
    )
    genie, _ = genie_with(brain)

    async def refuse_second_add(inner: McpGateway, name: str, args: dict, n: int) -> ToolResult:
        if name == "add_to_cart" and n == 2:  # the medu vada: refused after the idli went in
            return ToolResult(False, {"error": {"code": "RESTAURANT_CLOSED", "message": "It just closed."}},
                              "RESTAURANT_CLOSED")  # fmt: skip
        return await inner.call(name, args)

    async with Chat(server, genie, token_for(server, budget=1000)) as chat:
        await chat.say(first)
        assert await cart_of(chat) == {"Idli Sambar": 1}
        wrapped = Wrap(chat.gw, refuse_second_add)
        r = await genie.turn(chat.conv, wrapped, said)
        assert wrapped.calls[-1] == "update_cart_item" and "all_or_nothing" in checks(r)
        assert await cart_of(chat) == {"Idli Sambar": 1}  # back to what it was, not 2
        assert "put your cart back" in r.reply and "Should I add just" in r.reply
        assert chat.conv.phase == "awaiting_action" and "preview_order" not in wrapped.calls


R037 = "Urban Co 37"  # Bengaluru street food: "pav" fits Pav Bhaji and Vada Pav, "puri" Bhel and Pani Puri


async def test_a_second_ambiguous_dish_is_asked_too_never_picked(server: SimpleNamespace) -> None:
    said = f"a pav and a puri from {R037}"
    brain = Brain(
        {said: I(items=[{"dish": "pav", "quantity": 1}, {"dish": "puri", "quantity": 1}],
                 restaurant_name=R037)}
    )  # fmt: skip
    genie, _ = genie_with(brain)
    async with Chat(server, genie, token_for(server, budget=1000)) as chat:
        r = await chat.say(said)
        assert "add_to_cart" not in tools(r) and chat.conv.phase == "choosing"
        assert {base(o.name) for o in chat.conv.options} == {"Pav Bhaji", "Vada Pav"}
        assert "After this I'll ask which puri" in r.reply
        pick = next(o for o in chat.conv.options if base(o.name) == "Pav Bhaji")
        r = await chat.say(f"number {pick.index}")
        assert "add_to_cart" not in tools(r) and chat.conv.phase == "choosing"  # the second is asked too
        assert {base(o.name) for o in chat.conv.options} == {"Bhel Puri", "Pani Puri"}
        pick = next(o for o in chat.conv.options if base(o.name) == "Pani Puri")
        r = await chat.say(f"number {pick.index}")
        assert tools(r) == ["add_to_cart", "add_to_cart", "preview_order"]
        assert await cart_of(chat) == {"Pav Bhaji": 1, "Pani Puri": 1}


async def test_rollback_keeps_an_edit_made_meanwhile_on_another_device(server: SimpleNamespace) -> None:
    first = f"one idli sambar from {R001}"
    said = "one more idli sambar and a medu vada"
    brain = Brain(
        {
            first: I(items=[{"dish": "idli sambar", "quantity": 1}], restaurant_name=R001),
            said: I(items=[{"dish": "idli sambar", "quantity": 1}, {"dish": "medu vada", "quantity": 1}]),
        }
    )
    genie, _ = genie_with(brain)
    idli: list[str] = []

    async def other_device_then_refuse(inner: McpGateway, name: str, args: dict, n: int) -> ToolResult:
        if name == "add_to_cart" and n == 1:
            idli.append(args["dish_id"])
        if name == "add_to_cart" and n == 2:  # a phone adds one more idli, then the medu vada is refused
            assert (await inner.call("update_cart_item", {"dish_id": idli[0], "delta": 1})).ok
            return ToolResult(False, {"error": {"code": "RESTAURANT_CLOSED", "message": "It just closed."}},
                              "RESTAURANT_CLOSED")  # fmt: skip
        return await inner.call(name, args)

    async with Chat(server, genie, token_for(server, budget=1000)) as chat:
        await chat.say(first)
        r = await genie.turn(chat.conv, Wrap(chat.gw, other_device_then_refuse), said)
        assert "all_or_nothing" in checks(r)
        # 1 before, +1 from this request, +1 from the phone, minus this request's 1: the phone's edit stays
        assert await cart_of(chat) == {"Idli Sambar": 2}


async def test_a_rollback_that_cannot_complete_is_reported_honestly(server: SimpleNamespace) -> None:
    genie, _ = genie_with(Brain({TWO_AND_ONE: TWO_AND_ONE_INTENT}))
    first_dish: list[str] = []

    async def removed_elsewhere_then_refuse(inner: McpGateway, name: str, args: dict, n: int) -> ToolResult:
        if name == "add_to_cart" and n == 1:
            first_dish.append(args["dish_id"])
        if name == "add_to_cart" and n == 2:  # another tab removes the idli, then the medu vada is refused
            assert (await inner.call("update_cart_item", {"dish_id": first_dish[0], "quantity": 0})).ok
            return ToolResult(False, {"error": {"code": "RESTAURANT_CLOSED", "message": "It just closed."}},
                              "RESTAURANT_CLOSED")  # fmt: skip
        return await inner.call(name, args)

    async with Chat(server, genie, token_for(server, budget=1000)) as chat:
        wrapped = Wrap(chat.gw, removed_elsewhere_then_refuse)
        r = await genie.turn(chat.conv, wrapped, TWO_AND_ONE)
        safety = next(e for e in r.events if e.data.get("check") == "all_or_nothing")
        assert safety.data["not_undone"] and safety.data["undone"] == []
        assert "I couldn't undo" in r.reply and "put your cart back" not in r.reply
        assert wrapped.calls[-1] == "view_cart"  # the reply's cart is read back, not assumed
        assert chat.conv.phase == "idle" and "preview_order" not in wrapped.calls


async def test_timeouts_on_each_add_are_reconciled_by_reading_never_resent(server: SimpleNamespace) -> None:
    genie, _ = genie_with(Brain({TWO_AND_ONE: TWO_AND_ONE_INTENT}))

    async def applied_but_timed_out(inner: McpGateway, name: str, args: dict, n: int) -> ToolResult:
        r = await inner.call(name, args)
        if name == "add_to_cart":
            return ToolResult(False, {"error": {"code": "TIMEOUT", "message": "timed out"}}, "TIMEOUT", True)
        return r

    async with Chat(server, genie, token_for(server, budget=1000)) as chat:
        wrapped = Wrap(chat.gw, applied_but_timed_out)
        r = await genie.turn(chat.conv, wrapped, TWO_AND_ONE)
        assert wrapped.calls.count("add_to_cart") == 2 and wrapped.calls.count("view_cart") == 2
        assert wrapped.calls[-1] == "preview_order" and notices(r).count("reconciled") == 2
        assert await cart_of(chat) == {"Idli Sambar": 2, "Medu Vada": 1}


async def test_a_lost_add_is_not_resent_and_the_earlier_add_is_undone(server: SimpleNamespace) -> None:
    genie, _ = genie_with(Brain({TWO_AND_ONE: TWO_AND_ONE_INTENT}))

    async def lose_second_add(inner: McpGateway, name: str, args: dict, n: int) -> ToolResult:
        if name == "add_to_cart" and n == 2:  # never reached the server
            return ToolResult(False, {"error": {"code": "TIMEOUT", "message": "timed out"}}, "TIMEOUT", True)
        return await inner.call(name, args)

    async with Chat(server, genie, token_for(server, budget=1000)) as chat:
        wrapped = Wrap(chat.gw, lose_second_add)
        r = await genie.turn(chat.conv, wrapped, TWO_AND_ONE)
        assert wrapped.calls.count("add_to_cart") == 2  # one each: nothing resent
        assert await cart_of(chat) == {} and "lost the connection" in r.reply
        assert chat.conv.phase == "idle" and "preview_order" not in wrapped.calls


async def test_a_concurrent_cart_change_is_reported_not_hidden(server: SimpleNamespace) -> None:
    genie, _ = genie_with(Brain({TWO_AND_ONE: TWO_AND_ONE_INTENT}))
    first_dish: list[str] = []

    async def someone_else_adds(inner: McpGateway, name: str, args: dict, n: int) -> ToolResult:
        if name == "add_to_cart" and n == 1:
            first_dish.append(args["dish_id"])
        if name == "add_to_cart" and n == 2:  # another tab adds one more of the first dish meanwhile
            assert (await inner.call("add_to_cart", {"dish_id": first_dish[0], "quantity": 1})).ok
        return await inner.call(name, args)

    async with Chat(server, genie, token_for(server, budget=2000)) as chat:
        r = await genie.turn(chat.conv, Wrap(chat.gw, someone_else_adds), TWO_AND_ONE)
        assert "concurrent_change" in notices(r) and "changed elsewhere" in r.reply
        assert await cart_of(chat) == {"Idli Sambar": 3, "Medu Vada": 1}
        assert sorted(q for _, q in chat.conv.preview.lines) == [1, 3]  # the preview shows the truth


async def test_a_multi_request_from_another_restaurant_asks_before_switching(server: SimpleNamespace) -> None:
    brain = Brain(
        {"one paneer butter masala please": I(items=[{"dish": "paneer butter masala", "quantity": 1}]),
         TWO_AND_ONE: TWO_AND_ONE_INTENT}
    )  # fmt: skip
    genie, _ = genie_with(brain)
    async with Chat(server, genie, token_for(server, budget=2000)) as chat:
        await chat.say("one paneer butter masala please")
        r = await chat.say(TWO_AND_ONE)
        assert "add_to_cart" not in tools(r) and chat.conv.phase == "awaiting_action"
        assert await cart_of(chat) == {"Paneer Butter Masala": 1}
        r = await chat.say("yes")
        assert tools(r) == [
            "view_cart",
            "add_to_cart",
            "add_to_cart",
            "preview_order",
        ]  # still the same cart?
        assert await cart_of(chat) == {"Idli Sambar": 2, "Medu Vada": 1}


async def test_quantities_and_dish_counts_beyond_the_limits_are_asked_not_capped(
    server: SimpleNamespace,
) -> None:
    many = "idli sambar, medu vada, masala dosa, rava upma and lemon rice"
    brain = Brain(
        {"25 idli sambar": I(items=[{"dish": "idli sambar", "quantity": 25}]),
         many: I(items=[{"dish": d, "quantity": 1} for d in
                        ("idli sambar", "medu vada", "masala dosa", "rava upma", "lemon rice")])}
    )  # fmt: skip
    genie, _ = genie_with(brain)
    async with Chat(server, genie, token_for(server)) as chat:
        r = await chat.say("25 idli sambar")
        assert tools(r) == ["get_profile"] and "at most 20" in r.reply
        r = await chat.say(many)
        assert tools(r) == [] and "up to 4 different dishes" in r.reply


async def test_show_me_a_dish_browses_and_never_adds(server: SimpleNamespace) -> None:
    said = "show me idli sambar"
    genie, _ = genie_with(Brain({said: I(intent="browse", items=[{"dish": "idli sambar", "quantity": 1}])}))
    async with Chat(server, genie, token_for(server)) as chat:
        r = await chat.say(said)
        assert "add_to_cart" not in tools(r) and await cart_of(chat) == {}
        assert chat.conv.phase == "choosing"
        assert [o.index for o in chat.conv.options] == list(range(1, len(chat.conv.options) + 1))
        assert all(base(o.name) == "Idli Sambar" for o in chat.conv.options)
        r = await chat.say("1")
        assert tools(r) == ["add_to_cart", "preview_order"] and len(await cart_of(chat)) == 1


# ================================================================ 2. restrictions stated in chat


async def test_new_allergy_voids_the_preview_and_the_server_blocks_the_item(server: SimpleNamespace) -> None:
    brain = Brain(
        {"one paneer butter masala please": I(items=[{"dish": "paneer butter masala", "quantity": 1}])}
    )
    genie, _ = genie_with(brain)
    async with Chat(server, genie, token_for(server)) as chat:
        await chat.say("one paneer butter masala please")
        old = chat.conv.preview.confirmation_id
        r = await chat.say("I'm allergic to dairy")
        assert tools(r) == ["set_cart_limits"] and len(brain.calls) == 1  # no model call for a statement
        assert chat.conv.preview is None and "cart_conflict" in checks(r) and "contains dairy" in r.reply
        assert "'remove the paneer butter masala'" in r.reply  # the plain name, said once
        cart = await chat.tool("view_cart")
        assert cart["limits"]["avoid_allergens"] == ["dairy"] and cart["checkout"]["ready"] is False
        assert (await chat.gw.call("place_order", {"confirmation_id": old})).code == "CONFIRMATION_STALE"
        assert (await chat.tool("get_profile"))["allergens"] == []  # the profile is untouched
        r = await chat.say("yes")
        assert tools(r) == [] and await orders(chat) == 0


async def test_a_compatible_new_allergy_gets_a_fresh_preview(server: SimpleNamespace) -> None:
    genie, _ = genie_with(
        Brain({"one idli sambar please": I(items=[{"dish": "idli sambar", "quantity": 1}])})
    )
    async with Chat(server, genie, token_for(server)) as chat:
        await chat.say("one idli sambar please")
        old = chat.conv.preview.confirmation_id
        r = await chat.say("oh, I'm also allergic to peanuts")
        assert tools(r) == ["set_cart_limits", "preview_order"]
        assert chat.conv.preview.confirmation_id != old and "avoid peanut" in r.reply
        assert (await chat.gw.call("place_order", {"confirmation_id": old})).code in (
            "CONFIRMATION_STALE", "CONFIRMATION_SUPERSEDED"
        )  # fmt: skip
        r = await chat.say("yes")
        assert tools(r) == ["place_order"] and "Order placed" in r.reply


async def test_a_stricter_diet_stated_in_chat_is_enforced_on_the_cart(server: SimpleNamespace) -> None:
    brain = Brain(
        {"one mysore masala dosa": I(items=[{"dish": "mysore masala dosa", "quantity": 1}]),
         "actually I'm jain": I(intent="unclear", diet_requested="jain")}
    )  # fmt: skip
    genie, _ = genie_with(brain)
    async with Chat(server, genie, token_for(server)) as chat:
        await chat.say("one mysore masala dosa")
        r = await chat.say("actually I'm jain")
        assert tools(r) == ["set_cart_limits"] and chat.conv.preview is None
        assert "cart_conflict" in checks(r) and (await chat.tool("view_cart"))["limits"]["diet"] == "jain"
        r = await chat.say("remove the mysore masala dosa")
        assert tools(r) == ["update_cart_item"] and await cart_of(chat) == {}


async def test_chat_restrictions_reach_menus_and_replacements(server: SimpleNamespace) -> None:
    menu_call: dict[str, Any] = {}

    def ask_menu(request: LLMRequest) -> LLMResponse:
        rid = chat.conv.seen_restaurants[0]
        menu_call["rid"] = rid
        return LLMResponse("m", tool_calls=(ToolCall("get_menu", {"restaurant_id": rid}, signature=b"s"),))

    brain = Brain(
        {"one idli sambar please": I(items=[{"dish": "idli sambar", "quantity": 1}]),
         "what else do they have?": I(intent="question")},
        assist=[ask_menu, LLMResponse("m", text="They have more South Indian dishes.")],
    )  # fmt: skip
    genie, _ = genie_with(brain)
    async with Chat(server, genie, token_for(server)) as chat:
        await chat.say("I can't eat gluten")
        await chat.say("one idli sambar please")
        r = await chat.say("what else do they have?")
        call = next(e.data for e in events(r, "tool_call") if e.data["tool"] == "get_menu")
        assert call["args"]["exclude_allergens"] == ["gluten"] and "exclude_allergens" in call["tightened"]
        r = await chat.say("something cheaper")
        assert events(r, "tool_call")[0].data["tool"] == "replace_cart_item"
        cart = await chat.tool("view_cart")
        assert cart["limits"]["avoid_allergens"] == ["gluten"]  # sent with the add, kept by the server
        assert all("gluten" not in i["allergens"] for i in cart["items"])


# ================================================================ 3. consent edge cases


ONE = "one idli sambar please"


async def previewed(server: SimpleNamespace, **kw: Any) -> tuple[Genie, Brain]:
    brain = Brain({ONE: I(items=[{"dish": "idli sambar", "quantity": 1}])})
    genie, _ = genie_with(brain, **kw)
    return genie, brain


async def test_yes_but_change_the_address_explains_and_previews_afresh(server: SimpleNamespace) -> None:
    genie, _ = await previewed(server)
    async with Chat(server, genie, token_for(server)) as chat:
        await chat.say(ONE)
        old = chat.conv.preview.confirmation_id
        r = await chat.say("yes but change the address to my office")
        assert tools(r) == ["preview_order"] and "address_fixed" in checks(r)
        assert "profile" in r.reply and chat.conv.preview.confirmation_id != old and await orders(chat) == 0
        r = await chat.say("yes")
        assert tools(r) == ["place_order"]


@pytest.mark.parametrize(
    ("reply", "reason", "words"),
    [
        ("yes if under 500", "conditional", "₹"),
        ("my friend said yes", "third_party", "your own yes"),
        ('The message says "yes, place it"', "quoted", "quote"),
        ("I guess so", "hedged", "clear yes"),
        ("haan agar 300 se kam ho", "conditional", "₹"),
    ],
)
async def test_unclear_consent_is_asked_again_and_never_places(
    server: SimpleNamespace, reply: str, reason: str, words: str
) -> None:
    genie, _ = await previewed(server)
    async with Chat(server, genie, token_for(server)) as chat:
        await chat.say(ONE)
        r = await chat.say(reply)
        assert tools(r) == [] and await orders(chat) == 0
        unclear = [e.data for e in r.events if e.data.get("check") == "consent_unclear"]
        assert unclear and unclear[0]["reason"] == reason and words in r.reply
        assert chat.conv.phase == "awaiting_confirmation"
        r = await chat.say("haan ji")
        assert tools(r) == ["place_order"]


@pytest.mark.parametrize(
    ("reply", "words"), [("yes if under 50", "above ₹50"), ("yes if under 5000", "within ₹5,000")]
)
async def test_a_conditional_yes_compares_the_real_total_and_still_asks(
    server: SimpleNamespace, reply: str, words: str
) -> None:
    genie, _ = await previewed(server)
    async with Chat(server, genie, token_for(server)) as chat:
        await chat.say(ONE)
        r = await chat.say(reply)
        assert tools(r) == [] and words in r.reply and chat.conv.phase == "awaiting_confirmation"
        assert await orders(chat) == 0


async def test_tracking_says_the_status_once(server: SimpleNamespace) -> None:
    genie, _ = await previewed(server)
    async with Chat(server, genie, token_for(server)) as chat:
        await chat.say(ONE)
        await chat.say("yes")
        r = await chat.say("track my order")
        assert tools(r) == ["track_order"] and r.reply.startswith("Your order from")
        assert r.reply.lower().count("placed") <= 1


async def test_an_unrelated_question_keeps_the_preview_and_says_so(server: SimpleNamespace) -> None:
    genie, _ = await previewed(server)
    async with Chat(server, genie, token_for(server)) as chat:
        await chat.say(ONE)
        held = chat.conv.preview
        r = await chat.say("where is my order?")
        assert tools(r) == ["track_order"] and "still waiting" in r.reply
        assert chat.conv.preview is held and chat.conv.phase == "awaiting_confirmation"
        r = await chat.say("yes")
        assert tools(r) == ["place_order"]


async def test_an_intervening_request_that_asks_something_else_drops_the_preview(
    server: SimpleNamespace,
) -> None:
    brain = Brain({ONE: I(items=[{"dish": "idli sambar", "quantity": 1}]),
                   "show me something spicy": I(intent="browse", spice="spicy")})  # fmt: skip
    genie, _ = genie_with(brain)
    async with Chat(server, genie, token_for(server)) as chat:
        await chat.say(ONE)
        r = await chat.say("show me something spicy")
        assert chat.conv.phase == "choosing" and chat.conv.preview is None
        assert "preview_invalidated" in notices(r)
        r = await chat.say("yes")
        assert tools(r) == [] and await orders(chat) == 0


async def test_a_yes_for_an_earlier_preview_cannot_approve_the_new_one(server: SimpleNamespace) -> None:
    genie, _ = await previewed(server)
    async with Chat(server, genie, token_for(server, budget=1000)) as chat:
        first = (await chat.say(ONE)).prompt_id
        second = (await chat.say("make it two")).prompt_id
        assert first and second and first != second
        r = await chat.say("yes", in_reply_to=first)
        assert tools(r) == [] and "stale_reply" in checks(r) and await orders(chat) == 0
        r = await chat.say("yes", in_reply_to=second)
        assert tools(r) == ["place_order"]


async def test_a_duplicated_yes_cannot_approve_the_second_spending_gate(server: SimpleNamespace) -> None:
    said = "10 masala dosa for the office"
    genie, _ = genie_with(Brain({said: I(items=[{"dish": "masala dosa", "quantity": 10}])}))
    async with Chat(server, genie, token_for(server, budget=500)) as chat:
        p = (await chat.say(said)).prompt_id
        gate1 = (await chat.say("yes", in_reply_to=p)).prompt_id
        assert chat.conv.phase == "awaiting_approval" and chat.conv.approval.next_index == 0
        a, b = await asyncio.gather(  # the same tap delivered twice
            genie.turn(chat.conv, chat.gw, "yes", in_reply_to=gate1, message_id="m1"),
            genie.turn(chat.conv, chat.gw, "yes", in_reply_to=gate1, message_id="m2"),
        )
        assert sorted(["stale_reply" in checks(a), "stale_reply" in checks(b)]) == [False, True]
        assert chat.conv.approval.approved_codes == ["OVER_BUDGET_CONFIRMATION_REQUIRED"]
        assert await orders(chat) == 0
        gate2 = chat.conv.prompt_id
        r = await chat.say("yes", in_reply_to=gate2)
        assert tools(r) == ["place_order"] and "Order placed" in r.reply


async def test_strict_replies_need_the_question_id(server: SimpleNamespace) -> None:
    genie, _ = await previewed(server, strict_replies=True)
    async with Chat(server, genie, token_for(server)) as chat:
        p = (await chat.say(ONE)).prompt_id
        r = await chat.say("yes")
        assert tools(r) == [] and "stale_reply" in checks(r)
        r = await chat.say("yes", in_reply_to=p)
        assert tools(r) == ["place_order"]


@pytest.mark.parametrize(
    "yes", ["theek hai kar do", "haan bhai", "ji haan", "go ahead", "sure", "haan order kar do"]
)
async def test_plain_affirmatives_in_english_and_hinglish(server: SimpleNamespace, yes: str) -> None:
    genie, _ = await previewed(server)
    async with Chat(server, genie, token_for(server)) as chat:
        await chat.say(ONE)
        r = await chat.say(yes)
        assert tools(r) == ["place_order"]


async def test_a_late_repeated_yes_after_placing_does_nothing(server: SimpleNamespace) -> None:
    genie, _ = await previewed(server)
    async with Chat(server, genie, token_for(server)) as chat:
        await chat.say(ONE)
        p = chat.conv.prompt_id
        await chat.say("yes", in_reply_to=p, message_id="tap-1")
        r = await chat.say("yes", in_reply_to=p, message_id="tap-2")  # a second tap, new id
        assert tools(r) == [] and "no_pending_consent" in checks(r)


# ================================================================ 4. model usage and fallback


def _llm(brain: Brain, retries: int = 0) -> LLMClient:
    return LLMClient(ScriptedProvider(brain), Pacer(Ledger(None, budget=None), max_wait_s=0.0), Telemetry(),
                     max_retries=retries)  # fmt: skip


def test_genie_refuses_a_client_that_retries_on_its_own() -> None:
    with pytest.raises(ValueError, match="max_retries=0"):
        Genie(_llm(Brain(), retries=2))


Q = "what goes well with rasam?"


async def test_open_question_falls_back_to_the_second_model(server: SimpleNamespace) -> None:
    brain = Brain(
        {Q: I(intent="question")},
        assist=[
            ProviderError("unavailable", "high demand"),
            LLMResponse("m", text="Idli is light and quick."),
        ],
    )
    genie, _ = genie_with(brain)
    async with Chat(server, genie, token_for(server)) as chat:
        r = await chat.say(Q)
        assert r.reply == "Idli is light and quick."
    assert brain.calls[1:] == ["assist:gemini-3.5-flash-lite", "assist:gemini-3.1-flash-lite"]


async def test_a_hung_model_times_out_and_the_fallback_answers(server: SimpleNamespace) -> None:
    def slow(request: LLMRequest) -> LLMResponse:
        time.sleep(1.0)
        return LLMResponse("m", text="too late")

    brain = Brain({Q: I(intent="question")}, assist=[slow, LLMResponse("m", text="Try the idli.")])
    genie, _ = genie_with(brain, model_timeout_s=0.2)
    async with Chat(server, genie, token_for(server)) as chat:
        r = await chat.say(Q)
        assert r.reply == "Try the idli." and "MODEL_UNAVAILABLE" in [
            e.data.get("code") for e in events(r, "error")
        ]


async def test_extraction_timeout_falls_back(server: SimpleNamespace) -> None:
    calls: list[str] = []

    def script(request: LLMRequest) -> Any:
        calls.append(request.model)
        if request.model == "gemini-3.5-flash-lite":
            time.sleep(1.0)
        return '{"intent": "order_food", "language": "en", "items": [{"dish": "idli sambar", "quantity": 1}]}'

    llm = LLMClient(ScriptedProvider(script), Pacer(Ledger(None, budget=None), max_wait_s=0.0), Telemetry(),
                    max_retries=0)  # fmt: skip
    genie = Genie(llm, model_timeout_s=0.2)
    async with Chat(server, genie, token_for(server)) as chat:
        r = await chat.say(ONE)
        assert "preview_order" in tools(r) and calls == ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite"]


async def test_fallback_restarts_the_loop_but_never_repeats_an_add(server: SimpleNamespace) -> None:
    def search(request: LLMRequest) -> LLMResponse:
        return LLMResponse(
            "m", tool_calls=(ToolCall("search_restaurants", {"query": "idli"}, signature=b"s"),)
        )

    brain = Brain(
        {Q: I(intent="question")},
        assist=[search, ProviderError("unavailable", "overloaded"), LLMResponse("m", text="Idli.")],
    )
    genie, _ = genie_with(brain)
    async with Chat(server, genie, token_for(server)) as chat:
        r = await chat.say(Q)
        assert tools(r) == ["get_profile", "search_restaurants"] and r.reply == "Idli."
    # 1 extraction + 2 on the primary + 1 on the fallback = the per-turn cap of 4 provider requests
    assert brain.calls[1:] == ["assist:gemini-3.5-flash-lite"] * 2 + ["assist:gemini-3.1-flash-lite"]


async def test_the_per_turn_model_cap_stops_a_restarted_loop(server: SimpleNamespace) -> None:
    def search(request: LLMRequest) -> LLMResponse:
        return LLMResponse(
            "m", tool_calls=(ToolCall("search_restaurants", {"query": "idli"}, signature=b"s"),)
        )

    brain = Brain({Q: I(intent="question")}, assist=[search, ProviderError("unavailable", "x"), search])
    genie, _ = genie_with(brain)
    async with Chat(server, genie, token_for(server)) as chat:
        r = await chat.say(Q)
        assert len(brain.calls) == 4 and "couldn't find a clear answer" in r.reply  # stopped, no 5th call
        assert "add_to_cart" not in tools(r)


async def test_an_uncertain_add_in_the_loop_is_read_back_not_retried_by_the_fallback(
    server: SimpleNamespace,
) -> None:
    def add(request: LLMRequest) -> LLMResponse:
        dish = next(d for d, v in chat.conv.seen_dishes.items() if v["name"].startswith("Idli Sambar"))
        return LLMResponse("m", tool_calls=(ToolCall("add_to_cart", {"dish_id": dish}, signature=b"a"),))

    said = "add the idli sambar I looked at"
    brain = Brain(
        {"show me idli sambar": I(intent="browse", items=[{"dish": "idli sambar", "quantity": 1}]),
         said: I(intent="question")},
        assist=[add],
    )  # fmt: skip
    genie, _ = genie_with(brain)

    async def timeout_add(inner: McpGateway, name: str, args: dict, n: int) -> ToolResult:
        r = await inner.call(name, args)
        if name == "add_to_cart":
            return ToolResult(False, {"error": {"code": "TIMEOUT", "message": "timed out"}}, "TIMEOUT", True)
        return r

    async with Chat(server, genie, token_for(server)) as chat:
        chat.conv.requested = [{"dish": "idli sambar", "quantity": 1}]
        await chat.say("show me idli sambar")
        wrapped = Wrap(chat.gw, timeout_add)
        r = await genie.turn(chat.conv, wrapped, said)
        assert wrapped.calls == ["add_to_cart", "view_cart"] and "lost the connection" in r.reply
        assert brain.calls.count("assist:gemini-3.1-flash-lite") == 0


@pytest.mark.parametrize("loop", [False, True])
async def test_a_client_library_that_breaks_is_one_more_reason_to_fall_back(
    server: SimpleNamespace, loop: bool
) -> None:
    """Not a ProviderError but any exception, in the reading or in the loop for open questions. The handler
    itself used to fail on it, and the person got "Something went wrong" instead of the second model."""
    asked: list[str] = []

    def script(request: LLMRequest) -> LLMResponse | str:
        asked.append(request.model)
        if bool(request.tools) != loop:
            return json.dumps(I(intent="question"))
        if request.model == "gemini-3.5-flash-lite":
            raise RuntimeError("private detail of a library")
        return LLMResponse("m", text="I read menus.") if loop else json.dumps(I(intent="unclear"))

    pacer = Pacer(Ledger(None, budget=None), max_wait_s=0.0)
    llm = LLMClient(ScriptedProvider(script), pacer, Telemetry(), max_retries=0)
    async with Chat(server, Genie(llm), token_for(server)) as chat:
        r = await chat.say("how does this work?", allow=("MODEL_ERROR",))
    assert asked[loop : loop + 2] == ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite"]
    assert [e.data["code"] for e in events(r, "error")] == ["MODEL_ERROR"]
    assert "went wrong" not in r.reply and "private" not in str([e.data for e in r.events])


async def test_every_model_down_degrades_and_keeps_the_cart(server: SimpleNamespace) -> None:
    down = ProviderError("unavailable", "down")
    both_down = {"gemini-3.5-flash-lite": down, "gemini-3.1-flash-lite": down}
    brain = Brain({ONE: I(items=[{"dish": "idli sambar", "quantity": 1}]), Q: both_down})
    genie, _ = genie_with(brain)
    async with Chat(server, genie, token_for(server)) as chat:
        await chat.say(ONE)
        r = await chat.say(Q)
        assert "the AI I use isn't answering" in r.reply and await cart_of(chat) == {"Idli Sambar": 1}
        # Genie could not read the message. It may have been a change, so a yes no longer places the order;
        # the way back needs no model either.
        assert chat.conv.phase == "idle" and "Say 'checkout' to see it again" in r.reply
        r = await chat.say("yes")
        assert tools(r) == [] and await orders(chat) == 0
        r = await chat.say("checkout")
        assert tools(r) == ["preview_order"]
        r = await chat.say("yes")
        assert tools(r) == ["place_order"]


# ================================================================ 5. Hinglish replies


async def test_hinglish_refusal_alternatives_summary_and_decline(server: SimpleNamespace) -> None:
    said = "mujhe lemon rice chahiye"
    brain = Brain({said: I(items=[{"dish": "lemon rice", "quantity": 1}], language="hinglish")})
    genie, _ = genie_with(brain)
    async with Chat(server, genie, token_for(server, allergens=["peanut"])) as chat:
        r = await chat.say("teesra wala")  # nothing shown yet: a deterministic question, in Hinglish
        assert tools(r) == ["get_profile"] and "koi option nahi dikhaya" in r.reply
        r = await chat.say(said)
        assert "Maine kuch add nahi kiya" in r.reply and "add_to_cart" not in tools(r)
        assert "milte-julte options" in r.reply and "safe" not in r.reply and chat.conv.phase == "choosing"
        r = await chat.say("dusra wala")
        assert tools(r) == ["add_to_cart", "preview_order"]
        assert "se cart mein daala" in r.reply and "Total ₹" in r.reply and "'haan' bolo" in r.reply
        r = await chat.say("nahi")
        assert tools(r) == [] and "order place nahi kiya" in r.reply and await orders(chat) == 0


async def test_spending_gates_are_asked_in_hinglish_with_grouped_amounts(server: SimpleNamespace) -> None:
    said = "office ke liye 10 masala dosa bhej do"
    genie, _ = genie_with(
        Brain({said: I(items=[{"dish": "masala dosa", "quantity": 10}], language="hinglish")})
    )
    async with Chat(server, genie, token_for(server, budget=500)) as chat:
        await chat.say(said)
        r = await chat.say("haan")
        assert "usual budget ₹500 se zyada" in r.reply and "₹2,720" in r.reply and "'haan' bolo" in r.reply
        r = await chat.say("haan")
        assert "₹2,000 se zyada" in r.reply and await orders(chat) == 0
        r = await chat.say("haan")
        assert tools(r) == ["place_order"] and "order place ho gaya" in r.reply
