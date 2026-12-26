"""Genie chat API (Phase 4D). Signed-in users only (a session token from /api/auth/login).

    POST   /api/conversations                       create
    GET    /api/conversations                       list (newest first)
    GET    /api/conversations/{id}                  load: messages, current state, last_seq
    DELETE /api/conversations/{id}                  delete (refused while a turn runs)
    POST   /api/conversations/{id}/messages         send a message; the response streams the turn (SSE)
    GET    /api/conversations/{id}/events?after=N   resume: events after N, then live until the turn ends
    GET    /api/chat/restrictions                   chat restrictions in force across conversations
    DELETE /api/chat/restrictions                   clear them (and the cart's request limits)

Errors before a stream starts are the usual JSON `{"error": {...}}` with a status code. Once a stream has
started, problems arrive as `error` events and the stream ends with `turn.completed`.
"""

import uuid
from datetime import datetime
from typing import Annotated

import anyio
from fastapi import APIRouter, Header, Query, Request, Response
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.api.deps import DB, AppSettings, Now, SessionPrincipal
from app.chat.runner import TurnRunner, frame
from app.core.errors import AppError
from app.domain.normalize import NormalizationError
from app.genie.state import Conversation as AgentState
from app.models import Conversation
from app.schemas.chat import (
    ConversationCreate,
    ConversationDetail,
    ConversationList,
    ConversationOut,
    MessageIn,
    MessageOut,
    RestrictionsOut,
)
from app.services import cart as cart_svc
from app.services import conversations as store

router = APIRouter(prefix="/api/conversations", tags=["chat"])
restrictions_router = APIRouter(prefix="/api/chat", tags=["chat"])

SSE_HEADERS = {
    "Cache-Control": "no-cache, no-transform",
    "X-Accel-Buffering": "no",
    "Connection": "keep-alive",
}


def _runner(request: Request) -> TurnRunner:
    runner = getattr(request.app.state, "runner", None)
    if runner is None:
        raise AppError(503, "UNAVAILABLE", "Chat is starting.")
    return runner


async def _release(db: Session) -> None:
    """Give the connection back before streaming. The request's session is otherwise kept until the response
    ends, so a few open chats waiting for a model would use up the pool for the whole API."""
    await anyio.to_thread.run_sync(db.close)


def _out(
    conv: Conversation, running: uuid.UUID | None = None, *, open_question: bool = False
) -> ConversationOut:
    return ConversationOut(
        id=str(conv.id),
        title=conv.title,
        phase=conv.phase,
        awaiting_reply_to=conv.awaiting_reply_to if open_question else None,
        turn_count=conv.turn_count,
        last_seq=conv.next_seq,
        running_turn_id=str(running) if running else None,
        created_at=conv.created_at,
        updated_at=conv.updated_at,
    )


@router.post("", status_code=201, response_model=ConversationOut)
def create_conversation(body: ConversationCreate, principal: SessionPrincipal, db: DB) -> ConversationOut:
    return _out(store.create(db, principal.user_id, body.title))


@router.get("", response_model=ConversationList)
def list_conversations(
    principal: SessionPrincipal,
    db: DB,
    now: Now,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    before: datetime | None = None,
) -> ConversationList:
    rows = store.list_for(db, principal.user_id, limit=limit, before=before)
    nxt = rows[-1].updated_at if len(rows) == limit else None
    still = store.open_questions(db, principal.user_id, rows, now)
    return ConversationList(
        conversations=[_out(c, open_question=c.id in still) for c in rows], next_before=nxt
    )


@router.get("/{conversation_id}", response_model=ConversationDetail)
def load_conversation(
    conversation_id: uuid.UUID,
    principal: SessionPrincipal,
    db: DB,
    now: Now,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> ConversationDetail:
    conv = store.get(db, principal.user_id, conversation_id)
    running = store.running_turn(db, principal.user_id, conversation_id, now)
    messages: list[MessageOut] = []
    for t in store.turns(db, principal.user_id, conversation_id, limit=limit):
        messages.append(
            MessageOut(
                turn_id=str(t.id),
                number=t.number,
                role="user",
                text=t.user_text,
                status=t.status,
                at=t.started_at,
            )
        )
        if t.assistant_text is not None:
            messages.append(
                MessageOut(
                    turn_id=str(t.id),
                    number=t.number,
                    role="assistant",
                    text=t.assistant_text,
                    status=t.status,
                    prompt_id=t.prompt_id,
                    at=t.finished_at or t.started_at,
                )
            )
    # The agent's view without secrets: the secrets column is never read here.
    view = AgentState.from_record(
        str(principal.user_id), str(conv.id), dict(conv.state or {}), {}, view_only=True
    ).public()
    still = conv.id in store.open_questions(db, principal.user_id, [conv], now)
    if not still:
        view["awaiting_reply_to"] = None
    base = _out(conv, running.id if running else None, open_question=still).model_dump()
    return ConversationDetail(
        **base,
        messages=messages,
        state=view,
        restrictions=list((conv.state or {}).get("restrictions") or []),
        diet=(conv.state or {}).get("diet"),
    )


@router.delete("/{conversation_id}", status_code=204)
def delete_conversation(
    conversation_id: uuid.UUID, principal: SessionPrincipal, db: DB, now: Now
) -> Response:
    store.delete(db, principal.user_id, conversation_id, now)
    return Response(status_code=204)


@router.post(
    "/{conversation_id}/messages",
    response_class=StreamingResponse,
    responses={200: {"content": {"text/event-stream": {}}, "description": "The turn's events, live (SSE)."}},
)
async def send_message(
    conversation_id: uuid.UUID,
    body: MessageIn,
    principal: SessionPrincipal,
    request: Request,
    settings: AppSettings,
    db: DB,
) -> StreamingResponse:
    await _release(db)  # the token check is done, and the runner uses its own short sessions
    runner = _runner(request)
    if not request.app.state.rate_limiter.allow(
        f"chat:{principal.user_id}", settings.chat_messages_per_minute
    ):
        raise AppError(429, "RATE_LIMITED", "Too many messages. Wait a moment and try again.")
    claim = await runner.submit(
        principal.user_id,
        conversation_id,
        client_message_id=body.client_message_id,
        text=body.text.strip() or body.text,
        in_reply_to=body.in_reply_to,
    )
    preface: tuple[str, ...] = ()
    if claim.duplicate:  # the same message again: its recorded events, not a second turn
        note = {
            "v": 1,
            "type": "stream.replay",
            "data": {"reason": "duplicate_message", "turn_id": str(claim.turn.id)},
        }
        preface = (frame(note, with_id=False),)
    events = runner.stream(
        principal.user_id,
        conversation_id,
        after=claim.first_seq - 1,
        until_turn=claim.turn.id,
        preface=preface,
    )
    headers = {**SSE_HEADERS, "X-Turn-Id": str(claim.turn.id)}
    return StreamingResponse(events, media_type="text/event-stream", headers=headers)


@router.get(
    "/{conversation_id}/events",
    response_class=StreamingResponse,
    responses={
        200: {"content": {"text/event-stream": {}}, "description": "Events after `after`, then live."}
    },
)
async def stream_events(
    conversation_id: uuid.UUID,
    principal: SessionPrincipal,
    request: Request,
    db: DB,
    now: Now,
    after: Annotated[int | None, Query(ge=0)] = None,
    last_event_id: Annotated[str | None, Header()] = None,
) -> StreamingResponse:
    runner = _runner(request)
    start = after
    if start is None and last_event_id and last_event_id.isdigit():
        start = int(last_event_id)

    def look_up() -> uuid.UUID | None:
        store.get(db, principal.user_id, conversation_id)  # 404 before the stream starts
        running = store.running_turn(db, principal.user_id, conversation_id, now)
        return running.id if running else None

    running_turn = await anyio.to_thread.run_sync(look_up)
    await _release(db)
    events = runner.stream(
        principal.user_id,
        conversation_id,
        after=start or 0,
        until_turn=running_turn,
    )
    return StreamingResponse(events, media_type="text/event-stream", headers=SSE_HEADERS)


@restrictions_router.get("/restrictions", response_model=RestrictionsOut)
def read_restrictions(principal: SessionPrincipal, db: DB) -> RestrictionsOut:
    row = store.get_restrictions(db, principal.user_id)
    others = store.for_others_of(db, principal.user_id)
    if row is None:
        return RestrictionsOut(allergens=[], diet=None, this_order=others)
    return RestrictionsOut(
        allergens=list(row.allergens), diet=row.diet, this_order=others, updated_at=row.updated_at
    )


@restrictions_router.delete("/restrictions", response_model=RestrictionsOut)
def release_restrictions(
    principal: SessionPrincipal,
    db: DB,
    now: Now,
    settings: AppSettings,
    allergen: Annotated[list[str], Query(description="Chat allergens to stop avoiding (repeatable).")] = [],  # noqa: B006
    diet: Annotated[bool, Query(description="Stop applying the diet stated in chat.")] = False,
    all: Annotated[bool, Query(description="Every chat allergen and the chat diet.")] = False,  # noqa: A002
) -> RestrictionsOut:
    """The signed-in user's explicit choice, applied to every conversation and to the same restrictions held
    in the cart. Each part is independent: an allergen leaves the diet, the other allergens and every
    spending, delivery-time and spice limit alone. The profile is never changed and always applies."""
    if not (allergen or diet or all):
        raise AppError(422, "NOTHING_TO_RELEASE", "Name what to remove: allergen=…, diet=true or all=true.")
    try:
        removed, _ = store.release_restrictions(
            db, principal.user_id, now, terms=None if all else allergen, diet=diet or all
        )
        release = cart_svc.build_release(
            diet=diet or all, allergens=["all"] if all else [*allergen, *removed]
        )
    except NormalizationError as exc:
        raise AppError(422, "INVALID_ALLERGEN", str(exc)) from exc
    if not release.is_empty():
        cart_svc.release_constraints(
            db,
            principal.user_id,
            release,
            allow_safety=True,
            allow_spending=True,
            enforce_hours=settings.enforce_opening_hours,
        )
    row = store.get_restrictions(db, principal.user_id)
    return RestrictionsOut(
        allergens=list(row.allergens) if row else [],
        diet=row.diet if row else None,
        this_order=store.for_others_of(db, principal.user_id),
        updated_at=now,
    )
