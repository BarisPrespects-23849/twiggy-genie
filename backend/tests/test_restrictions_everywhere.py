# ruff: noqa: F811 - the imported fixtures are used by name
"""Phase 5B.1: a diet or an allergy means the same thing on every way in.

The scenarios of the phase (A to G), and one table: what the catalogue search, a menu, the cart, Genie and
an agent over MCP offer, for restrictions saved in the profile and for the same ones said in a chat. The
expected dishes come from the raw dataset through the evaluation's oracle.
"""

import re
from collections.abc import Iterator
from typing import Any

import pytest
from sqlalchemy import Engine

from app.core.clock import ManualClock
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
from tests.test_chat_consistency import button, deliver_to, said, send
from tests.test_genie_agent import Brain, I

if not DATASET.exists():
    pytest.skip("the dataset is not installed", allow_module_level=True)

from tests.test_cities import O, expected

pytestmark = pytest.mark.anyio
CITY = "Bengaluru"
SOY = "chinese food, i am allergic to soy"
TABLE = {
    "one egg fried rice please": I(items=[{"dish": "egg fried rice", "quantity": 1}]),
    SOY: I(intent="browse", cuisine="Chinese", allergens_mentioned=["soy"]),
    "show me chinese food": I(intent="browse", cuisine="Chinese"),
    "something spicy": I(intent="browse", spice="spicy"),
    "i want something with egg": I(intent="browse", items=[{"dish": "egg"}]),
    "one chicken biryani please": I(items=[{"dish": "chicken biryani", "quantity": 1}]),
}
ABSOLUTE = re.compile(
    r"\b(?:guarantee\w*|100%|completely safe|totally safe|safe for you|allergen[- ]free)\b", re.I
)


@pytest.fixture
def server(settings: Any, engine: Engine, clock: ManualClock, switch: Switch) -> Iterator[Server]:
    """A new one for each test: the model's quota of a few requests a minute is counted per process."""
    switch.brain = Brain(TABLE)
    s = Server(settings, clock, switch).start()
    yield s
    s.stop()


def offered(ev: list[dict[str, Any]]) -> set[str]:
    """Every dish Genie showed in this turn, whichever card it was on."""
    out = {
        o["dish"]["dish_id"] for e in ev if e["type"] == "results.comparison" for o in e["data"]["options"]
    }
    for e in ev:
        if e["type"] == "results.restaurants":
            out |= {d["dish_id"] for r in e["data"]["restaurants"] for d in r["dishes"]}
    assert not ABSOLUTE.search(said(ev)), said(ev)  # Genie reports what the data lists, and promises nothing
    return out


async def test_a_veg_user_asks_for_egg_fried_rice(server: Server, engine: Engine) -> None:
    async with user(server, diet="veg") as u:
        cid = await u.new()
        ev = await send(u, cid, "one egg fried rice please")
        assert "add_to_cart" not in tools(ev) and "outside your veg diet" in said(ev), said(ev)
        assert "Closest options" in said(ev)  # not passed off as what was asked for
        assert offered(ev) and offered(ev) <= expected(CITY, "veg")
        ev = await send(u, cid, "1", prompt(ev))
        [line] = last(ev, "checkout.preview")["items"]
        assert line["dish_id"] in expected(CITY, "veg")
    assert scalar(engine, "SELECT count(*) FROM orders") == 0


async def test_b_chinese_without_soy_for_a_vegetarian(server: Server) -> None:
    ok = expected(CITY, "veg", ("soy",))
    assert not expected(CITY, "veg", ("soy",), "Chinese")  # a fact of the catalogue: there is none
    async with user(server, diet="veg") as u:
        cid = await u.new()
        for message in (SOY, "show me chinese food"):
            ev = await send(u, cid, message)
            assert offered(ev) and offered(ev) <= ok
            assert "contains soy" in said(ev) and "veg diet" in said(ev), said(ev)
            assert "haven't added anything" in said(ev) and "Closest options" in said(ev)


async def test_c_something_with_egg_is_a_choice_not_an_order(server: Server) -> None:
    async with user(server, diet="nonveg") as u:
        cid = await u.new()
        ev = await send(u, cid, "i want something with egg")
        assert "add_to_cart" not in tools(ev), said(ev)
        assert offered(ev) and all("egg" in O.dishes[i]["allergens"] for i in offered(ev))
        ev = await send(u, cid, "1", prompt(ev))
        assert "checkout.preview" in types(ev)


async def test_d_preferences_changed_with_the_dish_in_the_cart(server: Server, engine: Engine) -> None:
    async with user(server, diet="nonveg") as u:
        cid = await u.new()
        p = prompt(await send(u, cid, "one egg fried rice please"))
        old = (await button(u, "POST", "checkout/preview"))["confirmation_id"]
        await button(u, "PATCH", "me/profile", allergens=["egg"])
        cart = await button(u, "GET", "cart")
        assert [x["code"] for x in cart["items"][0]["problems"]] == ["ALLERGEN_CONFLICT"]  # kept, and flagged
        ev = await send(u, cid, "yes", p)
        assert "place_order" not in tools(ev) and "gg" in said(ev), said(ev)
        r = await button(u, "POST", "checkout/place", 409, confirmation_id=old)
        assert r["error"]["code"] in ("CONFIRMATION_STALE", "CHECKOUT_BLOCKED")
    assert scalar(engine, "SELECT count(*) FROM orders") == 0


async def test_e_a_dish_nobody_sells_here(server: Server) -> None:
    async with user(server, diet="nonveg", allergens=["dairy"]) as u:
        ev = await send(u, await u.new(), "one chicken biryani please")
        assert "Nothing in Bengaluru matches 'chicken biryani'" in said(ev), said(ev)
        assert "add_to_cart" not in tools(ev) and offered(ev) <= expected(CITY, "nonveg", ("dairy",))


async def test_f_an_allergy_follows_into_every_conversation(server: Server) -> None:
    async with user(server, diet="nonveg") as u:
        old = await u.new()
        await send(u, old, "something spicy")
        await send(u, await u.new(), SOY)
        for cid in (old, await u.new()):
            ev = await send(u, cid, "show me chinese food")
            assert "another chat to avoid soy" in said(ev)
            assert offered(ev) <= expected(CITY, "nonveg", ("soy",))
            ev = await send(u, cid, "show me chinese food")
            assert "another chat" not in said(ev)  # said once in each conversation, and applied for good
            assert offered(ev) <= expected(CITY, "nonveg", ("soy",))


async def test_g_a_restriction_moves_house_too(server: Server) -> None:
    async with user(server, diet="veg") as u:
        cid = await u.new()
        await send(u, cid, SOY)
        await deliver_to(u, "2 Test Road", "Mumbai")
        for message in ("show me chinese food", "something spicy"):
            ev = await send(u, cid, message)
            assert offered(ev) and offered(ev) <= expected("Mumbai", "veg", ("soy",)), said(ev)


CASES = [("veg", ()), ("jain", ()), ("eggetarian", ()), ("nonveg", ("dairy",)), ("nonveg", ("egg",)),
         ("nonveg", ("shellfish", "peanut")), ("eggetarian", ("gluten", "soy", "tree_nut"))]  # fmt: skip


@pytest.mark.parametrize("saved", [True, False], ids=["saved", "said"])
@pytest.mark.parametrize(("diet", "avoid"), CASES, ids=lambda x: "+".join(x) if isinstance(x, tuple) else x)
async def test_every_way_in_agrees(
    server: Server, switch: Switch, diet: str, avoid: tuple[str, ...], saved: bool
) -> None:
    """The same person, the same dishes: in the search, a menu, the cart, the chat and over MCP."""
    said_ = {"diet": diet, "exclude_allergens": list(avoid)}
    profile = {"diet": diet, "allergens": list(avoid)} if saved else {"diet": "nonveg"}
    ok = expected(CITY, diet, avoid)
    async with user(server, **profile, default_budget=5000) as u:
        cid = await u.new()
        if not saved:  # in the user's own words; the reading only repeats them
            words = {"veg": "i am vegetarian", "jain": "i am jain", "eggetarian": "i am eggetarian"}
            parts = [words[diet]] if diet in words else []
            parts += [f"i am allergic to {'tree nuts' if a == 'tree_nut' else a}" for a in avoid]
            message = f"{', '.join(parts)}, something spicy"
            reading = I(
                intent="browse",
                spice="spicy",
                allergens_mentioned=list(avoid),
                diet_requested=diet if diet in words else None,
            )
            switch.brain = Brain({**TABLE, message: reading})
            ev = await send(u, cid, message)
        else:
            ev = await send(u, cid, "something spicy")
        assert offered(ev) and offered(ev) <= ok, said(ev)

        app = await button(u, "POST", "catalogue/search", limit=50, **({} if saved else said_))
        assert app["dishes"] and {d["id"] for d in app["dishes"]} <= ok
        args = {"limit": 20} if saved else {"limit": 20, "exclude_allergens": list(avoid)}
        if not saved and diet != "nonveg":
            args["diet"] = diet
        agent = await u.tool("search_restaurants", **args)
        found = {d["dish_id"] for r in agent["restaurants"] for d in r["dishes"]}
        assert found and found <= ok
        rid = O.dishes[sorted(ok)[0]]["restaurant_id"]
        here = {i for i in ok if O.dishes[i]["restaurant_id"] == rid}
        args.pop("limit")
        shown = await u.tool("get_menu", restaurant_id=rid, **args)
        assert {d["dish_id"] for d in shown["dishes"]} <= here

        # The cart refuses the others: with the profile alone, or with what was said to Genie before
        unsafe = sorted(i for i in expected(CITY) - ok)[:3]
        if not saved:  # what the start page's "+" sends along
            limits = {"avoid_allergens": list(avoid), **({"diet": diet} if diet != "nonveg" else {})}
        for i in unsafe:
            extra = {} if saved else {"constraints": limits}
            r = await button(u, "POST", "cart/items", 422, dish_id=i, quantity=1, **extra)
            assert r["error"]["code"] in ("DIET_CONFLICT", "ALLERGEN_CONFLICT")
            for alt in r["error"].get("safe_alternatives") or []:
                assert alt["dish_id"] in ok


async def test_what_was_said_in_a_chat_binds_the_buttons_too(server: Server) -> None:
    """A "+" on a tile from before the allergy was mentioned, and the next cart after an order."""
    async with user(server, diet="nonveg", default_budget=9000) as u:
        soy = sorted(i for i in expected(CITY) if "soy" in O.dishes[i]["allergens"])[0]
        fine = sorted(expected(CITY, "nonveg", ("soy",)))[0]
        cid = await u.new()
        await send(u, cid, SOY)
        r = await button(u, "POST", "cart/items", 422, dish_id=soy, quantity=1)
        assert r["error"]["code"] == "ALLERGEN_CONFLICT"
        await button(u, "POST", "cart/items", dish_id=fine, quantity=1)
        ev = await send(u, cid, "checkout")
        while "order.placed" not in types(ev):
            ev = await send(u, cid, "yes", prompt(ev))
        r = await button(u, "POST", "cart/items", 422, dish_id=soy, quantity=1)
        assert r["error"]["code"] == "ALLERGEN_CONFLICT"
