"""An allergy of somebody who eats with the user, on every way to the one cart: the chat it was said in,
another chat, the buttons (REST) and an agent (MCP). It binds them all until the order, and is never saved
as the user's own. What the database holds decides, not what a reply says."""

from collections.abc import Callable
from typing import Any

import pytest
from sqlalchemy import Engine, text

from tests.genie_state import cart_rows, order_rows
from tests.test_chat import (  # noqa: F401 - fixtures
    Server,
    Switch,
    User,
    _clean,
    anyio_backend,
    clock,
    server,
    switch,
    tools,
    user,
)
from tests.test_chat_consistency import button
from tests.test_genie_whose import NOTHING, RICE, brain, saved
from tests.test_past_orders import Chat

# ruff: noqa: F811 - the fixtures are imported

pytestmark = pytest.mark.anyio
SON = "My son is allergic to peanuts"


def dish(engine: Engine, *, peanut: bool) -> str:
    """The cheapest dish of an open restaurant in Bengaluru that lists peanut, or nothing at all."""
    with engine.connect() as c:
        q = (
            "SELECT d.id FROM dishes d JOIN restaurants r ON r.id = d.restaurant_id "
            "WHERE r.city = 'Bengaluru' AND r.is_open AND d.veg_type = 'veg' AND d.allergens = :has "
            "ORDER BY d.price, d.id LIMIT 1"
        )
        return c.execute(text(q), {"has": ["peanut"] if peanut else []}).scalar_one()


async def refused(u: User, dish_id: str) -> None:
    """By a button and by an agent."""
    r = await button(u, "POST", "cart/items", 422, dish_id=dish_id, quantity=1)
    assert r["error"]["code"] == "ALLERGEN_CONFLICT", r
    with pytest.raises(AssertionError, match="ALLERGEN_CONFLICT"):
        await u.tool("add_to_cart", dish_id=dish_id)


async def told(u: User, words: str = SON) -> Chat:
    chat = Chat(u)
    await chat.say(words)
    reply, _ = await chat.say("yes")
    assert "no peanut in this order" in reply, reply
    return chat


async def this_order(u: User) -> list[str]:
    return (await button(u, "GET", "chat/restrictions"))["this_order"]


async def test_every_way_to_the_cart_is_held_to_it(server: Server, engine: Engine, switch: Switch) -> None:
    switch.brain = brain()
    nutty, fine = dish(engine, peanut=True), dish(engine, peanut=False)
    async with user(server, diet="nonveg", default_budget=2000) as u:
        await told(u)
        assert await this_order(u) == ["peanut"]
        await refused(u, nutty)
        found = await u.tool("search_restaurants", query="lemon rice")
        assert not found.get("dishes") and nutty not in str(found.get("restaurants")), found
        reply, _ = await Chat(u).say(RICE)  # another chat
        assert cart_rows(engine) == {} and "somebody who eats with you" in reply, reply
        assert saved(engine) == NOTHING and (await u.tool("get_profile"))["allergens"] == []
        await button(u, "POST", "cart/items", dish_id=fine, quantity=1)  # everything else is free
        assert cart_rows(engine) == {fine: 1}


async def by_agent(u: User, engine: Engine) -> None:
    p = await u.tool("preview_order")
    await u.tool("place_order", confirmation_id=p["confirmation_id"])


async def by_other_chat(u: User, engine: Engine) -> None:
    chat = Chat(u)
    await chat.say("checkout")
    await chat.say("yes")


@pytest.mark.parametrize("place", [by_agent, by_other_chat])
async def test_it_ends_with_the_order_wherever_that_is_placed(
    server: Server, engine: Engine, switch: Switch, place: Callable[..., Any]
) -> None:
    switch.brain = brain()
    nutty, fine = dish(engine, peanut=True), dish(engine, peanut=False)
    async with user(server, diet="nonveg", default_budget=2000) as u:
        chat = await told(u)
        await button(u, "POST", "cart/items", dish_id=fine, quantity=1)
        await place(u, engine)
        assert order_rows(engine) == ["PLACED"]
        assert await this_order(u) == [] and saved(engine) == NOTHING
        await button(u, "POST", "cart/items", dish_id=nutty, quantity=1)
        await button(u, "DELETE", "cart")
        await chat.say(RICE)  # the chat it was said in has let go of it too
        assert len(cart_rows(engine)) == 1


async def test_a_dish_already_in_the_cart_cannot_be_ordered_by_an_agent(
    server: Server, engine: Engine, switch: Switch
) -> None:
    """Also with a confirmation id from before it was said."""
    switch.brain = brain()
    nutty = dish(engine, peanut=True)
    async with user(server, diet="nonveg", default_budget=2000) as u:
        await button(u, "POST", "cart/items", dish_id=nutty, quantity=1)
        before = await u.tool("preview_order")
        await told(u)
        with pytest.raises(AssertionError):
            await u.tool("place_order", confirmation_id=before["confirmation_id"])
        with pytest.raises(AssertionError, match="CHECKOUT_BLOCKED"):
            await u.tool("preview_order")
        assert order_rows(engine) == [] and cart_rows(engine) == {nutty: 1}  # flagged, never removed


async def test_the_user_takes_it_back_in_the_chat_or_in_preferences(
    server: Server, engine: Engine, switch: Switch
) -> None:
    switch.brain = brain()
    nutty = dish(engine, peanut=True)
    async with user(server, diet="nonveg", default_budget=2000) as u:
        chat = await told(u)
        other = Chat(u)
        await other.say(RICE)  # knows it by now
        await chat.say("peanuts are fine")
        assert await this_order(u) == []
        await button(u, "POST", "cart/items", dish_id=nutty, quantity=1)
        await button(u, "DELETE", "cart")
        await other.say(RICE)
        assert len(cart_rows(engine)) == 1
        await button(u, "DELETE", "cart")

        await told(u)
        r = await button(u, "DELETE", "chat/restrictions?allergen=peanut")
        assert r["this_order"] == [] and await this_order(u) == []
        await button(u, "POST", "cart/items", dish_id=nutty, quantity=1)


async def test_taken_back_and_ordered_in_one_message(server: Server, engine: Engine, switch: Switch) -> None:
    """The server lets go of it within the same turn."""
    words = "Peanuts are fine after all, one lemon rice please"
    switch.brain = brain(words)
    async with user(server, diet="nonveg", default_budget=2000) as u:
        chat = await told(u)
        reply, _ = await chat.say(words)
        assert await this_order(u) == [], reply


async def test_an_own_allergy_is_not_weakened_by_the_end_of_an_order(
    server: Server, engine: Engine, switch: Switch
) -> None:
    switch.brain = brain()
    nutty, fine = dish(engine, peanut=True), dish(engine, peanut=False)
    async with user(server, diet="nonveg", default_budget=2000) as u:
        chat = await told(u)
        await chat.say("I'm allergic to peanuts")
        assert saved(engine)["chats"] == {"peanut"}
        await button(u, "POST", "cart/items", dish_id=fine, quantity=1)
        await by_agent(u, engine)
        assert saved(engine)["chats"] == {"peanut"}
        await refused(u, nutty)


async def test_a_question_nobody_answered_binds_only_its_own_chat(
    server: Server, engine: Engine, switch: Switch
) -> None:
    switch.brain = brain()
    nutty = dish(engine, peanut=True)
    async with user(server, diet="nonveg", default_budget=2000) as u:
        chat = Chat(u)
        await chat.say(SON)
        assert await this_order(u) == []
        await button(u, "POST", "cart/items", dish_id=nutty, quantity=1)  # pressed knowingly
        reply, ev = await chat.say("checkout")
        assert "preview_order" not in tools(ev) and order_rows(engine) == [], reply


async def test_another_persons_account_is_untouched(server: Server, engine: Engine, switch: Switch) -> None:
    switch.brain = brain()
    nutty = dish(engine, peanut=True)
    async with user(server, diet="nonveg", default_budget=2000) as u, user(server, diet="nonveg") as v:
        await told(u)
        assert await this_order(v) == []
        await button(v, "POST", "cart/items", dish_id=nutty, quantity=1)


async def test_a_summary_in_another_chat_no_longer_counts(
    server: Server, engine: Engine, switch: Switch
) -> None:
    switch.brain = brain()
    async with user(server, diet="nonveg", default_budget=2000) as u:
        waiting = Chat(u)
        await waiting.say(RICE)
        assert len(cart_rows(engine)) == 1
        await told(u)
        reply, ev = await waiting.say("yes")
        assert "place_order" not in tools(ev) and order_rows(engine) == [], reply
        assert "peanut" in reply
