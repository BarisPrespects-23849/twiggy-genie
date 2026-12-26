"""Orders on their way, sent as they move on (`GET /api/orders/events`).

One stream carries all orders of one person. The server knows when each order moves on (its schedule), so
between two steps a stream waits without a thread, a connection or a query, and reads the orders once when a
step is due. What no schedule knows is told by the session that commits it: a new order or a cancellation,
from the web app, the chat or MCP, wakes the person's streams; so does a log-out. That works within one
process, which is what we run. A change made by another process is seen at the next step or the next
connection.

Every event holds the whole order as it is now, times of the earlier steps included. So a client that missed
some needs only the newest, and one that gets the same twice sees no difference.
"""

import asyncio
import json
import logging
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any

import anyio
from sqlalchemy import event
from sqlalchemy.orm import Session, sessionmaker

from app.core.clock import Clock
from app.models import Order
from app.schemas.checkout import OrderOut
from app.services import auth as auth_svc
from app.services import orders as orders_svc

log = logging.getLogger(__name__)

KEEPALIVE_S = 10.0  # a sign of life; the browser gives a silent connection up after 25 s
LONGEST_S = 240.0  # then the client connects again. The web app's host ends a request after 300 s.
STREAMS_EACH = 6  # open at once for one person; a newer one ends the oldest
JUST_ENDED = timedelta(minutes=2)  # an order that ended between the client's last look and its connection
LONGEST_ABSENCE = timedelta(days=1)


class _Watcher:
    def __init__(self) -> None:
        self.news = asyncio.Event()
        self.replaced = False


class OrderFeed:
    def __init__(self, session_factory: sessionmaker[Session], clock: Clock) -> None:
        self.session_factory, self.clock = session_factory, clock
        self.reads = 0
        self._watchers: dict[uuid.UUID, list[_Watcher]] = {}
        self._loop: asyncio.AbstractEventLoop | None = None
        event.listen(session_factory, "after_flush", self._flushed)
        event.listen(session_factory, "after_commit", self._committed)
        event.listen(session_factory, "after_rollback", self._undone)

    def start(self) -> None:
        self._loop = asyncio.get_running_loop()

    def stop(self) -> None:
        self._loop = None

    # ------------------------------------------------------------ what wakes a stream

    @staticmethod
    def _flushed(db: Session, _: object) -> None:
        people = {o.user_id for o in (*db.new, *db.dirty) if isinstance(o, Order)}
        if people:
            db.info.setdefault("ordered", set()).update(people)

    def _committed(self, db: Session) -> None:
        for user_id in db.info.pop("ordered", ()):
            self.changed(user_id)

    @staticmethod
    def _undone(db: Session) -> None:
        db.info.pop("ordered", None)

    def changed(self, user_id: uuid.UUID) -> None:
        """This person's orders or sessions are not what they were. From any thread."""
        loop = self._loop
        if loop is None:
            return
        try:
            loop.call_soon_threadsafe(self._wake, user_id)
        except RuntimeError:  # the server is stopping, and its streams with it
            log.debug("no loop left to tell")

    def _wake(self, user_id: uuid.UUID) -> None:
        for w in self._watchers.get(user_id, ()):
            w.news.set()

    def open_streams(self) -> int:
        return sum(map(len, self._watchers.values()))

    # ------------------------------------------------------------ one stream

    async def stream(self, principal: auth_svc.Principal, *, last_seen: int | None) -> AsyncIterator[str]:
        """`last_seen`: the id of the newest event the client has (milliseconds, the time of that step)."""
        loop = asyncio.get_running_loop()
        end = loop.time() + LONGEST_S
        since = self._since(last_seen)
        sent: dict[str, str] = {}
        me = _Watcher()
        mine = self._watchers.setdefault(principal.user_id, [])
        mine.append(me)
        if len(mine) > STREAMS_EACH:
            oldest = next(w for w in mine if not w.replaced)
            oldest.replaced = True
            oldest.news.set()
        try:
            while True:
                me.news.clear()  # before reading: what is committed meanwhile sets it again
                if me.replaced:
                    yield _end("replaced")
                    return
                orders = await self._read(principal, since)
                if orders is None:
                    yield _end("signed_out")
                    return
                for order in sorted(orders, key=_moved_at):
                    if sent.get(order.order_id) != order.status:
                        sent[order.order_id] = order.status
                        yield _frame(order)
                steps = [o.next_update_at for o in orders if o.next_update_at]
                if not steps:
                    yield _end("nothing_on_the_way")
                    return
                due = min(steps)
                while not me.news.is_set() and (left := (due - self.clock.now()).total_seconds()) > 0:
                    rest = end - loop.time()
                    if rest <= 0:
                        yield _end("time_limit")
                        return
                    try:
                        await asyncio.wait_for(me.news.wait(), min(left, rest, KEEPALIVE_S))
                    except TimeoutError:
                        yield ": keep-alive\n\n"
        finally:
            mine.remove(me)
            if not mine and self._watchers.get(principal.user_id) is mine:
                del self._watchers[principal.user_id]

    def _since(self, last_seen: int | None) -> datetime:
        now = self.clock.now()
        recent = now - JUST_ENDED
        if last_seen is None or last_seen >= recent.timestamp() * 1000:
            return recent
        earliest = now - LONGEST_ABSENCE
        if last_seen <= earliest.timestamp() * 1000:
            return earliest
        return datetime.fromtimestamp(last_seen / 1000, UTC)

    async def _read(self, principal: auth_svc.Principal, since: datetime) -> list[OrderOut] | None:
        """In one step on one thread: the connection is given back before anything is sent."""

        def look() -> list[OrderOut] | None:
            with self.session_factory() as db:
                if not auth_svc.still_signed_in(db, principal):
                    return None
                return orders_svc.on_the_way(db, principal.user_id, now=self.clock.now(), since=since)

        self.reads += 1
        return await anyio.to_thread.run_sync(look)


def _moved_at(order: OrderOut) -> datetime:
    return max(step.at for step in order.timeline if step.reached)


def _event(name: str, data: dict[str, Any]) -> str:
    body = json.dumps({"v": 1, "type": name, "data": data}, ensure_ascii=False, separators=(",", ":"))
    return f"event: {name}\ndata: {body}\n\n"


def _frame(order: OrderOut) -> str:
    step = int(_moved_at(order).timestamp() * 1000)
    return f"id: {step}\n" + _event("order.status", order.model_dump(mode="json"))


def _end(reason: str) -> str:
    return _event("stream.end", {"reason": reason})
