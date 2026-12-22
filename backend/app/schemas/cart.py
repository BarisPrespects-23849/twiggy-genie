"""Cart request and response models.

Requests are closed (`extra="forbid"`): a client cannot send a price, a total or a restaurant, and
an unknown field is a 422 rather than being silently ignored. Range checks on quantities live in the
domain (`domain/cart.quantity_problem`), so REST and the future MCP tools return the same
`INVALID_QUANTITY` error.
"""

from typing import Annotated, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, field_validator, model_validator

from app.domain.constants import ALLERGENS, CURRENCY
from app.domain.normalize import normalize_allergens, normalize_diet
from app.schemas.catalogue import AppliedOut, DeliveryOut, DishOut, RestaurantOut


def _no_bool(v: object) -> object:
    if isinstance(v, bool):
        raise ValueError("must be a whole number, not true/false")
    return v


WholeNumber = Annotated[int, BeforeValidator(_no_bool)]


def bounded(ge: int, le: int | None = None) -> object:
    """A WholeNumber with bounds that appear as standard `minimum`/`maximum` in the JSON schema.
    (Field(ge=...) on `WholeNumber | None` validates, but publishes non-standard `ge`/`le` keys.)"""
    return Annotated[int, Field(ge=ge, le=le), BeforeValidator(_no_bool)]


class ConstraintsIn(BaseModel):
    """Limits the user stated ("under ₹500", "nothing too spicy", "I'm also allergic to soy").
    They are kept for the rest of the cart's life and can only be tightened (or explicitly reset)."""

    model_config = ConfigDict(extra="forbid")

    diet: str | None = Field(default=None, description="Can only make the profile diet stricter.")
    avoid_allergens: list[str] = Field(default_factory=list, max_length=12)
    max_total: bounded(1, 100_000) | None = Field(default=None, description="Strict spending limit, ₹.")
    max_total_exclusive: bool = Field(
        default=False,
        description='true for "under ₹700" (the total must stay below 700); '
        'false for "up to ₹700" (700 itself is allowed).',
    )
    max_eta_minutes: bounded(1, 240) | None = None
    max_spice: bounded(0, 5) | None = None

    @field_validator("diet")
    @classmethod
    def _diet(cls, v: str | None) -> str | None:
        return None if v is None else normalize_diet(v)

    @field_validator("avoid_allergens")
    @classmethod
    def _allergens(cls, v: list[str]) -> list[str]:
        normalize_allergens(v)  # raises on nonsense
        return v

    def split_allergens(self) -> tuple[frozenset[str], frozenset[str]]:
        a = normalize_allergens(self.avoid_allergens)
        return frozenset(x for x in a.canonical if x in ALLERGENS), frozenset(a.extra)


class _Versioned(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: bounded(0) | None = Field(
        default=None,
        description="The cart version you last saw. If the cart has changed since, nothing is applied "
        "and CART_VERSION_CONFLICT is returned.",
    )


class AddItemIn(_Versioned):
    dish_id: str = Field(max_length=16, description="Dataset dish id: D followed by 4 digits.")
    quantity: WholeNumber = 1
    replace_existing_restaurant: bool = Field(
        default=False,
        description="The cart holds one restaurant. Only with true does adding a dish from another "
        "restaurant remove the current items; the reply lists what was removed.",
    )
    constraints: ConstraintsIn | None = None


class UpdateItemIn(_Versioned):
    quantity: WholeNumber | None = Field(default=None, description="New quantity; 0 removes the item.")
    delta: WholeNumber | None = Field(default=None, description="Change in quantity, e.g. 1 or -1.")

    @model_validator(mode="after")
    def _one(self) -> "UpdateItemIn":
        if (self.quantity is None) == (self.delta is None):
            raise ValueError("Send exactly one of quantity or delta.")
        return self


class ReplaceItemIn(_Versioned):
    dish_id: str | None = Field(default=None, max_length=16, description="The dish to put in its place.")
    strategy: Literal["similar", "less_spicy", "cheaper", "faster"] | None = Field(
        default=None,
        description="Let the server pick the best-ranked dish that fits. less_spicy, cheaper and faster are "
        "strict. With dish_id, the server checks that dish against the comparison instead.",
    )
    also: list[Literal["less_spicy", "cheaper", "faster"]] = Field(
        default_factory=list, max_length=3, description="Further comparisons that must hold too."
    )
    quantity: WholeNumber | None = Field(
        default=None, description="Defaults to the replaced item's quantity."
    )

    @model_validator(mode="after")
    def _one(self) -> "ReplaceItemIn":
        if self.dish_id is None and self.strategy is None:
            raise ValueError("Send dish_id, a strategy, or both.")
        if self.also and self.strategy is None:
            raise ValueError("`also` adds to a strategy: send the strategy too.")
        return self


class ConstraintsPatchIn(_Versioned):
    constraints: ConstraintsIn


# ---------------------------------------------------------------- responses


class ProblemOut(BaseModel):
    code: str
    message: str
    detail: dict = {}


class AllergenCheckOut(BaseModel):
    allergen: str
    status: Literal["contains_declared", "contains_inferred", "not_listed", "not_tracked"] = Field(
        description="not_listed: the restaurant data does not list it (not a guarantee). "
        "not_tracked: our data has no field for it; only the dish name was checked."
    )


class CartItemOut(BaseModel):
    dish: DishOut
    quantity: int
    unit_price: int
    line_total: int
    position: int
    allergen_checks: list[AllergenCheckOut]
    problems: list[ProblemOut] = Field(description="Non-empty when the item can no longer be ordered.")


class SpendingOut(BaseModel):
    currency: str = CURRENCY
    subtotal: int
    total: int
    default_budget: int
    over_default_budget: bool
    spending_limit: int | None
    spending_limit_exclusive: bool
    over_spending_limit: bool
    high_value_threshold: int
    high_value: bool


class ConstraintsOut(BaseModel):
    diet: str | None
    avoid_allergens: list[str]
    avoid_other: list[str] = Field(description="Allergens our data does not track, matched by dish name.")
    max_total: int | None
    max_total_exclusive: bool
    max_eta_minutes: int | None
    max_spice: int | None


class CheckoutOut(BaseModel):
    ready: bool
    blocking: list[ProblemOut] = Field(description="Must be fixed before checkout.")
    confirmations_required: list[ProblemOut] = Field(
        description="Each needs the user's explicit confirmation at checkout; they are independent."
    )


class ActionOut(BaseModel):
    type: str
    changed: bool
    message: str
    dish_id: str | None = None
    removed: list[dict] = []
    constraint_changes: list[str] = []


class CartOut(BaseModel):
    version: int
    fingerprint: str = Field(description="Changes whenever anything checkout depends on changes.")
    restaurant: RestaurantOut | None
    items: list[CartItemOut]
    item_count: int
    spending: SpendingOut
    eta_minutes: int | None
    delivery: DeliveryOut
    constraints: ConstraintsOut
    applied: AppliedOut
    checkout: CheckoutOut
    allergen_notice: str | None
    last_action: ActionOut | None = None
    replayed: bool = Field(
        default=False,
        description="True when this Idempotency-Key was already applied. Nothing was applied again; "
        "last_action describes the original request and the rest describes the cart as it is now.",
    )
    replay_of_version: int | None = Field(
        default=None, description="The version the original request produced."
    )


class AlternativeOut(BaseModel):
    dish: DishOut
    why: list[str]


class AlternativesOut(BaseModel):
    for_dish_id: str
    strategy: str
    alternatives: list[AlternativeOut]
    message: str
