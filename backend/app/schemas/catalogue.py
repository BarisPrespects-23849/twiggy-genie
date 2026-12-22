"""Discovery request and response models.

Responses are deliberately minimal and agent-safe:
- only sanitised text (names pass a character allowlist; descriptions are reduced to the clean
  template), with a flag whenever something was removed;
- no raw source rows; those stay in Postgres for audit;
- every number an agent needs to act (dish id, price, ETA) and every reason it might need to explain.
"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.domain.constants import ALLERGENS
from app.domain.discovery import CUISINE_ALIASES
from app.domain.normalize import normalize_allergens, normalize_city, normalize_diet
from app.domain.policy import Criteria

KNOWN_CUISINES = (
    "Biryani",
    "Chinese",
    "Desserts",
    "Healthy",
    "North Indian",
    "Seafood",
    "South Indian",
    "Street Food",
)


def normalize_cuisine(value: str) -> str:
    key = " ".join(value.strip().lower().replace("-", " ").split())
    for c in KNOWN_CUISINES:
        if key in (c.lower(), c.lower().rstrip("s")):
            return c
    alias = CUISINE_ALIASES.get(key.replace(" ", ""))
    if alias:
        return alias
    raise ValueError(f"Unknown cuisine {value!r}. Known cuisines: {', '.join(KNOWN_CUISINES)}.")


class SearchIn(BaseModel):
    """All filters are optional and only ever narrow the results.

    The profile's diet and allergens always apply."""

    model_config = ConfigDict(extra="forbid")

    query: str | None = Field(
        default=None, max_length=100, description="Dish or cuisine words, e.g. 'paneer biryani'."
    )
    cuisines: list[str] = Field(default_factory=list, max_length=8)
    restaurant_id: str | None = Field(default=None, pattern=r"^R\d{3}$")
    restaurant_name: str | None = Field(default=None, max_length=80)
    city: str | None = None
    diet: str | None = Field(default=None, description="Can only make the profile diet stricter.")
    jain_only: bool = False
    exclude_allergens: list[str] = Field(
        default_factory=list, max_length=12, description="Added to the profile's."
    )
    min_price: int | None = Field(default=None, ge=0, le=100_000)
    max_price: int | None = Field(default=None, ge=0, le=100_000)
    min_rating: float | None = Field(default=None, ge=0, le=5, description="Restaurant rating.")
    min_dish_rating: float | None = Field(default=None, ge=0, le=5)
    min_spice: int | None = Field(default=None, ge=0, le=5)
    max_spice: int | None = Field(default=None, ge=0, le=5)
    max_eta_minutes: int | None = Field(default=None, ge=1, le=240)
    include_closed: bool = False
    sort: Literal["recommended", "fastest", "cheapest", "top_rated"] = "recommended"
    limit: int = Field(default=10, ge=1, le=50)

    @field_validator("cuisines")
    @classmethod
    def _cuisines(cls, v: list[str]) -> list[str]:
        return sorted({normalize_cuisine(c) for c in v})

    @field_validator("city")
    @classmethod
    def _city(cls, v: str | None) -> str | None:
        return None if v is None else normalize_city(v)

    @field_validator("diet")
    @classmethod
    def _diet(cls, v: str | None) -> str | None:
        return None if v is None else normalize_diet(v)

    @model_validator(mode="after")
    def _blank_query(self) -> "SearchIn":
        if self.query is not None and not self.query.strip():
            self.query = None
        return self

    def to_criteria(self) -> Criteria:
        allergens = normalize_allergens(self.exclude_allergens)
        return Criteria(
            query=self.query,
            cuisines=tuple(self.cuisines),
            restaurant_id=self.restaurant_id,
            restaurant_name=self.restaurant_name,
            city=self.city,
            diet=self.diet,
            jain_only=self.jain_only,
            exclude_allergens=tuple(a for a in allergens.canonical if a in ALLERGENS),
            exclude_extra_allergens=tuple(allergens.extra),
            min_price=self.min_price,
            max_price=self.max_price,
            min_rating=self.min_rating,
            min_dish_rating=self.min_dish_rating,
            min_spice=self.min_spice,
            max_spice=self.max_spice,
            max_eta_minutes=self.max_eta_minutes,
            include_closed=self.include_closed,
            sort=self.sort,
            limit=self.limit,
        )


class NoteOut(BaseModel):
    code: str
    message: str


class RestaurantOut(BaseModel):
    id: str
    name: str
    name_flagged: bool
    cuisine: str
    city: str
    rating: float
    price_band: int
    open_hours: str
    accepting_orders: bool
    distance_km: float
    travel_minutes: int
    description: str
    description_flagged: bool = Field(description="True when restaurant-supplied text was removed as unsafe.")


class DishOut(BaseModel):
    id: str
    restaurant_id: str
    name: str
    name_flagged: bool
    variant: str | None
    price: int
    veg_type: str
    jain_friendly: bool
    spice_level: int = Field(description="0 (not spicy) to 5.")
    allergens: list[str]
    inferred_allergens: list[str] = Field(
        description="Implied by the dish name although not declared in the data."
    )
    rating: float
    prep_minutes: int
    eta_minutes: int
    exceeds_default_budget: bool
    badges: list[str] = []
    why: list[str] = []
    misses: list[str] = []
    restaurant_name: str | None = None


class RestaurantGroupOut(BaseModel):
    restaurant: RestaurantOut
    matching_dishes: int
    eta_range: tuple[int, int]
    dishes: list[DishOut]


class DiagnosisOut(BaseModel):
    summary: str
    conflicts: list[NoteOut]
    blocked_by_safety: dict[str, int]
    blocked_by_availability: dict[str, int]
    preference_blockers: dict[str, int]
    single_relaxations: list[dict]
    closest_options: list[DishOut]
    similar_restaurants: list[dict]
    reason: str = Field(description="Stable code for the first thing that stopped the request.")
    facts: dict = Field(
        description="What the summary is based on, e.g. the city, allergens or nearest values."
    )


class DeliveryOut(BaseModel):
    city: str
    eta_basis: Literal["address", "city_centre"]


class AppliedOut(BaseModel):
    diet: str
    allergens: list[str]
    extra_allergens: list[str]
    default_budget: int


class SearchOut(BaseModel):
    delivery: DeliveryOut
    applied: AppliedOut
    ranking: str
    total_matches: int
    dishes: list[DishOut]
    restaurants: list[RestaurantGroupOut]
    notes: list[NoteOut]
    query_cuisine: str | None = Field(
        default=None, description="Set when the query names a kind of food ('dessert'), not a dish."
    )
    no_match: DiagnosisOut | None


class BlockedDishOut(BaseModel):
    dish: DishOut
    reasons: list[str]


class MenuOut(BaseModel):
    restaurant: RestaurantOut
    delivery: DeliveryOut
    applied: AppliedOut
    accepting_orders_from_you: bool
    unavailable_reasons: list[NoteOut]
    dishes: list[DishOut]
    blocked_summary: dict[str, int] = Field(
        description="Dishes hidden because of your diet or allergens, by reason."
    )
    blocked: list[BlockedDishOut] = []
