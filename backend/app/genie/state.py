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
    kind: Literal["switch_restaurant", "raise_limit", "cancel_order", "partial_order", "unknown_allergy"]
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
    # The rest of the request behind `options`: {"wishes", "kitchens", "implied": search arguments Genie
    # chose itself ("cheaper" becomes a price to stay under) and must never call the user's limit, "shown":
    # kinds of dish already offered, "refused": kinds turned down, "told": explanations already given, "own":
    # the wishes they put in words, "pick": Genie's suggestion, "focus"/"pair": the option(s) last talked
    # about, "count": how many they want of the one they still have to name, "since": the turn this list was
    # first shown, "which_list": the turn Genie asked which earlier list they mean}.
    looking: dict[str, Any] = field(default_factory=dict)
    # Lists shown before the one on screen, oldest first: {"options", "search", "looking"}. For "go back to
    # the first ones" and "I'd rather have option 3". Emptied when a restriction or limit changes.
    past: list[dict[str, Any]] = field(default_factory=list)
    # Foods they don't want, by name: {"paneer": False (this order), "mushroom": True (this conversation)}. No
    # allergy and no diet: nothing on the server knows them (app/genie/leaveout.py).
    left_out: dict[str, bool] = field(default_factory=dict)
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
    # "Which of your usual orders?": {"baskets", "wanted", "turn"}. Counts only for the next message.
    usuals: dict[str, Any] | None = None
    # "A dosa each", and Genie asked for how many people: {"text", "intent", "unsure", "of": places of the
    # items meant, "turn"}. Counts only for the next message.
    heads: dict[str, Any] | None = None
    pending_safety: list[str] = field(default_factory=list)  # terms asked about ("should I avoid egg?")
    ingredient_asked: int = 0  # times Genie asked which ingredient caused a reaction, without an answer
    # The user reacts to something nobody could name. Genie then suggests nothing, and adds a dish only after
    # a yes to that dish (`risk_accepted`: dish ids).
    unknown_allergy: bool = False
    risk_accepted: list[str] = field(default_factory=list)
    # Terms asked about and not answered yet: left out of every search and blocked at the preview, but not
    # recorded as a restriction (never sent to the cart's limits or the user's other chats).
    unconfirmed: list[str] = field(default_factory=list)
    # Of `unconfirmed`: what is about somebody else. True: the user said yes, so it is left out until this
    # order is placed. Never saved for the user: not in `restrictions`, not in the cart's limits. The server
    # reads what is true here for every other way to the cart (`load_shopper`).
    theirs: dict[str, bool] = field(default_factory=dict)
    nameless_theirs: bool = False  # the reaction nobody has named an ingredient for is somebody else's
    # The request that was interrupted by a safety question: {"text", "intent" | None}. It continues after
    # the answer, so the user doesn't have to repeat it.
    pending_request: dict[str, Any] | None = None
    last_order_id: str | None = None
    address: str = ""  # the host's fingerprint of the delivery address `profile` was read with
    # Set by the host before a turn (Phase 4D): the cart may have changed out of this chat's sight, so it
    # must be re-read and any pending confirmation dropped; and restrictions from the user's other chats.
    resync: bool = False
    cart_moved: bool = False  # why: the cart itself, by a button or another client
    profile_change: str = ""  # "budget", or "rules": diet, allergens or address, so old options don't count
    inherited: list[str] = field(default_factory=list)
    told_elsewhere: list[str] = field(default_factory=list)  # confirmed in another chat for somebody else
    transcript: list[tuple[str, str]] = field(default_factory=list)  # last few (role, text)
    processed: dict[str, str] = field(default_factory=dict)  # message_id -> reply (dedupe)

    def cart_lines(self) -> list[dict[str, Any]]:
        return list((self.cart or {}).get("items") or [])

    def avoiding(self) -> list[str]:
        """What Genie leaves out of its offers: the restrictions, and what it has asked about."""
        return sorted({*self.restrictions, *self.unconfirmed})

    def for_others(self) -> set[str]:
        """Confirmed: left out of this order for somebody who eats with them."""
        return {x for x, yes in self.theirs.items() if yes}

    def open_terms(self) -> list[str]:
        """Asked about and not answered."""
        return [x for x in self.unconfirmed if not self.theirs.get(x)]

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

    def to_record(self) -> tuple[dict[str, Any], dict[str, Any]]:
        """(state, secrets): the state with every secret blanked, and the secrets alone, so they can be
        stored apart and never reach a transcript, an event or an API response."""
        self.compact()
        state = self.to_dict()
        secret: dict[str, Any] = {}
        if state.get("preview"):
            secret["confirmation_id"] = state["preview"]["confirmation_id"]
            state["preview"]["confirmation_id"] = ""
        if state.get("approval"):
            a = state["approval"]
            secret["approval_tokens"] = [q.get("token", "") for q in a["questions"]]
            secret["approved_tokens"] = list(a["approved_tokens"])
            for q in a["questions"]:
                q["token"] = ""
            a["approved_tokens"] = []
        for key in ("owner", "id"):  # the database row holds these
            state.pop(key, None)
        return state, secret

    @classmethod
    def from_record(
        cls,
        owner: str,
        conversation_id: str,
        state: dict[str, Any],
        secret: dict[str, Any],
        *,
        view_only: bool = False,
    ) -> "Conversation":
        """The inverse of `to_record`. A preview or approval whose secret is missing is dropped (never
        half-restored): Genie then shows a fresh preview instead of trusting a stale one. `view_only` keeps
        them, secret-less, for `public()` (a page reload); such a Conversation must never run a turn."""
        d = {**state, "owner": owner, "id": conversation_id}
        if view_only:
            return cls.from_dict({k: v for k, v in d.items() if k in cls.__dataclass_fields__})
        if d.get("preview"):
            if secret.get("confirmation_id"):
                d["preview"] = {**d["preview"], "confirmation_id": secret["confirmation_id"]}
            else:
                d["preview"] = d["approval"] = None
                d["phase"] = "idle"
        if d.get("approval"):
            tokens = list(secret.get("approval_tokens") or [])
            a = d["approval"]
            if len(tokens) != len(a["questions"]):
                d["preview"] = d["approval"] = None
                d["phase"] = "idle"
            else:
                d["approval"] = {
                    **a,
                    "questions": [{**q, "token": tok} for q, tok in zip(a["questions"], tokens, strict=True)],
                    "approved_tokens": list(secret.get("approved_tokens") or []),
                }
        known = {f for f in cls.__dataclass_fields__}
        return cls.from_dict({k: v for k, v in d.items() if k in known})

    def compact(self) -> None:
        """Bound what grows with a long conversation. Never trimmed: restrictions, diet, limits, pending
        steps, the cart and the last order (all safety- or consent-critical)."""
        self.seen_dishes = dict(list(self.seen_dishes.items())[-300:])
        self.seen_restaurants = self.seen_restaurants[-100:]
        self.authorised = self.authorised[-100:]
        self.transcript = self.transcript[-8:]
        self.processed = dict(list(self.processed.items())[-20:])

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
        # Fields that a newer version saved are left out: a rollback to this version keeps the conversation.
        return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})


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
