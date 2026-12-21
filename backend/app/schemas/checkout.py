"""Checkout and order models. Requests are closed (`extra="forbid"`): there is no field through which a
client could send a total, a price, an address or an "approved: true" flag."""

from datetime import UTC, datetime
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from app.domain.constants import CURRENCY

OrderStatus = Literal["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED", "CANCELLED"]
GateCode = Literal["OVER_BUDGET_CONFIRMATION_REQUIRED", "HIGH_VALUE_CONFIRMATION_REQUIRED"]


def _utc(value: datetime) -> datetime:
    return value.astimezone(UTC) if value.tzinfo else value.replace(tzinfo=UTC)


# Postgres hands timestamps back in the session time zone; replies are always UTC ("…Z" / +00:00).
UtcDatetime = Annotated[datetime, AfterValidator(_utc)]


class PlaceIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    confirmation_id: str | None = Field(default=None, max_length=200, description="From preview_order.")
    acknowledge: list[str] = Field(
        default_factory=list,
        max_length=4,
        description="One-time acknowledgement tokens from this order's approval request, sent only after "
        "the user explicitly agreed. Codes, booleans or invented tokens are refused.",
    )


class ApproveIn(BaseModel):
    """Approval given by the signed-in user in the Twiggy app (session token only)."""

    model_config = ConfigDict(extra="forbid")

    confirmation_id: str = Field(max_length=200)
    approve: list[GateCode] = Field(min_length=1, max_length=2)


class CancelIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str | None = Field(default=None, max_length=200)


class CheckOut(BaseModel):
    check: str
    status: Literal["ok", "fail", "needs_approval", "not_guaranteed"]
    detail: str


class ApprovalOut(BaseModel):
    code: GateCode
    question: str = Field(description="What to ask the user, word for word.")
    approved: bool
    via: str | None = Field(
        default=None,
        description="How the approval stage was completed: agent_acknowledgement (the client returned the "
        "one-time token; this does not prove a person agreed) or signed_in_app (approved in a password "
        "session).",
    )


class DeliveryAddressOut(BaseModel):
    label: str
    line1: str
    city: str


class RestaurantRefOut(BaseModel):
    id: str
    name: str


class PreviewItemOut(BaseModel):
    dish_id: str
    name: str
    variant: str | None
    quantity: int
    unit_price: int
    line_total: int
    veg_type: str
    spice_level: int
    allergens: list[str]
    inferred_allergens: list[str]


class PreviewOut(BaseModel):
    confirmation_id: str = Field(description="Single use, for this exact cart, valid for 10 minutes.")
    expires_at: UtcDatetime
    expires_in_seconds: int
    cart_version: int
    restaurant: RestaurantRefOut
    items: list[PreviewItemOut]
    item_count: int
    currency: str = CURRENCY
    subtotal: int
    total: int
    eta_minutes: int
    delivery_address: DeliveryAddressOut
    constraint_checks: list[CheckOut]
    approvals_required: list[ApprovalOut]
    allergen_notice: str | None
    next_step: str


class ApprovalStateOut(BaseModel):
    approvals: list[ApprovalOut]
    message: str


class OrderItemOut(BaseModel):
    dish_id: str
    name: str
    variant: str | None
    unit_price: int
    quantity: int
    line_total: int
    veg_type: str
    spice_level: int
    allergens: list[str]
    inferred_allergens: list[str]


class TimelineOut(BaseModel):
    status: OrderStatus
    at: UtcDatetime
    reached: bool


class OrderApprovalOut(BaseModel):
    code: str
    via: str = Field(
        description="How the approval stage was completed: agent_acknowledgement (the client returned the "
        "one-time token; this does not prove a person agreed) or signed_in_app (approved in a password "
        "session)."
    )
    at: UtcDatetime


class OrderOut(BaseModel):
    order_id: str
    status: OrderStatus = Field(
        description="The current status, calculated from the order's stored schedule at the moment of this "
        "request. Always up to date, whether or not the order was tracked before."
    )
    cancellable: bool
    placed_at: UtcDatetime
    restaurant: RestaurantRefOut
    items: list[OrderItemOut]
    item_count: int
    currency: str
    total: int
    eta_minutes: int
    estimated_delivery_at: UtcDatetime | None
    delivery_address: DeliveryAddressOut
    timeline: list[TimelineOut] = Field(
        description="Calculated: the statuses reached, with when each began, then the scheduled ones "
        "(reached=false)."
    )
    next_update_at: UtcDatetime | None = Field(
        description="When the status will next change (for live tracking)."
    )
    approvals: list[OrderApprovalOut]
    cancelled_at: UtcDatetime | None
    cancel_reason: str | None
    replayed: bool = Field(
        default=False, description="True when this confirmation id had already placed this order."
    )
    message: str


class OrderSummaryOut(BaseModel):
    order_id: str
    status: OrderStatus = Field(
        description="The current status, calculated from the order's stored schedule at the moment of this "
        "request. Always up to date, whether or not the order was tracked before."
    )
    placed_at: UtcDatetime
    restaurant: RestaurantRefOut
    total: int
    item_count: int
    estimated_delivery_at: UtcDatetime | None


class OrdersOut(BaseModel):
    orders: list[OrderSummaryOut]
    next_cursor: str | None = Field(
        description="Pass as `cursor` to get older orders; null on the last page."
    )
