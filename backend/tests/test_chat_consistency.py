# ruff: noqa: F811 - the imported fixtures are used by name
"""Phase 5B.1: a conversation and everything that changes outside it.

The cart, the profile and the delivery address can change between two messages: a cart button, another tab,
another conversation, a personal agent over MCP. Genie must see the change in its next turn, a question that
no longer applies must not look open, and nothing may make a valid "yes" impossible.

Real HTTP server, real MCP calls, local test database, scripted model (as in test_chat.py).
"""

import json
from collections.abc import Awaitable, Callable
from typing import Any

import pytest
from sqlalchemy import Engine, text

from tests.test_chat import (  # noqa: F401 - fixtures
    ONE,
    ONE_INTENT,
    Server,
    Switch,
    User,
    _clean,
    activity,
    anyio_backend,
    clock,
    last,
    prompt,
    scalar,
    server,
    switch,
    tools,
    types,
    user,
)
from tests.test_genie_agent import Brain, I

pytestmark = pytest.mark.anyio
DOSA, DOSA_REST = "D2118", "R085"  # Masala Dosa (Large), Bengaluru, ₹272, no allergens


async def button(u: User, method: str, path: str, expect: int = 200, **body: Any) -> dict[str, Any]:
    """What the web app's own buttons send."""
    u.server.clock.advance(seconds=1)
    r = await u.http.request(method, f"/api/{path}", json=body or None)
    assert r.status_code == expect, r.text
    return r.json() if r.content else {}


async def add(u: User, dish: str = DOSA, quantity: int = 1, **more: Any) -> dict[str, Any]:
    return await button(u, "POST", "cart/items", dish_id=dish, quantity=quantity, **more)


async def send(u: User, cid: str, text_: str, reply: str | None = None) -> list[dict[str, Any]]:
    u.server.clock.advance(seconds=1)
    return await u.send(cid, text_, reply=reply)


def said(ev: list[dict[str, Any]]) -> str:
    return last(ev, "assistant.message")["text"]


def lines(preview: dict[str, Any]) -> list[tuple[str, int]]:
    return [(i["dish_id"], i["quantity"]) for i in preview["items"]]


def dish_in(engine: Engine, city: str, kind: str = "veg", not_at: str = "") -> Any:
    """(id, name, base name, restaurant name) of the first such dish that can be ordered there."""
    sql = """
        SELECT d.id, d.name, d.base_name, r.name AS restaurant FROM dishes d
        JOIN restaurants r ON r.id = d.restaurant_id
        WHERE r.is_open AND r.city = :city AND d.veg_type = :kind AND r.id <> :not_at ORDER BY d.id LIMIT 1
    """
    with engine.connect() as conn:
        return conn.execute(text(sql), {"city": city, "kind": kind, "not_at": not_at}).one()


async def deliver_to(u: User, line1: str, city: str) -> None:
    where = {"label": "Work", "line1": line1, "city": city}
    await button(u, "POST", "me/addresses?make_default=true", 201, **where)


def orders(engine: Engine) -> int:
    return scalar(engine, "SELECT count(*) FROM orders")


# ================================================================ the cart


@pytest.mark.parametrize("message", ["checkout", "make it two"])
async def test_the_first_message_sees_a_cart_filled_with_buttons(
    server: Server, switch: Switch, engine: Engine, message: str
) -> None:
    async with user(server, default_budget=8000) as u:
        await add(u, quantity=20)
        ev = await send(u, await u.new(), message)
        wanted = 2 if message == "make it two" else 20
        assert lines(last(ev, "checkout.preview")) == [(DOSA, wanted)], said(ev)
        assert "resynced" not in activity(ev)  # nothing was waiting, so there is nothing to explain
    assert orders(engine) == 0


async def test_an_empty_cart_costs_no_extra_call(server: Server, switch: Switch) -> None:
    async with user(server) as u:
        assert "view_cart" not in tools(await send(u, await u.new(), "checkout"))
        await add(u)
        await button(u, "DELETE", f"cart/items/{DOSA}")
        cid = await u.new()
        assert "view_cart" not in tools(await send(u, cid, "checkout"))
        # and a cart Genie changed itself is not read again either
        switch.brain = Brain({ONE: ONE_INTENT})
        p = prompt(await send(u, cid, ONE))
        ev = await send(u, cid, "yes", p)
        assert tools(ev) == ["place_order"]
        assert "view_cart" not in tools(await send(u, cid, "checkout"))


async def test_changes_between_two_messages_are_seen(server: Server, switch: Switch, engine: Engine) -> None:
    async with user(server, default_budget=5000) as u:
        await add(u)
        cid = await u.new()
        p = prompt(await send(u, cid, "checkout"))
        await button(u, "PATCH", f"cart/items/{DOSA}", quantity=4)
        ev = await send(u, cid, "yes", p)  # a yes to one dosa never buys four
        assert "place_order" not in tools(ev) and "resynced" in activity(ev)
        assert lines(last(ev, "checkout.preview")) == [(DOSA, 4)] and "cart" in said(ev).lower()
        assert "another chat" not in said(ev)  # it was a button, and Genie says nothing else
        await button(u, "DELETE", f"cart/items/{DOSA}")
        ev = await send(u, cid, "yes", prompt(ev))
        assert "place_order" not in tools(ev) and "empty" in said(ev)
        assert orders(engine) == 0
        await add(u, quantity=2)  # "undo"
        p = prompt(await send(u, cid, "checkout"))
        ev = await send(u, cid, "yes", p)
        assert "order.placed" in types(ev)
    assert orders(engine) == 1
    assert scalar(engine, "SELECT quantity FROM order_items") == 2


async def test_a_replaced_restaurant_is_seen(server: Server, switch: Switch, engine: Engine) -> None:
    switch.brain = Brain({ONE: ONE_INTENT})
    async with user(server, default_budget=5000) as u:
        cid = await u.new()
        p = prompt(await send(u, cid, ONE))
        other = dish_in(engine, "Bengaluru", not_at=DOSA_REST)
        await add(u, other.id, replace_existing_restaurant=True)
        ev = await send(u, cid, "yes", p)
        preview = last(ev, "checkout.preview")
        assert preview["restaurant_name"] == other.restaurant and lines(preview) == [(other.id, 1)]
    assert orders(engine) == 0


async def test_an_older_conversation_sees_the_cart_of_today(server: Server, switch: Switch) -> None:
    switch.brain = Brain({ONE: ONE_INTENT})
    async with user(server, default_budget=5000) as u:
        old = await u.new()
        p = prompt(await send(u, old, ONE))
        assert "order.placed" in types(await send(u, old, "yes", p))
        await add(u, quantity=3)
        ev = await send(u, old, "checkout")
        assert lines(last(ev, "checkout.preview")) == [(DOSA, 3)]


async def test_a_limit_removed_with_its_button_does_not_come_back(server: Server, switch: Switch) -> None:
    ask, more = "one masala dosa under 300 please", "add one idli sambar"
    switch.brain = Brain({
        ask: I(items=[{"dish": "masala dosa", "quantity": 1}], max_total=300),
        more: I(items=[{"dish": "idli sambar", "quantity": 1}]),
    })  # fmt: skip
    async with user(server, default_budget=5000) as u:
        cid = await u.new()
        ev = await send(u, cid, ask)
        assert last(ev, "cart.updated")["limits"]["max_total"] == 300, said(ev)
        await button(u, "DELETE", "cart/constraints?limit=max_total")
        await button(u, "PATCH", f"cart/items/{DOSA}", quantity=1)
        ev = await send(u, cid, more)
        assert len(lines(last(ev, "checkout.preview"))) == 2, said(ev)
        assert not ((await button(u, "GET", "cart"))["constraints"] or {}).get("max_total")


# ================================================================ the limits of an order end with it

QUICK, MORE = "one masala dosa within 90 minutes please", "add one idli sambar"


def quick(switch: Switch) -> None:
    switch.brain = Brain({
        QUICK: I(items=[{"dish": "masala dosa", "quantity": 1}], max_eta_minutes=90),
        MORE: I(items=[{"dish": "idli sambar", "quantity": 1}]),
    })  # fmt: skip


async def limits_now(u: User) -> dict[str, Any]:
    c = (await button(u, "GET", "cart"))["constraints"]
    return {k: c[k] for k in ("max_total", "max_eta_minutes", "max_spice") if c[k] is not None}


async def test_a_time_limit_ends_with_its_order_in_this_chat_and_the_next(
    server: Server, switch: Switch, engine: Engine
) -> None:
    quick(switch)
    async with user(server, default_budget=5000) as u:
        cid = await u.new()
        ev = await send(u, cid, QUICK)
        assert await limits_now(u) == {"max_eta_minutes": 90}, said(ev)
        ev = await send(u, cid, "yes", prompt(ev))
        assert "order.placed" in types(ev) and await limits_now(u) == {}
        await send(u, cid, MORE)  # Genie's own copy is gone too, or this add would bring it back
        assert await limits_now(u) == {}
        await button(u, "DELETE", "cart")
        await send(u, await u.new(), MORE)
        assert await limits_now(u) == {}
    assert orders(engine) == 1


async def test_a_no_keeps_the_time_limit(server: Server, switch: Switch, engine: Engine) -> None:
    quick(switch)
    async with user(server, default_budget=5000) as u:
        cid = await u.new()
        p = prompt(await send(u, cid, QUICK))
        await send(u, cid, "no", p)
        assert await limits_now(u) == {"max_eta_minutes": 90}
    assert orders(engine) == 0


@pytest.mark.parametrize("emptied", [False, True])
async def test_an_order_placed_elsewhere_ends_the_limit_in_this_chat(
    server: Server, switch: Switch, engine: Engine, emptied: bool
) -> None:
    """The chat keeps its own copy of what was said. The order was placed from another chat: the copy ends."""
    quick(switch)
    async with user(server, default_budget=5000) as u:
        cid = await u.new()
        await send(u, cid, QUICK)
        if emptied:
            await button(u, "DELETE", f"cart/items/{DOSA}")
            await send(u, cid, "checkout")  # this chat has now seen the empty cart, with its limit
            await add(u)
        other = await u.new()
        ev = await send(u, other, "yes", prompt(await send(u, other, "checkout")))
        assert "order.placed" in types(ev) and await limits_now(u) == {}
        await send(u, cid, MORE)
        assert await limits_now(u) == {}
    assert orders(engine) == 1


# ================================================================ a restriction that is in two places


async def test_a_restriction_already_in_the_profile_never_voids_the_order(
    server: Server, switch: Switch, engine: Engine
) -> None:
    """The fault found in manual testing: soy in the profile this chat had read and in the chat restrictions
    looked new in every turn, and a new restriction voids a waiting order, so no yes could ever count."""
    async with user(server, allergens=["soy", "egg"], default_budget=800) as u:
        old = await u.new()
        await send(u, old, "checkout")  # this chat knows the profile with soy in it
        await button(u, "PATCH", "me/profile", allergens=[])
        await send(u, await u.new(), "I am allergic to soy")
        await add(u, quantity=4)
        ev = await send(u, old, "checkout")
        texts = [said(ev)]
        ev = await send(u, old, "yes", prompt(ev))
        texts.append(said(ev))
        assert "approval.requested" in types(ev), texts
        ev = await send(u, old, "yes", prompt(ev))
        texts.append(said(ev))
        assert "order.placed" in types(ev), texts
        assert sum("another chat" in t for t in texts) == 1  # said once, not in every reply
    assert orders(engine) == 1


async def test_the_same_with_the_restriction_still_in_the_profile(
    server: Server, switch: Switch, engine: Engine
) -> None:
    async with user(server, default_budget=5000) as u:
        await send(u, await u.new(), "I am allergic to soy")
        await button(u, "PATCH", "me/profile", allergens=["soy"])
        await add(u)
        cid = await u.new()
        ev = await send(u, cid, "checkout")
        assert "another chat" not in said(ev)  # the profile says it already: nothing new to tell
        ev = await send(u, cid, "yes", prompt(ev))
        assert "order.placed" in types(ev), said(ev)
        # Taken out of the profile, what was said in the chat still holds.
        await button(u, "PATCH", "me/profile", allergens=[])
        assert (await u.http.get("/api/chat/restrictions")).json()["allergens"] == ["soy"]
        await send(u, cid, "checkout")
        assert (await u.load(cid))["restrictions"] == ["soy"]


async def test_a_new_restriction_that_voids_an_order_shows_it_again(
    server: Server, switch: Switch, engine: Engine
) -> None:
    async with user(server, default_budget=5000) as u:
        await add(u)
        a, b = await u.new(), await u.new()
        p = prompt(await send(u, a, "checkout"))
        await send(u, b, "I am allergic to soy")
        ev = await send(u, a, "yes", p)
        assert "place_order" not in tools(ev) and "another chat to avoid soy" in said(ev)
        ev = await send(u, a, "yes", prompt(ev))
        assert "order.placed" in types(ev)
    assert orders(engine) == 1


# ================================================================ the profile and the address


async def test_a_new_city_applies_in_an_open_conversation(
    server: Server, switch: Switch, engine: Engine
) -> None:
    name = dish_in(engine, "Delhi").base_name
    ask = f"one {name.lower()} please"
    switch.brain = Brain({ONE: ONE_INTENT, ask: I(items=[{"dish": name.lower(), "quantity": 1}])})
    async with user(server, default_budget=5000) as u:
        cid = await u.new()
        p = prompt(await send(u, cid, ONE))
        await deliver_to(u, "2 Test Road", "Delhi")
        kept = await button(u, "GET", "cart")
        assert [i["dish"]["id"] for i in kept["items"]] == [DOSA]  # never thrown away silently
        ev = await send(u, cid, "yes", p)
        assert "order.placed" not in types(ev) and "checkout.preview" not in types(ev), said(ev)
        assert "Delhi" in said(ev) or "deliver" in said(ev), said(ev)
        ev = await send(u, cid, ask)
        found = last(ev, "results.restaurants")["restaurants"]
        with engine.connect() as conn:
            cities = {
                conn.execute(
                    text("SELECT city FROM restaurants WHERE id = :r"), {"r": r["restaurant_id"]}
                ).scalar()
                for r in found
            }
        assert cities == {"Delhi"}
    assert orders(engine) == 0


async def test_a_new_address_in_the_same_city_needs_a_new_yes(
    server: Server, switch: Switch, engine: Engine
) -> None:
    async with user(server, default_budget=5000) as u:
        await add(u)
        cid = await u.new()
        p = prompt(await send(u, cid, "checkout"))
        await deliver_to(u, "9 New Road", "Bengaluru")
        ev = await send(u, cid, "yes", p)
        assert "place_order" not in tools(ev) and "9 New Road" in last(ev, "checkout.preview")["deliver_to"]
        ev = await send(u, cid, "yes", prompt(ev))
        assert "order.placed" in types(ev)
    assert scalar(engine, "SELECT delivery_line1 FROM orders") == "9 New Road"


async def test_a_changed_diet_names_the_dish_that_no_longer_fits(
    server: Server, switch: Switch, engine: Engine
) -> None:
    dish = dish_in(engine, "Bengaluru", "nonveg")
    async with user(server, diet="nonveg", default_budget=5000) as u:
        await add(u, dish.id)
        cid = await u.new()
        p = prompt(await send(u, cid, "checkout"))
        await button(u, "PATCH", "me/profile", diet="veg")
        ev = await send(u, cid, "yes", p)
        assert "order.placed" not in types(ev) and dish.name in said(ev)
        assert (await button(u, "GET", "cart"))["items"]  # flagged, never removed
    assert orders(engine) == 0


async def test_options_from_another_city_cannot_be_picked(server: Server, switch: Switch) -> None:
    ask = "show me idli"
    switch.brain = Brain({ask: I(intent="browse", items=[{"dish": "idli"}])})
    async with user(server) as u:
        cid = await u.new()
        p = prompt(await send(u, cid, ask))
        assert p and (await u.load(cid))["awaiting_reply_to"] == p
        await deliver_to(u, "2 Test Road", "Mumbai")
        assert (await u.load(cid))["awaiting_reply_to"] is None
        ev = await send(u, cid, "1", p)
        assert "add_to_cart" not in tools(ev) and "no longer apply" in said(ev), said(ev)


@pytest.mark.parametrize("wanted", ["masala dosa", "idli sambar"])  # in the old cart too, and not in it
async def test_a_cart_from_the_old_city_does_not_stand_in_the_way(
    server: Server, switch: Switch, engine: Engine, wanted: str
) -> None:
    ask = f"one {wanted} please"
    switch.brain = Brain({ask: I(items=[{"dish": wanted, "quantity": 1}])})
    async with user(server, default_budget=5000) as u:
        await add(u)
        await deliver_to(u, "2 Test Road", "Mumbai")
        cid = await u.new()
        ev = await send(u, cid, ask)
        assert "Mumbai" in said(ev) and "didn't find" not in said(ev), said(ev)
        assert "already have" not in said(ev)  # that line can never be ordered there
        ev = await send(u, cid, "no", prompt(ev))
        kept = await button(u, "GET", "cart")
        assert [i["dish"]["id"] for i in kept["items"]] == [DOSA]
        ev = await send(u, cid, "yes", prompt(await send(u, cid, ask)))
        assert wanted in last(ev, "checkout.preview")["items"][0]["name"].lower()
        ev = await send(u, cid, "yes", prompt(ev))
        assert "order.placed" in types(ev), said(ev)
    sql = "SELECT r.city FROM orders o JOIN restaurants r ON r.id = o.restaurant_id"
    assert scalar(engine, sql) == "Mumbai" and orders(engine) == 1


async def test_a_cart_that_cannot_be_delivered_says_why_once_and_what_to_do(
    server: Server, switch: Switch
) -> None:
    async with user(server) as u:
        await add(u)
        await deliver_to(u, "2 Test Road", "Mumbai")
        for message in ("checkout", "make it two"):
            text_ = said(await send(u, await u.new(), message))
            assert text_.count("delivery address is in Mumbai") == 1, text_
            assert "still in the cart" in text_ and "cannot be ordered yet" not in text_


# ================================================================ which question is still open

Change = Callable[[User], Awaitable[Any]]


async def _button(u: User) -> None:
    await button(u, "PATCH", f"cart/items/{DOSA}", quantity=2)


async def _other_chat(u: User) -> None:
    await send(u, await u.new(), "checkout")


async def _budget(u: User) -> None:
    await button(u, "PATCH", "me/profile", default_budget=100)


async def _late(u: User) -> None:
    u.server.clock.advance(minutes=11)


async def _agent(u: User) -> None:
    await u.tool("update_cart_item", dish_id=DOSA, quantity=5)


@pytest.mark.parametrize("change", [_button, _other_chat, _budget, _late, _agent])
async def test_a_question_that_no_longer_applies_is_not_reported_as_open(
    server: Server, switch: Switch, engine: Engine, change: Change
) -> None:
    async with user(server, default_budget=5000) as u:
        await add(u)
        cid = await u.new()
        p = prompt(await send(u, cid, "checkout"))

        async def open_question() -> set[str | None]:
            listed = (await u.http.get("/api/conversations")).json()["conversations"]
            mine = next(c for c in listed if c["id"] == cid)
            one = await u.load(cid)
            return {mine["awaiting_reply_to"], one["awaiting_reply_to"], one["state"]["awaiting_reply_to"]}

        assert await open_question() == {p}
        await change(u)
        assert await open_question() == {None}
        ev = await send(u, cid, "yes", p)
        assert "order.placed" not in types(ev), said(ev)  # and the server means it
    assert orders(engine) == 0


async def test_an_open_question_stays_open_when_nothing_changed(
    server: Server, switch: Switch, engine: Engine
) -> None:
    async with user(server, default_budget=5000) as u:
        await add(u)
        cid = await u.new()
        await u.new()  # opened, never used
        p = prompt(await send(u, cid, "checkout"))
        await button(u, "GET", "cart")
        await button(u, "PATCH", "me/profile", default_budget=5000)  # saved without a change
        assert (await u.load(cid))["awaiting_reply_to"] == p
        assert "order.placed" in types(await send(u, cid, "yes", p))
    assert orders(engine) == 1
    assert "cnf_" not in json.dumps(await _dump(engine))


async def _dump(engine: Engine) -> list[Any]:
    with engine.connect() as conn:
        return [list(map(str, r)) for r in conn.execute(text("SELECT state FROM conversations"))]
