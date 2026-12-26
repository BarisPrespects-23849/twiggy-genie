"""The policy engine: one place that decides whether a dish may be offered to a user.

It combines the **floor** (the profile's diet and allergens, plus what the user told Genie) with a
**request** (what they asked for now). The merge is tighten-only. A request can make the diet stricter, add
allergens and narrow filters, but it can never weaken the floor. An attempt to loosen it is ignored and
recorded as a note, so the agent can tell the user why.

Search, menus and (later) the cart all go through `discovery.evaluate`, which calls `safety_failures`
here, so discovery and checkout cannot disagree.
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from typing import Literal

from app.domain.constants import ALLERGENS
from app.domain.normalize import NormalizationError, normalize_allergens

# ---------------------------------------------------------------- diet

DIET_STRICTNESS: tuple[str, ...] = ("nonveg", "eggetarian", "veg", "jain")  # least -> most strict


def stricter_diet(a: str, b: str) -> str:
    return a if DIET_STRICTNESS.index(a) >= DIET_STRICTNESS.index(b) else b


def diet_allows(diet: str, veg_type: str, jain_friendly: bool) -> bool:
    if diet == "nonveg":
        return True
    if diet == "eggetarian":
        return veg_type in ("veg", "egg")
    if diet == "veg":
        return veg_type == "veg"
    if diet == "jain":
        return veg_type == "veg" and jain_friendly
    raise ValueError(f"unknown diet {diet!r}")


# ---------------------------------------------------------------- allergens

_WORD_RE = re.compile(r"[a-z]+")

# Ingredient words that imply an allergen even when the dataset's allergen list omits it. These rules
# only ever ADD allergens, never remove declared ones, so they can only make us more cautious. The audit
# found two such gaps: "Bhel Puri" (puri is wheat) lists no gluten, and "Fish Fry" lists no allergens
# because the dataset has no "fish" category. Matching is on whole words, never on dish ids.
INGREDIENT_ALLERGENS: dict[str, str] = {
    "paneer": "dairy",
    "cheese": "dairy",
    "butter": "dairy",
    "malai": "dairy",
    "kulfi": "dairy",
    "lassi": "dairy",
    "kheer": "dairy",
    "rasmalai": "dairy",
    "ghee": "dairy",
    "custard": "dairy",
    "naan": "gluten",
    "roti": "gluten",
    "paratha": "gluten",
    "puri": "gluten",
    "bhature": "gluten",
    "pav": "gluten",
    "noodle": "gluten",
    "manchurian": "gluten",
    "brownie": "gluten",
    "rava": "gluten",
    "prawn": "shellfish",
    "shrimp": "shellfish",
    "crab": "shellfish",
    "lobster": "shellfish",
    "egg": "egg",
    "omelette": "egg",
    "peanut": "peanut",
    "chikki": "peanut",
    "cashew": "tree_nut",
    "almond": "tree_nut",
    "pistachio": "tree_nut",
    "soy": "soy",
    "tofu": "soy",
    "fish": "fish",
    "meen": "fish",
}


def words(text: str) -> tuple[str, ...]:
    """Lower-case words with a naive plural fold ("prawns" -> "prawn"), for name and query matching."""
    out = []
    for w in _WORD_RE.findall(text.lower()):
        out.append(w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w)
    return tuple(out)


@dataclass(frozen=True, slots=True)
class DishAllergens:
    declared: frozenset[str]
    inferred: frozenset[str]  # added by INGREDIENT_ALLERGENS, absent from the dataset

    @property
    def all(self) -> frozenset[str]:
        return self.declared | self.inferred


def dish_allergens(name: str, declared: tuple[str, ...] | list[str], veg_type: str) -> DishAllergens:
    found = {INGREDIENT_ALLERGENS[w] for w in words(name) if w in INGREDIENT_ALLERGENS}
    if veg_type == "egg":
        found.add("egg")
    declared_set = frozenset(declared)
    return DishAllergens(declared_set, frozenset(found) - declared_set)


# ---------------------------------------------------------------- inputs


@dataclass(frozen=True, slots=True)
class Shopper:
    """The safety floor and delivery point: the user's profile, what they said in a chat with Genie, and
    the default address."""

    diet: str
    allergens: frozenset[str]
    extra_allergens: frozenset[str]
    default_budget: int
    city: str
    lat: float
    lng: float
    eta_basis: Literal["address", "city_centre"]
    # Of the allergens above: said in a chat about somebody who eats with them, and only until they order.
    for_others: frozenset[str] = frozenset()


def with_restrictions(shopper: Shopper, diet: str | None, terms: Iterable[str]) -> Shopper:
    """The floor with what the user said in a chat on top. It only tightens. A term that can't be normalised
    is matched against dish names, so a stored restriction never gets lost and never breaks a request."""
    known, other = set(shopper.allergens), set(shopper.extra_allergens)
    for term in terms:
        try:
            found = normalize_allergens([term])
        except NormalizationError:
            other.add(" ".join(term.lower().split()))
        else:
            known.update(found.canonical)
            other.update(found.extra)
    return replace(
        shopper,
        diet=stricter_diet(shopper.diet, diet) if diet else shopper.diet,
        allergens=frozenset(known),
        extra_allergens=frozenset(other - {""}),
    )


SortMode = Literal["recommended", "fastest", "cheapest", "top_rated"]


@dataclass(frozen=True, slots=True)
class Criteria:
    """What the user asked for now. Every field is optional and can only narrow the results."""

    query: str | None = None
    cuisines: tuple[str, ...] = ()
    restaurant_id: str | None = None
    restaurant_name: str | None = None
    city: str | None = None
    diet: str | None = None
    jain_only: bool = False
    exclude_allergens: tuple[str, ...] = ()  # canonical allergens
    exclude_extra_allergens: tuple[str, ...] = ()  # out-of-vocabulary terms, e.g. "fish"
    min_price: int | None = None
    max_price: int | None = None
    min_rating: float | None = None  # restaurant rating
    min_dish_rating: float | None = None
    min_spice: int | None = None
    max_spice: int | None = None
    max_eta_minutes: int | None = None
    include_closed: bool = False
    sort: SortMode = "recommended"
    limit: int = 10


@dataclass(frozen=True, slots=True)
class Note:
    code: str
    message: str


@dataclass(frozen=True, slots=True)
class Policy:
    """Profile and request merged. This is what every check runs against."""

    shopper: Shopper
    criteria: Criteria
    diet: str
    allergens: frozenset[str]
    extra_allergens: frozenset[str]
    query_words: tuple[str, ...]
    notes: tuple[Note, ...] = field(default_factory=tuple)
    conflicts: tuple[Note, ...] = field(default_factory=tuple)

    @property
    def outside_delivery_area(self) -> bool:
        return self.criteria.city is not None and self.criteria.city != self.shopper.city


# Filler words dropped from search text. Matching uses words(), which folds plurals ("dishes" -> "dishe").
QUERY_STOPWORDS = frozenset(
    {
        "a",
        "an",
        "the",
        "me",
        "my",
        "i",
        "some",
        "something",
        "anything",
        "food",
        "dish",
        "dishe",
        "item",
        "meal",
        "please",
        "want",
        "order",
        "get",
        "for",
        "of",
        "with",
        "and",
        "to",
        "from",
        "good",
        "nice",
        "tasty",
    }
)


def build_policy(shopper: Shopper, criteria: Criteria) -> Policy:
    notes: list[Note] = []
    conflicts: list[Note] = []

    diet = shopper.diet
    if criteria.diet is not None:
        if DIET_STRICTNESS.index(criteria.diet) < DIET_STRICTNESS.index(shopper.diet):
            notes.append(
                Note(
                    "REQUESTED_DIET_IGNORED",
                    f"Your profile diet is {shopper.diet}; the requested '{criteria.diet}' would "
                    "loosen it, so it was ignored. Diet can only be relaxed in your profile settings.",
                )
            )
        diet = stricter_diet(diet, criteria.diet)
    if criteria.jain_only:
        diet = stricter_diet(diet, "jain")
    if diet != shopper.diet:
        notes.append(Note("DIET_TIGHTENED", f"Showing only {diet} dishes for this request."))

    extra_requested = set(criteria.exclude_allergens) - set(shopper.allergens)
    if extra_requested:
        notes.append(Note("ALLERGENS_ADDED", f"Also excluding: {', '.join(sorted(extra_requested))}."))
    allergens = frozenset(shopper.allergens) | frozenset(criteria.exclude_allergens)
    unknown = set(allergens) - set(ALLERGENS)
    if unknown:
        raise ValueError(f"non-canonical allergens reached the policy: {sorted(unknown)}")
    extras = frozenset(shopper.extra_allergens) | frozenset(criteria.exclude_extra_allergens)
    if extras:
        notes.append(
            Note(
                "ALLERGEN_NOT_IN_CATALOGUE_DATA",
                f"Our catalogue does not record {', '.join(sorted(extras))}. Dishes whose names suggest "
                "it are excluded, but other dishes cannot be guaranteed free of it.",
            )
        )

    if criteria.city is not None and criteria.city != shopper.city:
        notes.append(
            Note(
                "OUT_OF_DELIVERY_AREA",
                f"You deliver to {shopper.city}; restaurants in {criteria.city} cannot deliver to you.",
            )
        )

    for lo, hi, label in (
        (criteria.min_price, criteria.max_price, "price"),
        (criteria.min_spice, criteria.max_spice, "spice level"),
    ):
        if lo is not None and hi is not None and lo > hi:
            conflicts.append(
                Note("CONFLICTING_CONSTRAINTS", f"Minimum {label} ({lo}) is above the maximum ({hi}).")
            )

    query_words = tuple(w for w in words(criteria.query or "") if w not in QUERY_STOPWORDS)
    return Policy(shopper, criteria, diet, allergens, extras, query_words, tuple(notes), tuple(conflicts))


# ---------------------------------------------------------------- checks

Category = Literal["safety", "availability", "preference"]


@dataclass(frozen=True, slots=True)
class Failure:
    code: str
    category: Category
    detail: str = ""


def safety_failures(
    policy: Policy, name: str, veg_type: str, jain_friendly: bool, allergens: DishAllergens
) -> list[Failure]:
    """Diet and allergen checks: the part no request can relax."""
    out: list[Failure] = []
    if not diet_allows(policy.diet, veg_type, jain_friendly):
        out.append(
            Failure("DIET_CONFLICT", "safety", f"{veg_type} dish, not suitable for a {policy.diet} diet")
        )
    clash = sorted((allergens.all & policy.allergens) | (allergens.all & policy.extra_allergens))
    name_words = set(words(name))
    clash += sorted(t for t in policy.extra_allergens if t in name_words and t not in clash)
    if clash:
        out.append(Failure("ALLERGEN_CONFLICT", "safety", ",".join(clash)))
    return out
