"""Pure cart rules: constraint merging, quantities, gates, fingerprint, references, replacements."""

import dataclasses

import pytest

from app.domain.cart import (
    CartConstraints,
    Line,
    cart_policy,
    fingerprint,
    quantity_problem,
    replacement_candidates,
    resolve_ref,
    spending_limit_problem,
    summarize,
)
from app.domain.discovery import DishRow, RestaurantRow, evaluate
from app.domain.policy import Shopper

HOME = (12.9716, 77.5946)


def shopper(diet: str = "veg", allergens: tuple[str, ...] = (), budget: int = 500) -> Shopper:
    return Shopper(diet, frozenset(allergens), frozenset(), budget, "Bengaluru", *HOME, "city_centre")


R = RestaurantRow(
    "R900",
    "Test Kitchen",
    "Bengaluru",
    "South Indian",
    "South Indian favourites in Bengaluru, cooked fresh.",
    4.2,
    2,
    "10:00-23:00",
    True,
    *HOME,
)


def dish(did: str, name: str, price: int = 200, spice: int = 2, **kw) -> DishRow:  # type: ignore[no-untyped-def]
    base = dict(
        id=did,
        restaurant_id="R900",
        name=name,
        base_name=name.split(" (")[0],
        variant=None,
        veg_type="veg",
        jain_friendly=False,
        spice_level=spice,
        allergens=(),
        price=price,
        prep_minutes=15,
        rating=4.0,
    )
    base.update(kw)
    return DishRow(**base)


def line(d: DishRow, qty: int = 1, pos: int = 1) -> Line:
    return Line(d, R, qty, pos)


# ---------------------------------------------------------------- constraints


def test_constraints_only_tighten() -> None:
    a = CartConstraints(diet="veg", allergens=frozenset({"peanut"}), max_total=500, max_spice=3)
    looser = CartConstraints(diet="nonveg", max_total=900, max_spice=5)
    merged, changes = a.tightened(looser)
    assert merged == a and changes == []
    stricter = CartConstraints(diet="jain", allergens=frozenset({"soy"}), max_total=400, max_eta_minutes=30)
    merged, changes = a.tightened(stricter)
    assert merged.diet == "jain" and merged.allergens == {"peanut", "soy"}
    assert merged.max_total == 400 and merged.max_eta_minutes == 30 and merged.max_spice == 3
    assert len(changes) == 4


def test_exclusive_limit_is_one_rupee_stricter() -> None:
    up_to = CartConstraints(max_total=700)
    under = CartConstraints(max_total=700, max_total_exclusive=True)
    assert (up_to.spending_cap, under.spending_cap) == (700, 699)
    assert up_to.limit_text == "up to ₹700" and under.limit_text == "under ₹700"
    assert up_to.tightened(under)[0] == under
    assert under.tightened(up_to)[0] == under
    same_cap = CartConstraints(max_total=699)
    assert under.tightened(same_cap) == (under, [])  # a tie keeps the existing wording
    assert spending_limit_problem(700, up_to, 100, 0, more=True) is None
    assert spending_limit_problem(700, under, 100, 0, more=True) is not None
    assert spending_limit_problem(699, under, 100, 0, more=True) is None


def test_empty_constraints_adopt_any_value() -> None:
    merged, changes = CartConstraints().tightened(CartConstraints(max_total=300))
    assert merged.max_total == 300 and changes == ["spending limit: up to ₹300"]
    assert CartConstraints().is_empty() and not merged.is_empty()


def test_constraints_feed_the_shared_policy() -> None:
    p = cart_policy(shopper("nonveg"), CartConstraints(diet="veg", allergens=frozenset({"soy"}), max_spice=1))
    assert p.diet == "veg" and "soy" in p.allergens and p.criteria.max_spice == 1


# ---------------------------------------------------------------- quantities and money


@pytest.mark.parametrize(
    ("q", "ok"), [(1, True), (20, True), (0, False), (21, False), (-3, False), (True, False)]
)
def test_quantity_bounds(q: int, ok: bool) -> None:
    assert (quantity_problem(q) is None) is ok


def test_spending_limit_is_inclusive_and_reports_what_fits() -> None:
    limit = CartConstraints(max_total=600)
    assert spending_limit_problem(600, limit, 200, 200, more=True) is None
    p = spending_limit_problem(601, limit, 200, 199, more=True)
    assert p is not None and p.detail["max_affordable_quantity"] == 0
    p = spending_limit_problem(1000, limit, 200, 400, more=True)
    assert p is not None and p.detail["max_affordable_quantity"] == 2 and "2 more" in p.message
    assert spending_limit_problem(10**6, CartConstraints(), 200, 0, more=True) is None


def test_totals_are_integer_sums_of_catalogue_prices() -> None:
    s = summarize(shopper(budget=10_000), CartConstraints(), [line(dish("D1", "Idli", 199), 3)], 4)
    assert s.spending.total == 597 and isinstance(s.spending.total, int)
    assert s.item_count == 3 and s.version == 4


def test_gates_are_independent_and_strict_boundaries() -> None:
    def gates(
        total_lines: list[Line], budget: int, max_total: int | None = None
    ) -> tuple[list[str], list[str]]:
        s = summarize(shopper(budget=budget), CartConstraints(max_total=max_total), total_lines, 1)
        return [p.code for p in s.blocking], [p.code for p in s.confirmations]

    two_k = [line(dish("D1", "Thali", 1000), 2)]
    assert gates(two_k, budget=2000) == ([], [])
    assert gates(two_k, budget=1999) == ([], ["OVER_BUDGET_CONFIRMATION_REQUIRED"])
    over = [line(dish("D1", "Thali", 1001), 2)]
    assert gates(over, budget=5000) == ([], ["HIGH_VALUE_CONFIRMATION_REQUIRED"])
    assert gates(over, budget=100) == (
        [],
        ["OVER_BUDGET_CONFIRMATION_REQUIRED", "HIGH_VALUE_CONFIRMATION_REQUIRED"],
    )
    assert gates(over, budget=5000, max_total=2000)[0] == ["SPENDING_LIMIT_EXCEEDED"]
    assert gates([], budget=500) == (["CART_EMPTY"], [])


def test_unsafe_lines_block_checkout_and_are_never_dropped() -> None:
    lines = [line(dish("D1", "Chicken Fry", veg_type="nonveg")), line(dish("D2", "Idli"), pos=2)]
    s = summarize(shopper("veg"), CartConstraints(), lines, 1)
    assert [i.dish.id for i in s.items] == ["D1", "D2"]
    assert [p.code for p in s.blocking] == ["DIET_CONFLICT"]
    assert s.blocking[0].detail["dish_id"] == "D1"
    assert not s.ready_for_checkout


def test_eta_is_slowest_prep_plus_travel() -> None:
    lines = [line(dish("D1", "Idli", prep_minutes=10)), line(dish("D2", "Dosa", prep_minutes=25), pos=2)]
    assert summarize(shopper(), CartConstraints(), lines, 1).eta_minutes == 25  # zero distance


# ---------------------------------------------------------------- fingerprint


def test_fingerprint_moves_with_everything_checkout_depends_on() -> None:
    base_lines = [line(dish("D1", "Idli", 200), 2)]
    s0 = shopper()
    p0 = cart_policy(s0, CartConstraints())

    none = CartConstraints()

    def fp(s: Shopper = s0, c: CartConstraints = none, lines: list[Line] = base_lines) -> str:
        return fingerprint(s, cart_policy(s, c), c, lines, sum(ln.total for ln in lines))

    reference = fingerprint(s0, p0, CartConstraints(), base_lines, 400)
    assert fp() == reference  # deterministic
    variants = [
        fp(lines=[line(dish("D1", "Idli", 200), 3)]),
        fp(lines=[line(dish("D1", "Idli", 201), 2)]),
        fp(s=shopper("jain")),
        fp(s=shopper(allergens=("soy",))),
        fp(s=shopper(budget=501)),
        fp(s=dataclasses.replace(s0, lat=s0.lat + 0.01)),
        fp(c=CartConstraints(max_total=1000)),
    ]
    assert len({reference, *variants}) == len(variants) + 1
    # Line order does not matter; only content does.
    two = [line(dish("D1", "Idli"), 1, 1), line(dish("D2", "Vada"), 1, 2)]
    assert fp(lines=two) == fp(lines=list(reversed(two)))


# ---------------------------------------------------------------- references


def test_last_means_highest_position() -> None:
    lines = [
        line(dish("D1", "Idli"), pos=3),
        line(dish("D2", "Vada"), pos=7),
        line(dish("D3", "Dosa"), pos=5),
    ]
    assert resolve_ref(lines, "last").dish.id == "D2"  # type: ignore[union-attr]
    assert resolve_ref(lines, " LAST ").dish.id == "D2"  # type: ignore[union-attr]
    assert resolve_ref(lines, "d3").dish.id == "D3"  # type: ignore[union-attr]
    assert resolve_ref(lines, "D9") is None
    assert resolve_ref([], "last") is None


# ---------------------------------------------------------------- replacements


def candidates(target: DishRow, menu: list[DishRow], strategy: str, who: Shopper | None = None, **kw):  # type: ignore[no-untyped-def]
    policy = cart_policy(who or shopper(), CartConstraints())
    ev = [evaluate(policy, R, d) for d in menu]
    defaults = {"exclude": frozenset(), "max_unit_price": None}
    return [
        c.evaluated.dish.id
        for c in replacement_candidates(policy, target, ev, strategy, **{**defaults, **kw})
    ]


PANEER = dish("D1", "Paneer Tikka (Large)", 300, spice=4)
MENU = [
    PANEER,
    dish("D2", "Paneer Tikka (Regular)", 250, spice=3),  # same dish, smaller
    dish("D3", "Paneer Butter Masala", 280, spice=2),  # shares "paneer"
    dish("D4", "Dal Tadka", 200, spice=1),
    dish("D5", "Chicken Curry", 220, spice=1, veg_type="nonveg"),  # unsafe for veg
    dish("D6", "Peanut Salad", 150, spice=0, allergens=("peanut",)),
]


def test_less_spicy_prefers_a_similar_different_dish() -> None:
    assert candidates(PANEER, MENU, "less_spicy") == ["D3", "D4", "D6"]  # then closest price
    assert candidates(PANEER, MENU, "less_spicy", who=shopper("veg", ("peanut",))) == ["D3", "D4"]


def test_cheaper_accepts_a_smaller_size_of_the_same_dish() -> None:
    assert candidates(PANEER, MENU, "cheaper")[0] == "D2"


def test_candidates_respect_exclusions_and_budget() -> None:
    assert "D3" not in candidates(PANEER, MENU, "less_spicy", exclude=frozenset({"D3"}))
    assert candidates(PANEER, MENU, "similar", max_unit_price=200) == ["D4", "D6"]
    assert candidates(PANEER, MENU, "similar", max_unit_price=100) == []


def test_unknown_strategy_raises() -> None:
    with pytest.raises(ValueError):
        candidates(PANEER, MENU, "tastier")
