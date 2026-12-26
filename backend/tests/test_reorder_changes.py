"""An earlier order "but ...": without a dish, with other quantities, or doubled. Every turn runs through the
chat API and the real MCP server, and what the database holds afterwards decides.

Dataset ids and names appear here as test data only."""

import pytest
from sqlalchemy import Engine

from app.core.clock import ManualClock
from app.genie import usual
from tests.genie_state import cart_rows, order_rows
from tests.test_chat import (  # noqa: F401 - fixtures
    Server,
    Switch,
    _clean,
    anyio_backend,
    clock,
    last,
    server,
    switch,
    tools,
    user,
)
from tests.test_genie_agent import Brain, I
from tests.test_past_orders import DOSA, IDLI, JEERA, PANEER, USUAL, Chat, had
from tests.test_reorder_consent import put

# ruff: noqa: F811 - the fixtures are imported

NAMES = ["Masala Dosa", "Idli Sambar", "Medu Vada"]


def food(word: str) -> bool:
    return word in ("rice", "raita", "gulab", "jamun", "vada", "dosa")


# ================================================================ reading the changes


@pytest.mark.parametrize(
    ("words", "after"),
    [  # quantities of dosa, idli and vada, from 1, 2 and 3
        ("repeat my last order without the vada", (1, 2, 0)),
        ("same as last time minus idli and vada", (1, 0, 0)),
        ("reorder my last order, skip the dosa please", (0, 2, 3)),
        ("order my usual but don't add the idli", (1, 0, 3)),
        ("i want my last order but make the dosa two", (2, 2, 3)),
        ("order the same as last time with 4 idlis", (1, 4, 3)),
        ("repeat my last order, only one vada", (1, 2, 1)),
        ("repeat my last order, just the idli", (0, 2, 0)),
        ("order my usual plus one more dosa", (2, 2, 3)),
        ("repeat my last order but double the idli", (1, 4, 3)),
        ("reorder my last order, double everything", (2, 4, 6)),
        ("repeat my last order, no vada and three dosas", (3, 2, 0)),
        ("pichla order phir se mangwa do, vada ke bina", (1, 2, 0)),
        ("mera usual mangwa do, idli mat dena", (1, 0, 3)),
        ("wahi pichla order bhej do lekin dosa do kar do", (2, 2, 3)),
        ("mera usual mangwa do, vada hata do aur ek aur idli", (1, 3, 0)),
        ("pichle order wala hi mangwa do, bas idli char plate", (1, 4, 3)),
        ("repeat my last order", (1, 2, 3)),
    ],
)
def test_which_dishes_change(words: str, after: tuple[int, int, int]) -> None:
    found = usual.changes(words, NAMES, food)
    now = tuple(found.quantity(n, was) for n, was in zip(NAMES, (1, 2, 3), strict=True))
    assert now == after, found
    read = usual.read(found.rest)
    assert read is not None and read.what in ("last", "usual"), found.rest


@pytest.mark.parametrize(
    "words",
    [
        "should I repeat my last order without the idli?", "maybe repeat my last order, no idli",
        "I might reorder my last order with two dosas", "I repeated my last order without the idli yesterday",
        "never repeat my last order without the idli", "I wouldn't order my usual without the idli",
        "my last order had no idli", "last order mein idli nahi tha", "my usual, two dosas",
    ],
)  # fmt: skip
def test_a_change_makes_no_request_of_words_that_are_none(words: str) -> None:
    read = usual.read(usual.changes(words, NAMES, food).rest)
    assert read is None or not read.wanted


@pytest.mark.parametrize(
    "words",
    [
        "repeat my last order and find me a cheap lassi",
        "repeat my last order without waiting",
        "not my last order",
    ],
)
def test_other_words_are_not_changes(words: str) -> None:
    assert not usual.changes(words, NAMES, food)


def test_a_word_that_fits_two_dishes_says_nothing() -> None:
    found = usual.changes("repeat my last order with 3 dosas", ["Masala Dosa", "Plain Dosa"], food)
    assert not found and "3 dosas" in found.rest


def test_a_food_that_was_not_in_it() -> None:
    found = usual.changes("repeat my last order without the gulab jamun", NAMES, food)
    assert found.unknown == ("gulab jamun",) and usual.read(found.rest).wanted  # type: ignore[union-attr]


# ================================================================ turns


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("words", "cart"),
    [
        ("Repeat my last order, but without the idli", {DOSA: 1}),
        ("Order the same as last time, just make it three idlis", {DOSA: 1, IDLI: 3}),
        ("Reorder my last order but double everything", {DOSA: 2, IDLI: 4}),
        ("Pichla order phir se mangwa do, dosa hata do", {IDLI: 2}),
        ("Mera usual mangwa do aur idli ek kar do", {DOSA: 1, IDLI: 1}),
        ("Order my usual without the gulab jamun", USUAL),
    ],
)
async def test_a_request_with_changes_fills_the_cart_with_them(
    server: Server, clock: ManualClock, engine: Engine, switch: Switch, words: str, cart: dict[str, int]
) -> None:
    switch.brain = Brain({})  # a rule reads it: a model would only be able to get it wrong
    async with user(server, default_budget=2000) as u:
        had(server, clock, u, USUAL, 9, 7, 5)
        before = len(order_rows(engine))
        chat = Chat(u)
        reply, ev = await chat.say(words)
        assert cart_rows(engine) == cart, reply
        assert tools(ev)[-1] == "preview_order" and len(order_rows(engine)) == before
        if "idli" in words and "without" in words:
            assert "Without Idli" in reply
        if "gulab" in words:
            assert "no gulab jamun" in reply
        await chat.say("yes")
        assert len(order_rows(engine)) == before + 1 and cart_rows(engine) == {}


@pytest.mark.anyio
@pytest.mark.parametrize("words", ["My last order again, no idli", "Pichla order, idli ke bina?"])
async def test_naming_it_with_a_change_still_only_asks(
    server: Server, clock: ManualClock, engine: Engine, words: str
) -> None:
    async with user(server, default_budget=2000) as u:
        had(server, clock, u, USUAL, 5)
        chat = Chat(u)
        reply, _ = await chat.say(words)
        assert cart_rows(engine) == {} and "?" in reply
        await chat.say("yes")
        assert cart_rows(engine) == {DOSA: 1}


@pytest.mark.anyio
async def test_the_answer_may_change_the_order_that_was_offered(
    server: Server, clock: ManualClock, engine: Engine
) -> None:
    async with user(server, default_budget=2000) as u:
        had(server, clock, u, USUAL, 5)
        chat = Chat(u)
        await chat.say("What was my last order?")
        reply, _ = await chat.say("make it three idlis")  # no yes in it: asked again, with the new number
        assert cart_rows(engine) == {} and "3 × Idli" in reply and "?" in reply
        await chat.say("yes, but without the dosa")
        assert cart_rows(engine) == {IDLI: 3}


@pytest.mark.anyio
async def test_leaving_everything_out_orders_nothing(
    server: Server, clock: ManualClock, engine: Engine
) -> None:
    async with user(server, default_budget=2000) as u:
        had(server, clock, u, {DOSA: 1}, 5)
        chat = Chat(u)
        reply, _ = await chat.say("Repeat my last order without the dosa")
        assert cart_rows(engine) == {} and "nothing of this order is left" in reply


@pytest.mark.anyio
async def test_more_than_twenty_is_asked_about(server: Server, clock: ManualClock, engine: Engine) -> None:
    async with user(server, default_budget=2000) as u:
        had(server, clock, u, {DOSA: 12}, 5)
        chat = Chat(u)
        reply, _ = await chat.say("Repeat my last order but double it")
        assert cart_rows(engine) == {} and "at most 20" in reply


@pytest.mark.anyio
async def test_a_change_keeps_the_question_about_another_cart(
    server: Server, clock: ManualClock, engine: Engine
) -> None:
    async with user(server, default_budget=2000) as u:
        had(server, clock, u, USUAL, 5)
        put(u, {PANEER: 1})
        chat = Chat(u)
        reply, _ = await chat.say("Repeat my last order without the dosa")
        assert cart_rows(engine) == {PANEER: 1} and "?" in reply
        await chat.say("yes")
        assert cart_rows(engine) == {IDLI: 2}


@pytest.mark.anyio
async def test_an_allergy_in_the_same_sentence_stays_an_allergy(
    server: Server, clock: ManualClock, engine: Engine
) -> None:
    """The dish with dairy goes because of the allergy, and nothing is added without a question."""
    async with user(server, default_budget=2000) as u:
        had(server, clock, u, {PANEER: 1, JEERA: 2}, 5)
        chat = Chat(u)
        reply, _ = await chat.say("Repeat my last order but I'm allergic to dairy")
        assert PANEER not in cart_rows(engine), reply
        _, _ = await chat.say("show me something with paneer")
        assert PANEER not in cart_rows(engine)


@pytest.mark.anyio
@pytest.mark.parametrize(
    "reads",
    [
        I(intent="order_food", items=[{"dish": "last order", "quantity": 1}]),
        I(intent="order_food", items=[{"dish": "idli", "quantity": 7}]),
        I(intent="order_food", items=[{"dish": "masala dosa", "quantity": 1}]),
        I(intent="unclear"),
    ],
)
async def test_a_wrong_reading_of_a_longer_message_adds_nothing(
    server: Server, clock: ManualClock, engine: Engine, switch: Switch, reads: dict[str, object]
) -> None:
    words = "Repeat my last order without the dosa and something the kids can share"
    switch.brain = Brain({words: reads})
    async with user(server, default_budget=2000) as u:
        had(server, clock, u, USUAL, 5)
        chat = Chat(u)
        await chat.say(words)
        assert cart_rows(engine) == {}
