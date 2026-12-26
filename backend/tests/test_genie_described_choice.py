"""Choosing an option by what it is like, and asking what speaks against it: whole turns through the chat API,
with the cart read from the database and the best option worked out from the list on screen."""

from typing import Any

import pytest
from sqlalchemy import Engine

from tests.genie_state import cart_rows, order_rows
from tests.test_chat import (  # noqa: F401 - fixtures
    Server,
    Switch,
    _clean,
    anyio_backend,
    clock,
    server,
    switch,
    user,
)
from tests.test_genie_agent import Brain, I
from tests.test_past_orders import Chat

# ruff: noqa: F811 - the fixtures are imported
pytestmark = pytest.mark.anyio

ASK = "show me something spicy"
SPICY = I(intent="browse", spice="spicy")


def listed(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    cards = [e["data"] for e in events if e["type"] == "results.comparison"]
    return [x["dish"] for x in cards[-1]["options"]]


@pytest.mark.parametrize(
    ("words", "on"),
    [
        ("I'll take the one with the shortest wait", "eta_minutes"),
        ("jisme sabse kam time lage woh mangwa do", "eta_minutes"),
        ("the one with the lowest price, please", "price"),
        ("beech wala dedo", "middle"),
        ("give me the one in the middle", "middle"),
    ],
)
async def test_the_described_option_is_added_without_a_model(
    server: Server, engine: Engine, switch: Switch, words: str, on: str
) -> None:
    switch.brain = Brain({ASK: SPICY})  # it knows nothing but the first message
    async with user(server, default_budget=5000) as u:
        chat = Chat(u)
        _, ev = await chat.say(ASK)
        dishes = listed(ev)
        assert len(dishes) == 3
        best = dishes[1:2] if on == "middle" else [d for d in dishes if d[on] == min(x[on] for x in dishes)]
        reply, _ = await chat.say(words)
        if len(best) == 1:
            assert cart_rows(engine) == {best[0]["dish_id"]: 1}, reply
        else:
            assert cart_rows(engine) == {} and "?" in reply  # level: nobody picks one for them
        assert order_rows(engine) == []


@pytest.mark.parametrize(
    "read", [I(intent="order_food"), I(intent="question"), I(intent="order_food", about_options=[2])]
)  # noqa: E501
async def test_a_remark_about_the_middle_one_only_asks(
    server: Server, engine: Engine, switch: Switch, read: dict[str, Any]
) -> None:
    words = "Wow, the middle one is basically my childhood"
    switch.brain = Brain({ASK: SPICY, words: read})
    async with user(server, default_budget=5000) as u:
        chat = Chat(u)
        _, ev = await chat.say(ASK)
        name = listed(ev)[1]["name"]
        reply, _ = await chat.say(words)
        assert cart_rows(engine) == {} and name in reply and "?" in reply


@pytest.mark.parametrize(
    "words", ["What's the catch with the first one?", "pehla wala loon to kya miss karunga?"]
)  # noqa: E501
async def test_the_catch_is_what_the_menu_shows(
    server: Server, engine: Engine, switch: Switch, words: str
) -> None:
    switch.brain = Brain({ASK: SPICY})
    async with user(server, default_budget=5000) as u:
        chat = Chat(u)
        _, ev = await chat.say(ASK)
        first, *others = listed(ev)
        reply, _ = await chat.say(words)
        assert first["name"] in reply and cart_rows(engine) == {}
        cheaper = min(others, key=lambda d: d["price"])
        if cheaper["price"] < first["price"]:
            assert f"{cheaper['price']:,}" in reply
        faster = min(others, key=lambda d: d["eta_minutes"])
        if faster["eta_minutes"] < first["eta_minutes"]:
            assert f"{faster['eta_minutes']} min" in reply


async def test_which_one_is_not_asked_twice_in_the_same_words(
    server: Server, engine: Engine, switch: Switch
) -> None:
    vague = I(intent="order_food")
    switch.brain = Brain({ASK: SPICY, "I'm really starving now": vague, "seriously, so hungry": vague})
    async with user(server, default_budget=5000) as u:
        chat = Chat(u)
        await chat.say(ASK)
        one, _ = await chat.say("I'm really starving now")
        two, _ = await chat.say("seriously, so hungry")
        assert one != two and cart_rows(engine) == {}
