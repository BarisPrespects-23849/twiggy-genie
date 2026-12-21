"""Conversation state for Genie's state machine, and an owner-scoped store.

The state holds what code needs to decide the next step: the phase, the user's profile, safety
restrictions and stated limits (both only tighten), the options last shown, which dishes the user has
authorised, the cart as the server last reported it, and any pending consent step.

Secrets (the preview's confirmation id and approval tokens) live only here, server-side. They are left
out of `public()` and every event, and they never go into a model prompt. `to_dict()` includes them so
Phase 4D can persist a conversation in the server's own database; it must never be sent to a browser.

The store is keyed by (owner, conversation id): one user can never load another user's conversation,
and a missing or foreign conversation looks the same.
"""

import asyncio
import secrets
from dataclasses import asdict, dataclass, field
from typing import Any, Literal

Phase = Literal[
    "idle",  # nothing pending
    "clarifying",  # Genie asked one question
    "choosing",  # options were shown; "the second one" refers to them
    "awaiting_confirmation",  # a preview was shown; only an explicit yes next turn places it
    "awaiting_approval",  # place_order asked for a budget or high-value approval
    "awaiting_action",  # a destructive step (new cart, raised limit) needs a yes next turn
]


@dataclass
class Option:
    index: int  # 1-based, as shown to the user
    dish_id: str
    name: str
    price: int
    restaurant_id: str | None
    restaurant_name: str | None
    eta_minutes: int | None = None
    spice: int | None = None
    alternative: bool = False  # offered instead of what the user asked for: never added without a pick


@dataclass
class Limits:
    """What the user stated. Cart limits go to the server with add_to_cart and are enforced there."""

    max_total: int | None = None
    max_total_exclusive: bool = False
    max_eta_minutes: int | None = None
    max_spice: int | None = None
    min_spice: int | None = None  # search preference only ("something spicy")

    def per_dish_cap(self, quantity: int) -> int | None:
        """The highest unit price that can still fit the total for this quantity."""
        if self.max_total is None:
            return None
        ceiling = self.max_total - 1 if self.max_total_exclusive else self.max_total
        return max(ceiling // max(quantity, 1), 0)

    def cart_limits(self, diet: str | None, avoid: list[str]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        if self.max_total is not None:
            out["max_total"] = self.max_total
            out["max_total_exclusive"] = self.max_total_exclusive
        if self.max_eta_minutes is not None:
            out["max_eta_minutes"] = self.max_eta_minutes
        if self.max_spice is not None:
            out["max_spice"] = self.max_spice
        if diet is not None:
            out["diet"] = diet
        if avoid:
            out["avoid_allergens"] = avoid[:12]
        return out


@dataclass
class PendingPreview:
    confirmation_id: str  # secret
    total: int
    lines: list[tuple[str, int]]  # (name, quantity)
    restaurant_name: str
    preview_turn: int
    expires_at: float
    approvals_required: list[str] = field(default_factory=list)
    confirmed_turn: int | None = None  # the turn whose explicit yes authorised place_order


@dataclass
class PendingApproval:
    questions: list[dict[str, str]]  # {code, question, token (secret)}
    next_index: int  # the question currently asked
    asked_turn: int
    approved_tokens: list[str] = field(default_factory=list)  # secret
    approved_codes: list[str] = field(default_factory=list)
    confirmed_turn: int | None = None


@dataclass
class PendingAction:
    kind: Literal["switch_restaurant", "raise_limit", "cancel_order", "partial_order"]
    data: dict[str, Any]
    asked_turn: int
    confirmed_turn: int | None = None


@dataclass
class Conversation:
    owner: str
    id: str
    phase: Phase = "idle"
    turn: int = 0
    language: str = "en"
    profile: dict[str, Any] | None = None  # from get_profile
    restrictions: list[str] = field(default_factory=list)  # session allergen terms beyond the profile
    diet: str | None = None  # a stricter session diet, never looser than the profile
    limits: Limits = field(default_factory=Limits)
    requested: list[dict[str, Any]] = field(default_factory=list)  # [{dish, quantity}] in the user's words
    options: list[Option] = field(default_factory=list)
    last_search: dict[str, Any] | None = None  # arguments of the search behind `options`
    authorised: list[str] = field(default_factory=list)  # dish ids the user picked or named
    seen_dishes: dict[str, dict[str, Any]] = field(default_factory=dict)  # id -> {name, price, restaurant_id}
    seen_restaurants: list[str] = field(default_factory=list)
    cart: dict[str, Any] | None = None  # the last cart the server returned
    preview: PendingPreview | None = None
    approval: PendingApproval | None = None
    action: PendingAction | None = None
    last_question: str | None = None
    # The id of the question Genie is waiting on. Not a secret: the browser echoes it as `in_reply_to`, so
    # a delayed or duplicated "yes" sent for an earlier question cannot answer the current one.
    prompt_id: str | None = None
    # A multi-dish request waiting on one choice: {"lines": [[dish_id, quantity, name], ...],
    # "quantity": n} - the chosen option joins these lines (which were already resolved and checked).
    pending_order: dict[str, Any] | None = None
    pending_safety: list[str] = field(default_factory=list)  # terms asked about ("should I avoid egg?")
    last_order_id: str | None = None
    transcript: list[tuple[str, str]] = field(default_factory=list)  # last few (role, text)
    processed: dict[str, str] = field(default_factory=dict)  # message_id -> reply (dedupe)

    def cart_lines(self) -> list[dict[str, Any]]:
        return list((self.cart or {}).get("items") or [])

    def public(self) -> dict[str, Any]:
        """What a browser may see: no confirmation id, no tokens, no seen-id caches."""
        preview = None
        if self.preview is not None:
            preview = {
                "total": self.preview.total,
                "lines": self.preview.lines,
                "restaurant_name": self.preview.restaurant_name,
                "approvals_required": self.preview.approvals_required,
            }
        return {
            "id": self.id,
            "phase": self.phase,
            "turn": self.turn,
            "restrictions": self.restrictions,
            "diet": self.diet,
            "limits": asdict(self.limits),
            "options": [asdict(o) for o in self.options],
            "cart": self.cart,
            "preview": preview,
            "pending_question": self.last_question,
            "awaiting_reply_to": self.prompt_id,
            "last_order_id": self.last_order_id,
        }

    def to_dict(self) -> dict[str, Any]:
        """Everything, secrets included: for server-side persistence only (Phase 4D)."""
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Conversation":
        d = dict(data)
        d["limits"] = Limits(**d.get("limits", {}))
        d["options"] = [Option(**o) for o in d.get("options", [])]
        if d.get("preview"):
            p = dict(d["preview"])
            p["lines"] = [tuple(x) for x in p["lines"]]
            d["preview"] = PendingPreview(**p)
        if d.get("approval"):
            d["approval"] = PendingApproval(**d["approval"])
        if d.get("action"):
            d["action"] = PendingAction(**d["action"])
        d["transcript"] = [tuple(x) for x in d.get("transcript", [])]
        return cls(**d)


class ConversationNotFound(KeyError):
    pass


class ConversationStore:
    """In-memory, owner-scoped (Phase 4D replaces it with a database table behind the same methods)."""

    def __init__(self) -> None:
        self._items: dict[tuple[str, str], Conversation] = {}
        self._locks: dict[tuple[str, str], asyncio.Lock] = {}

    def create(self, owner: str) -> Conversation:
        conv = Conversation(owner=owner, id=secrets.token_urlsafe(12))
        self._items[(owner, conv.id)] = conv
        return conv

    def get(self, owner: str, conversation_id: str) -> Conversation:
        try:
            return self._items[(owner, conversation_id)]
        except KeyError:
            raise ConversationNotFound(conversation_id) from None

    def lock(self, owner: str, conversation_id: str) -> asyncio.Lock:
        self.get(owner, conversation_id)
        return self._locks.setdefault((owner, conversation_id), asyncio.Lock())
