"""Many requests in one instant.

A request keeps one database connection over several steps, and every step needs a worker thread. With 10
connections, 40 threads and no limit on who may start, about 50 requests in one instant stopped the whole
server for 30 seconds: ten held the connections and waited for a thread, and every thread waited for a
connection. Now a request first waits for a place, holding neither (`WaitingLine` in app/core/db.py).

The app runs inside the test's own event loop, so "in one instant" is exact and nothing depends on speed.
"""

import asyncio
import threading
import time
import uuid
from collections.abc import AsyncIterator, Iterator
from contextlib import AsyncExitStack, asynccontextmanager
from typing import Any

import anyio.to_thread
import httpx
import pytest
from sqlalchemy import Engine, event, text

from app.api.routes import auth as auth_
from app.api.routes import cart, catalogue, checkout, conversations, me, meta
from app.api.routes import eval as eval_
from app.core.db import MAX_OVERFLOW, PLACES, POOL_SIZE, WaitingLine, get_db, take_place
from app.core.errors import AppError
from app.main import create_app
from app.models import Dish
from tests.conftest import auth
from tests.test_chat import ONE, ONE_INTENT, Gate, Switch, genie_with, parse

pytestmark = pytest.mark.anyio
SOON = 12  # seconds. The old standstill lasted 30.


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture(autouse=True)
def _clean(engine: Engine) -> Iterator[None]:
    yield
    with engine.begin() as conn:
        conn.execute(text("SET LOCAL lock_timeout = '40s'"))  # after a failure, requests may still hold locks
        conn.execute(text("TRUNCATE users CASCADE"))


class Site:
    """The running app, a client without a network in between, and a look at its connections."""

    def __init__(self, app: Any, switch: Switch) -> None:
        self.app, self.switch, self.arrived, self.peak = app, switch, 0, 0
        self.pool = app.state.engine.pool
        self.http = httpx.AsyncClient(
            transport=httpx.ASGITransport(self._count, raise_app_exceptions=False),
            base_url="http://127.0.0.1:8000",
            timeout=60,
        )
        event.listen(app.state.engine, "checkout", self._look)

    async def _count(self, scope: Any, receive: Any, send: Any) -> None:
        self.arrived += 1
        await self.app(scope, receive, send)

    def _look(self, *_: Any) -> None:
        self.peak = max(self.peak, self.pool.checkedout())

    @property
    def line(self) -> WaitingLine:
        return self.app.state.line

    async def person(self, **profile: Any) -> dict[str, str]:
        body = {"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 500, **profile}
        r = await self.http.post("/api/eval/token", json=body)
        assert r.status_code == 200, r.text
        return auth(r.json()["token"])

    async def member(self) -> dict[str, str]:
        body = {
            "email": f"{uuid.uuid4().hex[:10]}@example.com",
            "password": "correct-horse-battery",
            "display_name": "Test",
            "diet": "veg",
            "allergens": [],
            "default_budget": 500,
            "address": {"label": "Home", "line1": "1 Test Road", "city": "Bengaluru"},
        }
        r = await self.http.post("/api/auth/signup", json=body)
        assert r.status_code == 201, r.text
        return auth(r.json()["token"])

    async def at_rest(self) -> None:
        """Everything that was taken is back: places, connections and threads."""
        threads = anyio.to_thread.current_default_thread_limiter()
        deadline = time.monotonic() + 5
        while self.line.free != PLACES or self.pool.checkedout() or threads.borrowed_tokens:
            assert time.monotonic() < deadline, (
                f"free {self.line.free}, connections {self.pool.checkedout()}, {threads.borrowed_tokens=}"
            )
            await asyncio.sleep(0.01)

    @asynccontextmanager
    async def all_taken(self) -> AsyncIterator[None]:
        """Every place is taken by a request that never seems to end."""
        async with several(self.line.place() for _ in range(PLACES)):
            assert self.line.free == 0
            yield


@asynccontextmanager
async def several(managers: Any) -> AsyncIterator[None]:
    async with AsyncExitStack() as stack:
        for m in managers:
            await stack.enter_async_context(m)
        yield


@pytest.fixture
async def site(settings: Any, engine: Engine) -> AsyncIterator[Site]:
    switch = Switch()
    app = create_app(settings, genie=genie_with(switch, strict_replies=True)[0])  # type: ignore[arg-type]
    async with app.router.lifespan_context(app):
        s = Site(app, switch)
        yield s
        await s.http.aclose()


# ------------------------------------------------------------------ the standstill itself


async def test_a_crowd_in_one_instant_does_not_stop_the_server(site: Site) -> None:
    """Built to stand still on the old code every time: the first statement of every request waits until all
    requests have arrived, so the connections are taken while more requests than threads are waiting."""
    who = await site.person()
    crowd, site.arrived, site.peak = 80, 0, 0
    everybody_here = threading.Event()

    def hold(*_: Any) -> None:
        everybody_here.wait(5)

    event.listen(site.app.state.engine, "before_cursor_execute", hold)
    asked = asyncio.gather(*(site.http.get("/api/cart", headers=who) for _ in range(crowd)))
    while site.arrived < crowd:
        await asyncio.sleep(0.01)
    await asyncio.sleep(0.3)  # whoever can take a connection or a thread has it by now
    everybody_here.set()
    answers = await asyncio.wait_for(asked, SOON)
    assert {a.status_code for a in answers} == {200}
    assert site.peak <= PLACES
    await site.at_rest()


def test_requests_with_a_place_leave_connections_for_mcp_and_chat() -> None:
    """The rule the fix rests on. With as many places as connections, waiting MCP calls and chat turns could
    fill the threads while every connection belongs to a request that needs one."""
    assert 1 <= PLACES < POOL_SIZE + MAX_OVERFLOW


def test_every_route_takes_its_session_from_behind_the_line() -> None:
    def calls(dep: Any) -> Iterator[Any]:
        for d in dep.dependencies:
            yield d
            yield from calls(d)

    with_db = 0
    routers = [auth_, cart, catalogue, checkout, conversations, eval_, me, meta]
    every = [r for module in routers for r in module.router.routes]
    for route in [*every, *conversations.restrictions_router.routes]:
        found = list(calls(route.dependant))
        sessions = [d for d in found if d.call is get_db]
        with_db += bool(sessions)
        # "function": place and connection go back before the answer is sent, however slow the reader is
        assert {d.scope for d in sessions} <= {"function"}, route.path
        assert all(any(s.call is take_place for s in d.dependencies) for d in sessions), route.path
    assert with_db > 30


# ------------------------------------------------------------------ waiting has an end


async def test_a_full_server_says_so_after_a_bounded_wait_and_recovers(site: Site) -> None:
    who = await site.person()
    site.line.patience_s = 0.2
    async with site.all_taken():
        started = time.monotonic()
        answers = await asyncio.gather(*(site.http.get("/api/cart", headers=who) for _ in range(60)))
        assert time.monotonic() - started < 3
        for a in answers:
            assert a.status_code == 503 and a.headers["Retry-After"] == "1"
            assert set(a.json()) == {"error"} and a.json()["error"]["code"] == "SERVER_BUSY"
        assert site.pool.checkedout() == 0  # nobody took a connection for nothing
    assert (await site.http.get("/api/cart", headers=who)).status_code == 200
    await site.at_rest()


async def test_a_busy_answer_means_that_nothing_was_done(site: Site, engine: Engine) -> None:
    who = await site.person()
    site.line.patience_s = 0.05
    key = {"Idempotency-Key": uuid.uuid4().hex}
    async with site.all_taken():
        r = await site.http.post("/api/cart/items", json={"dish_id": "D0001"}, headers=who | key)
        assert r.status_code == 503
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM cart_items")).scalar() == 0
    r = await site.http.post("/api/cart/items", json={"dish_id": "D0001"}, headers=who | key)
    assert r.status_code in (200, 201)
    assert [i["quantity"] for i in r.json()["items"]] == [1]


async def test_a_refused_visitor_does_not_wait_for_a_place(site: Site) -> None:
    """The limits for log-in and test tokens are checked first, so a flood of them can't fill the line."""
    site.app.state.settings = site.app.state.settings.model_copy(update={"auth_rate_limit_per_minute": 0})
    async with site.all_taken():
        r = await asyncio.wait_for(
            site.http.post("/api/auth/login", json={"email": "a@b.co", "password": "x"}), 2
        )
    assert r.status_code == 429


async def test_a_database_that_gives_no_connection_is_a_503_too(site: Site) -> None:
    who = await site.person()
    held = [site.app.state.engine.connect() for _ in range(POOL_SIZE + MAX_OVERFLOW)]
    site.pool._timeout = 0.1
    try:
        r = await site.http.get("/api/cart", headers=who)
        assert r.status_code == 503 and r.json()["error"]["code"] == "SERVER_BUSY"
        assert "pool" not in r.text.lower()
    finally:
        for c in held:
            c.close()
    assert (await site.http.get("/api/cart", headers=who)).status_code == 200
    await site.at_rest()


# ------------------------------------------------------------------ everything goes back


async def test_failed_requests_give_everything_back(site: Site, monkeypatch: pytest.MonkeyPatch) -> None:
    who = await site.person()

    def broken(*_: Any, **__: Any) -> Any:
        raise RuntimeError("a fault in the code")

    ask = site.http
    for _ in range(PLACES + 3):
        assert (await ask.get("/api/cart")).status_code == 401
        assert (await ask.get("/api/restaurants/R999/menu", headers=who)).status_code == 404
        assert (await ask.post("/api/cart/items", json={"dish_id": 5}, headers=who)).status_code == 422
    monkeypatch.setattr("app.api.routes.cart.svc.get_cart", broken)
    for _ in range(PLACES + 3):
        assert (await ask.get("/api/cart", headers=who)).status_code == 500
    await site.at_rest()


async def test_requests_that_are_cancelled_give_everything_back(site: Site, engine: Engine) -> None:
    """Cancelled while waiting for a place, and in the middle of a statement (a shutdown does that)."""
    who = await site.person()
    working, go_on = threading.Event(), threading.Event()

    def hold(*_: Any) -> None:
        working.set()
        go_on.wait(5)

    event.listen(site.app.state.engine, "before_cursor_execute", hold)
    body = {"dish_id": "D0001"}
    tasks = [
        asyncio.create_task(site.http.post("/api/cart/items", json=body, headers=who)) for _ in range(40)
    ]
    assert await asyncio.to_thread(working.wait, 5)
    await asyncio.sleep(0.1)
    assert site.line.free == 0
    for t in tasks:
        t.cancel()
    await asyncio.sleep(0.05)
    go_on.set()
    got = await asyncio.gather(*tasks, return_exceptions=True)
    assert all(isinstance(g, asyncio.CancelledError) for g in got)
    await site.at_rest()
    with engine.connect() as conn:  # nothing half-made, and no transaction left open
        assert conn.execute(text("SELECT count(*) FROM cart_items")).scalar() == 0
        idle = (
            "SELECT count(*) FROM pg_stat_activity "
            "WHERE datname = current_database() AND state LIKE 'idle in%'"
        )
        assert conn.execute(text(idle)).scalar() == 0
    assert (await site.http.get("/api/cart", headers=who)).status_code == 200


async def test_a_slow_reader_holds_neither_a_place_nor_a_connection(site: Site) -> None:
    who = await site.person()
    sending, go_on = asyncio.Event(), asyncio.Event()

    async def receive() -> dict[str, Any]:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(_: Any) -> None:
        sending.set()
        await go_on.wait()

    scope = {
        "type": "http",
        "http_version": "1.1",
        "method": "GET",
        "path": "/api/me",
        "raw_path": b"/api/me",
        "query_string": b"",
        "scheme": "http",
        "headers": [(b"host", b"127.0.0.1:8000"), (b"authorization", who["Authorization"].encode())],
        "client": ("127.0.0.1", 1),
        "server": ("127.0.0.1", 8000),
    }
    reader = asyncio.create_task(site.app(scope, receive, send))
    await asyncio.wait_for(sending.wait(), SOON)
    assert site.line.free == PLACES and site.pool.checkedout() == 0
    go_on.set()
    await reader


async def test_the_line_keeps_count_whatever_happens_to_those_in_it() -> None:
    line = WaitingLine(places=3, patience_s=0.02)

    async def visit(i: int) -> str:
        try:
            async with line.place():
                await asyncio.sleep((i % 5) * 0.005)
                if i % 7 == 0:
                    raise RuntimeError("broken")
                return "served"
        except AppError as e:
            return e.code
        except RuntimeError:
            return "broken"

    tasks = [asyncio.create_task(visit(i)) for i in range(300)]
    for i, t in enumerate(tasks):
        if i % 3 == 0:
            await asyncio.sleep(0.0005)
            t.cancel()
    got = await asyncio.gather(*tasks, return_exceptions=True)
    assert {"served", "SERVER_BUSY"} <= {g for g in got if isinstance(g, str)}
    assert any(isinstance(g, asyncio.CancelledError) for g in got)
    assert line.free == 3
    async with several(line.place() for _ in range(3)):
        with pytest.raises(AppError):
            async with line.place():
                pass


# ------------------------------------------------------------------ the others go on


async def test_mcp_and_a_running_chat_go_on_while_every_place_is_taken(site: Site) -> None:
    site.switch.brain = gate = Gate({ONE: ONE_INTENT}, hold=ONE)
    agent, me = await site.person(), await site.member()
    cid = (await site.http.post("/api/conversations", json={}, headers=me)).json()["id"]
    message = {"client_message_id": uuid.uuid4().hex, "text": ONE}
    turn = asyncio.create_task(site.http.post(f"/api/conversations/{cid}/messages", json=message, headers=me))
    assert await asyncio.to_thread(gate.entered.wait, 5)
    async with site.all_taken():
        call = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "view_cart", "arguments": {}},
        }
        accept = {"Accept": "application/json, text/event-stream", "MCP-Protocol-Version": "2025-06-18"}
        calls = [site.http.post("/mcp", json=call, headers=agent | accept) for _ in range(60)]
        for r in await asyncio.wait_for(asyncio.gather(*calls), SOON):
            assert r.status_code == 200 and not r.json()["result"].get("isError"), r.text
        gate.release.set()
        events = parse((await asyncio.wait_for(turn, SOON)).text)
    assert events[-1]["type"] == "turn.completed" and events[-1]["data"]["status"] == "completed"
    await site.at_rest()


async def test_a_crowd_that_waits_for_a_model_leaves_threads_for_the_others(site: Site) -> None:
    """A model call sits on a worker thread for up to 20 s. Our own limits (requests a minute, in
    app/genie/models.py) let fewer of them run than there are threads. Whoever raises them learns it here."""
    site.switch.brain = gate = Gate({ONE: ONE_INTENT}, hold=ONE)
    threads = anyio.to_thread.current_default_thread_limiter()
    crowd = int(threads.total_tokens) + 5
    people = await asyncio.gather(*(site.member() for _ in range(crowd)))

    async def talk(me: dict[str, str]) -> list[dict[str, Any]]:
        cid = (await site.http.post("/api/conversations", json={}, headers=me)).json()["id"]
        message = {"client_message_id": uuid.uuid4().hex, "text": ONE}
        r = await site.http.post(f"/api/conversations/{cid}/messages", json=message, headers=me)
        return parse(r.text)

    turns = asyncio.gather(*(talk(p) for p in people))
    assert await asyncio.to_thread(gate.entered.wait, 10)
    await asyncio.sleep(1.5)  # as many as can be are waiting for their model now
    assert 0 < threads.borrowed_tokens < threads.total_tokens
    r = await asyncio.wait_for(site.http.get("/api/cart", headers=people[0]), 3)
    assert r.status_code == 200
    gate.release.set()
    for events in await asyncio.wait_for(turns, 60):
        assert events[-1]["type"] == "turn.completed"
    await site.at_rest()


# ------------------------------------------------------------------ carts and orders in a crowd


async def test_a_crowd_of_equal_presses_makes_one_change_and_one_order(site: Site, engine: Engine) -> None:
    who = await site.person(budget=5000)
    key = {"Idempotency-Key": uuid.uuid4().hex}
    add = [site.http.post("/api/cart/items", json={"dish_id": "D0001"}, headers=who | key) for _ in range(60)]
    assert {r.status_code for r in await asyncio.wait_for(asyncio.gather(*add), SOON)} <= {200, 201}
    cart = (await site.http.get("/api/cart", headers=who)).json()
    assert [i["quantity"] for i in cart["items"]] == [1]

    preview = (await site.http.post("/api/checkout/preview", headers=who)).json()
    body = {"confirmation_id": preview["confirmation_id"]}
    place = [site.http.post("/api/checkout/place", json=body, headers=who) for _ in range(60)]
    placed = await asyncio.wait_for(asyncio.gather(*place), SOON)
    assert {r.status_code for r in placed} == {200}
    assert len({r.json()["order_id"] for r in placed}) == 1
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM orders")).scalar() == 1
    await site.at_rest()


async def test_a_crowd_of_different_people_never_sees_each_other(site: Site, db: Any) -> None:
    dishes = [d.id for d in db.query(Dish).filter_by(restaurant_id="R001", veg_type="veg").limit(8)]
    people = [await site.person() for _ in dishes]

    async def shop(who: dict[str, str], dish: str) -> None:
        for n in range(1, 4):
            r = await site.http.post("/api/cart/items", json={"dish_id": dish}, headers=who)
            assert r.status_code in (200, 201), r.text
            seen = await asyncio.gather(*(site.http.get("/api/cart", headers=who) for _ in range(6)))
            for s in seen:
                assert [(i["dish"]["id"], i["quantity"]) for i in s.json()["items"]] == [(dish, n)]

    await asyncio.wait_for(asyncio.gather(*map(shop, people, dishes)), 30)
    await site.at_rest()
