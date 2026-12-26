"""What counts as a habit (app/domain/habits.py) and how messages about earlier orders are read
(app/genie/usual.py). Pure: no database, no model."""

from datetime import UTC, datetime, timedelta

import pytest

from app.domain.habits import DAYS, OFTEN, RECENT, Line, PastOrder, habits
from app.genie import usual
from app.genie.again import Taste
from app.genie.suggest import Dish, part_of_day

NOW = datetime(2026, 12, 26, 12, 0, tzinfo=UTC)


def order(dishes: dict[str, int], *, ago: float, place: str = "A", cuisine: str = "South Indian",
          status: str = "DELIVERED", price: int = 100) -> PastOrder:  # fmt: skip
    """`dishes`: {"dosa": 2} is two of the dish whose id and kind are "dosa"; "dosa/large" is another size."""
    lines = tuple(Line(d, d, d.split("/")[0], n, price) for d, n in dishes.items())
    return PastOrder(NOW - timedelta(days=ago), place, f"Place {place}", cuisine,
                     sum(x.price * x.quantity for x in lines), status, lines)  # fmt: skip


def test_nothing_is_known_about_somebody_new() -> None:
    h = habits([], NOW)
    assert (h.delivered, h.last, h.usual, h.dish, h.favourite, h.spend) == (0, None, (), (), None, None)


@pytest.mark.parametrize("n", [1, OFTEN - 1])
def test_a_few_orders_are_no_habit(n: int) -> None:
    h = habits([order({"dosa": 1}, ago=i + 1) for i in range(n)], NOW)
    assert h.last is not None and h.delivered == n
    assert not (h.usual or h.dish or h.favourite or h.spend)


def test_the_same_dishes_three_times_are_the_usual() -> None:
    baskets = ({"dosa": 1, "idli": 2}, {"rice": 1}, {"idli": 2, "dosa": 1}, {"dosa": 1, "idli": 1})
    orders = [order(b, ago=i) for i, b in enumerate(baskets, 1)]
    (u,) = habits(orders, NOW).usual
    assert (u.times, u.of) == (3, 4)
    assert {x.dish_id: x.quantity for x in u.order.lines} == {
        "dosa": 1,
        "idli": 2,
    }  # the most frequent amounts


def test_equal_amounts_are_settled_by_the_latest() -> None:
    orders = [order({"dosa": n}, ago=i) for i, n in ((1, 3), (2, 2), (3, 1))]
    assert habits(orders, NOW).usual[0].order.lines[0].quantity == 3


def test_the_same_dish_from_another_restaurant_is_another_order() -> None:
    orders = [order({"dosa": 1}, ago=i, place=p) for i, p in ((1, "A"), (2, "B"), (3, "A"))]
    h = habits(orders, NOW)
    assert not h.usual
    assert [(d.times, d.order.restaurant_id) for d in h.dish] == [(3, "A")]  # but a dish they often have


def test_two_orders_equally_often_are_a_tie() -> None:
    orders = [order({d: 1}, ago=i) for i, d in enumerate(("dosa", "idli") * 3, 1)]
    assert [u.order.lines[0].kind for u in habits(orders, NOW).usual] == ["dosa", "idli"]


def test_sizes_count_as_one_dish_and_the_size_taken_most_is_named() -> None:
    orders = [
        order({"dosa/large": 1, "tea": 1}, ago=1),
        order({"dosa": 1}, ago=2),
        order({"dosa": 1, "rice": 1}, ago=3),
    ]
    h = habits(orders, NOW)
    assert not h.usual and [d.order.lines[0].dish_id for d in h.dish] == ["dosa"]
    assert h.dish[0].order.total == 100  # the dish alone, not the order it came in


def test_cancelled_and_running_orders_are_no_habit() -> None:
    orders = [order({"dosa": 1}, ago=1, status="CANCELLED"), order({"dosa": 1}, ago=0, status="PREPARING"),
              order({"dosa": 1}, ago=2), order({"dosa": 1}, ago=3)]  # fmt: skip
    h = habits(orders, NOW)
    assert h.delivered == 2 and not h.usual
    assert h.last is not None and h.last.status == "PREPARING"  # the last one that was not cancelled
    assert habits([orders[0]], NOW).last is None


def test_old_and_too_many_orders_do_not_count() -> None:
    old = [order({"dosa": 1}, ago=DAYS + i) for i in range(1, 5)]
    assert habits(old, NOW).delivered == 0 and habits(old, NOW).last is not None
    many = [order({"rice": 1}, ago=i) for i in range(1, RECENT + 1)] + [order({"dosa": 1}, ago=50)] * 30
    assert habits(many, NOW).usual[0].order.lines[0].kind == "rice"


def test_a_favourite_kind_of_food_needs_a_lead() -> None:
    south = [order({f"s{i}": 1}, ago=i) for i in range(1, 4)]
    north = [order({f"n{i}": 1}, ago=i + 5, cuisine="North Indian") for i in range(1, 4)]
    assert habits([*south, north[0]], NOW).favourite == ("South Indian", 3)
    assert habits([*south, *north], NOW).favourite is None  # level: neither is the favourite
    assert dict(habits([*south, *north], NOW).kitchens) == {"South Indian": 3, "North Indian": 3}


def test_typical_spend_is_only_said_of_similar_totals() -> None:
    def spent(*prices: int) -> int | None:
        return habits([order({"dosa": 1}, ago=i, price=p) for i, p in enumerate(prices, 1)], NOW).spend

    assert spent(290, 310, 304) == 300
    assert spent(290, 310, 304, 900) == 310  # one feast changes nothing
    assert spent(100, 500, 1500) is None


# ---------------------------------------------------------------- reading


@pytest.mark.parametrize(
    ("text", "what", "wanted"),
    [
        ("Order my usual", "usual", True),
        ("the usual, please", "usual", True),
        ("Get me what I usually have", "usual", True),
        ("hamesha wala order kar do", "usual", True),
        ("could you place my usual order", "usual", True),
        ("Can I get my usual?", "usual", True),
        ("Repeat my last order from Dosa Corner", "last", True),
        ("get me the same as last time", "last", True),
        ("order the same again", "last", True),
        ("can you repeat my last order?", "last", True),
        ("wahi phir se mangwa do", "last", True),
        ("usual laga do", "usual", True),
        # Named, not asked for: it may be a question, and then nothing goes into the cart.
        ("My last order", "last", False),
        ("Previous order", "last", False),
        ("My usual", "usual", False),
        ("The usual place", "usual", False),
        ("order from the usual place", "usual", False),
        ("That restaurant again", "last", False),
        ("usi restaurant se", "last", False),
        ("Last time wala", "last", False),
        ("Same as last time", "last", False),
        ("my last order again", "last", False),
        ("Wahi jo main hamesha khata hoon", "usual", False),
        ("Mera usual kya hai?", "usual", False),
        ("repeat my last order?", "last", False),
        ("should I repeat my last order", "last", False),
        ("I might repeat my last order", "last", False),
        ("get my last order", "last", False),
        ("mujhe pichla order do", "last", False),
        ("What do I normally order?", "usual", False),
        ("What's my usual?", "usual", False),
        ("Mera usual dikhao", "usual", False),
        ("main aksar kya khata hoon?", "usual", False),
        ("I'd love my usual", "usual", False),  # liking is no request, as everywhere
        ("I might go for my usual", "usual", False),
        ("Repeat my last order", "last", True),
        ("Pichli baar wala order kar do", "last", True),
        ("same again please", "last", True),
        ("mera pichla order repeat karo", "last", True),
        ("what did I order last time?", "last", False),
        ("show me my last order", "last", False),
        ("Anything similar to my last order?", "similar", False),
        ("pichle order jaisa kuch dikhao", "similar", False),
        ("something I haven't tried yet", "new", False),
        ("kuch aisa jo maine pehle nahi khaya", "new", False),
        ("anything but my usual", "new", False),
        ("usual se kuch alag", "new", False),
    ],
)  # fmt: skip
def test_messages_about_earlier_orders(text: str, what: str, wanted: bool) -> None:
    got = usual.read(text)
    assert got is not None and (got.what, got.wanted) == (what, wanted)


def test_the_restaurant_and_a_limit_are_understood_with_it() -> None:
    for text in ("order my usual from Dosa Corner please", "Dosa Corner se mera usual mangwa do"):
        got = usual.read(text)
        assert got == usual.Recall("usual", True, "dosa corner"), text
    assert usual.read("order my usual under 300") == usual.Recall("usual", True)


@pytest.mark.parametrize(
    "text",
    [
        "cancel my last order", "where is my last order", "my last order was cold", "the last one", "regular",
        "masala dosa regular", "what is the usual delivery time", "I always order the second one",
        "something new", "I usually eat at 9", "one masala dosa", "last mein kuch meetha",
        "my friend says 'order my usual'",
    ],
)  # fmt: skip
def test_what_only_sounds_like_it_is_left_alone(text: str) -> None:
    assert usual.read(text) is None and usual.mentions(text) is None


@pytest.mark.parametrize(
    "text", ["my usual with extra cheese", "two of my usual", "my last order was great, now I want biryani"]
)
def test_one_word_more_and_the_model_reads_it(text: str) -> None:
    """The rest of the message counts. What is mentioned beside it is never a wish to have it added."""
    assert usual.read(text) is None
    got = usual.mentions(text)
    assert got is not None and not got.wanted


def test_a_refusal_is_no_mention() -> None:
    assert usual.mentions("don't order my usual") is None


@pytest.mark.parametrize(
    "text",
    ["the same place, but without onions", "same restaurant, but a dessert", "usi jagah se kuch meetha"],
)
def test_the_same_place_with_a_wish_is_the_one_they_talk_about(text: str) -> None:
    assert usual.read(text) is None and usual.mentions(text) is None


def test_the_words_are_no_dish() -> None:
    assert all(usual.named(x) for x in ("usual", "my usual", "last order", "the usual order"))
    assert not any(usual.named(x) for x in ("masala dosa", "regular dosa", "biryani"))


# ---------------------------------------------------------------- what a suggestion leans on


def dish(name: str, kitchen: str, price: int = 200) -> Dish:
    return Dish(name, name, price, 30, 1, 4.0, kitchen, f"place of {name}", 4.0)


def test_a_favourite_goes_first_and_what_they_just_had_last() -> None:
    found = [
        dish("dal", "North Indian"),
        dish("dosa", "South Indian"),
        dish("vada", "South Indian"),
        dish("rice", "Biryani", 900),
    ]
    taste = Taste("South Indian", 3, 4, 300, frozenset({"dosa"}))
    assert [d.name for d in taste.order(found)] == ["vada", "dal", "rice", "dosa"]
    assert sorted(d.name for d in taste.order(found)) == sorted(d.name for d in found)  # nothing is hidden


def test_the_hour_names_a_meal_or_none() -> None:
    hours = {
        4: "",
        5: "breakfast",
        10: "breakfast",
        11: "lunch",
        15: "lunch",
        16: "snack",
        18: "snack",
        19: "dinner",
        22: "dinner",
        23: "",
    }
    assert {h: part_of_day(h) for h in hours} == hours
