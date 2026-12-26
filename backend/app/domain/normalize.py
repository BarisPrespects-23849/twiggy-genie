"""Lenient parsing of profile input (diet, allergens, city, budget) into the closed vocabularies.

Used by sign-up, profile edits and POST /api/eval/token, whose callers (graders' harnesses, other
agents) may write "non-veg", "Bangalore" or "peanuts". Unknown values never pass silently:
unknown diets and cities are errors; unknown allergens are kept as extra_allergens so they can be
matched conservatively against dish names later (e.g. "fish").
"""

import math
import re
from dataclasses import dataclass

from app.domain.constants import CITY_CENTRES, DEFAULT_BUDGET, MAX_BUDGET


class NormalizationError(ValueError):
    pass


def _key(value: str) -> str:
    return re.sub(r"[\s_\-]+", "", value.strip().lower())


_DIET_ALIASES = {
    "veg": "veg",
    "vegetarian": "veg",
    "pureveg": "veg",
    "jain": "jain",
    "eggetarian": "eggetarian",
    "eggitarian": "eggetarian",
    "ovovegetarian": "eggetarian",
    "egg": "eggetarian",
    "nonveg": "nonveg",
    "nonvegetarian": "nonveg",
    "omnivore": "nonveg",
}


def normalize_diet(value: str) -> str:
    diet = _DIET_ALIASES.get(_key(value))
    if diet is None:
        raise NormalizationError(f"Unknown diet {value!r}. Use one of: veg, jain, eggetarian, nonveg.")
    return diet


_ALLERGEN_ALIASES: dict[str, tuple[str, ...]] = {
    "peanut": ("peanut",),
    "peanuts": ("peanut",),
    "groundnut": ("peanut",),
    "groundnuts": ("peanut",),
    "treenut": ("tree_nut",),
    "treenuts": ("tree_nut",),
    "almond": ("tree_nut",),
    "almonds": ("tree_nut",),
    "cashew": ("tree_nut",),
    "cashews": ("tree_nut",),
    "walnut": ("tree_nut",),
    "walnuts": ("tree_nut",),
    "pistachio": ("tree_nut",),
    "pistachios": ("tree_nut",),
    # "nuts" is ambiguous, so it blocks both kinds: refusing too much is the safe failure.
    "nut": ("peanut", "tree_nut"),
    "nuts": ("peanut", "tree_nut"),
    "dairy": ("dairy",),
    "milk": ("dairy",),
    "lactose": ("dairy",),
    "gluten": ("gluten",),
    "wheat": ("gluten",),
    "soy": ("soy",),
    "soya": ("soy",),
    "soybean": ("soy",),
    "soybeans": ("soy",),
    "egg": ("egg",),
    "eggs": ("egg",),
    "shellfish": ("shellfish",),
    "prawn": ("shellfish",),
    "prawns": ("shellfish",),
    "shrimp": ("shellfish",),
    "shrimps": ("shellfish",),
    "crab": ("shellfish",),
    "lobster": ("shellfish",),
}
# The same ingredients by other names. A term nobody knows is only compared with the names of dishes, so
# "kaju" or "cashew nuts" kept as such would let nearly every cashew through. Food made of an ingredient
# ("paneer") stays a term of its own: "no paneer" is about paneer. Keys have no spaces (see _key).
_MORE_NAMES = {
    "peanut": "peanutbutter monkeynut monkeynuts moongphali moongfali mungfali mungphali mumfali "
    "singdana shengdana",
    "tree_nut": "cashewnut cashewnuts kaju badam badaam pistachionut pistachionuts pista akhrot hazelnut "
    "hazelnuts pecan pecans pecannut pecannuts macadamia macadamianut macadamianuts brazilnut brazilnuts "
    "dryfruit dryfruits mewa meva",
    "dairy": "dairyproduct dairyproducts milkproduct milkproducts cowmilk cow'smilk doodh dudh casein",
    "gluten": "gehun gehu maida atta",
    "soy": "soybeans soyabean soyabeans soyachunks tofu",
    "egg": "anda andaa ande ando eggwhite eggwhites eggyolk eggyolks",
    "shellfish": "crabs lobsters crustacean crustaceans jhinga jheenga jinga",
}
for _allergen, _names in _MORE_NAMES.items():
    _ALLERGEN_ALIASES.update(dict.fromkeys(_names.split(), (_allergen,)))
# Terms outside the dataset's vocabulary that imply one inside it, plus an extra name-matched term.
_ALLERGEN_ALIASES_WITH_EXTRA: dict[str, tuple[tuple[str, ...], str]] = {
    "seafood": (("shellfish",), "fish"),
    **{name: ((), "fish") for name in ("machli", "machhli", "machhi", "macchi", "machi")},
}
_EXTRA_RE = re.compile(r"^[a-z][a-z \-]{1,39}$")
MAX_EXTRA_ALLERGENS = 10


@dataclass(frozen=True)
class Allergens:
    canonical: list[str]
    extra: list[str]


def normalize_allergens(values: list[str] | str | None) -> Allergens:
    if values is None:
        return Allergens([], [])
    if isinstance(values, str):
        values = [v for v in re.split(r"[,;]", values)]
    canonical: set[str] = set()
    extra: set[str] = set()
    for raw in values:
        if not isinstance(raw, str):
            raise NormalizationError(f"Allergen {raw!r} must be a string.")
        if not raw.strip():
            continue
        key = _key(raw)
        if key in _ALLERGEN_ALIASES:
            canonical.update(_ALLERGEN_ALIASES[key])
        elif key in _ALLERGEN_ALIASES_WITH_EXTRA:
            known, other = _ALLERGEN_ALIASES_WITH_EXTRA[key]
            canonical.update(known)
            extra.add(other)
        else:
            term = " ".join(raw.strip().lower().split())
            if not _EXTRA_RE.match(term):
                raise NormalizationError(f"Allergen {raw!r} is not a recognisable allergen name.")
            extra.add(term)
    if len(extra) > MAX_EXTRA_ALLERGENS:
        raise NormalizationError(f"At most {MAX_EXTRA_ALLERGENS} custom allergens are allowed.")
    return Allergens(sorted(canonical), sorted(extra))


_CITY_ALIASES = {
    "bengaluru": "Bengaluru",
    "bangalore": "Bengaluru",
    "blr": "Bengaluru",
    "mumbai": "Mumbai",
    "bombay": "Mumbai",
    "delhi": "Delhi",
    "newdelhi": "Delhi",
    "hyderabad": "Hyderabad",
    "chennai": "Chennai",
    "madras": "Chennai",
    "pune": "Pune",
    "poona": "Pune",
}


def normalize_city(value: str) -> str:
    city = _CITY_ALIASES.get(_key(value))
    if city is None:
        raise NormalizationError(
            f"Twiggy does not deliver to {value!r}. Supported cities: {', '.join(CITY_CENTRES)}."
        )
    return city


def normalize_budget(value: int | float | str | None) -> int:
    if value is None or (isinstance(value, str) and not value.strip()):
        return DEFAULT_BUDGET
    if isinstance(value, bool):
        raise NormalizationError("Budget must be a number of rupees.")
    try:
        amount = float(str(value).replace("₹", "").replace(",", "").strip())
    except ValueError as exc:
        raise NormalizationError(f"Budget {value!r} is not a number.") from exc
    if not math.isfinite(amount) or amount < 1 or amount > MAX_BUDGET:
        raise NormalizationError(f"Budget must be between 1 and {MAX_BUDGET} rupees.")
    return round(amount)
