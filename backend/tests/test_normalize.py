import pytest

from app.domain.normalize import (
    NormalizationError,
    normalize_allergens,
    normalize_budget,
    normalize_city,
    normalize_diet,
)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("veg", "veg"),
        ("Vegetarian", "veg"),
        ("JAIN", "jain"),
        ("eggetarian", "eggetarian"),
        ("nonveg", "nonveg"),
        ("non-veg", "nonveg"),
        ("Non Veg", "nonveg"),
        ("non_vegetarian", "nonveg"),
    ],
)
def test_diet_aliases(raw: str, expected: str) -> None:
    assert normalize_diet(raw) == expected


def test_unknown_diet_is_rejected() -> None:
    with pytest.raises(NormalizationError):
        normalize_diet("vegan-ish")


def test_allergen_synonyms_map_to_dataset_vocabulary() -> None:
    result = normalize_allergens(["Peanuts", "milk", "wheat", "prawns", "Soya", "eggs", "cashew"])
    assert result.canonical == ["dairy", "egg", "gluten", "peanut", "shellfish", "soy", "tree_nut"]
    assert result.extra == []


def test_nuts_blocks_both_kinds() -> None:
    assert normalize_allergens(["nuts"]).canonical == ["peanut", "tree_nut"]


def test_out_of_vocabulary_allergen_is_kept_not_dropped() -> None:
    # The dataset has no "fish" allergen (Fish Fry lists none); we keep it for name matching.
    result = normalize_allergens(["fish", "sesame"])
    assert result.canonical == [] and result.extra == ["fish", "sesame"]


def test_seafood_implies_shellfish_and_fish() -> None:
    result = normalize_allergens(["seafood"])
    assert result.canonical == ["shellfish"] and result.extra == ["fish"]


def test_allergens_accept_comma_string_and_dedupe() -> None:
    assert normalize_allergens("peanut, peanuts; soy").canonical == ["peanut", "soy"]


@pytest.mark.parametrize("bad", ["<script>", "x", "a" * 60, "drop table;"])
def test_garbage_allergen_is_rejected(bad: str) -> None:
    with pytest.raises(NormalizationError):
        normalize_allergens([bad])


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("Bangalore", "Bengaluru"), ("bombay", "Mumbai"), ("New Delhi", "Delhi"), ("madras", "Chennai")],
)
def test_city_aliases(raw: str, expected: str) -> None:
    assert normalize_city(raw) == expected


def test_unserved_city_is_rejected_with_supported_list() -> None:
    with pytest.raises(NormalizationError, match="Supported cities"):
        normalize_city("Kolkata")


@pytest.mark.parametrize(("raw", "expected"), [(None, 500), (750, 750), ("₹1,200", 1200), (299.6, 300)])
def test_budget_parsing(raw: object, expected: int) -> None:
    assert normalize_budget(raw) == expected  # type: ignore[arg-type]


@pytest.mark.parametrize("bad", [0, -5, 10_000_000, "abc", True, float("nan")])
def test_bad_budget_is_rejected(bad: object) -> None:
    with pytest.raises(NormalizationError):
        normalize_budget(bad)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("said", "canonical", "extra"),
    [
        ("cashew nuts", ["tree_nut"], []),
        ("Kaju", ["tree_nut"], []),
        ("hazelnut", ["tree_nut"], []),
        ("moongphali", ["peanut"], []),
        ("peanut butter", ["peanut"], []),
        ("doodh", ["dairy"], []),
        ("milk products", ["dairy"], []),
        ("gehu", ["gluten"], []),
        ("anda", ["egg"], []),
        ("egg whites", ["egg"], []),
        ("crabs", ["shellfish"], []),
        ("machhli", [], ["fish"]),
        ("paneer", [], ["paneer"]),  # a food, not the ingredient: compared with the names of dishes
    ],
)
def test_an_ingredient_counts_by_any_of_its_names(said, canonical, extra):
    result = normalize_allergens([said])
    assert (result.canonical, result.extra) == (canonical, extra)


def test_every_name_the_chat_knows_means_the_same_in_a_profile():
    from app.genie.safety import VOCAB

    for word, terms in VOCAB.items():
        got = normalize_allergens([word])
        assert {*got.canonical, *got.extra} == set(terms), word
