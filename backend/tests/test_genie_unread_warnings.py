"""A reaction the user describes in words no rule was written for ("anything with cashews and my throat closes
up"): it is avoided or asked about, and no order goes on as if nothing had been said.

The wordings themselves are in test_genie_warning_words.py.
"""

from types import SimpleNamespace

import pytest

from app.genie.llm import ProviderError
from tests.test_genie_agent import (  # noqa: F401 - fixtures
    Brain,
    Chat,
    I,
    _clean,
    anyio_backend,
    events,
    genie_with,
    orders,
    server,
    token_for,
    tools,
)

# ---------------------------------------------------------------- whole turns

WARNING = "Anything with cashews and my throat closes up"
PBM = "one paneer butter masala please"
PBM_INTENT = I(items=[{"dish": "paneer butter masala", "quantity": 1}])
CHANGES = {"add_to_cart", "update_cart_item", "replace_cart_item", "place_order"}


async def cashew_dish(chat: Chat) -> bool:
    items = (await chat.tool("view_cart"))["items"]
    return any("tree_nut" in i["allergens"] for i in items)


@pytest.mark.anyio
@pytest.mark.parametrize("model", ["down", "silent"])
async def test_the_warning_holds_whatever_the_model_does(model: str, server: SimpleNamespace) -> None:  # noqa: F811
    said = f"one paneer butter masala please. {WARNING}"
    answer = PBM_INTENT if model == "silent" else ProviderError("unavailable", "x")  # says nothing about it
    genie, _ = genie_with(Brain({said: answer, PBM: PBM_INTENT}))
    async with Chat(server, genie, token_for(server)) as chat:
        r = await chat.say(said)
        assert chat.conv.restrictions == ["tree_nut"] and "tree nut" in r.reply
        r = await chat.say(PBM)
        assert all(
            "tree_nut" in e.data["args"]["exclude_allergens"]
            for e in events(r, "tool_call") if e.data["tool"] == "search_restaurants"
        )  # fmt: skip
        assert not await cashew_dish(chat)


# The reply to a summary also holds a warning: hedged, second-hand or quoted yeses used to be answered first.
REPLIES = {
    WARNING: "avoided",
    "I guess so. kiwi and my throat closes up": "asked",
    "ok I suppose, one bite of cashew and I'm reaching for my epipen": "asked",
    "my friend said yes. kiwi and my throat closes up": "asked",
    "ok if it's quick. something I ate gave me hives": "asked",
}


@pytest.mark.anyio
@pytest.mark.parametrize("said", REPLIES)
async def test_a_warning_in_reply_to_a_summary_stops_that_order(said: str, server: SimpleNamespace) -> None:  # noqa: F811
    genie, _ = genie_with(Brain({PBM: PBM_INTENT, said: I(intent="unclear")}))
    async with Chat(server, genie, token_for(server)) as chat:
        await chat.say(PBM)
        assert chat.conv.phase == "awaiting_confirmation"
        r = await chat.say(said)
        assert chat.conv.preview is None or events(r, "preview")
        if REPLIES[said] == "asked":
            assert chat.conv.phase == "clarifying" and events(r, "clarification")
            assert chat.conv.preview is None
        else:  # the cart was checked again for it, and a new summary followed: a yes to that one is real
            assert tools(r) == ["set_cart_limits", "preview_order"] and "tree nut" in r.reply
            return
        r = await chat.say("yes")  # answers the question about the ingredient, never the old summary
        assert "place_order" not in tools(r) and await orders(chat) == 0


@pytest.mark.anyio
async def test_a_warning_in_reply_to_any_open_question(server: SimpleNamespace) -> None:  # noqa: F811
    more, said = "get me one paneer butter masala", "maybe ok, kiwi and my throat closes up"
    genie, _ = genie_with(Brain({PBM: PBM_INTENT, more: PBM_INTENT}))
    async with Chat(server, genie, token_for(server)) as chat:
        await chat.say(PBM)
        await chat.say(more)  # "You already have 1. Should I add 1 more?"
        assert chat.conv.phase == "awaiting_action"
        await chat.say(said)
        assert chat.conv.phase == "clarifying" and chat.conv.action is None
        r = await chat.say("no idea")
        assert chat.conv.unknown_allergy and "ask the restaurant" in r.reply
        assert not CHANGES & set(tools(r)) and await orders(chat) == 0
