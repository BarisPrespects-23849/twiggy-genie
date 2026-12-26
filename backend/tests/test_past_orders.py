"""Earlier orders, end to end: "my usual", "same as last time" and the start page, through the chat API, the
real MCP server and a real database. What Genie says is checked beside what the database holds afterwards.

Dataset ids and names appear here as test data only."""

import json
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import httpx
import pytest
from sqlalchemy import Engine, event, text

from app.core.clock import ManualClock
from tests.genie_state import cart_rows, order_rows
from tests.past_orders import order
from tests.test_chat import (  # noqa: F401 - fixtures
    Server,
    Switch,
    User,
    _clean,
    activity,
    anyio_backend,
    clock,
    last,
    prompt,
    server,
    switch,
    tools,
    types,
    user,
)
from tests.test_genie_agent import Brain, I

# ruff: noqa: F811 - the fixtures are imported
pytestmark = pytest.mark.anyio

DOSA, IDLI = "D0001", "D0005"  # one South Indian kitchen in Bengaluru
PANEER, JEERA = "D1205", "D1201"  # one North Indian kitchen there
CHICKEN = "D0002"
USUAL = {DOSA: 1, IDLI: 2}


@contextmanager
def for_now(engine: Engine, table: str, id_: str, column: str, value: Any) -> Iterator[None]:
    """The catalogue changed since; put back afterwards."""
    with engine.begin() as c:
        old = c.execute(text(f"SELECT {column} FROM {table} WHERE id = :i"), {"i": id_}).scalar_one()  # noqa: S608
        c.execute(text(f"UPDATE {table} SET {column} = :v WHERE id = :i"), {"v": value, "i": id_})  # noqa: S608
    try:
        yield
    finally:
        with engine.begin() as c:
            c.execute(text(f"UPDATE {table} SET {column} = :v WHERE id = :i"), {"v": old, "i": id_})  # noqa: S608


class Chat:
    """One conversation; every message answers the question before it."""

    def __init__(self, u: User) -> None:
        self.u, self.cid, self.reply_to = u, "", None

    async def say(self, words: str) -> tuple[str, list[dict[str, Any]]]:
        self.cid = self.cid or await self.u.new()
        ev = await self.u.send(self.cid, words, reply=self.reply_to)
        self.reply_to = prompt(ev)  # type: ignore[assignment]
        return last(ev, "assistant.message")["text"], ev


def had(
    server: Server, clock: ManualClock, u: User, dishes: dict[str, int], *days: float, **more: Any
) -> None:
    for d in days:
        order(server.base, u.h, clock, dishes, days_ago=d, **more)


# ================================================================ your usual


@pytest.mark.parametrize("words", ["Order my usual", "Wahi jo main hamesha khata hoon mangwa do"])
async def test_the_usual_is_added_with_its_reason_and_placed_only_after_a_yes(
    server: Server, clock: ManualClock, engine: Engine, words: str
) -> None:
    async with user(server, default_budget=2000) as u:
        had(server, clock, u, USUAL, 9, 7, 5)
        had(server, clock, u, {PANEER: 1}, 2)
        before = len(order_rows(engine))
        chat = Chat(u)
        reply, ev = await chat.say(words)
        assert "3 of your last 4" in reply or "4 delivered orders mein se 3" in reply
        assert "past_orders" in activity(ev) and tools(ev)[-1] == "preview_order"
        assert "get_menu" in tools(ev)  # read again, today
        assert cart_rows(engine) == USUAL and len(order_rows(engine)) == before
        reply, ev = await chat.say("sounds great")  # praise is no yes
        assert len(order_rows(engine)) == before and "place_order" not in tools(ev)
        _, ev = await chat.say("yes")
        assert "order.placed" in types(ev)
        assert len(order_rows(engine)) == before + 1 and cart_rows(engine) == {}
        _, ev = await chat.say("yes")  # said twice: nothing is waiting any more
        assert len(order_rows(engine)) == before + 1 and "place_order" not in tools(ev)


@pytest.mark.parametrize("words", ["What do I normally order?", "Mera usual dikhao"])
async def test_asking_about_the_usual_adds_nothing(
    server: Server, clock: ManualClock, engine: Engine, words: str
) -> None:
    async with user(server, default_budget=2000) as u:
        had(server, clock, u, USUAL, 9, 7, 5)
        chat = Chat(u)
        reply, ev = await chat.say(words)
        assert "Mysore Masala Dosa" in reply and cart_rows(engine) == {} and "add_to_cart" not in tools(ev)
        await chat.say("yes")  # to "shall I add it to your cart?": the cart, never the order
        assert cart_rows(engine) == USUAL and len(order_rows(engine)) == 3


async def test_one_order_is_no_usual(server: Server, clock: ManualClock, engine: Engine) -> None:
    async with user(server) as u:
        chat = Chat(u)
        reply, ev = await chat.say("order my usual")
        assert "haven't ordered" in reply and "add_to_cart" not in tools(ev)
        assert "results.comparison" in types(ev)  # something to start with instead
        had(server, clock, u, USUAL, 1)
        reply, _ = await Chat(u).say("order my usual")
        assert "one order" in reply and "3 times" in reply and "yesterday" in reply
        assert "your usual is" not in reply.lower() and cart_rows(engine) == {}
        reply, _ = await Chat(u).say("what do I normally order?")
        assert "one order" in reply


async def test_a_dish_they_often_have_is_named_as_such_and_asked_about(
    server: Server, clock: ManualClock, engine: Engine
) -> None:
    async with user(server) as u:
        had(server, clock, u, {DOSA: 1}, 9)
        had(server, clock, u, {DOSA: 1, IDLI: 1}, 7)
        had(server, clock, u, {DOSA: 1, "D0003": 1}, 5)
        chat = Chat(u)
        reply, _ = await chat.say("order my usual")
        assert "vary your orders" in reply and "3 of your last 3" in reply and cart_rows(engine) == {}
        await chat.say("yes")
        assert cart_rows(engine) == {DOSA: 1}


async def test_two_usuals_are_a_question_never_a_guess(
    server: Server, clock: ManualClock, engine: Engine
) -> None:
    async with user(server) as u:
        had(server, clock, u, USUAL, 9, 7, 5)
        had(server, clock, u, {PANEER: 1}, 8, 6, 4)
        chat = Chat(u)
        reply, _ = await chat.say("order my usual")
        assert "Which one" in reply and "3 times" in reply and cart_rows(engine) == {}
        await chat.say("the kadai paneer")
        assert cart_rows(engine) == {PANEER: 1}
        chat = Chat(u)
        await chat.say("order my usual")
        await chat.say("something else entirely")  # not an answer: the question is over
        reply, _ = await chat.say("2")
        assert cart_rows(engine) == {PANEER: 1}


async def test_the_usual_from_one_restaurant(server: Server, clock: ManualClock, engine: Engine) -> None:
    async with user(server) as u:
        had(server, clock, u, {DOSA: 1}, 10, 9, 8, 7)
        had(server, clock, u, {PANEER: 1}, 6, 5, 4)
        reply, _ = await Chat(u).say("order my usual from Chaat House 49")
        assert "3 of your last 3" in reply and cart_rows(engine) == {PANEER: 1}
        reply, ev = await Chat(u).say("my usual from Dragon Hub")
        assert "don't see an order from Dragon Hub" in reply and "add_to_cart" not in tools(ev)


# ================================================================ the last order


@pytest.mark.parametrize("words", ["Repeat my last order", "Pichli baar wala order kar do"])
async def test_the_last_order_is_the_last_one_not_cancelled(
    server: Server, clock: ManualClock, engine: Engine, words: str
) -> None:
    async with user(server, default_budget=2000) as u:
        had(server, clock, u, {PANEER: 1}, 9)
        had(server, clock, u, USUAL, 3)
        had(server, clock, u, {JEERA: 1}, 1, cancel=True)
        reply, _ = await Chat(u).say(words)
        assert cart_rows(engine) == USUAL and "Jeera" not in reply
        assert len(order_rows(engine)) == 3


async def test_only_cancelled_orders_are_nothing_to_repeat(
    server: Server, clock: ManualClock, engine: Engine
) -> None:
    async with user(server) as u:
        had(server, clock, u, {JEERA: 1}, 1, cancel=True)
        reply, _ = await Chat(u).say("repeat my last order")
        assert "cancelled" in reply and cart_rows(engine) == {}


async def test_a_new_price_is_said_and_charged(server: Server, clock: ManualClock, engine: Engine) -> None:
    async with user(server) as u:
        had(server, clock, u, {DOSA: 1}, 2)
        with for_now(engine, "dishes", DOSA, "price", 399):
            reply, ev = await Chat(u).say("get me the same as last time")
            assert "₹399 now, not ₹343" in reply and last(ev, "checkout.preview")["total"] == 399


async def test_a_closed_restaurant_is_said_and_nothing_replaces_it(
    server: Server, clock: ManualClock, engine: Engine
) -> None:
    async with user(server) as u:
        had(server, clock, u, {DOSA: 1}, 2)
        with for_now(engine, "restaurants", "R001", "is_open", False):
            reply, ev = await Chat(u).say("repeat my last order")
            assert "closed" in reply and cart_rows(engine) == {} and "add_to_cart" not in tools(ev)
            assert "results.comparison" in types(ev)  # the closest is offered, not added


async def test_a_new_diet_or_allergy_beats_every_habit(
    server: Server, clock: ManualClock, engine: Engine
) -> None:
    async with user(server, diet="nonveg", default_budget=2000) as u:
        had(server, clock, u, {CHICKEN: 1, IDLI: 1}, 9, 7, 5)
        assert (await u.http.patch("/api/me/profile", json={"diet": "veg"})).status_code == 200
        chat = Chat(u)
        reply, ev = await chat.say("order my usual")
        assert (
            "can't order Chettinad Chicken" in reply and "add the rest" in reply and cart_rows(engine) == {}
        )
        await chat.say("yes")
        assert cart_rows(engine) == {IDLI: 1}
    async with user(server) as u:
        had(server, clock, u, {PANEER: 1}, 9, 7, 5)
        assert (await u.http.patch("/api/me/profile", json={"allergens": ["dairy"]})).status_code == 200
        reply, ev = await Chat(u).say("order my usual")
        assert "can't order Kadai Paneer" in reply and "dairy" in reply and "add_to_cart" not in tools(ev)


async def test_a_new_city_is_out_of_reach(server: Server, clock: ManualClock, engine: Engine) -> None:
    async with user(server) as u:
        had(server, clock, u, {DOSA: 1}, 9, 7, 5)
        body = {"label": "Work", "line1": "2 Test Road", "city": "Pune"}
        assert (await u.http.post("/api/me/addresses?make_default=true", json=body)).status_code == 201
        reply, ev = await Chat(u).say("order my usual")
        assert "can't order Mysore Masala Dosa" in reply and "Pune" in reply and cart_rows(engine) == {}


async def test_another_cart_is_replaced_only_after_a_yes(
    server: Server, clock: ManualClock, engine: Engine
) -> None:
    async with user(server) as u:
        had(server, clock, u, {DOSA: 1}, 9, 7, 5)
        await u.tool("add_to_cart", dish_id=PANEER)
        chat = Chat(u)
        reply, _ = await chat.say("order my usual")
        assert "Start a new cart" in reply and cart_rows(engine) == {PANEER: 1}
        await chat.say("no")
        assert cart_rows(engine) == {PANEER: 1}
        await chat.say("order my usual")
        await chat.say("yes")
        assert cart_rows(engine) == {DOSA: 1} and len(order_rows(engine)) == 3
        reply, _ = await Chat(u).say("order my usual")  # it is in the cart already
        assert "already has" in reply and cart_rows(engine) == {DOSA: 1}


async def test_a_limit_and_a_dish_left_out_apply_to_the_usual(
    server: Server, clock: ManualClock, engine: Engine
) -> None:
    async with user(server, default_budget=2000) as u:
        had(server, clock, u, USUAL, 9, 7, 5)
        reply, _ = await Chat(u).say("order my usual under 700")  # ₹915
        assert cart_rows(engine) == {} and "700" in reply
    async with user(server, default_budget=2000) as u:
        had(server, clock, u, USUAL, 9, 7, 5)
        reply, _ = await Chat(u).say("order my usual without the idli")
        assert cart_rows(engine) == {DOSA: 1} and "Without Idli Sambar" in reply


async def test_a_large_order_keeps_both_approvals(server: Server, clock: ManualClock, engine: Engine) -> None:
    async with user(server, default_budget=500) as u:
        had(server, clock, u, {DOSA: 7}, 9)
        chat = Chat(u)
        await chat.say("repeat my last order")
        assert cart_rows(engine) == {DOSA: 7}
        for _ in range(2):  # the yes to the summary, and to the first gate
            _, ev = await chat.say("yes")
            assert "order.placed" not in types(ev) and len(order_rows(engine)) == 1
        _, ev = await chat.say("yes")
        assert "order.placed" in types(ev) and len(order_rows(engine)) == 2


# ================================================================ similar, new, and what a suggestion leans
# on


async def test_similar_and_new_are_suggestions(server: Server, clock: ManualClock, engine: Engine) -> None:
    async with user(server, default_budget=1000) as u:
        had(server, clock, u, USUAL, 9, 7, 5)
        reply, ev = await Chat(u).say("Anything similar to my last order?")
        kitchens = {r["cuisine"] for r in last(ev, "results.restaurants")["restaurants"]}
        assert kitchens == {"South Indian"} and "Mysore Masala Dosa" not in reply.split("1)")[1]
        reply, ev = await Chat(u).say("something I haven't tried yet")
        kitchens = {r["cuisine"] for r in last(ev, "results.restaurants")["restaurants"]}
        assert "South Indian" not in kitchens and "None of these dishes are in your recent orders" in reply
        assert cart_rows(engine) == {}


async def test_an_open_request_leans_on_the_orders_and_says_so(
    server: Server, clock: ManualClock, switch: Switch
) -> None:
    async with user(server, default_budget=1000) as u, user(server, default_budget=1000) as new:
        had(server, clock, u, {DOSA: 1}, 9, 7, 5)
        reply, ev = await Chat(u).say("surprise me")
        first = last(ev, "results.comparison")["options"][0]["dish"]
        south = [r for r in last(ev, "results.restaurants")["restaurants"] if r["cuisine"] == "South Indian"]
        assert first["dish_id"] in {d["dish_id"] for r in south for d in r["dishes"]}
        assert "South Indian food in 3 of your last 3" in reply and first["name"] != "Mysore Masala Dosa"
        assert len({r["cuisine"] for r in last(ev, "results.restaurants")["restaurants"]}) == 3  # and variety
        reply, ev = await Chat(new).say("surprise me")
        assert "past_orders" not in activity(ev) and "your last" not in reply and "usually" not in reply
        # what is asked for now comes first, whatever they had before
        switch.brain = Brain({"north indian food": I(intent="browse", cuisine="North Indian")})
        reply, ev = await Chat(u).say("north indian food")
        assert {r["cuisine"] for r in last(ev, "results.restaurants")["restaurants"]} == {"North Indian"}
        assert "past_orders" not in activity(ev)


@pytest.mark.parametrize(
    ("hour_utc", "first", "said"),
    [(2, {"South Indian", "Street Food", "Healthy"}, "breakfast time"), (12, {"Street Food"}, "snack time"),
     (15, {"North Indian", "South Indian", "Chinese", "Biryani", "Seafood", "Healthy"}, "")],
)  # fmt: skip
async def test_the_hour_orders_an_open_request_and_refuses_nothing(
    server: Server, clock: ManualClock, switch: Switch, hour_utc: int, first: set[str], said: str
) -> None:
    now = clock.now()
    clock.set(now.replace(hour=hour_utc, minute=0))
    try:
        async with user(server, default_budget=1000) as u:
            reply, ev = await Chat(u).say("surprise me")
            one = last(ev, "results.comparison")["options"][0]["dish"]["dish_id"]
            cards = last(ev, "results.restaurants")["restaurants"]
            (kitchen,) = {r["cuisine"] for r in cards if one in {d["dish_id"] for d in r["dishes"]}}
            assert kitchen in first and said in reply
            switch.brain = Brain({"gulab jamun": I(intent="browse", items=[{"dish": "gulab jamun"}])})
            reply, ev = await Chat(u).say("gulab jamun")  # sweets at breakfast are nobody's business
            assert "Gulab Jamun" in reply and "time" not in reply
    finally:
        clock.set(now)


# ================================================================ privacy, models and failures


async def test_nothing_of_the_history_reaches_a_model(
    server: Server, clock: ManualClock, switch: Switch
) -> None:
    seen: list[str] = []

    class Listening(Brain):
        def __call__(self, request: Any) -> Any:
            seen.append(repr(request))
            return super().__call__(request)

    switch.brain = Listening({})
    async with user(server, default_budget=2000) as u:
        had(server, clock, u, {PANEER: 1}, 9, 7, 5)
        chat = Chat(u)
        for words in ("what do I normally order?", "no", "surprise me", "is any of it good for my gran?",
                      "how does this work?"):  # fmt: skip
            await chat.say(words)
    assert seen, "the last questions go to a model"
    for prompt_ in seen:
        assert (
            "Kadai Paneer" not in prompt_
            and "delivered orders" not in prompt_
            and "Chaat House" not in prompt_
        )


@pytest.mark.parametrize("dish", ["usual", "my usual order", None])
async def test_a_model_that_takes_the_usual_for_a_dish_adds_nothing(
    server: Server, clock: ManualClock, switch: Switch, engine: Engine, dish: str | None
) -> None:
    words = "my usual with extra cheese on top"
    switch.brain = Brain({words: I(items=[{"dish": dish, "quantity": 1}] if dish else [])})
    async with user(server) as u:
        had(server, clock, u, {DOSA: 1}, 9, 7, 5)
        reply, _ = await Chat(u).say(words)
        assert (
            "Your usual is Mysore Masala Dosa" in reply and "Shall I add" in reply and cart_rows(engine) == {}
        )


async def test_a_dish_named_beside_the_last_order_is_what_counts(
    server: Server, clock: ManualClock, switch: Switch, engine: Engine
) -> None:
    words = "my last order was great, now I want one jeera rice"
    switch.brain = Brain({words: I(items=[{"dish": "jeera rice", "quantity": 1}])})
    async with user(server) as u:
        had(server, clock, u, {DOSA: 1}, 2)
        await Chat(u).say(words)
        assert DOSA not in cart_rows(engine)


async def test_nobody_sees_the_orders_of_somebody_else(
    server: Server, clock: ManualClock, engine: Engine
) -> None:
    async with user(server) as a, user(server) as b:
        had(server, clock, a, {DOSA: 1}, 9, 7, 5)
        for words in ("order my usual", "repeat my last order", "what do I normally order?"):
            reply, _ = await Chat(b).say(words)
            assert "haven't ordered" in reply and "Mysore" not in reply.split("1)")[0]
        assert (await b.http.get("/api/me/for-you")).json() == {
            "delivered": 0,
            "usual": None,
            "last": None,
            "ideas": None,
        }
        assert cart_rows(engine) == {}


async def test_suggestions_survive_a_history_that_cannot_be_read(
    server: Server, clock: ManualClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*_: Any, **__: Any) -> Any:
        raise RuntimeError("database hiccup")

    monkeypatch.setattr("app.services.habits.for_genie", broken)
    async with user(server) as u:
        reply, ev = await Chat(u).say("surprise me")
        assert "results.comparison" in types(ev) and "error" not in types(ev)


# ================================================================ the start page


async def test_the_start_page_says_only_what_the_orders_support(
    server: Server, clock: ManualClock, engine: Engine
) -> None:
    async with user(server, default_budget=1000) as u:

        async def page() -> dict[str, Any]:
            r = await u.http.get("/api/me/for-you")
            assert r.status_code == 200, r.text
            return r.json()

        had(server, clock, u, USUAL, 9)
        p = await page()
        assert p["usual"] is None and p["ideas"] is None and p["last"]["available"]
        assert p["last"]["total"] == 343 + 2 * 286
        had(server, clock, u, USUAL, 7, 5)
        had(server, clock, u, {PANEER: 1}, 1)
        p = await page()
        assert (p["usual"]["times"], p["usual"]["of"], p["delivered"]) == (3, 4, 4)
        assert [(i["dish_id"], i["quantity"]) for i in p["usual"]["items"]] == [(DOSA, 1), (IDLI, 2)]
        assert p["last"]["items"][0]["dish_id"] == PANEER
        ideas = p["ideas"]
        assert ideas["cuisine"] == "South Indian" and (ideas["times"], ideas["of"]) == (3, 4)
        names = [d["name"] for d in ideas["dishes"]]
        assert names and not any(
            n.startswith(("Mysore Masala Dosa", "Idli Sambar", "Kadai Paneer")) for n in names
        )
        with (
            for_now(engine, "restaurants", "R001", "is_open", False),
            for_now(engine, "dishes", PANEER, "price", 200),
        ):
            p = await page()
            assert not p["usual"]["available"] and "closed" in p["usual"]["items"][0]["problem"]
            assert p["usual"]["total"] is None and p["last"]["items"][0]["price"] == 200
            assert p["last"]["items"][0]["price_then"] == 184


async def test_the_start_page_needs_few_queries(server: Server, clock: ManualClock, engine: Engine) -> None:
    async with user(server, default_budget=1000) as u:
        had(server, clock, u, USUAL, *range(2, 12))
        count = 0

        def note(*_: Any) -> None:
            nonlocal count
            count += 1

        # the app's own engine, not the tests'
        engine_ = server.app.state.session_factory.kw["bind"]
        event.listen(engine_, "before_cursor_execute", note)
        try:
            assert (await u.http.get("/api/me/for-you")).status_code == 200
        finally:
            event.remove(engine_, "before_cursor_execute", note)
        assert count <= 8, count  # the token (1 or 2), then 6, however many orders there are


def test_the_start_page_needs_a_login(server: Server) -> None:
    r = httpx.get(f"{server.base}/api/me/for-you")
    assert r.status_code == 401 and "usual" not in json.dumps(r.json())
