"""What `app.genie.reading` takes from the user's own words. Pure: no database, no model."""

import pytest

from app.genie import reading as rd


@pytest.mark.parametrize(
    ("text", "found"),
    [
        ("something less spicy", ("less_spicy",)),
        ("a milder one", ("less_spicy",)),
        ("thoda kam teekha", ("less_spicy",)),
        ("isse sasta kuch", ("cheaper",)),
        ("less expensive please", ("cheaper",)),
        ("something that comes sooner", ("faster",)),
        ("jaldi aane wala kuch", ("faster",)),
        ("cheaper and less spicy", ("less_spicy", "cheaper")),
        ("cheaper than 300", ()),  # a limit, not a comparison
        ("a spicy one", ()),
        ("something healthier", ()),
    ],
)
def test_comparisons(text: str, found: tuple[str, ...]) -> None:
    assert rd.comparisons(text) == found


def test_a_plain_adjective_compares_only_in_a_swap() -> None:
    assert rd.comparisons("something mild") == ()
    assert rd.comparisons("something mild", swapping=True) == ("less_spicy",)
    assert rd.unsupported_comparison("swap it for something healthier") == "healthier"


@pytest.mark.parametrize(
    ("text", "money"),
    [
        ("under 300", [(300, True)]),
        ("up to ₹1,500", [(1500, False)]),
        ("300 ke andar", [(300, False)]),
        ("250 se kam", [(250, True)]),
        ("budget is 400", [(400, False)]),
        ("arrives within 40 minutes", []),
        ("under 45 min and under 200", [(200, True)]),
        ("10 idlis", []),
    ],
)
def test_money_limits(text: str, money: list[tuple[int, bool]]) -> None:
    assert [(m.amount, m.exclusive) for m in rd.money_limits(text)] == money


@pytest.mark.parametrize(
    ("text", "minutes"),
    [("in 30 minutes", 30), ("under 45 min", 44), ("half an hour", 30), ("20 minute mein", 20),
     ("ordered 20 minutes ago", None), ("under 300", None)],
)  # fmt: skip
def test_delivery_time(text: str, minutes: int | None) -> None:
    assert rd.eta_limit(text) == minutes


@pytest.mark.parametrize(
    ("text", "diet"),
    [("I am vegetarian", "veg"), ("jain khana", "jain"), ("sirf veg khana", "veg"), ("a veg thali", None),
     ("non-veg chalega", "nonveg"), ("I'm not vegetarian", None), ("eggetarian here", "eggetarian")],
)  # fmt: skip
def test_diet(text: str, diet: str | None) -> None:
    assert rd.diet(text) == diet


@pytest.mark.parametrize(
    ("text", "spice"),
    [("something spicy", "spicy"), ("not too spicy", "less_spicy"), ("not spicy", "mild"),
     ("zyada teekha nahi", "less_spicy"), ("very spicy", "more_spicy"), ("a masala dosa", None)],
)  # fmt: skip
def test_spice_and_its_negations(text: str, spice: str | None) -> None:
    assert rd.spice(text) == spice


@pytest.mark.parametrize(
    ("text", "dish", "n"),
    [("10 paneer rolls", "paneer roll", 10), ("teen idli bhej do", "idli", 3), 
     ("paneer roll x2", "paneer roll", 2),
     ("paneer roll for two", "paneer roll", 2), ("half dozen rolls", "roll", 6), ("de do idli", "idli", None),
     ("a couple of rolls", "roll", 2), ("rolls under 300", "roll", None)],
)  # fmt: skip
def test_quantities(text: str, dish: str, n: int | None) -> None:
    assert rd.quantity_for(text, dish) == n


@pytest.mark.parametrize(
    ("text", "old", "new"),
    [
        ("swap it for something milder", "it", "something milder"),
        ("replace the roll with idli", "the roll", "idli"),
        ("isko kisi kam teekhe dish se badal do", "isko", "kisi kam teekhe dish"),
        ("roll ki jagah idli de do", "roll", "idli"),
        ("iski jagah kuch sasta de do", "iski", "kuch sasta"),
        ("idli instead of the roll", "the roll", "idli"),
    ],
)
def test_swaps(text: str, old: str, new: str) -> None:
    s = rd.swap(text)
    assert s is not None and (s.old, s.new) == (old, new)


def test_changing_a_count_is_not_a_swap_and_pointers_are_not_dishes() -> None:
    assert rd.swap("change it to three") is None
    for pointer in ("it", "isko", "usko", "that", "this one"):
        assert rd.dish_words(pointer) == "", pointer
    assert rd.dish_words("something that arrives faster") == ""  # generalisation run 1: read as "arrive"
    assert rd.dish_words("a less spicy dosa") == "dosa"


def test_browsing_is_not_buying() -> None:
    assert rd.browsing("show me some rolls") and rd.browsing("rolls dikhao")
    assert not rd.browsing("get me a roll") and rd.buying("get me a roll")


def test_qualities_no_menu_records() -> None:
    assert rd.unfilterable("a light lunch") == "light" and rd.unfilterable("a mild lunch") is None


# ---------------------------------------------------------------- another restaurant


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("a raita from another restaurant", True),
        ("get it from somewhere else", True),
        ("I don't like this one, get a raita from another place", True),
        ("raita, but not from here", True),
        ("dusre restaurant se ek raita", True),
        ("ek raita kahin aur se", True),
        ("a raita, not from another restaurant please", False),
        ("don't switch restaurants, just add a raita", False),
        ("kisi aur restaurant se nahi", False),
        ("if they don't have raita, try another restaurant", False),
        ("another raita please", False),
        ("add a different dessert", False),
        ("ek aur raita", False),
    ],
)
def test_elsewhere_is_read_from_the_users_words(text: str, expected: bool) -> None:
    assert rd.elsewhere(text) is expected


def test_words_that_only_point_at_a_restaurant_are_not_its_name() -> None:
    for x in ("another restaurant", "the same place", "here", "kisi aur restaurant", "this restaurant"):
        assert rd.no_place_name(x), x
    for x in ("Spice House 64", "The Dosa Place 9", "Kitchen Junction 3", "Another Kitchen 12"):
        assert not rd.no_place_name(x), x
