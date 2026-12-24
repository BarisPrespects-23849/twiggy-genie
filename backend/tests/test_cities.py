# ruff: noqa: F811 - the imported fixtures are used by name
"""Every supported city, from sign-up to a cancelled order, over HTTP, the chat and MCP (phase 5B.1).

The cities and every expected value come from the raw dataset files through the evaluation's oracle, which
never imports `app`. Nothing here names a city, a restaurant or a dish. Real HTTP server, real MCP calls,
local test database; only the language model is scripted.
"""

import asyncio
import itertools
from collections import Counter
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
from sqlalchemy import Engine, text

from app.core.clock import ManualClock
from scripts.genie_eval.oracle import CENTRES, DATASET, Oracle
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
    types,
    user,
)
from tests.test_chat_consistency import button, deliver_to, said, send
from tests.test_genie_agent import Brain, I

if not DATASET.exists():
    pytest.skip("the dataset is not installed", allow_module_level=True)

pytestmark = pytest.mark.anyio
O = Oracle()  # noqa: E741
CITIES = sorted({r["city"] for r in O.restaurants.values()})
CUISINES = sorted({r["cuisine"] for r in O.restaurants.values()})
ALLERGENS = sorted({a for d in O.dishes.values() for a in d["allergens"]})
DIETS = ("veg", "jain", "eggetarian", "nonveg")
AFTER = dict(zip(CITIES, CITIES[1:] + CITIES[:1], strict=True))  # each city's move goes to the next one
every_city = pytest.mark.parametrize("city", CITIES)


@pytest.fixture
def server(settings: Any, engine: Engine, clock: ManualClock, switch: Switch) -> Iterator[Server]:
    """A new one for each test: the model's quota of a few requests a minute is counted per process."""
    s = Server(settings, clock, switch).start()
    yield s
    s.stop()


def test_the_dataset_has_six_cities() -> None:
    assert len(CITIES) == 6 and set(CITIES) == set(CENTRES)


def expected(city: str, diet: str = "nonveg", avoid: Any = (), cuisine: str | None = None) -> set[str]:
    """Every dish that can be ordered in this city now by this person, from the raw files."""
    return {
        i
        for i, d in O.dishes.items()
        if (r := O.restaurants[d["restaurant_id"]])["city"] == city
        and r["is_open"]
        and cuisine in (None, r["cuisine"])
        and not O.unsafe_because(i, [diet], set(avoid))
    }


def base(dish: str) -> str:
    """The name without "(Large)" and the like."""
    return O.dishes[dish]["name"].split(" (")[0]


def cheapest(ids: set[str]) -> str:
    return min(ids, key=lambda i: (O.dishes[i]["price"], i))


def eta(city: str, *ids: str) -> int:
    return O.eta(list(ids), *CENTRES[city])


async def search(u: User, **body: Any) -> dict[str, Any]:
    return await button(u, "POST", "catalogue/search", **{"limit": 50, **body})


async def menu(u: User, rid: str) -> dict[str, Any]:
    return await button(u, "GET", f"restaurants/{rid}/menu?include_blocked=true")


def fits(found: dict[str, Any], wanted: set[str]) -> None:
    """The right number of matches, and nothing among those returned that is not one of them."""
    assert found["total_matches"] == len(wanted)
    assert {d["id"] for d in found["dishes"]} <= wanted
    assert bool(found["dishes"]) == bool(wanted)


def stored(engine: Engine, sql: str) -> list[tuple[Any, ...]]:
    with engine.connect() as conn:
        return [tuple(r) for r in conn.execute(text(sql))]


@every_city
async def test_registration_and_login(server: Server, city: str) -> None:
    who = {"email": f"{city.lower()}@example.com", "password": "correct-horse-battery"}
    async with httpx.AsyncClient(base_url=server.base) as http:
        assert city in str((await http.get("/api/cities")).json())
        home = {"label": "Home", "line1": "1 Test Road", "city": city}
        new = {**who, "display_name": "Test", "diet": "veg", "address": home}
        assert (await http.post("/api/auth/signup", json=new)).status_code == 201
        assert (
            await http.post("/api/auth/login", json={**who, "password": "wrong-horse-battery"})
        ).status_code == 401
        token = (await http.post("/api/auth/login", json=who)).json()["token"]
        h = {"Authorization": f"Bearer {token}"}
        me = (await http.get("/api/me", headers=h)).json()
        assert me["default_address"]["city"] == city
        assert (await http.post("/api/auth/logout", headers=h)).status_code == 204
        assert (await http.get("/api/me", headers=h)).status_code == 401


@every_city
async def test_profile(server: Server, city: str) -> None:
    async with user(server, city=city, diet="jain", allergens=["milk", "peanuts"], default_budget=750) as u:
        me = await button(u, "GET", "me")
        assert me["profile"]["diet"] == "jain" and me["profile"]["default_budget"] == 750
        assert sorted(me["profile"]["allergens"]) == ["dairy", "peanut"]
        fits(await search(u), expected(city, "jain", ("dairy", "peanut")))
        await button(u, "PATCH", "me/profile", diet="nonveg", allergens=[])
        fits(await search(u), expected(city))


@every_city
async def test_addresses_within_the_city(server: Server, city: str) -> None:
    async with user(server, city=city, diet="nonveg") as u:
        home = (await button(u, "GET", "me"))["default_address"]
        dish = cheapest(expected(city))
        r = O.restaurants[O.dishes[dish]["restaurant_id"]]
        door = {"label": "Work", "line1": "2 Road", "city": city, "lat": r["lat"], "lng": r["lng"]}
        await button(u, "POST", "me/addresses?make_default=true", 201, **door)
        near = {d["id"]: d["eta_minutes"] for d in (await menu(u, r["id"]))["dishes"]}
        assert near[dish] == O.eta([dish], r["lat"], r["lng"]) == O.dishes[dish]["prep_minutes"]
        await button(u, "POST", f"me/addresses/{home['id']}/default")
        far = {d["id"]: d["eta_minutes"] for d in (await menu(u, r["id"]))["dishes"]}
        assert far[dish] == eta(city, dish) > near[dish]
        saved = await button(u, "GET", "me/addresses")
        assert [a["city"] for a in saved] == [city, city]  # type: ignore[index]


@every_city
async def test_start_page(server: Server, city: str) -> None:
    """The two requests the start page sends, and the kinds of food it offers from the first of them."""
    async with user(server, city=city, diet="veg", allergens=["dairy"], default_budget=800) as u:
        ok = expected(city, "veg", ("dairy",))
        quick = await search(u, exclude_allergens=[], sort="fastest", limit=40)
        fits(quick, ok)
        times = [d["eta_minutes"] for d in quick["dishes"]]
        assert times == sorted(times) and times[0] == min(eta(city, i) for i in ok)
        cuisines = {g["restaurant"]["cuisine"] for g in quick["restaurants"]}
        assert cuisines == {O.restaurants[O.dishes[i]["restaurant_id"]]["cuisine"] for i in ok}
        rated = await search(u, exclude_allergens=[], sort="top_rated", max_price=400, limit=40)
        fits(rated, {i for i in ok if O.dishes[i]["price"] <= 400})


@every_city
async def test_every_cuisine(server: Server, city: str) -> None:
    async with user(server, city=city, diet="nonveg") as u:
        for cuisine in CUISINES:
            found, wanted = await search(u, cuisines=[cuisine]), expected(city, cuisine=cuisine)
            fits(found, wanted)
            if not wanted:  # the reason is a fact about this city, not a guess
                here = any(r["city"] == city and r["cuisine"] == cuisine for r in O.restaurants.values())
                reason = "restaurant_closed" if here else "not_sold_in_city"
                assert found["no_match"]["reason"] == reason, cuisine


@every_city
async def test_restaurants_and_their_menus(server: Server, city: str) -> None:
    here = [r for r in O.restaurants.values() if r["city"] == city]
    async with user(server, city=city, diet="nonveg") as u:
        for r in here:
            shown = await menu(u, r["id"])
            assert shown["accepting_orders_from_you"] is r["is_open"]
            assert {d["id"]: d["price"] for d in shown["dishes"]} == {
                i: d["price"] for i, d in O.dishes.items() if d["restaurant_id"] == r["id"]
            }
            if r["is_open"]:
                found = await search(u, restaurant_name=r["name"])
                assert r["id"] in {g["restaurant"]["id"] for g in found["restaurants"]}, r["id"]
        away = next(r for r in O.restaurants.values() if r["city"] == AFTER[city] and r["is_open"])
        assert (await menu(u, away["id"]))["accepting_orders_from_you"] is False
        there = await search(u, restaurant_id=away["id"])
        assert there["total_matches"] == 0


@every_city
async def test_every_dish_name(server: Server, city: str) -> None:
    """Search by name finds the dishes of that name here, and nothing from elsewhere or that isn't safe."""
    async with user(server, city=city, diet="nonveg") as u:
        names = {base(i) for i in expected(city)}
        for name in sorted(names):
            exact = {i for i in expected(city) if base(i) == name}
            found = await search(u, query=name)
            got = {d["id"] for d in found["dishes"]}
            assert found["total_matches"] >= len(exact) and got <= expected(city), name
            assert got & exact, name


@every_city
async def test_diets(server: Server, city: str) -> None:
    async with user(server, city=city, diet="nonveg") as u:
        for diet in DIETS:
            await button(u, "PATCH", "me/profile", diet=diet)
            fits(await search(u), expected(city, diet))
            unfit = sorted(expected(city) - expected(city, diet))[:3]
            for i in unfit:
                r = await button(u, "POST", "cart/items", 422, dish_id=i, quantity=1)
                assert r["error"]["code"] == "DIET_CONFLICT"
        await button(u, "PATCH", "me/profile", diet="nonveg")
        for diet in DIETS[:3]:  # said in the request instead of saved
            fits(await search(u, diet=diet), expected(city, diet))


@every_city
async def test_allergens(server: Server, city: str) -> None:
    async with user(server, city=city, diet="nonveg") as u:
        # Withheld although the data does not declare it, because the dish's name says so ("puri" is wheat):
        # stricter than the dataset on purpose, and always labelled as inferred.
        inferred: dict[str, list[str]] = {}
        for rid in {O.dishes[i]["restaurant_id"] for i in expected(city)}:
            inferred |= {d["id"]: d["inferred_allergens"] for d in (await menu(u, rid))["dishes"]}

        def safe(*avoid: str) -> set[str]:
            return {i for i in expected(city, avoid=avoid) if not set(inferred[i]) & set(avoid)}

        assert {base(i) for i, a in inferred.items() if a} <= {"Bhel Puri", "Fish Fry"}
        groups = [(a,) for a in ALLERGENS] + list(itertools.combinations(ALLERGENS, 2)) + [tuple(ALLERGENS)]
        for avoid in groups:
            fits(await search(u, exclude_allergens=list(avoid)), safe(*avoid))
        for a in ALLERGENS:  # saved in the profile: the same dishes, and none of the others can be added
            await button(u, "PATCH", "me/profile", allergens=[a])
            fits(await search(u), safe(a))
            for i in sorted(expected(city) - safe(a))[:2]:
                r = await button(u, "POST", "cart/items", 422, dish_id=i, quantity=1)
                assert r["error"]["code"] == "ALLERGEN_CONFLICT"
                for alt in r["error"].get("safe_alternatives") or []:
                    assert alt["dish_id"] in safe(a)


@every_city
async def test_budget(server: Server, city: str) -> None:
    async with user(server, city=city, diet="nonveg", default_budget=300) as u:
        prices = sorted(O.dishes[i]["price"] for i in expected(city))
        for cap in (prices[0] - 1, prices[0], prices[len(prices) // 2]):
            fits(await search(u, max_price=cap), {i for i in expected(city) if O.dishes[i]["price"] <= cap})
        dish = cheapest(expected(city))
        price = O.dishes[dish]["price"]
        under = {"max_total": 2 * price, "max_total_exclusive": True}
        await button(u, "POST", "cart/items", dish_id=dish, quantity=1, constraints=under)
        r = await button(u, "POST", "cart/items", 422, dish_id=dish, quantity=1)
        assert r["error"]["code"] == "SPENDING_LIMIT_EXCEEDED"
        assert (await button(u, "GET", "cart"))["spending"]["total"] == price


@every_city
async def test_genie_recommends(server: Server, switch: Switch, city: str) -> None:
    """Asked for each kind of food by a vegetarian who mentions an allergy: what Genie shows is here, open
    and safe, and when there is none it says so instead of passing something else off as it."""
    ask = {c: f"show me {c.lower()}, i am allergic to dairy" for c in CUISINES}
    switch.brain = Brain(
        {m: I(intent="browse", cuisine=c, allergens_mentioned=["dairy"]) for c, m in ask.items()}
    )
    async with user(server, city=city, diet="veg") as u:
        cid = await u.new()
        for c, message in ask.items():
            ev = await send(u, cid, message)
            shown = {o["dish"]["dish_id"] for e in ev if e["type"] == "results.comparison"
                     for o in e["data"]["options"]}  # fmt: skip
            shown |= {d["dish_id"] for e in ev if e["type"] == "results.restaurants"
                      for r in e["data"]["restaurants"] for d in r["dishes"]}  # fmt: skip
            assert shown <= expected(city, "veg", ("dairy",)), said(ev)
            if direct := expected(city, "veg", ("dairy",), c):
                assert shown and shown <= direct, said(ev)
            else:
                assert "haven't added" in said(ev) and "Here are" not in said(ev), said(ev)


@every_city
async def test_cart_changes(server: Server, switch: Switch, engine: Engine, city: str) -> None:
    async with user(server, city=city, diet="nonveg", default_budget=9000) as u:
        mine = expected(city)
        first = cheapest(mine)
        rid = O.dishes[first]["restaurant_id"]
        second = next(i for i in sorted(mine) if O.dishes[i]["restaurant_id"] == rid and i != first)
        other = next(i for i in sorted(mine) if O.dishes[i]["restaurant_id"] != rid)
        p, q = O.dishes[first]["price"], O.dishes[second]["price"]
        await button(u, "POST", "cart/items", dish_id=first, quantity=1)
        await button(u, "PATCH", f"cart/items/{first}", quantity=3)
        cart = await button(u, "POST", "cart/items", dish_id=second, quantity=2)
        assert cart["spending"]["total"] == 3 * p + 2 * q
        assert cart["eta_minutes"] == eta(city, first, second)
        switch.brain = Brain({})
        ev = await send(u, await u.new(), "make it two")  # the line added last
        assert last(ev, "cart.updated")["total"] == 3 * p + 2 * q
        cart = await button(u, "DELETE", f"cart/items/{second}")
        assert cart["spending"]["total"] == 3 * p
        cart = await button(u, "POST", "cart/items", dish_id=second, quantity=2)  # what "Undo" sends
        assert cart["spending"]["total"] == 3 * p + 2 * q
        r = await button(u, "POST", "cart/items", 409, dish_id=other, quantity=1)
        assert r["error"]["code"] == "CART_HAS_OTHER_RESTAURANT"
        away = cheapest(expected(AFTER[city]))
        more = {"replace_existing_restaurant": True}
        r = await button(u, "POST", "cart/items", 422, dish_id=away, quantity=1, **more)
        assert r["error"]["code"] == "OUT_OF_DELIVERY_AREA"
        closed = {x["id"] for x in O.restaurants.values() if x["city"] == city and not x["is_open"]}
        for shut in [i for i, d in O.dishes.items() if d["restaurant_id"] in closed][:1]:
            r = await button(u, "POST", "cart/items", 422, dish_id=shut, quantity=1, **more)
            assert r["error"]["code"] == "RESTAURANT_CLOSED"
        cart = await button(u, "POST", "cart/items", dish_id=other, quantity=1, **more)
        assert cart["spending"]["total"] == O.dishes[other]["price"]
    assert stored(engine, "SELECT dish_id, quantity FROM cart_items") == [(other, 1)]


@every_city
async def test_genie_orders_with_both_approvals(
    server: Server, switch: Switch, engine: Engine, city: str
) -> None:
    """A named dish by chat, above the usual budget and above ₹2,000: two separate yeses, then one order."""
    ok = expected(city, "veg")
    cheap = {base(i) for i in ok if O.dishes[i]["price"] <= 100}  # 20 of them may stay within ₹2,000
    names = Counter(base(i) for i in ok if base(i) not in cheap)
    name = min(names, key=lambda n: (-names[n], n)).lower()
    switch.brain = Brain({f"20 {name}": I(items=[{"dish": name, "quantity": 20}])})
    async with user(server, city=city, diet="veg", default_budget=500) as u:
        cid = await u.new()
        ev = await send(u, cid, f"20 {name}")
        shown = last(ev, "checkout.preview")
        [line] = shown["items"]
        assert line["dish_id"] in expected(city, "veg") and line["quantity"] == 20
        assert shown["total"] == 20 * O.dishes[line["dish_id"]]["price"] > 2000
        assert shown["eta_minutes"] == eta(city, line["dish_id"])
        seen = set()
        for _ in range(4):
            assert scalar(engine, "SELECT count(*) FROM orders") == 0
            old, ev = prompt(ev), await send(u, cid, "yes", prompt(ev))
            if "order.placed" in types(ev):
                break
            assert prompt(ev) != old
            seen.add(prompt(ev))
        assert "order.placed" in types(ev) and len(seen) == 2, said(ev)
    rows = stored(
        engine,
        "SELECT r.city, o.total, i.dish_id, i.quantity FROM orders o JOIN restaurants r ON "
        "r.id = o.restaurant_id JOIN order_items i ON i.order_id = o.id",
    )
    assert rows == [(city, shown["total"], line["dish_id"], 20)]
    [(approved,)] = stored(engine, "SELECT approvals FROM orders")
    assert set(approved) == {"OVER_BUDGET_CONFIRMATION_REQUIRED", "HIGH_VALUE_CONFIRMATION_REQUIRED"}


@every_city
async def test_an_agent_orders_over_mcp(server: Server, engine: Engine, city: str) -> None:
    async with user(server, city=city, diet="jain", default_budget=5000) as u:
        ok = expected(city, "jain")
        found = await u.tool("search_restaurants", limit=10)
        ids = [d["dish_id"] for r in found["restaurants"] for d in r["dishes"]]
        assert ids and set(ids) <= ok
        dish = ids[0]
        rid = O.dishes[dish]["restaurant_id"]
        shown = await u.tool("get_menu", restaurant_id=rid)
        assert {d["dish_id"] for d in shown["dishes"]} == {
            i for i in ok if O.dishes[i]["restaurant_id"] == rid
        }
        await u.tool("add_to_cart", dish_id=dish, quantity=2)
        before = await u.tool("preview_order")
        assert before["total"] == 2 * O.dishes[dish]["price"] and before["eta_minutes"] == eta(city, dish)
        assert scalar(engine, "SELECT count(*) FROM orders") == 0
        order = await u.tool("place_order", confirmation_id=before["confirmation_id"])
        again = await u.tool("place_order", confirmation_id=before["confirmation_id"])
        assert again["order_id"] == order["order_id"]
    assert scalar(engine, "SELECT count(*) FROM orders") == 1


@every_city
async def test_tracking_and_cancelling(server: Server, city: str) -> None:
    async with user(server, city=city, diet="nonveg", default_budget=5000) as u:
        dish = cheapest(expected(city))

        async def place() -> str:
            await button(u, "POST", "cart/items", dish_id=dish, quantity=1)
            shown = await button(u, "POST", "checkout/preview")
            done = await button(u, "POST", "checkout/place", confirmation_id=shown["confirmation_id"])
            assert done["status"] == "PLACED" and done["eta_minutes"] == eta(city, dish)
            return done["order_id"]

        order, seen = await place(), ["PLACED"]
        for _ in range(eta(city, dish) + 5):
            u.server.clock.advance(minutes=1)
            now = await button(u, "GET", f"orders/{order}")
            if now["status"] != seen[-1]:
                seen.append(now["status"])
        assert seen == ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]
        late = await button(u, "POST", f"orders/{order}/cancel", 409)
        assert late["error"]["code"] == "CANCEL_NOT_ALLOWED"
        second = await place()
        assert (await button(u, "POST", f"orders/{second}/cancel"))["status"] == "CANCELLED"
        assert (await button(u, "GET", f"orders/{second}"))["status"] == "CANCELLED"


@every_city
async def test_delivery_times(server: Server, city: str) -> None:
    """The documented formula for every dish that can be ordered here."""
    async with user(server, city=city, diet="nonveg") as u:
        got: dict[str, int] = {}
        for rid in {O.dishes[i]["restaurant_id"] for i in expected(city)}:
            got |= {d["id"]: d["eta_minutes"] for d in (await menu(u, rid))["dishes"]}
        assert got == {i: eta(city, i) for i in expected(city)}
        for limit in (20, 30, 45):
            fits(await search(u, max_eta_minutes=limit), {i for i, m in got.items() if m <= limit})


@every_city
async def test_moving_to_another_city(server: Server, switch: Switch, engine: Engine, city: str) -> None:
    """With a cart, an open conversation and an order waiting for a yes: the cart stays, the old preview is
    dead for the app and for agents, what is suggested is there, and the next order goes there."""
    there = AFTER[city]
    name = base(cheapest(expected(there, "veg"))).lower()
    switch.brain = Brain({f"one {name}": I(items=[{"dish": name, "quantity": 1}])})
    async with user(server, city=city, diet="veg", default_budget=5000) as u:
        dish = cheapest(expected(city, "veg"))
        await button(u, "POST", "cart/items", dish_id=dish, quantity=2)
        cid = await u.new()
        old = prompt(await send(u, cid, "checkout"))
        confirmation = (await button(u, "POST", "checkout/preview"))["confirmation_id"]
        await deliver_to(u, "2 New Road", there)
        r = await button(u, "POST", "checkout/place", 409, confirmation_id=confirmation)
        assert r["error"]["code"] in ("CONFIRMATION_STALE", "CHECKOUT_BLOCKED"), r
        assert (await u.load(cid))["awaiting_reply_to"] is None
        cart = await button(u, "GET", "cart")
        assert [(i["dish"]["id"], i["quantity"]) for i in cart["items"]] == [(dish, 2)]
        assert cart["eta_minutes"] is None and cart["checkout"]["blocking"]
        ev = await send(u, cid, "yes", old)
        assert "order.placed" not in types(ev) and there in said(ev), said(ev)
        fits(await search(u), expected(there, "veg"))
        ev = await send(u, cid, f"one {name}")
        assert "checkout.preview" not in types(ev) and there in said(ev), said(ev)
        ev = await send(u, cid, "yes", prompt(ev))  # to a new cart
        ev = await send(u, cid, "yes", prompt(ev))  # to the order
        assert "order.placed" in types(ev), said(ev)
    sql = "SELECT r.city, o.delivery_city FROM orders o JOIN restaurants r ON r.id = o.restaurant_id"
    assert stored(engine, sql) == [(there, there)]


async def test_the_cities_do_not_mix_when_used_at_once(server: Server) -> None:
    async def one(city: str) -> None:
        async with user(server, city=city, diet="nonveg") as u:
            for _ in range(3):
                fits(await search(u), expected(city))

    await asyncio.gather(*(one(c) for c in CITIES))
