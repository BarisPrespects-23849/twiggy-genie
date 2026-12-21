"""Closed vocabularies, verified against the dataset by scripts/audit_dataset.py."""

from typing import Final, Literal

Diet = Literal["veg", "jain", "eggetarian", "nonveg"]
DIETS: Final[tuple[str, ...]] = ("veg", "jain", "eggetarian", "nonveg")

VegType = Literal["veg", "egg", "nonveg"]
VEG_TYPES: Final[tuple[str, ...]] = ("veg", "egg", "nonveg")

# The dataset's complete allergen vocabulary. There is no "fish": Fish Fry lists none.
ALLERGENS: Final[tuple[str, ...]] = ("dairy", "egg", "gluten", "peanut", "shellfish", "soy", "tree_nut")

TOKEN_KINDS: Final[tuple[str, ...]] = ("session", "mcp", "eval")

# The six served cities, with the city-centre point used as an address when none is given.
CITY_CENTRES: Final[dict[str, tuple[float, float]]] = {
    "Bengaluru": (12.9716, 77.5946),
    "Mumbai": (19.0760, 72.8777),
    "Delhi": (28.6139, 77.2090),
    "Hyderabad": (17.3850, 78.4867),
    "Chennai": (13.0827, 80.2707),
    "Pune": (18.5204, 73.8567),
}

# Every restaurant lies within 12.1 km of its city centre; addresses must lie within this radius.
MAX_ADDRESS_DISTANCE_KM: Final[float] = 25.0

DEFAULT_BUDGET: Final[int] = 500
MAX_BUDGET: Final[int] = 100_000
