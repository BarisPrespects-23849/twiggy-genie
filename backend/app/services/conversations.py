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
"""

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import bindparam, exists, func, select, text, update
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.domain.normalize import normalize_allergens
from app.domain.policy import stricter_diet
from app.models import ChatRestriction, Conversation, ConversationEvent, ConversationTurn

LEASE = timedelta(seconds=150)  # longer than Genie's 90 s turn limit, so a live turn never loses it
MAX_CONVERSATIONS = 100
MAX_TURNS = 500
MAX_RESTRICTIONS = 40
TITLE_CHARS = 60
DEFAULT_TITLE = "New chat"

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
    inherited: list[str] = field(default_factory=list)
    restrictions: list[str] = field(default_factory=list)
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
    that order afterwards. Refused while a turn is running: the turn could be placing an order."""
    conv = _owned(db, user_id, conversation_id, lock=True)
    busy = running_turn(db, user_id, conversation_id, now)
    if busy is not None:
        raise AppError(
            409,
            "TURN_IN_PROGRESS",
            "A message is still being handled in this conversation.",
            turn_id=str(busy.id),
        )
    db.delete(conv)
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
    row = _restrictions(db, user_id)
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
        resync=previous == "interrupted" or elsewhere,
        inherited=inherited,
        restrictions=allergens,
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
    tree_nut). Each part is independent: an allergen leaves the diet and every limit alone. Refused while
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
