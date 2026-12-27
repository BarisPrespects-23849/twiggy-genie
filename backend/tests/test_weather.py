"""Weather for open suggestions: the rules, the lookup and whole turns. Nothing here asks a real service: the
answers are made up in the shape Open-Meteo documents.

Dataset names appear here as test data only."""

import asyncio
from collections.abc import Iterator
from datetime import timedelta
from typing import Any

import pytest

from app.chat.weather import AGAIN_S, FRESH_S, Weather, read
from app.core.clock import ManualClock
from app.core.config import Settings
from app.domain.constants import CITY_CENTRES
from app.genie import weather
from app.genie.suggest import SUITS_HOUR, Dish, part_of_day
from app.genie.weather import Sky
from tests.genie_state import cart_rows
from tests.test_chat import (  # noqa: F401 - fixtures
    Server,
    Switch,
    _clean,
    anyio_backend,
    clock,
    last,
    server,
    switch,
    user,
)
from tests.test_genie_agent import Brain, I
from tests.test_past_orders import DOSA, Chat, had

# ruff: noqa: F811 - the fixtures are imported

NOW = 1_800_000_000


def answer(feels: Any = 27.4, falling: Any = 0.0, code: Any = 2, at: Any = NOW - 600) -> dict[str, Any]:
    now = {"time": at, "interval": 900, "apparent_temperature": feels}
    return {"current": {**now, "precipitation": falling, "weather_code": code}}


# ================================================================ reading an answer


@pytest.mark.parametrize(
    ("given", "kind", "feels"),
    [
        (answer(), "", 27),
        (answer(falling=0.4, code=61), "rain", 27),
        (answer(falling=2, code=95, feels=36), "rain", 36),
        (answer(falling=0, code=61), "", 27),  # it has stopped
        (answer(falling=0.4, code=3), "", 27),
        (answer(feels=38.6), "hot", 39),
        (answer(feels=12), "cool", 12),
    ],
)
def test_an_answer_is_read_as_it_is(given: dict[str, Any], kind: str, feels: int) -> None:
    assert read("Pune", given, NOW) == Sky(kind, "Pune", feels)


@pytest.mark.parametrize(
    "given",
    [
        {}, {"current": None}, {"current": []}, {"error": True, "reason": "limit"},
        answer(feels=None), answer(feels="38"), answer(feels=True), answer(feels=float("nan")),
        answer(feels=412), answer(falling=-1), answer(falling=None), answer(code=None),
        answer(at=NOW - 3 * 3600), answer(at="2026-12-26T10:00"),
    ],
)  # fmt: skip
def test_an_answer_with_anything_missing_or_impossible_is_no_weather(given: dict[str, Any]) -> None:
    assert read("Pune", given, NOW) is None


# ================================================================ asking for it


class Service:
    """A stand-in for the weather service that counts how often it is asked, and with what."""

    def __init__(self, *answers: Any, wait: float = 0) -> None:
        self.answers, self.asked, self.wait = list(answers), [], wait  # type: ignore[var-annotated]
        self.time = 0.0
        self.weather = Weather(self, clock=lambda: self.time, now=lambda: NOW, patience_s=0.1)

    async def __call__(self, lat: float, lng: float) -> dict[str, Any]:
        self.asked.append((lat, lng))
        await asyncio.sleep(self.wait)
        given = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(given, Exception):
            raise given
        return given


async def _all_at_once(s: Service, city: str) -> list[Sky | None]:
    return await asyncio.gather(*(s.weather.at(city) for _ in range(8)))


def test_one_answer_serves_a_city_for_half_an_hour() -> None:
    async def go() -> None:
        s = Service(answer(feels=38), answer(feels=20), wait=0.01)
        assert {x.feels for x in await _all_at_once(s, "Pune") if x} == {38}
        assert s.asked == [CITY_CENTRES["Pune"]]  # the city's centre, and nobody's address
        s.time = FRESH_S - 1
        assert (await s.weather.at("Pune")).feels == 38  # type: ignore[union-attr]
        s.time = FRESH_S + 1
        assert (await s.weather.at("Pune")).feels == 20  # type: ignore[union-attr]
        await s.weather.at("Delhi")
        assert len(s.asked) == 3
        assert await s.weather.at("Atlantis") is None and len(s.asked) == 3

    asyncio.run(go())


@pytest.mark.parametrize("broken", [ConnectionError("x"), ValueError("not json"), {"error": True}])
def test_a_failure_is_quiet_and_not_repeated_at_once(broken: Any) -> None:
    async def go() -> None:
        s = Service(broken, answer(feels=38))
        assert await s.weather.at("Pune") is None and await s.weather.at("Pune") is None
        assert len(s.asked) == 1
        s.time = AGAIN_S + 1
        assert (await s.weather.at("Pune")).kind == "hot"  # type: ignore[union-attr]

    asyncio.run(go())


def test_a_slow_service_costs_no_more_than_the_patience_and_only_once() -> None:
    async def go() -> None:
        s = Service(answer(), wait=30)
        loop = asyncio.get_running_loop()
        start = loop.time()
        assert await _all_at_once(s, "Pune") == [None] * 8
        assert await s.weather.at("Pune") is None
        assert loop.time() - start < 1 and len(s.asked) <= 2

    asyncio.run(go())


def test_it_is_off_unless_somebody_turns_it_on() -> None:
    assert Settings.model_fields["weather_enabled"].default is False


# ================================================================ what it may change


def dish(kitchen: str, spice: int = 2) -> Dish:
    return Dish("x", "Dish", 100, 20, spice, 4.0, kitchen, "p", 4.0)


def test_the_weather_only_uses_what_the_catalogue_records() -> None:
    assert Sky("hot").suits(dish("Chinese", 1)) and not Sky("hot").suits(dish("Healthy", 3))
    assert Sky("cool").suits(dish("Biryani")) and not Sky("cool").suits(dish("Healthy"))
    assert not Sky("").suits(dish("Street Food"))
    # whatever the hour prefers, rain finds something in it
    assert all({"Street Food", "North Indian"} & set(kitchens) for kitchens in SUITS_HOUR.values())


@pytest.mark.parametrize(
    ("words", "kind"),
    [
        ("it's raining, surprise me", "rain"), ("baarish ho rahi hai, kuch bhi", "rain"),
        ("bahut garmi hai", "hot"), ("cold evening, what should I eat", "cool"),
        ("something hot", ""), ("chilli paneer", ""), ("a cold coffee", ""), ("chilled lassi", ""),
        ("it's not raining", ""), ("surprise me", ""),
    ],
)  # fmt: skip
def test_only_words_that_can_mean_nothing_else_are_weather(words: str, kind: str) -> None:
    assert weather.said(words) == kind


def test_feeling_under_the_weather_is_not_about_the_weather() -> None:
    assert not weather.for_the_weather("feeling under the weather, something gentle")
    assert weather.for_the_weather("what should I eat in this weather?")
    assert not weather.for_the_weather("will the weather be nice tomorrow?")


# ================================================================ whole turns


@pytest.fixture
def sky(server: Server) -> Iterator[Any]:
    """Sets the weather of the running app: `sky(answer(...))`, or an exception."""
    runner = server.app.state.runner

    def is_now(given: Any, wait: float = 0) -> Service:
        s = Service(given, wait=wait)
        runner.weather = s.weather
        return s

    yield is_now
    runner.weather = None


@pytest.fixture
def in_india(clock: ManualClock, hour: int) -> Iterator[None]:
    """It is this hour in India, whenever the tests run: what a kitchen is suggested for depends on it."""
    now = clock.now()
    clock.set((now + timedelta(hours=5.5)).replace(hour=hour, minute=30) - timedelta(hours=5.5))
    yield
    clock.set(now)


def first(ev: list[dict[str, Any]]) -> tuple[str, dict[str, Any]]:
    """The first option: the kitchen it comes from, and the dish."""
    one = last(ev, "results.comparison")["options"][0]["dish"]
    for r in last(ev, "results.restaurants")["restaurants"]:
        for d in r["dishes"]:
            if d["dish_id"] == one["dish_id"]:
                return r["cuisine"], d
    raise AssertionError("the first option is not among the results")


def source(ev: list[dict[str, Any]]) -> Any:
    return last(ev, "assistant.message").get("source")


@pytest.mark.anyio
@pytest.mark.usefixtures("in_india")
@pytest.mark.parametrize("hour", [2, 8, 13, 17, 20])  # night, breakfast, lunch, snack, dinner
@pytest.mark.parametrize(
    ("now", "said"),
    [
        (answer(falling=1, code=63), "It looks rainy in Bengaluru right now, so I started with"),
        (answer(feels=38), "It feels like 38°C in Bengaluru right now, so I started with a mild dish."),
        (answer(feels=14), "It feels like 14°C in Bengaluru right now, so I started with"),
    ],
)
async def test_an_open_request_follows_the_weather_and_says_so(
    server: Server, clock: ManualClock, sky: Any, now: dict[str, Any], said: str, hour: int
) -> None:
    s = sky(now)
    async with user(server, default_budget=1000) as u:
        reply, ev = await Chat(u).say("surprise me")
        kitchen, d = first(ev)
        kind = read("Bengaluru", now, NOW).kind  # type: ignore[union-attr]
        if kind == "cool" and (part := part_of_day(hour)) in ("breakfast", "snack"):
            # No kitchen of these hours is one for cold weather, and the hour counts for more.
            assert kitchen in SUITS_HOUR[part] and not {"North Indian", "Biryani"} & set(SUITS_HOUR[part])
            assert "°C" not in reply and source(ev) is None and len(s.asked) == 1
            return
        assert said in reply and source(ev) == "open-meteo"
        if kind == "hot":
            assert d["spice"] <= 1
        else:
            assert (
                kitchen
                in {"rain": {"Street Food", "North Indian"}, "cool": {"North Indian", "Biryani"}}[kind]
            )
        assert len(last(ev, "results.comparison")["options"]) == 3 and len(s.asked) == 1


@pytest.mark.anyio
@pytest.mark.parametrize("broken", [ConnectionError("x"), {"error": True}, answer(feels=None), "slow"])
async def test_without_an_answer_everything_goes_on_and_nothing_is_said(
    server: Server, clock: ManualClock, sky: Any, broken: Any
) -> None:
    async with user(server, default_budget=1000) as u:
        usual, ev = await Chat(u).say("surprise me")
        options = [o["dish"]["dish_id"] for o in last(ev, "results.comparison")["options"]]
        sky(answer(), wait=30) if broken == "slow" else sky(broken)
        reply, ev = await Chat(u).say("surprise me")
        assert reply == usual and source(ev) is None and "source" not in last(ev, "assistant.message")
        assert [o["dish"]["dish_id"] for o in last(ev, "results.comparison")["options"]] == options


@pytest.mark.anyio
async def test_mild_weather_is_not_worth_a_word(server: Server, clock: ManualClock, sky: Any) -> None:
    sky(answer())
    async with user(server, default_budget=1000) as u:
        reply, ev = await Chat(u).say("surprise me")
        assert "°C" not in reply and "rain" not in reply and source(ev) is None


@pytest.mark.anyio
async def test_what_is_asked_for_comes_before_the_weather(
    server: Server, clock: ManualClock, switch: Switch, sky: Any
) -> None:
    s = sky(answer(falling=1, code=63))
    switch.brain = Brain({
        "chinese food": I(intent="browse", cuisine="Chinese"),
        "gulab jamun": I(intent="browse", items=[{"dish": "gulab jamun"}]),
        "something spicy": I(intent="browse", spice="spicy"),
        "something light": I(intent="browse"),
    })  # fmt: skip
    async with user(server, default_budget=1000) as u:
        for words in (
            "chinese food",
            "gulab jamun",
            "something spicy",
            "something light",
        ):
            reply, ev = await Chat(u).say(words)
            assert "rainy" not in reply and source(ev) is None, words
        assert s.asked == [] and cart_rows(server.app.state.engine) == {}


@pytest.mark.anyio
async def test_the_weather_never_brings_back_what_a_person_must_not_have(
    server: Server, clock: ManualClock, switch: Switch, sky: Any
) -> None:
    sky(answer(falling=1, code=63))
    switch.brain = Brain({"something under 150": I(intent="browse", max_total=150, max_total_exclusive=True)})
    async with user(server, diet="jain", allergens=["dairy", "gluten"]) as u:
        reply, ev = await Chat(u).say("something under 150")
        dishes = [d for r in last(ev, "results.restaurants")["restaurants"] for d in r["dishes"]]
        assert dishes and all(d["price"] < 150 for d in dishes)
        for d in dishes:
            assert d["veg_type"] == "veg" and not {"dairy", "gluten"} & set(d["allergens"])


@pytest.mark.anyio
async def test_what_a_person_usually_has_and_the_hour_count_for_more(
    server: Server, clock: ManualClock, sky: Any
) -> None:
    sky(answer(falling=1, code=63))
    now = clock.now()
    async with user(server, default_budget=1000) as u, user(server, default_budget=1000) as new:
        had(server, clock, u, {DOSA: 1}, 9, 7, 5)
        reply, ev = await Chat(u).say("surprise me")
        assert first(ev)[0] == "South Indian" and "South Indian food in 3 of your last 3" in reply
        assert "rainy" not in reply and source(ev) is None  # one reason is enough
        clock.set(now.replace(hour=12, minute=0))  # half past five in India: snack time
        try:
            assert first((await Chat(new).say("surprise me"))[1])[0] == "Street Food"
        finally:
            clock.set(now)


@pytest.mark.anyio
async def test_what_the_person_says_about_the_weather_beats_the_service(
    server: Server, clock: ManualClock, switch: Switch, sky: Any
) -> None:
    s = sky(answer(feels=38))
    switch.brain = Brain({"it's raining, suggest something": I(intent="browse")})
    async with user(server, default_budget=1000) as u:
        reply, ev = await Chat(u).say("it's raining, suggest something")
        assert "For the rain I started with" in reply and first(ev)[0] in {"Street Food", "North Indian"}
        assert s.asked == [] and source(ev) is None and "°C" not in reply
        # A message that says more than the weather is read as before.
        more = "it's raining and I want something to munch on"
        switch.brain = Brain({more: I(intent="browse", wishes=["comfort"], kitchens=["Chinese"])})
        reply, ev = await Chat(u).say(more)
        assert first(ev)[0] == "Chinese" and "For the rain" not in reply


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("now", "said", "credit"),
    [
        (answer(feels=24.2), "like 24°C in Bengaluru right now; the weather didn't change", "open-meteo"),
        (ConnectionError("x"), "I can't see the weather right now", None),
    ],
)  # fmt: skip
async def test_who_asks_about_the_weather_gets_an_honest_answer(
    server: Server, clock: ManualClock, switch: Switch, sky: Any, now: Any, said: str, credit: str | None
) -> None:
    sky(now)
    # Even if a model has its own idea of what suits the weather.
    guess = I(intent="browse", wishes=["comfort"], kitchens=["Biryani"])
    switch.brain = Brain({"what goes with this weather?": guess})
    async with user(server, default_budget=1000) as u:
        reply, ev = await Chat(u).say("what goes with this weather?")
        assert said in reply and source(ev) == credit
