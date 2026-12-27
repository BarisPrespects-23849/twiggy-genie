"""The row of the start page for this hour and this weather (GET /api/me/right-now).

What may be suggested at all is worked out from the raw dataset by the evaluation's oracle, which never
imports `app`. The hour comes from a clock that stands still and the weather is made up: nobody is asked."""

import asyncio
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, event, text

from app.chat.weather import Weather
from app.core.clock import ManualClock
from app.core.config import Settings
from app.core.db import PLACES
from app.domain.constants import CITY_CENTRES
from app.genie.suggest import SUITS_HOUR
from app.genie.weather import Sky
from app.main import create_app
from app.services.catalogue import INDIA_TZ
from app.services.right_now import FEWEST, MOST, Found, arrange
from scripts.genie_eval.oracle import DATASET, Oracle
from tests.conftest import auth, eval_token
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
from tests.test_chat_consistency import button
from tests.test_for_others import told
from tests.test_genie_whose import brain
from tests.test_past_orders import had

# ruff: noqa: F811 - the fixtures are imported

if not DATASET.exists():
    pytest.skip("the dataset is not installed", allow_module_level=True)

O = Oracle()  # noqa: E741
HOURS = {8: "breakfast", 13: "lunch", 17: "snack", 20: "dinner", 1: "night"}
SKIES = (None, ("rain", 24), ("hot", 38), ("cool", 12), ("", 27))
every_city = pytest.mark.parametrize("city", sorted(CITY_CENTRES))


def at(hour: int, minute: int = 10) -> datetime:
    return datetime(2026, 12, 28, hour, minute, tzinfo=INDIA_TZ).astimezone(UTC)


class SetWeather:
    """The weather somebody set, for every city."""

    def __init__(self) -> None:
        self.sky: tuple[str, int] | None = None
        self.asked: list[str] = []

    async def at(self, city: str) -> Sky | None:
        self.asked.append(city)
        return Sky(self.sky[0], city, self.sky[1]) if self.sky else None


class Page:
    def __init__(self, client: TestClient, weather: Any, clock: ManualClock, engine: Engine) -> None:
        self.http, self.weather, self.clock, self.engine = client, weather, clock, engine
        self.sql: list[str] = []
        event.listen(client.app.state.engine, "before_cursor_execute", lambda *a: self.sql.append(a[2]))  # type: ignore[attr-defined]

    def person(self, **profile: Any) -> dict[str, str]:
        asked = {"diet": "nonveg", "allergens": [], "city": "Bengaluru", "budget": 500} | profile
        return auth(eval_token(self.http, **asked))

    def look(self, who: dict[str, str], hour: int = 13, sky: tuple[str, int] | None = None) -> dict[str, Any]:
        self.clock._now, self.weather.sky = at(hour), sky
        r = self.http.get("/api/me/right-now", headers=who)
        assert r.status_code == 200, r.text
        return r.json()  # type: ignore[no-any-return]

    def add(self, who: dict[str, str], dish: str, **more: Any) -> dict[str, Any]:
        r = self.http.post("/api/cart/items", headers=who, json={"dish_id": dish, **more})
        assert r.status_code == 200, r.text
        return r.json()  # type: ignore[no-any-return]


@pytest.fixture
def page(client: TestClient, settings: Settings, engine: Engine) -> Iterator[Page]:
    weather, clock = SetWeather(), ManualClock()
    app = create_app(settings, clock=clock, weather=weather)  # type: ignore[arg-type]
    with TestClient(app) as c:
        yield Page(c, weather, clock, engine)


def allowed(city: str, diet: str = "nonveg", avoid: Any = (), budget: int = 500) -> set[str]:
    return {
        i
        for i, d in O.dishes.items()
        if (r := O.restaurants[d["restaurant_id"]])["city"] == city
        and r["is_open"]
        and d["price"] <= budget
        and not O.unsafe_because(i, [diet], set(avoid))
    }


def base(name: str) -> str:
    return name.split(" (")[0] if not name.startswith("Veg Thali (Coastal)") else "Veg Thali (Coastal)"


def kitchen(d: dict[str, Any]) -> str:
    return str(O.restaurants[O.dishes[d["id"]]["restaurant_id"]]["cuisine"])


def ids(answer: dict[str, Any]) -> list[str]:
    return [d["id"] for d in answer["dishes"]]


# ================================================================ what may be suggested


@every_city
def test_every_hour_and_weather_offers_only_what_this_person_can_order_here(page: Page, city: str) -> None:
    for diet in ("veg", "jain", "eggetarian", "nonveg"):
        may = allowed(city, diet)
        who = page.person(city=city, diet=diet)
        for hour, part in HOURS.items():
            for sky in SKIES:
                a = page.look(who, hour, sky)
                got = ids(a)
                assert set(got) <= may, (city, diet, part, sky)
                assert (a["city"], a["part"], a["joins"], a["within"]) == (city, part, None, 500)
                assert len(got) == 0 or FEWEST <= len(got) <= MOST
                assert len({base(d["name"]) for d in a["dishes"]}) == len(got), "the same dish twice"
                for d in a["dishes"]:
                    raw = O.dishes[d["id"]]
                    assert (d["name"], d["price"], d["kitchen"]) == (raw["name"], raw["price"], kitchen(d))
                    assert d["restaurant_name"] == O.restaurants[raw["restaurant_id"]]["name"]
                    if d["suits"] == "weather":
                        assert sky and sky[0]
                        assert raw["spice_level"] <= 1 if sky[0] == "hot" else True
                    if d["suits"] == "hour":
                        assert d["kitchen"] in SUITS_HOUR[part]
                if sky and got:
                    assert a["weather"] == {"kind": sky[0] or None, "feels": sky[1], "source": "open-meteo"}
                else:
                    assert a["weather"] is None
        if diet != "jain":
            assert all(ids(page.look(who, h)) for h in HOURS), (
                "somebody without allergies always sees something"
            )


@pytest.mark.parametrize(
    "allergen", ["dairy", "gluten", "soy", "peanut", "tree_nut", "egg", "shellfish", "fish"]
)
def test_no_weather_brings_back_what_an_allergy_forbids(page: Page, allergen: str) -> None:
    for city in sorted(CITY_CENTRES):
        may = allowed(city, avoid={allergen}, budget=300)
        who = page.person(city=city, allergens=[allergen], budget=300)
        for hour in HOURS:
            for sky in SKIES[:4]:
                assert set(ids(page.look(who, hour, sky))) <= may, (city, allergen, hour, sky)


def test_synonyms_and_a_tiny_budget(page: Page) -> None:
    who = page.person(allergens=["groundnut", "prawns"], budget=100)
    may = allowed("Bengaluru", avoid={"peanut", "shellfish"}, budget=100)
    for hour in HOURS:
        assert set(ids(page.look(who, hour, ("rain", 24)))) <= may
    a = page.look(page.person(budget=1), 13, ("rain", 24))
    assert (a["dishes"], a["weather"]) == ([], None)  # nothing fits: nothing is said, and nothing is relaxed
    assert page.weather.asked and page.weather.asked.count("Bengaluru") == len(HOURS)  # not for an empty row


@pytest.mark.anyio
async def test_what_was_said_in_a_chat_and_somebody_who_eats_along_count_here_too(
    server: Server, clock: ManualClock, switch: Switch
) -> None:
    switch.brain = brain()

    async def seen(u: Any) -> set[str]:
        found: set[str] = set()
        for hour in HOURS:
            clock._now = at(hour)
            found |= {a for d in (await button(u, "GET", "me/right-now"))["dishes"] for a in d["allergens"]}
        return found

    async with user(server, diet="nonveg", default_budget=2000) as u:
        assert "peanut" in await seen(u)
        await told(u)  # "My son is allergic to peanuts", and a yes
        assert "peanut" not in await seen(u)
        await button(u, "DELETE", "chat/restrictions?all=true")
        assert "peanut" in await seen(u)


# ================================================================ the cart


def test_with_a_cart_only_its_own_restaurant_and_only_what_the_money_left_allows(page: Page) -> None:
    who = page.person()
    first = page.look(who, 20, ("rain", 24))["dishes"][0]
    before = page.add(who, first["id"])
    page.weather.asked.clear()
    a = page.look(who, 20, ("rain", 24))
    place = O.dishes[first["id"]]["restaurant_id"]
    left = 500 - first["price"]
    assert (a["joins"], a["within"], a["weather"]) == (O.restaurants[place]["name"], left, None)
    assert page.weather.asked == []  # the weather can't change which restaurant it is
    for d in a["dishes"]:
        raw = O.dishes[d["id"]]
        assert raw["restaurant_id"] == place and raw["price"] <= left
        assert base(raw["name"]) != base(first["name"]), "it is in the cart already"
    after = page.http.get("/api/cart", headers=who).json()
    assert after["version"] == before["version"] and len(after["items"]) == 1
    page.add(who, first["id"], quantity=int(500 / first["price"]))  # nothing is left of the budget
    assert page.look(who, 20)["dishes"] == []


def test_limits_somebody_stated_hold_here_as_well(page: Page) -> None:
    who = page.person()
    mild = [i for i in allowed("Bengaluru", "veg", {"gluten"}, 199) if O.dishes[i]["spice_level"] <= 1]
    some = min(mild, key=lambda i: (O.eta([i], *CITY_CENTRES["Bengaluru"]), i))
    limits = {"max_total": 200, "max_total_exclusive": True, "max_spice": 1, "max_eta_minutes": 45}
    v = page.add(who, some, constraints={**limits, "avoid_allergens": ["gluten"], "diet": "veg"})
    r = page.http.delete(f"/api/cart/items/{some}?expected_version={v['version']}", headers=who)
    assert r.status_code == 200 and r.json()["constraints"]["max_total"] == 200
    for hour in HOURS:
        a = page.look(who, hour, ("rain", 24))
        assert (a["joins"], a["within"]) == (None, 199)
        assert set(ids(a)) <= allowed("Bengaluru", "veg", {"gluten"}, 199)
        assert all(d["spice_level"] <= 1 and d["eta_minutes"] <= 45 for d in a["dishes"])


# ================================================================ what comes first


@every_city
def test_the_weather_sorts_within_the_hour_and_only_where_it_can(page: Page, city: str) -> None:
    who = page.person(city=city, diet="veg")
    open_here = {O.restaurants[O.dishes[i]["restaurant_id"]]["cuisine"] for i in allowed(city, "veg")}
    for hour, part in HOURS.items():
        fits_hour = {k for k in SUITS_HOUR.get(part, ()) if k in open_here}
        plain = page.look(who, hour)
        if fits_hour:
            assert plain["dishes"][0]["kitchen"] in fits_hour and plain["dishes"][0]["suits"] == "hour"
        hot = page.look(who, hour, ("hot", 38))["dishes"]
        assert hot[0]["spice_level"] <= 1 and hot[0]["suits"] == "weather", (city, part)
        for kind, kitchens in (
            ("rain", {"Street Food", "North Indian"}),
            ("cool", {"North Indian", "Biryani"}),
        ):
            a = page.look(who, hour, (kind, 24 if kind == "rain" else 12))["dishes"]
            can = kitchens & open_here & (fits_hour or open_here)
            assert (a[0]["suits"] == "weather") == bool(can), (city, part, kind)
            if not can:  # then it changes nothing, and says so by calling nothing suited
                assert [d["id"] for d in a] == ids(plain) and all(d["suits"] != "weather" for d in a)


def test_a_rainy_morning_is_not_a_rainy_evening(page: Page) -> None:
    who = page.person(city="Delhi", diet="veg")
    morning, evening = page.look(who, 8, ("rain", 20)), page.look(who, 20, ("rain", 20))
    assert morning["dishes"][0]["kitchen"] == "Street Food"
    assert evening["dishes"][0]["kitchen"] == "North Indian"


@every_city
def test_nothing_that_goes_beside_a_meal_is_offered_as_one(page: Page, city: str) -> None:
    beside = {"Jeera Rice", "Medu Vada", "Pani Puri", "Bhel Puri", "Sprouts Chaat", "Peanut Chikki"}
    for diet in ("veg", "jain"):
        who = page.person(city=city, diet=diet)
        for hour, part in HOURS.items():
            names = {base(d["name"]) for d in page.look(who, hour, ("rain", 24))["dishes"]}
            assert "Jeera Rice" not in names
            assert part in ("breakfast", "snack") or not names & beside, (city, diet, part)


@pytest.mark.anyio
async def test_what_they_had_lately_comes_last(server: Server, clock: ManualClock) -> None:
    async with user(server, default_budget=500) as u:
        clock._now = at(20)
        fresh = (await button(u, "GET", "me/right-now"))["dishes"]
        had(server, clock, u, {fresh[0]["id"]: 1}, 2)
        clock._now = at(20)
        again = (await button(u, "GET", "me/right-now"))["dishes"]
        assert again[0]["id"] != fresh[0]["id"]
        assert base(again[0]["name"]) != base(fresh[0]["name"])


# ================================================================ time


@pytest.mark.parametrize(
    ("hour", "minute", "part", "ends"),
    [
        (4, 59, "night", (5, 0)), (5, 0, "breakfast", (5, 30)), (10, 45, "breakfast", (11, 0)),
        (15, 59, "lunch", (16, 0)), (18, 40, "snack", (19, 0)), (22, 50, "dinner", (23, 0)),
        (23, 0, "night", (23, 30)), (23, 50, "night", (0, 20)), (0, 0, "night", (0, 30)),
    ],
)  # fmt: skip
def test_the_hour_is_india_and_an_answer_ends_with_it(
    hour: int, minute: int, part: str, ends: tuple[int, int]
) -> None:
    a = arrange(Found("Pune", 500, (), {}), None, at(hour, minute))
    until = a.until.astimezone(INDIA_TZ)
    assert (a.part, (until.hour, until.minute)) == (part, ends)
    assert timedelta() < a.until - at(hour, minute) <= timedelta(minutes=30)


# ================================================================ the weather service, accounts, queries


@pytest.mark.parametrize(
    "answer",
    [ConnectionError("x"), {}, {"current": None}, {"current": {"apparent_temperature": 412}}, "slow", None],
)
def test_without_a_weather_the_hour_is_enough(
    client: TestClient, settings: Settings, engine: Engine, answer: Any
) -> None:
    """Also while the service hangs: nobody else waits for a place or a connection because of it."""
    free: list[Any] = []

    async def ask(lat: float, lng: float) -> dict[str, Any]:
        free.append((app.state.line.free, app.state.engine.pool.checkedout()))
        if answer == "slow":
            await asyncio.sleep(5)
        if isinstance(answer, Exception):
            raise answer
        return answer  # type: ignore[no-any-return]

    weather = Weather(ask, patience_s=0.1) if answer is not None else None
    app = create_app(settings, clock=ManualClock(at(13)), weather=weather)
    with TestClient(app) as c:
        who = auth(eval_token(c, diet="veg", allergens=[], city="Pune", budget=500))
        for _ in range(2):
            a = c.get("/api/me/right-now", headers=who).json()
            assert a["weather"] is None and a["part"] == "lunch" and len(a["dishes"]) >= FEWEST
        assert free == ([(PLACES, 0)] if weather else [])  # asked once, with everything given back


def test_it_needs_a_person_and_tells_two_apart(page: Page) -> None:
    assert page.http.get("/api/me/right-now").status_code == 401
    assert page.http.get("/api/me/right-now", headers=auth("nonsense")).status_code == 401
    one, two = page.person(city="Pune", diet="veg"), page.person(city="Chennai")
    assert [page.look(w)["city"] for w in (one, two, one)] == ["Pune", "Chennai", "Pune"]


def test_it_only_reads_and_asks_little(page: Page) -> None:
    who = page.person()
    page.look(who)
    page.sql.clear()
    page.look(who, 13, ("rain", 24))
    assert len(page.sql) <= 6, page.sql
    assert not [q for q in page.sql if not q.lstrip().upper().startswith("SELECT")]


def test_without_an_address_it_says_so_like_every_search(page: Page, engine: Engine) -> None:
    who = page.person()
    with engine.begin() as c:
        c.execute(text("UPDATE addresses SET is_default = false"))
    r = page.http.get("/api/me/right-now", headers=who)
    assert (r.status_code, r.json()["error"]["code"]) == (409, "NO_DELIVERY_ADDRESS")
