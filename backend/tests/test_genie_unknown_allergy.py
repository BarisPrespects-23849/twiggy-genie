"""A reaction to something nobody can name, and what a bare "yes" may approve (Phase 4E.4).

No tool can check a dish for an ingredient we don't know. So Genie suggests nothing and adds nothing by
itself: the user names a dish, hears what is not known, and decides. Whole turns over the real MCP server.
"""

from types import SimpleNamespace
from typing import Any

import pytest

from app.genie.llm import LLMRequest, LLMResponse, ProviderError, ToolCall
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
DOSA, DOSA_INTENT = "one masala dosa please", I(items=[{"dish": "masala dosa", "quantity": 1}])
HIVES = "something I ate last week gave me hives, one masala dosa please"
ADDS = {"add_to_cart", "replace_cart_item"}


async def cart(chat: Chat) -> dict[str, int]:
    return {i["name"]: i["quantity"] for i in (await chat.tool("view_cart"))["items"]}


async def unknown(chat: Chat) -> None:
    await chat.say(HIVES)
    await chat.say("no idea")
    await chat.say("no")
    assert chat.conv.unknown_allergy and await cart(chat) == {}


SUGGEST = {
    "show me something spicy": I(intent="browse", spice="spicy"),
    "north indian food please": I(cuisine="north indian"),
    "suggest a dish under 200": I(intent="browse", max_total=200, max_total_exclusive=True),
    "what should I eat today?": I(intent="question"),
    "is there anything safe for me?": I(intent="question"),
}


@pytest.mark.parametrize("said", SUGGEST)
async def test_genie_suggests_nothing_it_cannot_check(said: str, server: SimpleNamespace) -> None:  # noqa: F811
    def pushy(_: LLMRequest) -> LLMResponse:
        return LLMResponse("m", tool_calls=(ToolCall("add_to_cart", {"dish_id": "D0001"}, signature=b"s"),))

    genie, _ = genie_with(Brain({HIVES: DOSA_INTENT, **SUGGEST}, assist=[pushy] * 3))
    async with Chat(server, genie, token_for(server)) as chat:
        await unknown(chat)
        r = await chat.say(said)
        assert "won't suggest dishes" in r.reply and not events(r, "options")
        assert not ADDS & set(tools(r)) and chat.conv.options == [] and await cart(chat) == {}
        assert not ADDS & set(tools(await chat.say("yes")))


async def test_a_dish_is_added_only_after_a_yes_to_that_dish(server: SimpleNamespace) -> None:  # noqa: F811
    vada = "one medu vada too"
    genie, _ = genie_with(Brain({
        HIVES: DOSA_INTENT, DOSA: DOSA_INTENT, vada: I(items=[{"dish": "medu vada", "quantity": 1}]),
    }))  # fmt: skip
    async with Chat(server, genie, token_for(server)) as chat:
        await unknown(chat)
        r = await chat.say(DOSA)
        assert (
            "can't tell whether" in r.reply
            and "The menu lists no allergens" in r.reply
            and "unknown_allergy" in checks(r)
        )
        assert not ADDS & set(tools(r))
        r = await chat.say("yes")
        assert tools(r) == ["add_to_cart", "preview_order"] and "ask the restaurant" in r.reply
        r = await chat.say("make it two")  # the dish they accepted
        assert sum((await cart(chat)).values()) == 2 and "ask the restaurant" in r.reply
        r = await chat.say(vada)  # another dish is another decision
        assert not ADDS & set(tools(r)) and "Medu Vada" in r.reply
        r = await chat.say("no")
        assert sum((await cart(chat)).values()) == 2


async def test_swaps_and_alternatives_are_suggestions_too(server: SimpleNamespace) -> None:  # noqa: F811
    missing = "one pumpkin risotto please"
    genie, _ = genie_with(Brain({
        HIVES: DOSA_INTENT, DOSA: DOSA_INTENT, missing: I(items=[{"dish": "pumpkin risotto", "quantity": 1}]),
    }))  # fmt: skip
    async with Chat(server, genie, token_for(server)) as chat:
        await unknown(chat)
        await chat.say(DOSA)
        await chat.say("yes")
        before = await cart(chat)
        for said in ("something cheaper", "swap it for something less spicy"):
            r = await chat.say(said)
            assert "won't suggest dishes" in r.reply and not ADDS & set(tools(r))
        r = await chat.say("swap the masala dosa for a medu vada")
        assert not ADDS & set(tools(r)) and "can't tell whether Medu Vada" in r.reply
        assert await cart(chat) == before
        r = await chat.say("yes")
        assert "replace_cart_item" in tools(r) and [x.startswith("Medu Vada") for x in await cart(chat)] == [
            True
        ]
        r = await chat.say(missing)
        assert not events(r, "options") and not ADDS & set(tools(r))


async def test_it_ends_when_the_ingredient_is_known(server: SimpleNamespace) -> None:  # noqa: F811
    soy = "I'm also allergic to soy"
    genie, _ = genie_with(
        Brain({HIVES: DOSA_INTENT, "show me something spicy": I(intent="browse", spice="spicy")})
    )
    async with Chat(server, genie, token_for(server)) as chat:
        await unknown(chat)
        await chat.say(soy)  # another allergy: the unexplained one is still unexplained
        assert chat.conv.restrictions == ["soy"] and chat.conv.unknown_allergy
        await chat.say("it turned out to be the cashews")
        assert not chat.conv.unknown_allergy and set(chat.conv.restrictions) == {"soy", "tree_nut"}
        r = await chat.say("show me something spicy")
        search = events(r, "tool_call")[0].data["args"]
        assert events(r, "options") and set(search["exclude_allergens"]) == {"soy", "tree_nut"}


@pytest.mark.parametrize(
    ("answer", "stays"),
    [
        ("none", False),
        ("I'm not allergic to anything", False),
        ("no", True),
        ("idk", True),
        ("nahi pata", True),
    ],
)
async def test_only_a_clear_answer_settles_it(
    answer: str,
    stays: bool,
    server: SimpleNamespace,  # noqa: F811
) -> None:
    genie, _ = genie_with(Brain({HIVES: DOSA_INTENT}))
    async with Chat(server, genie, token_for(server)) as chat:
        await chat.say(HIVES)
        r = await chat.say(answer)
        assert chat.conv.unknown_allergy is stays
        assert (set(tools(r)) & ADDS == set()) is stays  # with nothing left to ask, the order goes on


async def test_it_survives_a_reload(server: SimpleNamespace) -> None:  # noqa: F811
    genie, _ = genie_with(
        Brain({HIVES: DOSA_INTENT, "show me something hot": I(intent="browse", spice="spicy")})
    )
    async with Chat(server, genie, token_for(server)) as chat:
        await unknown(chat)
        state, secrets = chat.conv.to_record()
        old = {k: v for k, v in state.items() if k not in ("unknown_allergy", "risk_accepted")}
        assert (
            type(chat.conv).from_record("o", "c", old, {}).unknown_allergy is False
        )  # an older record loads
        chat.conv = type(chat.conv).from_record("user-a", "c", state, secrets)
        assert "won't suggest dishes" in (await chat.say("show me something hot")).reply


# ---------------------------------------------------------------- what a bare yes may approve


BETWEEN: dict[str, Any] = {
    "a change nobody could read": ("make both of them extra crispy", ProviderError("unavailable", "x")),
    "a change the model refused": ("make both of them extra crispy", ProviderError("blocked", "x")),
    "an answer that is not JSON": ("make both of them extra crispy", "hm?"),
    "an unclear edit": ("change the thing", I(intent="modify_cart")),
    "a new allergy": ("wait, dairy makes me ill", I(intent="unclear")),
    "an unnamed reaction": ("something in it gave me hives once", I(intent="unclear")),
    "a request to cancel": ("I want to cancel the whole thing", I(intent="cancel_order")),
}


@pytest.mark.parametrize("strict", [True, False])
@pytest.mark.parametrize("name", BETWEEN)
async def test_a_yes_after_another_message_never_places_the_old_order(
    name: str,
    strict: bool,
    server: SimpleNamespace,  # noqa: F811
) -> None:
    said, answer = BETWEEN[name]
    genie, _ = genie_with(Brain({DOSA: DOSA_INTENT, said: answer}), strict_replies=strict)
    async with Chat(server, genie, token_for(server)) as chat:
        old = (await chat.say(DOSA)).prompt_id
        assert chat.conv.phase == "awaiting_confirmation"
        r = await chat.say(said)
        summary = chat.conv.phase == "awaiting_confirmation" and bool(events(r, "preview"))
        if strict:  # the browser sent this yes before it had seen the reply above
            assert "place_order" not in tools(await chat.say("yes", in_reply_to=old))
        if not summary:  # else: a new summary was shown, and a yes to that one is a real yes
            for reply_to in (r.prompt_id, None):
                await chat.say("yes", in_reply_to=reply_to)
        assert await orders(chat) == 0


async def test_a_yes_never_reaches_a_question_that_was_dropped(server: SimpleNamespace) -> None:  # noqa: F811
    again, hello = "get me one masala dosa", "what are you?"
    genie, _ = genie_with(
        Brain({DOSA: DOSA_INTENT, again: DOSA_INTENT, hello: I(intent="question")},
              assist=[LLMResponse("m", text="I help you order food. Shall I add one more?")])
    )  # fmt: skip
    async with Chat(server, genie, token_for(server)) as chat:
        await chat.say(DOSA)
        r = await chat.say(again)  # "You already have 1. Add 1 more?"
        assert chat.conv.phase == "awaiting_action"
        r = await chat.say(hello)
        assert "Shall I" not in r.reply
        r = await chat.say("yes")
        assert not (ADDS | {"place_order", "update_cart_item"}) & set(tools(r)) and await orders(chat) == 0
        assert sum((await cart(chat)).values()) == 1
