"""The chat API and its streamed events: the contract the Next.js frontend codes against.

Every event has the same envelope (version 1):

    {"v": 1, "seq": 17, "type": "cart.updated", "conversation_id": "...", "turn_id": "...",
     "at": "2026-12-21T18:03:11.402Z", "summary": "Added 2 × Idli Sambar.", "data": {...}}

`seq` increases by one per event within a conversation and is the SSE `id`; send it back as
`Last-Event-ID` (or `?after=`) to resume. `type` selects the `data` model below. Within version 1, fields
are only added, never renamed or removed; a breaking change would be version 2.

The frontend renders from `data`, never by parsing `summary` or the assistant's prose. Prices, ETAs,
availability and safety receipts in every card come from MCP tool results, never from the model.
"""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.checkout import UtcDatetime

EVENT_VERSION = 1


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


# ---------------------------------------------------------------- cards


class DishCard(Model):
    dish_id: str
    name: str
    price: int = Field(description="₹ per unit, from the catalogue.")
    veg_type: Literal["veg", "egg", "nonveg"] | None = None
    spice: int | None = Field(default=None, description="0 (not spicy) to 5.")
    rating: float | None = None
    eta_minutes: int | None = None
    allergens: list[str] = Field(default_factory=list, description="Declared by the restaurant.")
    restaurant_id: str | None = None
    restaurant_name: str | None = None
    receipt: list[str] = Field(
        default_factory=list,
        description='Why it is safe, from the filters the server applied: ["veg", "no peanut"].',
    )


class RestaurantCard(Model):
    restaurant_id: str
    name: str
    cuisine: str | None = None
    rating: float | None = None
    accepting_orders: bool = True
    matching_dishes: int | None = None
    note: str | None = Field(default=None, description="Server note, e.g. that a description was removed.")
    dishes: list[DishCard] = Field(default_factory=list)


class NoMatch(Model):
    summary: str
    blocked_for_safety: dict[str, int] | None = None
    closest: list[DishCard] = Field(
        default_factory=list, description="Safe dishes; never added without a pick."
    )


class RestaurantResults(Model):
    query: str | None = None
    total_matches: int = 0
    restaurants: list[RestaurantCard] = Field(default_factory=list)
    no_match: NoMatch | None = None


class MenuResults(Model):
    restaurant: RestaurantCard
    hidden_for_safety: int = Field(default=0, description="Dishes hidden because of diet or allergens.")


class ComparisonOption(Model):
    index: int = Field(description="What the user types or taps to choose it (1-based).")
    dish: DishCard


class ComparisonResult(Model):
    prompt_id: str | None = Field(default=None, description="Send as in_reply_to when choosing.")
    alternative: bool = Field(
        default=False, description="Offered instead of what was asked; nothing was added."
    )
    options: list[ComparisonOption]
    cheapest: int | None = None
    fastest: int | None = None
    mildest: int | None = None


class CartLine(Model):
    dish_id: str
    name: str
    quantity: int
    unit_price: int
    line_total: int
    veg_type: str | None = None
    spice: int | None = None
    allergens: list[str] = Field(default_factory=list)
    problems: list[str] = Field(default_factory=list, description="Why this item blocks checkout now.")


class CartSnapshot(Model):
    cart_version: int
    restaurant_id: str | None = None
    restaurant_name: str | None = None
    items: list[CartLine] = Field(default_factory=list)
    total: int = 0
    eta_minutes: int | None = None
    limits: dict[str, Any] | None = Field(
        default=None, description="Limits the user stated; they only tighten."
    )
    ready_for_checkout: bool = False
    blocking: list[dict[str, str]] = Field(default_factory=list)
    approvals_needed: list[str] = Field(default_factory=list)
    last_action: str | None = None


class CheckoutLine(Model):
    dish_id: str
    name: str
    quantity: int
    unit_price: int
    line_total: int


class CheckoutSummary(Model):
    """The preview. The confirmation id behind it stays on the server: the browser approves with a reply
    ("yes" plus the prompt id), never with the id itself."""

    restaurant_id: str | None = None
    restaurant_name: str
    items: list[CheckoutLine]
    total: int
    eta_minutes: int | None = None
    deliver_to: str | None = None
    expires_in_seconds: int | None = None
    checks: dict[str, str] | None = None
    approvals_required: list[str] = Field(
        default_factory=list, description="Gates asked one at a time after yes."
    )
    allergen_notice: str | None = None


class ReplyButton(Model):
    label: str
    reply: str = Field(description="Send this text as the message, with in_reply_to = prompt_id.")


class ConfirmationAction(Model):
    prompt_id: str | None
    action: Literal["place_order"] = "place_order"
    total: int
    held: bool = Field(default=False, description="Still waiting after an unrelated message.")
    accept: ReplyButton = ReplyButton(label="Yes, place it", reply="yes")
    decline: ReplyButton = ReplyButton(label="No", reply="no")


class ApprovalRequest(Model):
    prompt_id: str | None
    code: str
    question: str = Field(description="The server's own wording of the spending gate.")
    step: int
    of: int
    accept: ReplyButton = ReplyButton(label="Yes, approve", reply="yes")
    decline: ReplyButton = ReplyButton(label="No", reply="no")


class TimelineStep(Model):
    status: str
    reached: bool
    at: UtcDatetime | None = None


class OrderTimeline(Model):
    source: Literal["placed", "track", "cancel"]
    order_id: str
    status: str
    cancellable: bool | None = None
    restaurant_name: str | None = None
    total: int | None = None
    placed_at: UtcDatetime | None = None
    estimated_delivery_at: UtcDatetime | None = None
    steps: list[TimelineStep]


# ---------------------------------------------------------------- event payloads


class MessageReceived(Model):
    client_message_id: str
    text: str
    in_reply_to: str | None = None


class TurnStarted(Model):
    turn: int


class AgentActivity(Model):
    kind: Literal["progress", "safety", "notice"]
    check: str | None = Field(
        default=None, description="Machine-readable reason, e.g. allergen, stale_reply."
    )
    details: dict[str, Any] = Field(default_factory=dict)


class ToolStarted(Model):
    call_id: int
    tool: str
    label: str
    args: dict[str, Any]
    origin: str


class ToolCompleted(Model):
    call_id: int
    tool: str
    ok: bool
    code: str | None = None
    uncertain: bool = False
    duration_ms: int | None = None


class Clarification(Model):
    question: str
    kind: str | None = None
    prompt_id: str | None = None


class AssistantMessage(Model):
    text: str
    prompt_id: str | None = None
    # Whose data the text quotes, if that has to be credited beside it. Left out otherwise.
    source: Literal["open-meteo"] | None = Field(default=None, exclude_if=lambda v: v is None)


class ErrorPayload(Model):
    code: str
    message: str
    recoverable: bool = True


class TurnCompleted(Model):
    status: Literal["completed", "failed", "interrupted"]
    phase: str | None = None
    prompt_id: str | None = Field(default=None, description="Echo as in_reply_to on the next message.")


class StreamReplay(Model):
    reason: Literal["duplicate_message"]
    turn_id: str


EVENT_TYPES: dict[str, type[Model]] = {
    "message.received": MessageReceived,
    "turn.started": TurnStarted,
    "agent.activity": AgentActivity,
    "tool.started": ToolStarted,
    "tool.completed": ToolCompleted,
    "results.restaurants": RestaurantResults,
    "results.dishes": MenuResults,
    "results.comparison": ComparisonResult,
    "clarification.requested": Clarification,
    "cart.updated": CartSnapshot,
    "checkout.preview": CheckoutSummary,
    "confirmation.requested": ConfirmationAction,
    "approval.requested": ApprovalRequest,
    "order.placed": OrderTimeline,
    "order.status": OrderTimeline,
    "assistant.message": AssistantMessage,
    "error": ErrorPayload,
    "turn.completed": TurnCompleted,
}
CONTROL_TYPES: dict[str, type[Model]] = {"stream.replay": StreamReplay}  # not persisted, no seq


class EventOut(Model):
    v: int = EVENT_VERSION
    seq: int
    type: str
    conversation_id: str
    turn_id: str
    at: UtcDatetime
    summary: str
    data: dict[str, Any]


# ---------------------------------------------------------------- REST bodies


class ConversationCreate(Model):
    title: str | None = Field(default=None, max_length=80)


class ConversationOut(Model):
    id: str
    title: str
    phase: str
    awaiting_reply_to: str | None = Field(description="Echo as in_reply_to when answering Genie's question.")
    turn_count: int
    last_seq: int = Field(description="The latest event seq; resume streaming after it.")
    running_turn_id: str | None = None
    created_at: UtcDatetime
    updated_at: UtcDatetime


class ConversationList(Model):
    conversations: list[ConversationOut]
    next_before: UtcDatetime | None = None


class MessageOut(Model):
    turn_id: str
    number: int
    role: Literal["user", "assistant"]
    text: str
    status: str
    prompt_id: str | None = None
    at: UtcDatetime


class ConversationDetail(ConversationOut):
    """Everything to restore the chat view after a refresh: messages, the current cart and pending step
    as Genie last saw them (no secrets), and the events of the latest turn for its cards."""

    messages: list[MessageOut]
    state: dict[str, Any]
    restrictions: list[str]
    diet: str | None


class MessageIn(Model):
    client_message_id: str = Field(
        min_length=8,
        max_length=64,
        pattern=r"^[A-Za-z0-9_\-]+$",
        description="A fresh random id per message (e.g. a UUID). Resending the same id never repeats work.",
    )
    text: str = Field(min_length=1, max_length=1000)
    in_reply_to: str | None = Field(
        default=None,
        max_length=32,
        description="The prompt_id of the question being answered. Required for a yes to count.",
    )


class RestrictionsOut(Model):
    allergens: list[str]
    diet: str | None
    this_order: list[str] = Field(
        default_factory=list, description="Left out for somebody who eats with the user, until they order."
    )
    updated_at: datetime | None = None
