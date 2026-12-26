"""Live order tracking over SSE (`GET /api/orders/events`), over real HTTP connections and the real database.

The clock stands still unless a test moves it, so a stream is woken either by the clock (looked at with every
keep-alive, made short here) or by the commit that changed something.
"""

import asyncio
import json
import time
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import Engine, event, text

from app.core.clock import ManualClock
from app.models import Order
from app.services import tracking
from tests.test_chat import ONE, ONE_INTENT, Brain, Server, Switch, User, signup

pytestmark = pytest.mark.anyio
DOSA = "D0001"


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def site(settings: Any, engine: Engine, monkeypatch: pytest.MonkeyPatch) -> Iterator[Server]:
    monkeypatch.setattr(tracking, "KEEPALIVE_S", 0.05)
    s = Server(settings, ManualClock(datetime.now(UTC)), Switch()).start()
    yield s
    s.stop()
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE users CASCADE"))


class Reader:
    """The events of one open stream, in the order they came."""

    def __init__(self, response: httpx.Response) -> None:
        self.response, self.got, self.raw = response, [], ""
        self.comments = 0
        self._new = asyncio.Event()

    async def run(self) -> None:
        async for piece in self.response.aiter_text():
            self.raw += piece
            while "\n\n" in self.raw:
                block, self.raw = self.raw.split("\n\n", 1)
                if block.startswith(":"):
                    self.comments += 1
                    continue
                fields = dict(line.split(": ", 1) for line in block.split("\n"))
                body = json.loads(fields["data"])
                assert body["v"] == 1 and body["type"] == fields["event"]
                self.got.append((fields.get("id"), fields["event"], body["data"]))
                self._new.set()

    def steps(self) -> list[str]:
        return [d["status"] for _, name, d in self.got if name == "order.status"]

    def end(self) -> str | None:
        return next((d["reason"] for _, name, d in self.got if name == "stream.end"), None)


@asynccontextmanager
async def listening(u: User, last: str | None = None) -> AsyncIterator[Reader]:
    headers = {"Last-Event-ID": last} if last else {}
    async with u.http.stream("GET", "/api/orders/events", headers=headers) as r:
        assert r.status_code == 200, await r.aread()
        assert r.headers["content-type"].startswith("text/event-stream")
        assert "no-transform" in r.headers["cache-control"]
        reader = Reader(r)
        task = asyncio.create_task(reader.run())
        try:
            yield reader
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


async def until(what: Any, message: str = "it never came to that") -> None:
    limit = time.monotonic() + 8
    while not what():
        assert time.monotonic() < limit, message
        await asyncio.sleep(0.01)


async def order(u: User) -> dict[str, Any]:
    assert (await u.http.post("/api/cart/items", json={"dish_id": DOSA})).status_code == 200
    shown = (await u.http.post("/api/checkout/preview")).json()
    r = await u.http.post("/api/checkout/place", json={"confirmation_id": shown["confirmation_id"]})
    assert r.status_code == 200, r.text
    return r.json()


@asynccontextmanager
async def person(s: Server, **profile: Any) -> AsyncIterator[User]:
    u = User(s, signup(s.base, **profile))
    try:
        yield u
    finally:
        await u.close()


def feed(s: Server) -> tracking.OrderFeed:
    return s.app.state.order_feed


async def test_every_step_is_pushed_once_until_the_order_is_there(site: Server) -> None:
    async with person(site) as u:
        placed = await order(u)
        async with listening(u) as r:
            await until(lambda: r.steps() == ["PLACED"])
            for at in [t["at"] for t in placed["timeline"][1:]]:
                n = len(r.got)
                site.clock.set(datetime.fromisoformat(at))
                await until(lambda n=n: len(r.got) > n)
            await until(lambda: r.end() is not None)
        assert r.steps() == ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]
        assert r.end() == "nothing_on_the_way"
        ids = [int(i) for i, name, _ in r.got if name == "order.status"]
        assert ids == sorted(set(ids))
        # The same answer as reading the order, to the letter.
        read = (await u.http.get(f"/api/orders/{placed['order_id']}")).json()
        assert r.got[-2][2] == read
        assert "cnf_" not in json.dumps([d for _, _, d in r.got])


async def test_an_order_and_a_cancellation_from_elsewhere_arrive_at_once(
    site: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Keep-alives are far apart here, so only the commit itself can wake the stream."""
    monkeypatch.setattr(tracking, "KEEPALIVE_S", 30.0)
    async with person(site) as u:
        first = await order(u)
        async with listening(u) as r:
            await until(lambda: r.steps() == ["PLACED"])
            await u.tool("add_to_cart", dish_id=DOSA)
            shown = await u.tool("preview_order")
            second = await u.tool("place_order", confirmation_id=shown["confirmation_id"])
            await until(lambda: len(r.steps()) == 2)
            assert r.got[-1][2]["order_id"] == second["order_id"]
            started = time.monotonic()
            await u.tool("cancel_order", order_id=second["order_id"])
            await until(lambda: r.steps()[-1] == "CANCELLED")
            assert time.monotonic() - started < 3
            assert r.end() is None  # the first one is still under way
            assert (await u.http.post(f"/api/orders/{first['order_id']}/cancel")).status_code == 200
            await until(lambda: r.end() == "nothing_on_the_way")
            assert r.steps() == ["PLACED", "PLACED", "CANCELLED", "CANCELLED"]


async def test_an_order_that_was_not_saved_wakes_nobody(site: Server) -> None:
    told: list[Any] = []
    site.app.state.order_feed.changed = told.append
    async with person(site) as u:
        placed = await order(u)
        assert len(told) == 1
        with site.app.state.session_factory() as db:
            one = db.get(Order, placed["order_id"])
            one.cancelled_at = one.placed_at + timedelta(seconds=1)
            db.flush()
            db.rollback()
            db.commit()
        assert len(told) == 1


async def test_nobody_sees_the_orders_of_another(site: Server) -> None:
    async with person(site) as a, person(site) as b:
        mine = await order(a)
        async with listening(b) as other:
            await until(lambda: other.end() == "nothing_on_the_way")
        async with listening(a) as ra:
            await until(lambda: ra.steps() == ["PLACED"])
            theirs = await order(b)
            async with listening(b) as rb:
                await until(lambda: rb.steps() == ["PLACED"])
                await b.http.post(f"/api/orders/{theirs['order_id']}/cancel")
                await until(lambda: rb.end() is not None)
            assert {d["order_id"] for _, n, d in rb.got if n == "order.status"} == {theirs["order_id"]}
            await asyncio.sleep(0.2)
            assert {d["order_id"] for _, n, d in ra.got if n == "order.status"} == {mine["order_id"]}
            assert ra.steps() == ["PLACED"]


async def test_only_a_signed_in_person_may_listen(site: Server) -> None:
    async with person(site) as u:
        made = (await u.http.post("/api/me/tokens", json={"name": "agent"})).json()["token"]
        evaluator = httpx.post(f"{site.base}/api/eval/token", json={"diet": "veg", "city": "Pune"}).json()
        for token, status in [(made, 403), (evaluator["token"], 403), ("nonsense", 401)]:
            r = httpx.get(f"{site.base}/api/orders/events", headers={"Authorization": f"Bearer {token}"})
            assert r.status_code == status, r.text
            assert r.headers["content-type"] == "application/json"


@pytest.mark.parametrize("everywhere", [False, True])
async def test_a_log_out_ends_the_streams_of_that_session_at_once(
    site: Server, monkeypatch: pytest.MonkeyPatch, everywhere: bool
) -> None:
    monkeypatch.setattr(tracking, "KEEPALIVE_S", 30.0)
    email = "stream@example.com"
    here = User(site, signup(site.base, email=email))
    login = {"email": email, "password": "correct-horse-battery"}
    there = User(site, httpx.post(f"{site.base}/api/auth/login", json=login).json()["token"])
    placed = await order(here)
    async with listening(here) as a, listening(there) as b:
        await until(lambda: a.steps() == b.steps() == ["PLACED"])
        r = await here.http.post("/api/auth/logout", params={"all": everywhere})
        assert r.status_code == 204
        await until(lambda: a.end() == "signed_out")
        if everywhere:
            await until(lambda: b.end() == "signed_out")
        else:
            await there.http.post(f"/api/orders/{placed['order_id']}/cancel")
            await until(lambda: b.steps() == ["PLACED", "CANCELLED"])
            assert a.steps() == ["PLACED"]
    assert httpx.get(f"{site.base}/api/orders/events", headers=here.h).status_code == 401
    await here.close()
    await there.close()


async def test_a_client_that_was_away_gets_what_it_missed_and_no_older_order(site: Server) -> None:
    async with person(site) as u:
        old = await order(u)
        site.clock.advance(hours=3)
        await order(u)
        async with listening(u) as r:
            await until(lambda: r.steps() == ["PLACED"])
        last = r.got[0][0]
        site.clock.advance(hours=2)  # delivered long ago
        async with listening(u) as r:
            await until(lambda: r.end() is not None)
        assert r.steps() == []  # without a cursor only what ended just now
        async with listening(u, last) as r:
            await until(lambda: r.end() is not None)
        assert r.steps() == ["DELIVERED"]
        assert all(t["reached"] for t in r.got[0][2]["timeline"])
        assert r.got[0][2]["order_id"] != old["order_id"]
        for odd in ["-1", "abc", "9" * 15, "9" * 40, "1.5"]:
            async with listening(u, odd) as r:
                await until(lambda: r.end() is not None)  # noqa: B023
            assert r.steps() == []
        async with listening(u, "0") as r:  # a day at most, so both
            await until(lambda: r.end() is not None)
        assert r.steps() == ["DELIVERED", "DELIVERED"]


async def test_waiting_costs_no_query_and_holds_nothing(site: Server, engine: Engine) -> None:
    async with person(site) as u:
        placed = await order(u)
        said: list[str] = []
        at = site.app.state.engine
        event.listen(at, "before_cursor_execute", lambda *a: said.append(a[2]))
        async with listening(u) as r:
            await until(lambda: r.steps() == ["PLACED"])
            first, reads = len(said), feed(site).reads
            assert first <= 2 + 1 + 4, said  # the token check; then token, orders, steps, dishes
            await until(lambda: r.comments >= 10)
            assert (len(said), feed(site).reads) == (first, reads)
            assert at.pool.checkedout() == 0 and site.app.state.line.free == tracking_places()
            site.clock.set(datetime.fromisoformat(placed["timeline"][1]["at"]))
            await until(lambda: r.steps()[-1] == "ACCEPTED")
            assert feed(site).reads == reads + 1
            assert len(said) - first <= 5


def tracking_places() -> int:
    from app.core.db import PLACES

    return PLACES


async def test_more_streams_than_connections_leave_the_api_working(site: Server) -> None:
    people = [User(site, signup(site.base)) for _ in range(4)]
    for u in people:
        await order(u)
    async with asyncio.TaskGroup() as g:
        ready, done = asyncio.Semaphore(0), asyncio.Event()

        async def hold(u: User) -> None:
            async with listening(u) as r:
                await until(lambda: r.steps() == ["PLACED"])
                ready.release()
                await done.wait()

        for u in people:
            for _ in range(5):
                g.create_task(hold(u))
        for _ in range(20):
            await ready.acquire()
        assert feed(site).open_streams() == 20
        started = time.monotonic()
        answers = await asyncio.gather(*(u.http.get("/api/cart") for u in people for _ in range(5)))
        assert {a.status_code for a in answers} == {200} and time.monotonic() - started < 5
        done.set()
    await until(lambda: feed(site).open_streams() == 0, "a stream whose reader left is still there")
    for u in people:
        await u.close()


async def test_a_new_stream_beyond_the_limit_ends_the_oldest(site: Server) -> None:
    async with person(site) as u:
        await order(u)
        open_ = [listening(u) for _ in range(tracking.STREAMS_EACH + 1)]
        readers = []
        for one in open_:
            r = await one.__aenter__()
            readers.append(r)
            await until(lambda r=r: r.steps() == ["PLACED"])
        await until(lambda: readers[0].end() == "replaced")
        assert [r.end() for r in readers[1:]] == [None] * tracking.STREAMS_EACH
        for one in open_:
            await one.__aexit__(None, None, None)


async def test_a_long_stream_ends_and_the_next_goes_on_from_there(
    site: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tracking, "LONGEST_S", 0.3)
    async with person(site) as u:
        placed = await order(u)
        async with listening(u) as r:
            await until(lambda: r.end() == "time_limit")
        site.clock.set(datetime.fromisoformat(placed["timeline"][2]["at"]))
        async with listening(u, r.got[0][0]) as r:
            await until(lambda: r.end() == "time_limit")
        assert r.steps() == ["PREPARING"]


async def test_the_steps_are_written_down_for_the_audit(site: Server, engine: Engine) -> None:
    async with person(site) as u:
        placed = await order(u)
        site.clock.set(datetime.fromisoformat(placed["timeline"][3]["at"]))
        async with listening(u) as r:
            await until(lambda: r.steps() == ["OUT_FOR_DELIVERY"])
        with engine.connect() as c:
            rows = c.execute(text("SELECT status FROM order_events ORDER BY at")).scalars().all()
        assert rows == ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY"]


async def test_a_yes_in_the_chat_reaches_an_open_stream(site: Server) -> None:
    site.switch.brain = Brain({ONE: ONE_INTENT})
    async with person(site) as u:
        await order(u)
        async with listening(u) as r:
            await until(lambda: r.steps() == ["PLACED"])
            cid = await u.new()
            ev = await u.send(cid, ONE)
            for _ in range(3):
                if any(e["type"] == "order.placed" for e in ev):
                    break
                ev = await u.send(cid, "yes", reply=ev[-1]["data"]["prompt_id"])
            await until(lambda: len(r.steps()) == 2)
            placed = next(e for e in ev if e["type"] == "order.placed")
            assert r.got[1][2]["order_id"] in json.dumps(placed)
