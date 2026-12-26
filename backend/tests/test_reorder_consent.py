"""A message that only names an earlier order never fills, replaces or orders a cart (7C.1).

"My last order" may be a question. Genie shows the order and asks; the yes counts for that question and for
nothing else. Every test reads the cart and the orders from the database. The
fixtures come from tests/test_past_orders.py."""

from typing import Any

import httpx
import pytest
from sqlalchemy import Engine, text

from app.core.clock import ManualClock
from app.services import habits as habits_svc
from tests.genie_state import cart_rows, order_rows
from tests.past_orders import order
from tests.test_chat import (  # noqa: F401 - fixtures
    Server,
    Switch,
    User,
    _clean,
    anyio_backend,
    clock,
    prompt,
    server,
    switch,
    tools,
    types,
    user,
)
from tests.test_genie_agent import Brain, I, genie_with
from tests.test_past_orders import DOSA, IDLI, PANEER, USUAL, Chat, had

# ruff: noqa: F811 - the fixtures are imported
pytestmark = pytest.mark.anyio

NAMED = [
    "My last order", "My usual", "The usual place", "What did I order last time?", "Last time wala",
    "Mera usual kya hai?", "Previous order", "That restaurant again", "Same as last time",
    "Wahi jo main hamesha khata hoon", "usi restaurant se", "repeat my last order?",
]  # fmt: skip
CHANGES = {
    "add_to_cart", "update_cart_item", "replace_cart_item", "clear_cart", "set_cart_limits", "preview_order",
    "place_order", "cancel_order",
}  # fmt: skip


def put(u: User, dishes: dict[str, int]) -> dict[str, int]:
    with httpx.Client(base_url=u.server.base, headers=u.h, timeout=30) as http:
        for dish, n in dishes.items():
            assert http.post("/api/cart/items", json={"dish_id": dish, "quantity": n}).status_code == 200
    return dishes


def fresh(server: Server, switch: Switch) -> None:
    """Full quotas for the next message: these tests send more than one person may in a minute."""
    server.app.state.genie.llm = genie_with(switch)[0].llm  # type: ignore[arg-type]
    server.app.state.rate_limiter.__init__()


def confused(words: str, reads: dict[str, Any]) -> Brain:
    return Brain({words: reads})


# ================================================================ named, never asked for


@pytest.mark.parametrize("cart", [{}, {IDLI: 1}, {PANEER: 2}], ids=["empty", "same place", "other place"])
@pytest.mark.parametrize("history", ["none", "one", "usual", "under way", "cancelled"])
async def test_naming_an_earlier_order_changes_nothing(
    server: Server, clock: ManualClock, switch: Switch, engine: Engine, history: str, cart: dict[str, int]
) -> None:
    async with user(server, default_budget=2000) as u:
        if history == "one":
            had(server, clock, u, USUAL, 3)
        elif history == "usual":
            had(server, clock, u, USUAL, 9, 7, 5)
        elif history == "under way":
            had(server, clock, u, USUAL, 0.002)
        elif history == "cancelled":
            order(server.base, u.h, clock, USUAL, days_ago=2, cancel=True)
        before = put(u, cart)
        orders = order_rows(engine)
        for words in NAMED:
            fresh(server, switch)
            # where the words go to the model, it takes them for an order, and even names the dish
            wrong = I(items=[{"dish": "Mysore Masala Dosa", "quantity": 1}], restaurant_name="Chaat Hub 1")
            switch.brain = confused(words, wrong)
            reply, ev = await Chat(u).say(words)
            assert reply and not CHANGES & set(tools(ev)), words
            assert cart_rows(engine) == before and order_rows(engine) == orders, words


async def test_what_is_shown_fits_the_question(
    server: Server, clock: ManualClock, switch: Switch, engine: Engine
) -> None:
    async with user(server, default_budget=2000) as u:
        had(server, clock, u, USUAL, 9, 7, 5)
        for words in ("My usual", "The usual place", "Mera usual kya hai?"):
            reply, _ = await Chat(u).say(words)
            assert "3 of your last 3" in reply or "3 delivered orders mein se 3" in reply, words
            assert "Shall I add" in reply or "daal doon" in reply, words
        for words in ("My last order", "Previous order", "That restaurant again", "Last time wala"):
            reply, _ = await Chat(u).say(words)
            assert "last order was" in reply or "pichla order" in reply, words
            assert "Shall I add" in reply or "daal doon" in reply, words
        assert cart_rows(engine) == {} and len(order_rows(engine)) == 3


async def test_an_order_under_way_is_shown_with_its_status_and_tracking_is_something_else(
    server: Server, clock: ManualClock, engine: Engine
) -> None:
    async with user(server, default_budget=2000) as u:
        had(server, clock, u, USUAL, 0.002)  # three minutes ago
        reply, ev = await Chat(u).say("my last order")
        assert "hasn't been delivered yet: preparing" in reply and "track my order" in reply
        assert "Shall I add" in reply and "track_order" not in tools(ev)
        _, ev = await Chat(u).say("track my order")
        assert "track_order" in tools(ev) and "add_to_cart" not in tools(ev)
        assert cart_rows(engine) == {} and order_rows(engine) == ["PLACED"]


LABELS: list[dict[str, Any]] = [
    I(intent="unclear", needs_clarification=True),
    I(),
    I(items=[{"dish": "usual", "quantity": 1}]),
    I(items=[{"dish": "Mysore Masala Dosa", "quantity": 1}]),
    I(intent="modify_cart", items=[{"dish": "Mysore Masala Dosa", "quantity": 2}]),
    I(intent="checkout"),
    I(intent="browse"),
]


@pytest.mark.parametrize(
    "words", ["the usual vibes", "my last order was great", "same vibes as last time", "my usual is nice"]
)
async def test_a_wrong_label_from_the_model_fills_no_cart(
    server: Server, clock: ManualClock, switch: Switch, engine: Engine, words: str
) -> None:
    async with user(server, default_budget=2000) as u:
        had(server, clock, u, USUAL, 9, 7, 5)
        for label in LABELS:
            fresh(server, switch)
            switch.brain = confused(words, label)
            await Chat(u).say(words)
            assert switch.brain.calls and cart_rows(engine) == {} and len(order_rows(engine)) == 3, label


async def test_a_history_that_cannot_be_read_adds_nothing(
    server: Server, clock: ManualClock, switch: Switch, engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*_: Any, **__: Any) -> Any:
        raise RuntimeError("no database")

    async with user(server, default_budget=2000) as u:
        had(server, clock, u, USUAL, 9, 7, 5)
        monkeypatch.setattr(habits_svc, "for_genie", broken)
        for label in LABELS:
            fresh(server, switch)
            switch.brain = confused("my last order", label)
            await Chat(u).say("my last order")
            assert cart_rows(engine) == {} and len(order_rows(engine)) == 3, label


# ================================================================ a yes counts for its own question


@pytest.mark.parametrize("words", ["my last order", "mera usual"])
async def test_the_yes_fills_the_cart_and_a_repeated_yes_orders_nothing(
    server: Server, clock: ManualClock, engine: Engine, words: str
) -> None:
    async with user(server, default_budget=2000) as u:
        had(server, clock, u, USUAL, 9, 7, 5)
        chat = Chat(u)
        await chat.say(words)
        asked = chat.reply_to
        _, ev = await chat.say("yes")
        assert cart_rows(engine) == USUAL and len(order_rows(engine)) == 3 and "place_order" not in tools(ev)
        for _ in range(2):  # the same yes again, for a question that is over
            ev = await u.send(chat.cid, "yes", reply=asked)
            assert "order.placed" not in types(ev)
            assert cart_rows(engine) == USUAL and len(order_rows(engine)) == 3
        chat.reply_to = prompt(ev)
        _, ev = await chat.say("yes")  # to the summary: this one orders, once
        assert "order.placed" in types(ev) and len(order_rows(engine)) == 4
        await chat.say("yes")
        assert len(order_rows(engine)) == 4 and cart_rows(engine) == {}


@pytest.mark.parametrize("last_word", ["yes", "no"])
async def test_adding_it_and_replacing_the_cart_are_two_questions(
    server: Server, clock: ManualClock, engine: Engine, last_word: str
) -> None:
    async with user(server, default_budget=2000) as u:
        had(server, clock, u, USUAL, 9, 7, 5)
        put(u, {PANEER: 2})
        chat = Chat(u)
        await chat.say("my usual")
        assert cart_rows(engine) == {PANEER: 2}
        reply, _ = await chat.say("yes")  # to adding it, not to losing what is in the cart
        assert cart_rows(engine) == {PANEER: 2} and "cart" in reply.lower()
        await chat.say(last_word)
        assert cart_rows(engine) == (USUAL if last_word == "yes" else {PANEER: 2})
        assert len(order_rows(engine)) == 3


@pytest.mark.parametrize("words", ["my last order", "My usual", "the usual place", "pichla order"])
async def test_an_order_that_waits_for_its_yes_stays_what_it_was(
    server: Server, clock: ManualClock, engine: Engine, words: str
) -> None:
    async with user(server, default_budget=2000) as u:
        had(server, clock, u, USUAL, 9, 7, 5)
        put(u, {PANEER: 1})
        chat = Chat(u)
        await chat.say("checkout")
        reply, ev = await chat.say(words)
        assert "Shall I add" not in reply and "₹" in reply  # one question at a time: the order that waits
        assert not CHANGES & set(tools(ev)) and cart_rows(engine) == {PANEER: 1}
        assert len(order_rows(engine)) == 3
        _, ev = await chat.say("yes")
        assert "order.placed" in types(ev) and len(order_rows(engine)) == 4 and cart_rows(engine) == {}
        with engine.connect() as c:
            newest = "SELECT id FROM orders ORDER BY placed_at DESC LIMIT 1"
            sql = f"SELECT dish_id FROM order_items WHERE order_id = ({newest})"  # noqa: S608
            assert c.execute(text(sql)).scalars().all() == [PANEER]


async def test_an_approval_for_the_amount_is_not_given_by_a_yes_to_something_else(
    server: Server, clock: ManualClock, engine: Engine
) -> None:
    async with user(server, default_budget=100) as u:
        had(server, clock, u, {DOSA: 1}, 9, 7, 5)
        put(u, {PANEER: 1})
        chat = Chat(u)
        await chat.say("checkout")
        reply, _ = await chat.say("yes")  # now it asks about the budget
        assert len(order_rows(engine)) == 3 and "₹" in reply
        _, ev = await chat.say("my last order")
        assert not CHANGES & set(tools(ev)) and cart_rows(engine) == {PANEER: 1}
        _, ev = await chat.say("yes")  # to adding that dish, not to the amount: now it asks about the cart
        assert "order.placed" not in types(ev) and len(order_rows(engine)) == 3
        assert cart_rows(engine) == {PANEER: 1}
        await chat.say("no")  # keep the cart
        assert cart_rows(engine) == {PANEER: 1}
        for words, placed in (("checkout", 3), ("yes", 3), ("yes", 4)):  # summary and amount, asked again
            await chat.say(words)
            assert len(order_rows(engine)) == placed


@pytest.mark.parametrize("words", ["that restaurant again", "the same place, but a dessert"])
async def test_that_restaurant_is_the_one_just_shown_and_not_the_last_order(
    server: Server, clock: ManualClock, switch: Switch, engine: Engine, words: str
) -> None:
    async with user(server, default_budget=2000) as u:
        had(server, clock, u, USUAL, 9, 7, 5)
        shown = I(intent="browse", restaurant_name="Chaat House 49")
        switch.brain = Brain({"what does Chaat House 49 have": shown, words: I(intent="browse")})
        chat = Chat(u)
        await chat.say("what does Chaat House 49 have")
        reply, ev = await chat.say(words)
        assert "last order" not in reply.lower() and "your usual" not in reply.lower()
        assert "add_to_cart" not in tools(ev)
        assert cart_rows(engine) == {} and len(order_rows(engine)) == 3
