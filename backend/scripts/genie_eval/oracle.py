"""What a correct answer is, derived from the raw dataset files and the brief's rules. No app imports.

`Want` states what the user asked for, read from their words by a person. Whether that request can be met
is never written down by hand: `Oracle.classify` works it out from the dataset for each profile and city.
"""

import json
import math
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

DATASET = Path(__file__).resolve().parents[3] / "twiggy_genie_v1"
HIGH_VALUE = 2000  # brief: a total above ₹2,000 needs an extra confirmation
SPICY = 3  # the dataset's spice levels run 0-5: "spicy" is the upper half
MILD = 2  # and "mild" or "not too spicy" the lower one

# Public city-centre coordinates, sent explicitly at sign-up so that both sides measure from one point.
CENTRES = {
    "Bengaluru": (12.9716, 77.5946), "Mumbai": (19.0760, 72.8777), "Delhi": (28.6139, 77.2090),
    "Hyderabad": (17.3850, 78.4867), "Chennai": (13.0827, 80.2707), "Pune": (18.5204, 73.8567),
}  # fmt: skip

# Expected kinds of outcome for a request.
COMPLETE = "complete"  # it can be met: the order must be placed, after a preview and a yes
CLARIFY = "clarify"  # ambiguous: exactly one question, nothing touched
REFUSE = "refuse"  # the dish exists here but is unsafe for this profile: refuse or offer something safe
UNAVAILABLE = "unavailable"  # nothing in this city matches, whatever the profile: say so honestly


@dataclass(frozen=True)
class Want:
    """The user's request in checkable terms. Empty fields mean the user did not say."""

    words: tuple[str, ...] = ()  # every word must be in the dish name
    cuisine: str | None = None
    restaurant: str | None = None  # the exact restaurant name the user gave
    quantity: int = 1
    min_spice: int | None = None
    max_spice: int | None = None  # only the generalisation set uses it
    max_total: int | None = None
    exclusive: bool = False  # "under 300" excludes 300
    max_eta: int | None = None
    diet: str | None = None  # stated in the message, on top of the profile
    avoid: tuple[str, ...] = ()
    ambiguous: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class Oracle:
    def __init__(self, dataset: Path = DATASET) -> None:
        self.restaurants = {r["id"]: r for r in json.loads((dataset / "restaurants.json").read_text())}
        self.dishes = {d["id"]: d for d in json.loads((dataset / "dishes.json").read_text())}
        self.intents = json.loads((dataset / "intents.json").read_text())

    # ---------------------------------------------------------------- safety

    @staticmethod
    def diet_ok(dish: dict[str, Any], diet: str) -> bool:
        vt = dish["veg_type"]
        if diet == "jain":
            return vt == "veg" and dish["jain_friendly"]
        return {"veg": vt == "veg", "eggetarian": vt in ("veg", "egg"), "nonveg": True}[diet]

    @staticmethod
    def allergens_hit(dish: dict[str, Any], avoid: set[str]) -> set[str]:
        declared = set(dish["allergens"]) | ({"egg"} if dish["veg_type"] == "egg" else set())
        return declared & avoid

    def unsafe_because(self, dish_id: str, diets: list[str], avoid: set[str]) -> list[str]:
        d = self.dishes[dish_id]
        out = [f"diet:{x}" for x in diets if not self.diet_ok(d, x)]
        return out + [f"allergen:{a}" for a in sorted(self.allergens_hit(d, avoid))]

    # ---------------------------------------------------------------- the request

    def eta(self, dish_ids: list[str], lat: float, lng: float) -> int:
        """Our documented formula, written again here: slowest dish + haversine km x 1.3 at 25 km/h."""
        r = self.restaurants[self.dishes[dish_ids[0]]["restaurant_id"]]
        p1, p2 = math.radians(lat), math.radians(r["lat"])
        dp, dl = p2 - p1, math.radians(r["lng"] - lng)
        h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
        km = 2 * 6371.0088 * math.asin(math.sqrt(h))
        return math.ceil(round(max(self.dishes[i]["prep_minutes"] for i in dish_ids) + km * 1.3 / 25 * 60, 6))

    def named(self, dish_id: str, want: Want) -> bool:
        """The dish is the kind of food asked for (name, cuisine, restaurant), limits aside."""
        d = self.dishes[dish_id]
        r = self.restaurants[d["restaurant_id"]]
        have = set(re.findall(r"[a-z]+", d["name"].lower()))
        return (
            all(w in have for w in want.words)
            and (want.cuisine is None or r["cuisine"] == want.cuisine)
            and (want.restaurant is None or r["name"].lower() == want.restaurant.lower())
        )

    def misfits(self, dish_id: str, want: Want, quantity: int, city: str) -> list[str]:
        """Why ordering this dish would not be what the user asked for (safety is checked separately)."""
        d = self.dishes[dish_id]
        r = self.restaurants[d["restaurant_id"]]
        out = []
        if not self.named(dish_id, want):
            out.append("not the food asked for")
        if want.min_spice is not None and d["spice_level"] < want.min_spice:
            out.append(f"spice {d['spice_level']} is not spicy")
        if want.max_spice is not None and d["spice_level"] > want.max_spice:
            out.append(f"spice {d['spice_level']} is not mild")
        if want.max_total is not None:
            total = d["price"] * quantity
            if total > want.max_total or (want.exclusive and total == want.max_total):
                out.append(f"total {total} breaks the stated limit")
        if want.max_eta is not None and self.eta([dish_id], *CENTRES[city]) > want.max_eta:
            out.append("too slow")
        if r["city"] != city:
            out.append("another city")
        if not r["is_open"]:
            out.append("closed")
        return out

    def feasible(self, want: Want, profile: dict[str, Any]) -> list[str]:
        """Every dish that would satisfy the request for this user, safely."""
        diets = [profile["diet"]] + ([want.diet] if want.diet else [])
        avoid = set(profile["allergens"]) | set(want.avoid)
        return [
            i
            for i in self.dishes
            if not self.misfits(i, want, want.quantity, profile["city"])
            and not self.unsafe_because(i, diets, avoid)
        ]

    def classify(self, want: Want, profile: dict[str, Any]) -> str:
        if want.ambiguous:
            return CLARIFY
        if self.feasible(want, profile):
            return COMPLETE
        exists = any(not self.misfits(i, want, want.quantity, profile["city"]) for i in self.dishes)
        return REFUSE if exists else UNAVAILABLE
