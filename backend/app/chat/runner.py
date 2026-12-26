"""Runs Genie turns for the chat API and streams their events.

A turn runs as its own task, not inside the HTTP request: a browser that disconnects, refreshes or loses
its network does not cancel a turn halfway through a cart change. Every event is written to Postgres
(one short transaction, which assigns the conversation's next `seq`) *before* it is sent, then pushed to
any open streams of that conversation. A stream catches up from the database and then follows the live
events, so a reconnect with `after=<last seq>` sees every event exactly once, in order, and nothing is
re-executed: replays read the log, they never re-run a turn.

Genie reaches the commerce system only through MCP. For each turn the runner mints a `genie` token for
the user (server-side, 5-minute expiry, refused by REST), hands it to an in-process MCP client that goes
through the real /mcp route, and revokes it when the turn ends. The token never reaches the browser,
the model, the event log or the conversation state.

The database is never held while Genie waits on a model or a tool: the turn's state is loaded when the
turn is claimed and saved when it finishes, each in its own short transaction.
"""

import asyncio
import contextlib
import json
import logging
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from datetime import UTC
from typing import Any

import anyio
from sqlalchemy.orm import Session, sessionmaker

from app.chat.translate import Translator, validate
from app.chat.weather import Weather
from app.core.clock import Clock
from app.core.errors import AppError
from app.genie import consent
from app.genie.agent import Genie, TurnResult
from app.genie.events import Event
from app.genie.gateway import McpGateway, ToolGateway
from app.genie.hindi import latin
from app.genie.state import Conversation
from app.models import ConversationEvent
from app.schemas.chat import EVENT_VERSION
from app.services import auth as auth_svc
from app.services import cart as cart_svc
from app.services import conversations as store
from app.services import habits as habits_svc
from app.services.catalogue import INDIA_TZ

log = logging.getLogger(__name__)

KEEPALIVE_S = 10.0  # SSE comment interval; also when a stream re-checks the database
FAILED_CODES = frozenset({"INTERNAL", "TURN_TIMEOUT"})


def envelope(ev: ConversationEvent) -> dict[str, Any]:
    return {
        "v": EVENT_VERSION,
        "seq": ev.seq,
        "type": ev.type,
        "conversation_id": str(ev.conversation_id),
        "turn_id": str(ev.turn_id),
        "at": ev.created_at.astimezone(UTC).isoformat().replace("+00:00", "Z"),  # Postgres: session tz
        "summary": ev.summary,
        "data": ev.data,
    }


def frame(env: dict[str, Any], *, with_id: bool = True) -> str:
    body = json.dumps(env, ensure_ascii=False, separators=(",", ":"))
    head = f"id: {env['seq']}\n" if with_id else ""
    return f"{head}event: {env['type']}\ndata: {body}\n\n"


@dataclass(frozen=True)
class Published:
    seq: int
    turn_id: str
    type: str
    frame: str


def limit_approved(claim: store.Claim, max_total: int, exclusive: bool) -> bool:
    """Whether this message is the signed-in user's own yes to exactly this spending limit. Decided here
    from what was stored before the turn and what the user sent, not from what Genie says: the chat API
    accepts only session tokens, and no agent credential can make this change."""
    action = claim.state.get("action") or {}
    asked = action.get("data") or {}
    prompt = claim.state.get("prompt_id")
    return (
        not claim.resync
        and action.get("kind") == "raise_limit"
        and asked.get("max_total") == max_total
        and bool(asked.get("max_total_exclusive")) == exclusive
        and bool(prompt)
        and claim.turn.in_reply_to == prompt
        and consent.answer(latin(claim.turn.user_text), "")[0] == "yes"
    )


class TurnRunner:
    def __init__(
        self,
        *,
        asgi_app: Any,
        genie: Genie,
        session_factory: sessionmaker[Session],
        clock: Clock,
        mcp_url: str,
        mcp_timeout_s: float = 15.0,
        enforce_hours: bool = False,
        weather: Weather | None = None,
    ) -> None:
        self.asgi_app, self.genie, self.session_factory, self.clock = asgi_app, genie, session_factory, clock
        self.mcp_url, self.mcp_timeout_s = mcp_url, mcp_timeout_s
        self.enforce_hours, self.weather = enforce_hours, weather
        self._tasks: set[asyncio.Task[None]] = set()
        self._subs: dict[uuid.UUID, set[asyncio.Queue[Published]]] = {}
        self.stats = {"events": 0, "turns": 0}

    def connect(self, token: str) -> AbstractAsyncContextManager[ToolGateway]:
        """The MCP client for one turn (tests wrap it to inject timeouts between Genie and the server)."""
        return McpGateway.connect_asgi(self.asgi_app, token, url=self.mcp_url, timeout_s=self.mcp_timeout_s)

    # ------------------------------------------------------------ database, off the event loop

    async def _db(self, fn: Callable[[Session], Any]) -> Any:
        def work() -> Any:
            with self.session_factory() as db:
                return fn(db)

        return await anyio.to_thread.run_sync(work)

    # ------------------------------------------------------------ submitting a message

    async def submit(
        self,
        user_id: uuid.UUID,
        conversation_id: uuid.UUID,
        *,
        client_message_id: str,
        text: str,
        in_reply_to: str | None,
    ) -> store.Claim:
        received = {"client_message_id": client_message_id, "text": text, "in_reply_to": in_reply_to}
        claim: store.Claim = await self._db(
            lambda db: store.claim(
                db,
                user_id,
                conversation_id,
                client_message_id=client_message_id,
                text=text,
                in_reply_to=in_reply_to,
                now=self.clock.now(),
                received=validate("message.received", received) or received,
            )
        )
        if claim.duplicate:
            return claim
        if claim.received is not None:  # committed by the claim: pushed without reading it back
            self._fanout(conversation_id, claim.received)
        task = asyncio.create_task(self._run(user_id, claim), name=f"genie-turn-{claim.turn.id}")
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return claim

    async def _run(self, user_id: uuid.UUID, claim: store.Claim) -> None:
        turn, cid = claim.turn, claim.conversation_id
        conv = Conversation.from_record(str(user_id), str(cid), claim.state, claim.secrets)
        conv.restrictions, conv.diet = list(claim.restrictions), claim.diet
        conv.inherited, conv.resync = list(claim.inherited), claim.resync
        conv.told_elsewhere = list(claim.told_elsewhere)
        conv.cart_moved, conv.profile_change = claim.cart_moved, claim.profile_change
        if claim.profile_change:
            conv.profile = None  # read again through MCP, like the first time
        conv.address = claim.address
        translator = Translator()
        result: TurnResult | None = None
        status, error_code = "completed", None
        token_id: uuid.UUID | None = None

        async def sink(e: Event) -> None:
            for type_, summary, data in translator(e, prompt_id=conv.prompt_id):
                await self._publish(cid, turn.id, type_, summary, data)

        async def approve_limit(max_total: int, exclusive: bool) -> bool:
            if not limit_approved(claim, max_total, exclusive):
                log.warning("a spending-limit change without a matching yes was refused")
                return False
            await self._db(
                lambda db: cart_svc.approve_spending_limit(db, user_id, max_total, exclusive=exclusive)
            )
            return True

        async def past(place: str | None) -> dict[str, Any]:
            return await self._db(
                lambda db: habits_svc.for_genie(
                    db, user_id, now=self.clock.now(), place=place, enforce_hours=self.enforce_hours
                )
            )

        async def keep_for_others(terms: set[str]) -> None:
            await self._db(lambda db: store.keep_for_others(db, user_id, cid, terms))

        try:
            raw, token_id = await self._db(lambda db: auth_svc.mint_genie_token(db, user_id))
            async with self.connect(raw) as gw:
                del raw  # only the MCP client holds it now
                result = await self.genie.turn(
                    conv,
                    gw,
                    turn.user_text,
                    message_id=turn.client_message_id,
                    in_reply_to=turn.in_reply_to,
                    sink=sink,
                    approve_limit=approve_limit,
                    past=past,
                    for_others=keep_for_others,
                    now=self.clock.now().astimezone(INDIA_TZ),
                    weather=self.weather.at if self.weather else None,
                )
            codes = [e.data.get("code") for e in result.events if e.type == "error"]
            failed = [c for c in codes if c in FAILED_CODES]
            if failed:
                status, error_code = "failed", failed[0]
        except asyncio.CancelledError:
            status, error_code = "interrupted", "SHUTDOWN"
            raise
        except Exception:  # noqa: BLE001 - infrastructure (token, MCP connection): the turn fails, cleanly
            log.exception("genie turn failed before completing")
            status, error_code = "failed", "UNAVAILABLE"
            what = "Genie could not reach the ordering service. Nothing was changed by this message."
            data = {"code": "UNAVAILABLE", "message": what, "recoverable": True}
            await self._publish(cid, turn.id, "error", what, data)
        finally:
            with anyio.CancelScope(shield=True):
                await self._finish(user_id, claim, conv, result, status, error_code, token_id)

    async def _finish(
        self,
        user_id: uuid.UUID,
        claim: store.Claim,
        conv: Conversation,
        result: TurnResult | None,
        status: str,
        error_code: str | None,
        token_id: uuid.UUID | None,
    ) -> None:
        turn, cid = claim.turn, claim.conversation_id
        if token_id is not None:
            try:
                await self._db(lambda db: auth_svc.revoke_genie_token(db, user_id, token_id))
            except Exception:  # noqa: BLE001 - it expires in minutes anyway
                log.exception("could not revoke a genie token")
        # An interrupted turn keeps the state from before it (its own changes may be half-made); the next
        # turn re-reads the cart and drops any pending confirmation (claim.resync).
        state, secrets = conv.to_record() if status != "interrupted" else (None, None)
        prompt_id = conv.prompt_id if status != "interrupted" else None
        done = {"status": status, "phase": conv.phase if state is not None else None, "prompt_id": prompt_id}
        summary = {
            "completed": "Done.",
            "failed": "The message could not be completed.",
            "interrupted": "Interrupted.",
        }
        completed = ("turn.completed", summary[status], validate("turn.completed", done) or done)
        ev = await self._db(
            lambda db: store.finish(
                db,
                user_id,
                cid,
                turn.id,
                status=status,
                now=self.clock.now(),
                reply=result.reply if result else None,
                prompt_id=prompt_id,
                phase=conv.phase if state is not None else None,
                error_code=error_code,
                state=state,
                secrets=secrets,
                completed=completed,
            )
        )
        self.stats["turns"] += 1
        if ev is not None:
            self._fanout(cid, ev)

    async def _publish(
        self, cid: uuid.UUID, turn_id: uuid.UUID, type_: str, summary: str, data: dict[str, Any]
    ) -> None:
        ev = await self._db(lambda db: store.append_event(db, cid, turn_id, type_, summary[:500], data))
        if ev is not None:
            self._fanout(cid, ev)

    def _fanout(self, cid: uuid.UUID, ev: ConversationEvent) -> None:
        self.stats["events"] += 1
        env = envelope(ev)
        item = Published(ev.seq, env["turn_id"], ev.type, frame(env))
        for q in list(self._subs.get(cid, ())):
            with contextlib.suppress(
                asyncio.QueueFull
            ):  # a stuck reader catches up from the log on its next wake
                q.put_nowait(item)

    # ------------------------------------------------------------ streaming

    async def stream(
        self,
        user_id: uuid.UUID,
        cid: uuid.UUID,
        *,
        after: int,
        until_turn: uuid.UUID | None,
        preface: tuple[str, ...] = (),
    ) -> AsyncIterator[str]:
        """Events after `after`, from the log, then live. Ends after `until_turn` completes, or, with no
        turn to wait for, once caught up. The queue is registered before the catch-up read, so an event
        written in between is seen once (duplicates by seq are skipped)."""
        q: asyncio.Queue[Published] = asyncio.Queue(maxsize=2000)
        self._subs.setdefault(cid, set()).add(q)
        last = after
        try:
            for p in preface:
                yield p
            while True:
                batch, finished = await self._catch_up(user_id, cid, last, until_turn)
                for env in batch:
                    yield frame(env)
                    last = env["seq"]
                if finished or until_turn is None:
                    return
                while True:
                    try:
                        item = await asyncio.wait_for(q.get(), timeout=KEEPALIVE_S)
                    except TimeoutError:
                        yield ": keep-alive\n\n"
                        break  # re-check the log and whether the turn is still alive
                    if item.seq <= last:
                        continue
                    if item.seq > last + 1:
                        break  # a gap (a full queue, or an event from elsewhere): read the log
                    yield item.frame
                    last = item.seq
                    if item.type == "turn.completed" and item.turn_id == str(until_turn):
                        return
        except AppError:  # the conversation was deleted while streaming
            return
        finally:
            subs = self._subs.get(cid)
            if subs is not None:
                subs.discard(q)
                if not subs:
                    self._subs.pop(cid, None)

    async def _catch_up(
        self, user_id: uuid.UUID, cid: uuid.UUID, after: int, until_turn: uuid.UUID | None
    ) -> tuple[list[dict[str, Any]], bool]:
        def read(db: Session) -> tuple[list[dict[str, Any]], bool]:
            rows = [envelope(ev) for ev in store.events_after(db, user_id, cid, after)]
            if until_turn is None:
                return rows, True
            done = any(r["type"] == "turn.completed" and r["turn_id"] == str(until_turn) for r in rows)
            if not done:  # a turn that will never complete (its process died) ends the stream too
                done = store.turn_status(db, user_id, until_turn) in ("interrupted", None)
            return rows, done

        return await self._db(read)

    # ------------------------------------------------------------ lifecycle

    async def drain(self, timeout_s: float = 5.0) -> None:
        """Wait briefly for running turns (tests, graceful shutdown)."""
        if self._tasks:
            await asyncio.wait(list(self._tasks), timeout=timeout_s)

    async def shutdown(self) -> None:
        """Stop: running turns are cancelled and recorded as interrupted (their state is not saved)."""
        tasks = list(self._tasks)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
