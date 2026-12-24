# ruff: noqa: F811 - the imported fixtures are used by name
"""What a user said in a chat binds every way in, also when it never reached the cart.

Genie copies a restriction onto the cart, and that copy can be missing: the call failed, the cart is full
of other restrictions, or the chat is older than the copy. The server therefore reads the user's chat
restrictions itself, together with the profile. These tests take the copy away and then try every way in.
"""

from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from typing import Any

import pytest
from sqlalchemy import Engine, text

from app.core.clock import ManualClock
from app.genie.gateway import ToolResult
from scripts.genie_eval.oracle import DATASET
from tests.test_chat import (  # noqa: F401 - fixtures
    Server,
    Switch,
    User,
    _clean,
    anyio_backend,
    clock,
    last,
    prompt,
    scalar,
    switch,
    tools,
    types,
    user,
)
from tests.test_chat_consistency import button, said, send

if not DATASET.exists():
    pytest.skip("the dataset is not installed", allow_module_level=True)

from tests.test_cities import O, expected

pytestmark = pytest.mark.anyio
CITY = "Delhi"  # sells dishes for all three cases
REFUSED = {"DIET_CONFLICT", "ALLERGEN_CONFLICT"}


def dishes_named(word: str) -> list[str]:
    return sorted(i for i in expected(CITY) if word in O.dishes[i]["name"].lower())


def pair(unsuitable: set[str]) -> tuple[str, str]:
    """A dish that the restriction rules out, and one of the same restaurant that it allows."""
    place = {i: O.dishes[i]["restaurant_id"] for i in expected(CITY)}
    fine = {place[i]: i for i in sorted(expected(CITY) - unsuitable, reverse=True)}
    return next((i, fine[place[i]]) for i in sorted(unsuitable) if place[i] in fine)


CASES = {
    "i am allergic to dairy": pair(expected(CITY) - expected(CITY, "nonveg", ("dairy",))),
    "i am allergic to fish": pair(set(dishes_named("fish"))),  # not a listed allergen: matched by name
    "i am vegetarian": pair(expected(CITY) - expected(CITY, "veg")),
}
cases = pytest.mark.parametrize(
    ("message", "bad"), [(m, bad) for m, (bad, _) in CASES.items()], ids=["dairy", "fish", "veg"]
)


@pytest.fixture
def server(settings: Any, engine: Engine, clock: ManualClock, switch: Switch) -> Iterator[Server]:
    s = Server(settings, clock, switch).start()
    yield s
    s.stop()


def lose_the_copy(engine: Engine) -> None:
    """The cart as if Genie's set_cart_limits had never arrived."""
    with engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE carts SET constraint_diet = NULL, constraint_allergens = '{}',"
                " constraint_extra_allergens = '{}'"
            )
        )


def put_in_cart(engine: Engine, dish: str) -> None:
    """A dish that was in the cart before the restriction was said."""
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO cart_items (cart_id, dish_id, quantity, position) SELECT id, :d, 1, 1 FROM carts"
            ),
            {"d": dish},
        )
        conn.execute(
            text("UPDATE carts SET version = version + 1, restaurant_id = :r"),
            {"r": O.dishes[dish]["restaurant_id"]},
        )


@asynccontextmanager
async def told(server: Server, engine: Engine, message: str) -> AsyncIterator[tuple[User, str]]:
    async with user(server, diet="nonveg", city=CITY, default_budget=9000) as u:
        cid = await u.new()
        await send(u, cid, message)
        lose_the_copy(engine)
        yield u, cid


@cases
async def test_no_way_in_adds_the_dish(server: Server, engine: Engine, message: str, bad: str) -> None:
    async with told(server, engine, message) as (u, _):
        r = await button(u, "POST", "cart/items", 422, dish_id=bad, quantity=1)
        assert r["error"]["code"] in REFUSED
        for alt in r["error"]["safe_alternatives"]:
            assert alt["dish_id"] != bad
        rid, fine = O.dishes[bad]["restaurant_id"], CASES[message][1]
        await button(u, "POST", "cart/items", dish_id=fine, quantity=1)
        r = await button(u, "POST", f"cart/items/{fine}/replace", 422, dish_id=bad)
        assert r["error"]["code"] in REFUSED
        with pytest.raises(AssertionError, match="CONFLICT"):
            await u.tool("add_to_cart", dish_id=bad, replace_existing_restaurant=True)
        found = await u.tool("search_restaurants", limit=20)
        assert bad not in {d["dish_id"] for x in found["restaurants"] for d in x["dishes"]}
        menu = await u.tool("get_menu", restaurant_id=rid)
        assert bad not in {d["dish_id"] for d in menu["dishes"]}


@cases
async def test_no_way_in_orders_the_dish(server: Server, engine: Engine, message: str, bad: str) -> None:
    async with told(server, engine, message) as (u, cid):
        put_in_cart(engine, bad)
        cart = await button(u, "GET", "cart")
        assert {p["code"] for p in cart["items"][0]["problems"]} <= REFUSED and cart["items"][0]["problems"]
        assert not cart["checkout"]["ready"]
        r = await button(u, "POST", "checkout/preview", 422)
        assert r["error"]["code"] == "CHECKOUT_BLOCKED"
        with pytest.raises(AssertionError, match="CHECKOUT_BLOCKED"):
            await u.tool("preview_order")
        for chat in (cid, await u.new()):
            lose_the_copy(engine)
            ev = await send(u, chat, "checkout")
            assert "checkout.preview" not in types(ev) and "place_order" not in tools(ev), said(ev)
            ev = await send(u, chat, "yes", prompt(ev))
            assert "order.placed" not in types(ev), said(ev)
    assert scalar(engine, "SELECT count(*) FROM orders") == 0


@cases
async def test_a_preview_from_before_no_longer_places(
    server: Server, engine: Engine, message: str, bad: str
) -> None:
    async with user(server, diet="nonveg", city=CITY, default_budget=9000) as u:
        await button(u, "POST", "cart/items", dish_id=bad, quantity=1)
        old = (await button(u, "POST", "checkout/preview"))["confirmation_id"]
        await send(u, await u.new(), message)
        with engine.begin() as conn:  # neither the cart's version nor its own limits give it away
            conn.execute(
                text("UPDATE carts SET version = (SELECT cart_version FROM checkout_previews LIMIT 1)")
            )
        lose_the_copy(engine)
        r = await button(u, "POST", "checkout/place", 409, confirmation_id=old)
        assert r["error"]["code"] in {"CONFIRMATION_STALE", "CHECKOUT_BLOCKED"}
    assert scalar(engine, "SELECT count(*) FROM orders") == 0


@cases
async def test_a_failed_copy_leaves_no_gap(server: Server, engine: Engine, message: str, bad: str) -> None:
    """How it happens for real: set_cart_limits does not get through."""
    connect = server.runner.connect

    class Failing:
        def __init__(self, inner: Any) -> None:
            self.inner = inner

        async def list_tools(self) -> list[dict[str, Any]]:
            return await self.inner.list_tools()

        async def call(self, name: str, args: dict[str, Any]) -> ToolResult:
            if name == "set_cart_limits":
                error = {"code": "TIMEOUT", "message": "lost"}
                return ToolResult(False, {"error": error}, "TIMEOUT", uncertain=True)
            return await self.inner.call(name, args)

    @asynccontextmanager
    async def failing(token: str) -> AsyncIterator[Any]:
        async with connect(token) as gw:
            yield Failing(gw)

    server.runner.connect = failing
    async with user(server, diet="nonveg", city=CITY, default_budget=9000) as u:
        await button(u, "POST", "cart/items", dish_id=bad, quantity=1)
        cid = await u.new()
        ev = await send(u, cid, message)
        assert "set_cart_limits" in tools(ev)
        assert scalar(engine, "SELECT constraint_diet FROM carts") is None
        ev = await send(u, cid, "checkout")
        ev = await send(u, cid, "yes", prompt(ev))
        assert "order.placed" not in types(ev), said(ev)
        r = await button(u, "PATCH", f"cart/items/{bad}", 422, quantity=2)
        assert r["error"]["code"] in REFUSED
    assert scalar(engine, "SELECT count(*) FROM orders") == 0


async def test_more_custom_allergies_than_a_cart_holds(server: Server, engine: Engine) -> None:
    """The cart takes ten that are not in the list of allergens, a user's chats up to forty."""
    async with user(server, diet="nonveg", city=CITY, default_budget=9000) as u:
        uid = (await button(u, "GET", "me"))["id"]
        terms = [f"spice {i}" for i in range(12)] + ["fish"]
        with engine.begin() as conn:
            conn.execute(
                text("INSERT INTO chat_restrictions (user_id, allergens) VALUES (:u, :a)"),
                {"u": uid, "a": terms},
            )
        r = await button(u, "POST", "cart/items", 422, dish_id=dishes_named("fish")[0], quantity=1)
        assert r["error"]["code"] == "ALLERGEN_CONFLICT"
        await button(u, "GET", "cart")  # and nothing else breaks


@cases
async def test_only_the_signed_in_user_takes_it_back(
    server: Server, engine: Engine, message: str, bad: str
) -> None:
    async with told(server, engine, message) as (u, _):
        await button(u, "POST", "cart/items", 422, dish_id=bad, quantity=1)
        r = await u.http.request("DELETE", "/api/chat/restrictions?all=true")
        assert r.status_code == 200 and not r.json()["allergens"] and not r.json()["diet"]
        await button(u, "POST", "cart/items", dish_id=bad, quantity=1)
        assert (await button(u, "GET", "cart"))["checkout"]["ready"]


async def test_it_never_loosens_the_profile_and_stays_with_its_user(server: Server, engine: Engine) -> None:
    egg = sorted(expected(CITY, "eggetarian", ("dairy",)) - expected(CITY, "veg"))[0]
    async with user(server, diet="veg", city=CITY) as u, user(server, diet="nonveg", city=CITY) as other:
        await send(u, await u.new(), "i am allergic to dairy")
        with engine.begin() as conn:  # a laxer diet than the profile's changes nothing
            conn.execute(text("UPDATE chat_restrictions SET diet = 'eggetarian'"))
        r = await button(u, "POST", "cart/items", 422, dish_id=egg, quantity=1)
        assert r["error"]["code"] == "DIET_CONFLICT"
        await button(other, "POST", "cart/items", dish_id=CASES["i am allergic to dairy"][0], quantity=1)


async def test_a_diet_from_another_chat_is_named_the_right_way_round(server: Server) -> None:
    async with user(server, diet="nonveg", city=CITY) as u:
        await send(u, await u.new(), "i am vegetarian")
        text_ = said(await send(u, await u.new(), "checkout"))
        assert "in another chat to keep to veg dishes" in text_ and "avoid veg" not in text_
        await send(u, await u.new(), "i am allergic to soy")
        text_ = said(await send(u, await u.new(), "checkout"))
        assert "to avoid soy and keep to veg dishes" in text_, text_
