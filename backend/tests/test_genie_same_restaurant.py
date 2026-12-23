"""Ordering one more dish with a cart open: the cart's own restaurant comes first, and replacing the cart is
offered only when there is no other way or the user asks for another restaurant.

Whole turns over the real MCP server. Carts are started at a chosen restaurant, so no test depends on which
one the search happens to rank first. Dataset ids and names are test data only.
"""

from types import SimpleNamespace
from typing import Any

import pytest

from app.genie.gateway import McpGateway, ToolResult
from tests.test_genie_agent import (  # noqa: F401 - fixtures
    Brain,
    Chat,
    I,
    _clean,
    anyio_backend,
    checks,
    checks_and_notices,
    events,
    genie_with,
    server,
    token_for,
    tools,
)
from tests.test_genie_hardening import Wrap

pytestmark = pytest.mark.anyio
DOSA, NORTH = ("R001", "R085"), ("R025", "R043", "R049", "R073", "R097")  # each group sells the same dishes
CHANGES = {"add_to_cart", "update_cart_item", "replace_cart_item", "clear_cart"}
VADA = "also a medu vada"


def one(dish: str, quantity: int = 1, **more: Any) -> dict[str, Any]:
    return I(items=[{"dish": dish, "quantity": quantity}], **more)


async def menu(chat: Chat, rid: str, dish: str) -> list[dict[str, Any]]:
    """The restaurant's portions of a dish, cheapest first."""
    found = (await chat.tool("get_menu", restaurant_id=rid))["dishes"]
    return sorted((d for d in found if d["name"].split(" (")[0] == dish), key=lambda d: d["price"])


async def start(chat: Chat, rid: str, dish: str, quantity: int = 1) -> dict[str, Any]:
    """A cart that already holds this dish, as if filled before this message."""
    d = (await menu(chat, rid, dish))[0]
    chat.conv.resync = True
    return await chat.tool("add_to_cart", dish_id=d["dish_id"], quantity=quantity)


async def cart(chat: Chat) -> tuple[str | None, dict[str, int]]:
    c = await chat.tool("view_cart")
    return c["restaurant_id"], {i["name"].split(" (")[0]: i["quantity"] for i in c["items"]}


def searches(r: Any) -> list[dict[str, Any]]:
    return [e.data["args"] for e in events(r, "tool_call") if e.data["tool"] == "search_restaurants"]


@pytest.mark.parametrize(
    ("rid", "first", "said", "dish"),
    [(rid, "Masala Dosa", VADA, "medu vada") for rid in DOSA]
    + [(rid, "Kadai Paneer", "and one jeera rice", "jeera rice") for rid in NORTH],
)
async def test_the_carts_own_restaurant_comes_first(
    rid: str, first: str, said: str, dish: str, server: SimpleNamespace  # noqa: F811
) -> None:  # fmt: skip
    genie, _ = genie_with(Brain({said: one(dish)}))
    async with Chat(server, genie, token_for(server, budget=2000)) as chat:
        await start(chat, rid, first, 2)
        r = await chat.say(said)
        assert await cart(chat) == (rid, {first: 2, dish.title(): 1})
        assert chat.conv.phase == "awaiting_confirmation" and "new cart" not in r.reply
        assert len(searches(r)) == 1  # nothing else needs to be looked up


async def test_restrictions_and_limits_apply_to_the_added_dish(server: SimpleNamespace) -> None:  # noqa: F811
    said = "also a medu vada, no peanuts, within 90 minutes"
    genie, _ = genie_with(Brain({said: one("medu vada", max_eta_minutes=90)}))
    async with Chat(server, genie, token_for(server)) as chat:
        await start(chat, "R001", "Masala Dosa")
        chat.conv.limits.max_total = 900
        r = await chat.say(said)
        assert all(s["exclude_allergens"] == ["peanut"] and s["max_eta_minutes"] == 90 for s in searches(r))
        limits = (await chat.tool("view_cart"))["limits"]
        assert limits["max_total"] == 900 and "peanut" in str(limits)


async def test_a_dish_it_does_not_have_is_explained_before_any_switch(server: SimpleNamespace) -> None:  # noqa: F811
    said = "also a gulab jamun"
    genie, _ = genie_with(Brain({said: one("gulab jamun")}))
    async with Chat(server, genie, token_for(server)) as chat:
        before = await start(chat, "R001", "Masala Dosa", 2)
        r = await chat.say(said)
        assert f"didn't find gulab jamun at {before['restaurant_name']}" in r.reply and "new cart" in r.reply
        assert await cart(chat) == ("R001", {"Masala Dosa": 2})
        await chat.say("no")
        assert await cart(chat) == ("R001", {"Masala Dosa": 2})
        await chat.say(said)
        await chat.say("yes")
        assert (await cart(chat))[1] == {"Gulab Jamun": 1}


async def test_a_dish_nobody_has_never_touches_the_cart(server: SimpleNamespace) -> None:  # noqa: F811
    said = "also one pumpkin risotto"
    genie, _ = genie_with(Brain({said: one("pumpkin risotto")}))
    async with Chat(server, genie, token_for(server)) as chat:
        await start(chat, "R001", "Masala Dosa")
        r = await chat.say(said)
        assert not CHANGES & set(tools(r)) and "no_substitution" in checks(r)
        assert await cart(chat) == ("R001", {"Masala Dosa": 1})


# ---------------------------------------------------------------- the user wants another restaurant


@pytest.mark.parametrize("how", ["named", "unnamed", "unnamed_but_reported", "hinglish"])
async def test_another_restaurant_is_respected_after_a_yes(how: str, server: SimpleNamespace) -> None:  # noqa: F811
    async with Chat(server, genie_with(Brain())[0], token_for(server)) as chat:
        name = (await chat.tool("get_menu", restaurant_id="R085"))["name"]
        said, answer = {
            "named": (f"also a medu vada from {name}", one("medu vada", restaurant_name=name)),
            "unnamed": ("also a medu vada, but from another restaurant", one("medu vada")),
            "unnamed_but_reported": (
                "also a medu vada from a different place",
                one("medu vada", restaurant_name="a different place"),
            ),
            "hinglish": ("ek medu vada bhi, kisi aur restaurant se", one("medu vada")),
        }[how]
        chat.genie = genie_with(Brain({said: answer}))[0]
        await start(chat, "R001", "Masala Dosa")
        r = await chat.say(said)
        assert chat.conv.phase == "awaiting_action" and name in str(events(r, "tool_result"))
        assert await cart(chat) == ("R001", {"Masala Dosa": 1})
        await chat.say("yes")
        assert await cart(chat) == ("R085", {"Medu Vada": 1})


@pytest.mark.parametrize("place", ["the same restaurant", "here", None])
async def test_asking_for_the_same_restaurant(place: str | None, server: SimpleNamespace) -> None:  # noqa: F811
    said = f"also a medu vada from {place or 'them'}"
    genie, _ = genie_with(Brain({said: one("medu vada", restaurant_name=place)}))
    async with Chat(server, genie, token_for(server)) as chat:
        await start(chat, "R085", "Masala Dosa")
        await chat.say(said)
        assert await cart(chat) == ("R085", {"Masala Dosa": 1, "Medu Vada": 1})


@pytest.mark.parametrize(("now", "other"), [DOSA, DOSA[::-1]])
@pytest.mark.parametrize("several", [False, True])
async def test_another_restaurant_is_never_the_carts_own(
    now: str, other: str, several: bool, server: SimpleNamespace  # noqa: F811
) -> None:  # fmt: skip
    """Whichever of the two the search ranks first."""
    said, dishes = "also a medu vada from another restaurant", ["medu vada"]
    if several:
        said, dishes = "also a medu vada and a rava upma from another restaurant", ["medu vada", "rava upma"]
    genie, _ = genie_with(Brain({said: I(items=[{"dish": d, "quantity": 1} for d in dishes])}))
    async with Chat(server, genie, token_for(server, budget=2000)) as chat:
        await start(chat, now, "Masala Dosa")
        await chat.say(said)
        assert chat.conv.phase == "awaiting_action"
        assert await cart(chat) == (now, {"Masala Dosa": 1})
        await chat.say("yes")
        assert await cart(chat) == (other, {d.title(): 1 for d in dishes})


# ---------------------------------------------------------------- prices, limits and names


async def test_a_limit_is_never_a_reason_to_replace_the_cart(server: SimpleNamespace) -> None:  # noqa: F811
    genie, _ = genie_with(Brain({VADA: one("medu vada")}))
    async with Chat(server, genie, token_for(server)) as chat:
        have = (await start(chat, "R001", "Masala Dosa"))["total"]
        least = (await menu(chat, "R001", "Medu Vada"))[0]["price"]
        chat.conv.limits.max_total = max(have, least) + 1  # either dish alone, never both
        r = await chat.say(VADA)
        assert "over your limit" in r.reply and "new cart" not in r.reply
        assert not CHANGES & set(tools(r)) and chat.conv.phase == "clarifying"
        assert await cart(chat) == ("R001", {"Masala Dosa": 1})


async def test_a_cheaper_portion_that_fits_the_limit_is_used(server: SimpleNamespace) -> None:  # noqa: F811
    tried = 0
    for rid, first, second in [(r, a, b) for r in NORTH for a, b in (("Kadai Paneer", "Jeera Rice"),
                               ("Jeera Rice", "Dal Makhani"), ("Dal Makhani", "Kadai Paneer"))]:  # fmt: skip
        said = f"also a {second.lower()}"
        genie, _ = genie_with(Brain({said: one(second.lower())}))
        async with Chat(server, genie, token_for(server, budget=2000)) as chat:
            portions = await menu(chat, rid, second)
            if portions[0]["price"] == portions[-1]["price"]:
                continue
            tried += 1
            have = (await start(chat, rid, first))["total"]
            chat.conv.limits.max_total = have + portions[0]["price"]  # exactly the cheapest one
            r = await chat.say(said)
            c = await chat.tool("view_cart")
            assert c["total"] == have + portions[0]["price"] and len(c["items"]) == 2, r.reply
    assert tried


async def test_an_ambiguous_name_is_asked_among_the_carts_own_dishes(server: SimpleNamespace) -> None:  # noqa: F811
    said = "also a dosa"
    genie, _ = genie_with(Brain({said: one("dosa")}))
    for rid in DOSA:
        async with Chat(server, genie, token_for(server)) as chat:
            await start(chat, rid, "Idli Sambar")
            r = await chat.say(said)
            assert not CHANGES & set(tools(r)) and "Which one" in r.reply
            assert {o.restaurant_id for o in chat.conv.options} == {rid} and len(chat.conv.options) == 2
            await chat.say("the second one")
            place, items = await cart(chat)
            assert place == rid and len(items) == 2 and items["Idli Sambar"] == 1


async def test_looking_around_shows_the_carts_restaurant_first(server: SimpleNamespace) -> None:  # noqa: F811
    said = "show me jeera rice"
    genie, _ = genie_with(Brain({said: one("jeera rice") | {"intent": "browse"}}))
    for rid in NORTH[:2]:
        async with Chat(server, genie, token_for(server)) as chat:
            await start(chat, rid, "Kadai Paneer")
            r = await chat.say(said)
            assert not CHANGES & set(tools(r)) and chat.conv.options[0].restaurant_id == rid
            assert len({o.restaurant_id for o in chat.conv.options}) > 1  # the others are still shown
            await chat.say("the first one")
            assert await cart(chat) == (rid, {"Kadai Paneer": 1, "Jeera Rice": 1})


async def test_several_dishes_prefer_it_too(server: SimpleNamespace) -> None:  # noqa: F811
    said, two = "also a medu vada and a pumpkin risotto", I(items=[
        {"dish": "medu vada", "quantity": 1}, {"dish": "pumpkin risotto", "quantity": 1}])  # fmt: skip
    genie, _ = genie_with(Brain({said: two}))
    for rid in DOSA:
        async with Chat(server, genie, token_for(server)) as chat:
            await start(chat, rid, "Masala Dosa")
            await chat.say(said)  # one of them can't be had: "add the medu vada anyway?"
            await chat.say("yes")
            assert await cart(chat) == (rid, {"Masala Dosa": 1, "Medu Vada": 1})


# ---------------------------------------------------------------- the cart changes meanwhile


async def refill(chat: Chat, rid: str, dish: str) -> None:
    """Another tab empties the cart and starts one elsewhere."""
    await chat.tool("clear_cart")
    await chat.tool("add_to_cart", dish_id=(await menu(chat, rid, dish))[0]["dish_id"])


@pytest.mark.parametrize("known", [True, False])
async def test_a_cart_that_moved_is_used_where_it_is_now(known: bool, server: SimpleNamespace) -> None:  # noqa: F811
    genie, _ = genie_with(Brain({VADA: one("medu vada"), "hello": I(intent="unclear")}))
    for old, new in (DOSA, DOSA[::-1]):
        async with Chat(server, genie, token_for(server)) as chat:
            if known:  # Genie read the old cart in an earlier turn
                await start(chat, old, "Masala Dosa")
                await chat.say("hello")
            else:
                await chat.say("hello")  # Genie believes the cart is empty
            await refill(chat, new, "Idli Sambar")
            r = await chat.say(VADA)
            assert await cart(chat) == (new, {"Idli Sambar": 1, "Medu Vada": 1}), r.reply


async def test_a_cart_that_moved_twice_ends_in_a_question(server: SimpleNamespace) -> None:  # noqa: F811
    genie, _ = genie_with(Brain({VADA: one("medu vada")}))
    async with Chat(server, genie, token_for(server)) as chat:
        await start(chat, "R001", "Masala Dosa")

        async def moving(inner: McpGateway, name: str, args: dict, n: int) -> ToolResult:
            if name == "add_to_cart":  # each time just before the add
                await refill(chat, DOSA[n % 2], "Idli Sambar")
            return await inner.call(name, args)

        r = await genie.turn(chat.conv, Wrap(chat.gw, moving), VADA)  # type: ignore[arg-type]
        assert chat.conv.phase == "awaiting_action" and "new cart" in r.reply
        assert (await cart(chat))[1] == {"Idli Sambar": 1}


@pytest.mark.parametrize("change", ["one more item", "emptied", "already there"])
async def test_a_yes_covers_only_the_cart_it_was_asked_about(change: str, server: SimpleNamespace) -> None:  # noqa: F811
    said = "also a gulab jamun"
    genie, _ = genie_with(Brain({said: one("gulab jamun")}))
    async with Chat(server, genie, token_for(server, budget=2000)) as chat:
        await start(chat, "R001", "Masala Dosa")
        await chat.say(said)
        wanted = chat.conv.action.data["lines"][0][0]  # type: ignore[union-attr]
        if change == "one more item":
            await chat.tool("add_to_cart", dish_id=(await menu(chat, "R001", "Medu Vada"))[0]["dish_id"])
        else:
            await chat.tool("clear_cart")
        if change == "already there":
            rid = chat.conv.seen_dishes[wanted]["restaurant_id"]
            await chat.tool("add_to_cart", dish_id=(await menu(chat, rid, "Rasmalai"))[0]["dish_id"])
        r = await chat.say("yes")
        items = (await cart(chat))[1]
        if change == "one more item":  # what the user would lose is not what they agreed to
            assert items == {"Masala Dosa": 1, "Medu Vada": 1} and "changed since I asked" in r.reply
            assert "concurrent_change" in checks_and_notices(r)
            await chat.say("yes")
            assert (await cart(chat))[1] == {"Gulab Jamun": 1}
        else:
            assert items == {"Gulab Jamun": 1} | ({"Rasmalai": 1} if change == "already there" else {})
            sent = [e.data["args"] for e in events(r, "tool_call") if e.data["tool"] == "add_to_cart"]
            assert not any(a.get("replace_existing_restaurant") for a in sent)


async def test_a_failed_lookup_offers_nothing(server: SimpleNamespace) -> None:  # noqa: F811
    genie, _ = genie_with(Brain({VADA: one("medu vada")}))
    async with Chat(server, genie, token_for(server)) as chat:
        await start(chat, "R001", "Masala Dosa")

        async def down(inner: McpGateway, name: str, args: dict, n: int) -> ToolResult:
            if name == "search_restaurants":
                return ToolResult(False, {"error": {"code": "TIMEOUT", "message": "no answer"}}, "TIMEOUT")
            return await inner.call(name, args)

        r = await genie.turn(chat.conv, Wrap(chat.gw, down), VADA)  # type: ignore[arg-type]
        assert "new cart" not in r.reply and not CHANGES & set(tools(r))
        assert await cart(chat) == ("R001", {"Masala Dosa": 1})
