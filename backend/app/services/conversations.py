"""Genie conversations in Postgres: every query is scoped by user_id, and every transaction is short.

Nothing here waits on a model or an MCP call. A turn is *claimed* in one transaction (the user message is
recorded and the turn marked running), its events are appended one short transaction each while it runs,
and it is *finished* in one transaction that saves the agent state, the reply and the final event. The
agent runs between those, holding no database connection.

Concurrency:
- At most one running turn per user, enforced by a partial unique index: two tabs or devices cannot drive
  the user's single cart at the same time. A second message gets 409 TURN_IN_PROGRESS.
- A turn holds a lease. A process that dies mid-turn leaves a running row whose lease expires; the next
  claim marks it `interrupted`, and the next turn re-reads the cart and drops any pending confirmation.
- `client_message_id` is unique per conversation: a retried submission never starts a second turn.

What changes outside a conversation:
- The cart, the profile and the address can change between two messages (a button, another chat, an agent).
  Each claim compares them with what this conversation last saw, in one query. If something differs, the turn
  starts by reading it again, and a question that waited for a yes is dropped.
- `awaiting_reply_to` is shown only while a yes would still count (`open_questions`, the same comparison).
"""

import hashlib
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Literal

from sqlalchemy import bindparam, cast, exists, func, or_, select, text, update
from sqlalchemy.dialects.postgresql import JSONB, distinct_on
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.domain.normalize import normalize_allergens
from app.domain.policy import stricter_diet
from app.models import (
    Address,
    Cart,
    CartItem,
    ChatRestriction,
    CheckoutPreview,
    Conversation,
    ConversationEvent,
    ConversationTurn,
    UserProfile,
)
from app.services.catalogue import for_others

LEASE = timedelta(seconds=150)  # longer than Genie's 90 s turn limit, so a live turn never loses it
MAX_CONVERSATIONS = 100
MAX_TURNS = 500
MAX_RESTRICTIONS = 40
TITLE_CHARS = 60
DEFAULT_TITLE = "New chat"

# The phases in which a plain yes changes something.
CONSENT_PHASES = frozenset({"awaiting_confirmation", "awaiting_approval", "awaiting_action"})
# What changed since this conversation's last turn. "rules": the diet, an allergen or where it is delivered,
# which also makes the options it showed outdated. "budget": only the usual budget.
ProfileChange = Literal["", "budget", "rules"]

_NOT_FOUND = AppError(404, "NOT_FOUND", "Conversation not found.")


@dataclass
class Claim:
    turn: ConversationTurn
    conversation_id: uuid.UUID
    state: dict[str, Any]
    secrets: dict[str, Any]
    first_seq: int  # the seq of this turn's message.received event
    duplicate: bool = False  # the same client_message_id was already submitted
    resync: bool = False
    cart_moved: bool = False  # not by a turn of any conversation: a cart button or another client
    profile_change: ProfileChange = ""
    address: str = ""  # a fingerprint of the delivery address as it is now
    inherited: list[str] = field(default_factory=list)
    restrictions: list[str] = field(default_factory=list)
    # confirmed in the user's other chats for somebody else, in this order
    told_elsewhere: list[str] = field(default_factory=list)
    diet: str | None = None
    received: ConversationEvent | None = None  # this turn's message.received, as committed


def _owned(
    db: Session, user_id: uuid.UUID, conversation_id: uuid.UUID, *, lock: bool = False
) -> Conversation:
    q = select(Conversation).where(Conversation.id == conversation_id, Conversation.user_id == user_id)
    conv = db.scalar(q.with_for_update() if lock else q)
    if conv is None:
        raise _NOT_FOUND
    return conv


def create(db: Session, user_id: uuid.UUID, title: str | None = None) -> Conversation:
    count = db.scalar(select(func.count()).select_from(Conversation).where(Conversation.user_id == user_id))
    if (count or 0) >= MAX_CONVERSATIONS:
        raise AppError(
            409,
            "CONVERSATION_LIMIT",
            f"You have {MAX_CONVERSATIONS} conversations. Delete one to start another.",
        )
    conv = Conversation(
        user_id=user_id, title=(title or DEFAULT_TITLE).strip()[:TITLE_CHARS] or DEFAULT_TITLE
    )
    db.add(conv)
    db.commit()
    return conv


def list_for(
    db: Session, user_id: uuid.UUID, *, limit: int, before: datetime | None = None
) -> list[Conversation]:
    q = select(Conversation).where(Conversation.user_id == user_id)
    if before is not None:
        q = q.where(Conversation.updated_at < before)
    return list(db.scalars(q.order_by(Conversation.updated_at.desc(), Conversation.id).limit(limit)))


def get(db: Session, user_id: uuid.UUID, conversation_id: uuid.UUID) -> Conversation:
    return _owned(db, user_id, conversation_id)


def running_turn(
    db: Session, user_id: uuid.UUID, conversation_id: uuid.UUID, now: datetime
) -> ConversationTurn | None:
    return db.scalar(
        select(ConversationTurn).where(
            ConversationTurn.conversation_id == conversation_id,
            ConversationTurn.user_id == user_id,
            ConversationTurn.status == "running",
            ConversationTurn.lease_expires_at > now,
        )
    )


def turns(
    db: Session, user_id: uuid.UUID, conversation_id: uuid.UUID, *, limit: int
) -> list[ConversationTurn]:
    _owned(db, user_id, conversation_id)
    rows = db.scalars(
        select(ConversationTurn)
        .where(ConversationTurn.conversation_id == conversation_id, ConversationTurn.user_id == user_id)
        .order_by(ConversationTurn.number.desc())
        .limit(limit)
    )
    return list(reversed(list(rows)))


def delete(db: Session, user_id: uuid.UUID, conversation_id: uuid.UUID, now: datetime) -> None:
    """Deleting drops the conversation's state with any pending confirmation id, so nothing can approve
    that order afterwards. Refused while a turn is running: the turn could be placing an order. What the
    user confirmed for somebody who eats with them goes on: it is about the order, not about this chat."""
    conv = _owned(db, user_id, conversation_id, lock=True)
    busy = running_turn(db, user_id, conversation_id, now)
    if busy is not None:
        raise AppError(
            409,
            "TURN_IN_PROGRESS",
            "A message is still being handled in this conversation.",
            turn_id=str(busy.id),
        )
    theirs = _confirmed(conv.state)
    db.delete(conv)
    db.flush()
    if theirs:
        _hold_for_others(db, user_id, theirs)
    db.commit()


# One statement per event: the conversation row is updated (taking its row lock until commit, so seqs are
# gapless and ordered) and the event inserted with that seq, returning what the envelope needs.
_ADD_EVENT = text(
    """
    WITH s AS (
        UPDATE conversations SET next_seq = next_seq + 1 WHERE id = :cid RETURNING next_seq
    )
    INSERT INTO conversation_events (conversation_id, turn_id, seq, type, summary, data)
    SELECT :cid, :tid, s.next_seq, :type, :summary, :data FROM s
    RETURNING id, seq, created_at
    """
).bindparams(
    bindparam("cid", type_=PG_UUID(as_uuid=True)),
    bindparam("tid", type_=PG_UUID(as_uuid=True)),
    bindparam("data", type_=JSONB),
)


def _add_event(
    db: Session,
    conversation_id: uuid.UUID,
    turn_id: uuid.UUID,
    type_: str,
    summary: str,
    data: dict[str, Any],
) -> ConversationEvent | None:
    """Append an event in the caller's transaction. None if the conversation was deleted meanwhile. The
    returned object is detached (built from the RETURNING row), for the envelope only."""
    row = db.execute(
        _ADD_EVENT,
        {"cid": conversation_id, "tid": turn_id, "type": type_, "summary": summary, "data": data},
    ).one_or_none()
    if row is None:
        return None
    return ConversationEvent(
        id=row.id,
        conversation_id=conversation_id,
        turn_id=turn_id,
        seq=row.seq,
        type=type_,
        summary=summary,
        data=data,
        created_at=row.created_at,
    )


def _restrictions(db: Session, user_id: uuid.UUID) -> ChatRestriction | None:
    return db.get(ChatRestriction, user_id)


@dataclass(frozen=True)
class _Outside:
    """What a conversation depends on and does not own, as it is now."""

    cart_version: int | None
    cart_filled: bool
    limited: bool  # a spending, time or spice limit waits in the cart
    profile: dict[str, Any]
    address: str
    for_others: frozenset[str] = frozenset()  # left out for somebody else, in any conversation
    preview_version: int | None = None  # the cart version of the user's one live, unexpired preview


def _outside(db: Session, user_id: uuid.UUID, now: datetime) -> _Outside:
    a, p = Address, UserProfile
    row = db.execute(
        select(
            Cart.version,
            exists().where(CartItem.cart_id == Cart.id).label("filled"),
            or_(*(c.is_not(None) for c in (Cart.max_total, Cart.max_eta_minutes, Cart.max_spice))).label(
                "limited"
            ),
            p.diet,
            p.allergens,
            p.extra_allergens,
            p.default_budget,
            a.id.label("address_id"),
            a.city,
            a.label,
            a.line1,
            a.lat,
            a.lng,
            CheckoutPreview.cart_version.label("preview_version"),
            for_others().label("for_others"),
        )
        .select_from(p)
        .outerjoin(Cart, Cart.user_id == p.user_id)
        .outerjoin(a, (a.user_id == p.user_id) & a.is_default)
        .outerjoin(
            CheckoutPreview,
            (CheckoutPreview.user_id == p.user_id)
            & CheckoutPreview.superseded_at.is_(None)
            & CheckoutPreview.used_at.is_(None)
            & (CheckoutPreview.expires_at > now),
        )
        .where(p.user_id == user_id)
    ).one()
    where = f"{row.address_id}|{row.city}|{row.label}|{row.line1}|{row.lat}|{row.lng}"
    return _Outside(
        cart_version=row.version,
        cart_filled=bool(row.filled),
        limited=bool(row.limited),
        profile={
            "city": row.city,
            "diet": row.diet,
            "allergens": sorted([*row.allergens, *row.extra_allergens]),
            "default_budget": row.default_budget,
        },
        address=hashlib.sha256(where.encode()).hexdigest()[:16],
        for_others=frozenset(row.for_others or ()),
        preview_version=row.preview_version,
    )


def _limited(cart: dict[str, Any]) -> bool:
    limits = cart.get("limits") or {}
    return any(limits.get(k) is not None for k in ("max_total", "max_eta_minutes", "max_spice"))


def _cart_moved(state: dict[str, Any], outside: _Outside) -> bool:
    """Whether the cart is another one than this conversation last saw. Two empty carts are the same cart,
    unless limits wait in it, or were there and are gone (their order was placed): that saves reading it
    again after every order."""
    seen = state.get("cart") or {}
    if seen.get("cart_version") == outside.cart_version:
        return False
    return outside.cart_filled or outside.limited or bool(seen.get("items") or _limited(seen))


def _profile_change(state: dict[str, Any], outside: _Outside) -> ProfileChange:
    seen = state.get("profile")
    if not seen:
        return ""  # nothing was read yet
    if state.get("address") != outside.address or any(
        seen.get(k) != outside.profile[k] for k in ("city", "diet", "allergens")
    ):
        return "rules"
    return "" if seen.get("default_budget") == outside.profile["default_budget"] else "budget"


def open_questions(
    db: Session, user_id: uuid.UUID, convs: list[Conversation], now: datetime
) -> set[uuid.UUID]:
    """The conversations whose last question can still be answered. For a yes this is what the next turn
    checks before it lets one count; an order also needs the user's live preview, made from this cart."""
    asking = [c for c in convs if c.awaiting_reply_to]
    if not asking:
        return set()
    outside = _outside(db, user_id, now)
    since = min((c.last_turn_at for c in asking if c.last_turn_at), default=now)
    turn = ConversationTurn
    latest = db.execute(
        select(turn.conversation_id, turn.started_at, turn.status)
        .where(
            turn.user_id == user_id,
            (turn.started_at >= since) | turn.conversation_id.in_([c.id for c in asking]),
        )
        .ext(distinct_on(turn.conversation_id))
        .order_by(turn.conversation_id, turn.number.desc())
    ).all()

    def holds(c: Conversation) -> bool:
        state = c.state or {}
        if any(t.conversation_id == c.id and t.status in ("running", "interrupted") for t in latest):
            return False
        change = _profile_change(state, outside)
        if c.phase not in CONSENT_PHASES:
            return change != "rules"
        elsewhere = any(
            t.conversation_id != c.id and c.last_turn_at is not None and t.started_at >= c.last_turn_at
            for t in latest
        )
        if change or elsewhere or _cart_moved(state, outside):
            return False
        return c.phase == "awaiting_action" or outside.preview_version == outside.cart_version

    return {c.id for c in asking if holds(c)}


def claim(
    db: Session,
    user_id: uuid.UUID,
    conversation_id: uuid.UUID,
    *,
    client_message_id: str,
    text: str,
    in_reply_to: str | None,
    now: datetime,
    received: dict[str, Any],
) -> Claim:
    conv = _owned(db, user_id, conversation_id, lock=True)
    db.execute(  # a turn whose process died: its lease has run out
        update(ConversationTurn)
        .where(
            ConversationTurn.user_id == user_id,
            ConversationTurn.status == "running",
            ConversationTurn.lease_expires_at <= now,
        )
        .values(status="interrupted", finished_at=now, error_code="LEASE_EXPIRED")
    )
    existing = db.scalar(
        select(ConversationTurn).where(
            ConversationTurn.conversation_id == conversation_id,
            ConversationTurn.client_message_id == client_message_id,
        )
    )
    if existing is not None:
        db.commit()
        if existing.user_text != text or existing.in_reply_to != in_reply_to:
            raise AppError(
                409,
                "IDEMPOTENCY_CONFLICT",
                "This client_message_id was already used for a different message.",
                turn_id=str(existing.id),
            )
        first = db.scalar(
            select(func.min(ConversationEvent.seq)).where(ConversationEvent.turn_id == existing.id)
        )
        return Claim(existing, conversation_id, {}, {}, int(first or 1), duplicate=True)

    busy = db.scalar(
        select(ConversationTurn).where(
            ConversationTurn.user_id == user_id, ConversationTurn.status == "running"
        )
    )
    if busy is not None:
        db.commit()
        raise AppError(
            409,
            "TURN_IN_PROGRESS",
            "Genie is still answering your previous message. Follow it, or try again when it finishes.",
            conversation_id=str(busy.conversation_id),
            turn_id=str(busy.id),
        )
    if conv.turn_count >= MAX_TURNS:
        db.commit()
        raise AppError(
            409, "CONVERSATION_FULL", f"This conversation has {MAX_TURNS} messages. Start a new one."
        )

    previous = db.scalar(
        select(ConversationTurn.status)
        .where(ConversationTurn.conversation_id == conversation_id)
        .order_by(ConversationTurn.number.desc())
        .limit(1)
    )
    since = conv.last_turn_at
    elsewhere = since is not None and bool(
        db.scalar(
            select(
                exists().where(
                    ConversationTurn.user_id == user_id,
                    ConversationTurn.conversation_id != conversation_id,
                    ConversationTurn.started_at >= since,  # ties count: re-reading is the safe side
                )
            )
        )
    )
    state, secrets = dict(conv.state or {}), dict(conv.secrets or {})
    outside = _outside(db, user_id, now)
    moved, change = _cart_moved(state, outside), _profile_change(state, outside)
    waiting = conv.phase in CONSENT_PHASES
    row = _restrictions(db, user_id)
    told_elsewhere = sorted(outside.for_others - _confirmed(state))
    had = set(state.get("restrictions") or [])
    allergens = sorted(had | set(row.allergens if row else []))
    inherited = [a for a in allergens if a not in had]
    diet = state.get("diet")
    if row is not None and row.diet is not None:
        tighter = row.diet if diet is None else stricter_diet(diet, row.diet)
        if tighter != diet:
            inherited.append(f"diet:{tighter}")
            diet = tighter

    turn = ConversationTurn(
        conversation_id=conversation_id,
        user_id=user_id,
        number=conv.turn_count + 1,
        client_message_id=client_message_id,
        user_text=text,
        in_reply_to=in_reply_to,
        status="running",
        started_at=now,
        lease_expires_at=now + LEASE,
    )
    db.add(turn)
    conv.turn_count += 1
    if conv.title == DEFAULT_TITLE and conv.turn_count == 1:
        conv.title = " ".join(text.split())[:TITLE_CHARS] or DEFAULT_TITLE
    try:
        db.flush()
        event = _add_event(db, conversation_id, turn.id, "message.received", "Message received.", received)
        db.commit()
    except IntegrityError as exc:  # lost a race for the one running turn per user
        db.rollback()
        raise AppError(
            409,
            "TURN_IN_PROGRESS",
            "Genie is still answering your previous message.",
            conversation_id=str(conversation_id),
        ) from exc
    assert event is not None
    return Claim(
        turn,
        conversation_id,
        state,
        secrets,
        event.seq,
        # A changed profile alone also asks for a fresh look: it can make a dish in the cart unsuitable.
        resync=previous == "interrupted"
        or elsewhere
        or moved
        or (bool(change) and (waiting or outside.cart_filled)),
        cart_moved=moved and not elsewhere and previous != "interrupted",
        profile_change=change,
        address=outside.address,
        inherited=inherited,
        restrictions=allergens,
        told_elsewhere=told_elsewhere,
        diet=diet,
        received=event,
    )


def append_event(
    db: Session,
    conversation_id: uuid.UUID,
    turn_id: uuid.UUID,
    type_: str,
    summary: str,
    data: dict[str, Any],
) -> ConversationEvent | None:
    event = _add_event(db, conversation_id, turn_id, type_, summary, data)
    db.commit()
    return event


def finish(
    db: Session,
    user_id: uuid.UUID,
    conversation_id: uuid.UUID,
    turn_id: uuid.UUID,
    *,
    status: str,
    now: datetime,
    reply: str | None,
    prompt_id: str | None,
    phase: str | None,
    error_code: str | None,
    state: dict[str, Any] | None,
    secrets: dict[str, Any] | None,
    completed: tuple[str, str, dict[str, Any]],
) -> ConversationEvent | None:
    """Save the agent state, close the turn and record the final event, in one transaction. With `state`
    None (an interrupted turn) the stored state is left as it was before the turn."""
    conv = db.scalar(
        select(Conversation)
        .where(Conversation.id == conversation_id, Conversation.user_id == user_id)
        .with_for_update()
    )
    if conv is None:
        db.rollback()
        return None
    if state is not None:
        conv.state, conv.secrets = state, secrets or {}
        conv.phase = phase or "idle"
        conv.awaiting_reply_to = prompt_id
        _remember_restrictions(db, user_id, state.get("restrictions") or [], state.get("diet"), now)
    conv.updated_at = conv.last_turn_at = now
    db.execute(
        update(ConversationTurn)
        .where(ConversationTurn.id == turn_id, ConversationTurn.user_id == user_id)
        .values(
            status=status,
            assistant_text=reply,
            prompt_id=prompt_id,
            phase=phase,
            error_code=error_code,
            finished_at=now,
        )
    )
    event = _add_event(db, conversation_id, turn_id, *completed)
    db.commit()
    return event


def _remember_restrictions(
    db: Session, user_id: uuid.UUID, allergens: list[str], diet: str | None, now: datetime
) -> None:
    """Union into the user's chat restrictions (tighten only)."""
    if not allergens and diet is None:
        return
    row = _restrictions(db, user_id)
    if row is None:
        row = ChatRestriction(user_id=user_id, allergens=[], diet=None)
        db.add(row)
    merged = sorted(set(row.allergens) | set(allergens))
    if len(merged) > MAX_RESTRICTIONS:  # never drop a stated term silently
        raise AppError(422, "TOO_MANY_RESTRICTIONS", "Too many chat restrictions; set them in your profile.")
    row.allergens = merged
    if diet is not None:
        row.diet = diet if row.diet is None else stricter_diet(row.diet, diet)
    row.updated_at = now


# ---------------------------------------------------------------- left out for somebody else, in this order
#
# "My son is allergic to peanuts", and a yes: no peanut in this order. It is nobody's saved allergy, so it is
# in no profile, no chat restriction and no cart limit. It is in the state of the conversations (`theirs`,
# true), and `load_shopper` reads it there, so another chat, a button and an agent are held to it as well.


def _confirmed(state: dict[str, Any] | None) -> set[str]:
    return {x for x, yes in ((state or {}).get("theirs") or {}).items() if yes is True}


def _with_theirs(db: Session, user_id: uuid.UUID) -> list[Conversation]:
    """Locked in one order, so two of these never wait for each other."""
    q = select(Conversation).where(
        Conversation.user_id == user_id, Conversation.state["theirs"].op("<>")(cast({}, JSONB))
    )
    return list(db.scalars(q.order_by(Conversation.id).with_for_update()))


def _without(conv: Conversation, terms: set[str] | frozenset[str]) -> bool:
    state = dict(conv.state or {})
    gone = _confirmed(state) & terms
    if gone:
        state["theirs"] = {x: yes for x, yes in state["theirs"].items() if x not in gone}
        state["unconfirmed"] = [x for x in state.get("unconfirmed") or [] if x not in gone]
        conv.state = state  # reassigned: JSONB changes are tracked by identity
    return bool(gone)


def for_others_of(db: Session, user_id: uuid.UUID) -> list[str]:
    return sorted(db.scalar(select(for_others()).where(UserProfile.user_id == user_id)) or ())


def end_for_others(db: Session, user_id: uuid.UUID, terms: frozenset[str]) -> None:
    """The order they were for is being placed. In the caller's transaction."""
    for conv in _with_theirs(db, user_id):
        _without(conv, terms)
    db.flush()


def keep_for_others(db: Session, user_id: uuid.UUID, conversation_id: uuid.UUID, terms: set[str]) -> None:
    """What the user has confirmed by now, while the turn still runs: exactly `terms`, in every chat. Genie's
    next call and every other way in are then checked against it, and what the user took back is free."""
    for conv in _with_theirs(db, user_id):
        _without(conv, _confirmed(conv.state) - terms)
    if terms:
        conv = _owned(db, user_id, conversation_id, lock=True)
        state = dict(conv.state or {})
        state["theirs"] = {**(state.get("theirs") or {}), **dict.fromkeys(sorted(terms), True)}
        state["unconfirmed"] = sorted({*(state.get("unconfirmed") or []), *terms})
        conv.state = state
    db.commit()


def _hold_for_others(db: Session, user_id: uuid.UUID, terms: set[str]) -> None:
    """In a conversation without a message, which the web app doesn't list. The other chats then say once
    that they still leave it out, as they do for anything that was said elsewhere."""
    empty = select(Conversation).where(Conversation.user_id == user_id, Conversation.turn_count == 0)
    conv = db.scalars(empty.order_by(Conversation.id).limit(1).with_for_update()).first()
    if conv is None:
        conv = Conversation(user_id=user_id, title=DEFAULT_TITLE, state={})
        db.add(conv)
    state = dict(conv.state or {})
    state["theirs"] = {**(state.get("theirs") or {}), **dict.fromkeys(sorted(terms), True)}
    state["unconfirmed"] = sorted({*(state.get("unconfirmed") or []), *terms})
    conv.state = state


def get_restrictions(db: Session, user_id: uuid.UUID) -> ChatRestriction | None:
    return _restrictions(db, user_id)


def release_restrictions(
    db: Session,
    user_id: uuid.UUID,
    now: datetime,
    *,
    terms: list[str] | None,
    diet: bool,
) -> tuple[list[str], bool]:
    """The signed-in user's explicit choice: stop applying these chat restrictions in every conversation.
    `terms` None means every chat allergen; a term matches its normalised forms too ("nuts" → peanut,
    tree_nut), also what is left out for somebody else in this order. Each part is independent: an allergen
    leaves the diet and every limit alone. Refused while
    a turn runs, which would otherwise save them back. Returns (allergens removed, whether the diet was)."""
    busy = db.scalar(
        select(ConversationTurn.id).where(
            ConversationTurn.user_id == user_id,
            ConversationTurn.status == "running",
            ConversationTurn.lease_expires_at > now,
        )
    )
    if busy is not None:
        raise AppError(409, "TURN_IN_PROGRESS", "Wait for Genie to finish answering, then try again.")
    match: set[str] | None = None
    if terms is not None:
        norm = normalize_allergens(terms)
        match = {" ".join(t.lower().split()) for t in terms} | set(norm.canonical) | set(norm.extra)

    def drop(values: list[str]) -> list[str]:
        return [] if match is None else [v for v in values if v not in match]

    removed: set[str] = set()
    row = _restrictions(db, user_id)
    diet_removed = False
    if row is not None:
        kept = drop(list(row.allergens))
        removed |= set(row.allergens) - set(kept)
        diet_removed = diet and row.diet is not None
        row.allergens, row.updated_at = kept, now
        if diet:
            row.diet = None
    for conv in db.scalars(select(Conversation).where(Conversation.user_id == user_id).with_for_update()):
        state = dict(conv.state or {})
        had = list(state.get("restrictions") or [])
        kept = drop(had)
        removed |= set(had) - set(kept)
        theirs = _confirmed(conv.state)
        if _without(conv, theirs - set(drop(list(theirs)))):
            state = dict(conv.state)
        if diet and state.get("diet") is not None:
            diet_removed = True
        if kept != had or (diet and state.get("diet") is not None):
            state["restrictions"] = kept
            if diet:
                state["diet"] = None
            conv.state = state  # reassigned: JSONB changes are tracked by identity
    db.commit()
    return sorted(removed), diet_removed


def events_after(
    db: Session, user_id: uuid.UUID, conversation_id: uuid.UUID, after: int, *, limit: int = 500
) -> list[ConversationEvent]:
    """Events after `after`. Ownership is part of the same query (a join), so another user's conversation
    reads as empty; the routes answer 404 for it before any stream starts."""
    return list(
        db.scalars(
            select(ConversationEvent)
            .join(Conversation, Conversation.id == ConversationEvent.conversation_id)
            .where(
                Conversation.user_id == user_id,
                ConversationEvent.conversation_id == conversation_id,
                ConversationEvent.seq > after,
            )
            .order_by(ConversationEvent.seq)
            .limit(limit)
        )
    )


def turn_status(db: Session, user_id: uuid.UUID, turn_id: uuid.UUID) -> str | None:
    return db.scalar(
        select(ConversationTurn.status).where(
            ConversationTurn.id == turn_id, ConversationTurn.user_id == user_id
        )
    )
