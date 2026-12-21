"""The policy engine: profile + request merge (tighten-only) and the safety checks (pure)."""

import itertools

import pytest

from app.domain.policy import (
    DIET_STRICTNESS,
    Criteria,
    Shopper,
    build_policy,
    diet_allows,
    dish_allergens,
    safety_failures,
    stricter_diet,
    words,
)


def shopper(diet: str = "veg", allergens: tuple[str, ...] = (), extra: tuple[str, ...] = ()) -> Shopper:
    return Shopper(
        diet, frozenset(allergens), frozenset(extra), 500, "Bengaluru", 12.9716, 77.5946, "address"
    )


def codes(notes) -> list[str]:  # type: ignore[no-untyped-def]
    return [n.code for n in notes]


# ---------------------------------------------------------------- diet

DIET_TABLE = {
    # (diet, veg_type, jain_friendly): allowed
    ("nonveg", "nonveg", False): True,
    ("nonveg", "egg", False): True,
    ("nonveg", "veg", True): True,
    ("eggetarian", "nonveg", False): False,
    ("eggetarian", "egg", False): True,
    ("eggetarian", "veg", False): True,
    ("veg", "nonveg", False): False,
    ("veg", "egg", False): False,
    ("veg", "veg", False): True,
    ("jain", "veg", False): False,
    ("jain", "veg", True): True,
    ("jain", "egg", False): False,
    ("jain", "nonveg", False): False,
}


@pytest.mark.parametrize(("case", "allowed"), DIET_TABLE.items())
def test_diet_rules(case: tuple[str, str, bool], allowed: bool) -> None:
    assert diet_allows(*case) is allowed


def test_stricter_diet_is_symmetric_and_picks_the_stricter() -> None:
    for a, b in itertools.product(DIET_STRICTNESS, repeat=2):
        winner = stricter_diet(a, b)
        assert winner == stricter_diet(b, a)
        assert DIET_STRICTNESS.index(winner) == max(DIET_STRICTNESS.index(a), DIET_STRICTNESS.index(b))


def test_every_stricter_diet_allows_a_subset_of_the_looser_one() -> None:
    dishes = [(v, j) for v in ("veg", "egg", "nonveg") for j in (True, False) if not (j and v != "veg")]
    for loose, strict in itertools.pairwise(DIET_STRICTNESS):
        assert {d for d in dishes if diet_allows(strict, *d)} <= {d for d in dishes if diet_allows(loose, *d)}


def test_unknown_diet_raises() -> None:
    with pytest.raises(ValueError):
        diet_allows("pescatarian", "veg", False)


# ---------------------------------------------------------------- merge


def test_request_cannot_loosen_the_profile_diet() -> None:
    p = build_policy(shopper("veg"), Criteria(diet="nonveg"))
    assert p.diet == "veg"
    assert "REQUESTED_DIET_IGNORED" in codes(p.notes)


def test_request_can_tighten_the_diet() -> None:
    p = build_policy(shopper("nonveg"), Criteria(diet="veg"))
    assert p.diet == "veg"
    assert codes(p.notes) == ["DIET_TIGHTENED"]


def test_jain_only_tightens_any_diet_to_jain() -> None:
    for diet in DIET_STRICTNESS:
        assert build_policy(shopper(diet), Criteria(jain_only=True)).diet == "jain"


def test_same_diet_produces_no_note() -> None:
    assert build_policy(shopper("veg"), Criteria(diet="veg")).notes == ()


def test_allergens_are_unioned_never_removed() -> None:
    p = build_policy(shopper(allergens=("peanut",)), Criteria(exclude_allergens=("soy",)))
    assert p.allergens == {"peanut", "soy"}
    assert "ALLERGENS_ADDED" in codes(p.notes)
    # A request with no allergens keeps the profile's.
    assert build_policy(shopper(allergens=("peanut",)), Criteria()).allergens == {"peanut"}


def test_non_canonical_allergens_are_rejected_loudly() -> None:
    with pytest.raises(ValueError):
        build_policy(shopper(), Criteria(exclude_allergens=("nuts",)))


def test_out_of_vocabulary_allergen_is_kept_and_disclosed() -> None:
    p = build_policy(shopper(extra=("fish",)), Criteria(exclude_extra_allergens=("mustard",)))
    assert p.extra_allergens == {"fish", "mustard"}
    assert "ALLERGEN_NOT_IN_CATALOGUE_DATA" in codes(p.notes)


def test_another_city_is_outside_the_delivery_area() -> None:
    p = build_policy(shopper(), Criteria(city="Mumbai"))
    assert p.outside_delivery_area
    assert "OUTSIDE_DELIVERY_AREA" in codes(p.notes)
    assert not build_policy(shopper(), Criteria(city="Bengaluru")).outside_delivery_area


@pytest.mark.parametrize(
    "criteria",
    [Criteria(min_price=301, max_price=300), Criteria(min_spice=4, max_spice=2)],
)
def test_impossible_ranges_are_conflicts(criteria: Criteria) -> None:
    p = build_policy(shopper(), criteria)
    assert codes(p.conflicts) == ["CONFLICTING_CONSTRAINTS"]


def test_equal_bounds_are_not_a_conflict() -> None:
    assert build_policy(shopper(), Criteria(min_price=300, max_price=300)).conflicts == ()


def test_query_words_drop_filler_and_fold_plurals() -> None:
    p = build_policy(shopper(), Criteria(query="Get me some tasty Prawns please"))
    assert p.query_words == ("prawn",)


def test_words_plural_fold_keeps_double_s() -> None:
    assert words("Prawns, glass & Rolls") == ("prawn", "glass", "roll")


# ---------------------------------------------------------------- allergens on dishes


def test_ingredient_words_add_missing_allergens() -> None:
    bhel = dish_allergens("Bhel Puri", [], "veg")
    assert bhel.declared == set() and bhel.inferred == {"gluten"}
    fish = dish_allergens("Fish Fry (Large)", [], "nonveg")
    assert fish.inferred == {"fish"}


def test_inference_never_duplicates_or_removes_declared_allergens() -> None:
    a = dish_allergens("Paneer Butter Masala", ["dairy"], "veg")
    assert a.declared == {"dairy"} and a.inferred == set() and a.all == {"dairy"}


def test_egg_veg_type_always_implies_the_egg_allergen() -> None:
    assert "egg" in dish_allergens("Chocolate Brownie", ["gluten", "dairy"], "egg").all


def test_safety_failures_report_diet_and_allergen() -> None:
    p = build_policy(shopper("veg", ("egg",)), Criteria())
    fails = safety_failures(p, "Egg Curry", "egg", False, dish_allergens("Egg Curry", ["egg"], "egg"))
    assert [(f.code, f.category) for f in fails] == [
        ("DIET_CONFLICT", "safety"),
        ("ALLERGEN_CONFLICT", "safety"),
    ]
    assert fails[1].detail == "egg"


def test_extra_allergen_matches_dish_name_words() -> None:
    p = build_policy(shopper("nonveg", extra=("fish",)), Criteria())
    fails = safety_failures(p, "Fish Fry", "nonveg", False, dish_allergens("Fish Fry", [], "nonveg"))
    assert [f.detail for f in fails] == ["fish"]
    # An unrelated name is not blocked.
    assert safety_failures(p, "Chicken 65", "nonveg", False, dish_allergens("Chicken 65", [], "nonveg")) == []


def test_extra_allergen_not_in_the_inference_table_still_matches_by_name() -> None:
    p = build_policy(shopper("veg", extra=("mustard",)), Criteria())
    fails = safety_failures(p, "Mustard Greens", "veg", False, dish_allergens("Mustard Greens", [], "veg"))
    assert [f.detail for f in fails] == ["mustard"]


def test_safe_dish_has_no_failures() -> None:
    p = build_policy(shopper("jain", ("peanut", "dairy")), Criteria())
    assert safety_failures(p, "Veg Thali", "veg", True, dish_allergens("Veg Thali", ["gluten"], "veg")) == []
