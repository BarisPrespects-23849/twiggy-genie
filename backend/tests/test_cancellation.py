"""All of it or nothing: requests that are cut off, at every point of their work with the database.

A shutdown whose grace period is over cancels requests by force and doesn't wait for their threads. The
session used to be closed under such a thread, which undid the first half of a transaction and could let the
thread commit the second: an order without the new cart version, or an idempotency key without its dish.

`Stops` holds a thread before every statement and every commit, and `Threads` knows when it has finished, so
nothing here depends on speed. Visitors who only disconnect cancel nothing. They are tested apart, on a real
server, and so is a real shutdown.
"""

import asyncio
import gc
import json
import socket
import threading
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Any

import anyio.to_thread
import httpx
import pytest
import uvicorn
from sqlalchemy import Engine, event, text

from app.core.clock import ManualClock
from app.core.db import PLACES
from app.main import create_app
from app.models import Base
from app.services.conversations import LEASE
from tests.conftest import auth
from tests.test_chat import ONE, ONE_INTENT, Switch, genie_with, parse
from tests.test_genie_agent import Brain

pytestmark = pytest.mark.anyio
SOON = 12  # seconds; only a failure waits that long
CATALOGUE = {"cities", "restaurants", "dishes", "catalogue_imports"}
OPEN = (
    "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND state LIKE 'idle in tran%'"
)


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture(autouse=True)
def _clean(engine: Engine) -> Iterator[None]:
    yield
    empty(engine)


def empty(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(text("SET LOCAL lock_timeout = '10s'"))
        conn.execute(text("TRUNCATE users CASCADE"))


# ------------------------------------------------------------------ holding a thread, and knowing it is done


class Threads:
    """How many functions worker threads are running, whether or not somebody still waits for them."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.busy, self._changed = 0, threading.Condition()
        real = anyio.to_thread.run_sync

        def counted(func: Callable[..., Any]) -> Callable[..., Any]:
            def work(*args: Any) -> Any:
                self._add(1)
                try:
                    return func(*args)
                finally:
                    self._add(-1)

            return work

        async def run_sync(func: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
            return await real(counted(func), *args, **kwargs)

        monkeypatch.setattr(anyio.to_thread, "run_sync", run_sync)

    def _add(self, n: int) -> None:
        with self._changed:
            self.busy += n
            self._changed.notify_all()

    def finished(self) -> bool:
        with self._changed:
            return self._changed.wait_for(lambda: self.busy == 0, SOON)


class Stops:
    """Counts the points of a request's work, or holds the thread that reaches the `at`-th one."""

    def __init__(self, engine: Engine) -> None:
        self.at, self.count, self.where, self.reads_too = 0, 0, "", True
        self.reached, self.go = threading.Event(), threading.Event()
        self.held: Any = None  # the connection of the thread that is held
        self.taken_away = 0  # how often that connection was given back meanwhile
        event.listen(engine, "before_cursor_execute", lambda *a: self._point(a[0], "before " + a[2]))
        event.listen(engine, "commit", lambda conn: self._point(conn, "before COMMIT"))
        event.listen(engine, "checkin", self._given_back)

    def start(self, at: int = 0) -> None:
        self.at, self.count, self.taken_away = at, 0, 0
        self.reached.clear()
        self.go.clear()

    def stop(self) -> int:
        self.at, n = 0, self.count
        self.go.set()
        return n

    def _point(self, conn: Any, what: str) -> None:
        if not self.reads_too and what.split()[1] == "SELECT":
            return
        self.count += 1
        if self.at and self.count == self.at:
            self.where = " ".join(what.split())[:60]
            self.held = conn.connection.dbapi_connection
            self.reached.set()
            self.go.wait(SOON)
            self.held = None

    def _given_back(self, dbapi_connection: Any, _: Any) -> None:
        self.taken_away += dbapi_connection is not None and dbapi_connection is self.held


async def given_back(engine: Engine) -> None:
    """After a write this is so at once. A cancelled request that only read holds its connection until Python
    collects its session, and that needs the thread and the event loop to have let go of it."""
    deadline = time.monotonic() + SOON
    while engine.pool.checkedout():  # type: ignore[attr-defined]
        assert time.monotonic() < deadline, "a connection was not given back"
        await asyncio.sleep(0.001)
        gc.collect()


# ------------------------------------------------------------------ what the database says


class Books:
    """Everything the user tables hold. Values that differ between two equal, undisturbed runs (ids, times,
    hashes) are reduced to whether they are there."""

    def __init__(self, engine: Engine) -> None:
        self.engine, self.vary = engine, set[tuple[str, str]]()

    def rows(self) -> dict[str, list[dict[str, Any]]]:
        with self.engine.connect() as conn:
            return {
                t.name: [dict(r) for r in conn.execute(t.select()).mappings()]
                for t in Base.metadata.sorted_tables
                if t.name not in CATALOGUE
            }

    def learn(self, one: dict[str, list[dict[str, Any]]], two: dict[str, list[dict[str, Any]]]) -> None:
        for table, rows in one.items():
            assert len(rows) == len(two[table]), table
            for a, b in zip(rows, two[table], strict=True):
                self.vary |= {(table, k) for k in a if a[k] != b[k]}

    def read(self, rows: dict[str, list[dict[str, Any]]] | None = None) -> dict[str, list[str]]:
        def shown(table: str, column: str, value: Any) -> Any:
            if (table, column) in self.vary or isinstance(value, uuid.UUID | datetime):
                return bool(value)
            return value

        return {
            t: sorted(repr({k: shown(t, k, v) for k, v in r.items()}) for r in rs)
            for t, rs in (rows or self.rows()).items()
        }

    def open_transactions(self) -> int:
        with self.engine.connect() as conn:
            return int(conn.execute(text(OPEN)).scalar() or 0)


# ------------------------------------------------------------------ the shop


class Shop:
    def __init__(self, app: Any, threads: Threads, engine: Engine, switch: Switch) -> None:
        self.app, self.threads, self.engine, self.switch = app, threads, engine, switch
        self.stops, self.books = Stops(app.state.engine), Books(engine)
        transport = httpx.ASGITransport(app, raise_app_exceptions=False)
        self.http = httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000", timeout=60)

    async def ask(self, method: str, path: str, who: dict[str, str] | None = None, body: Any = None) -> Any:
        r = await self.http.request(method, path, json=body, headers=who)
        assert r.status_code < 300, r.text
        return r.json() if r.content else None

    async def person(self, budget: int = 5000) -> dict[str, str]:
        body = {"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": budget}
        who = auth((await self.ask("POST", "/api/eval/token", None, body))["token"])
        await self.ask("GET", "/api/cart", who)  # the token's first use is written down here, not later
        return who

    async def member(self) -> dict[str, str]:
        who = auth((await self.ask("POST", "/api/auth/signup", None, new_member()))["token"])
        await self.ask("GET", "/api/cart", who)
        return who

    async def add(self, who: dict[str, str], dish: str, n: int = 1) -> None:
        await self.ask("POST", "/api/cart/items", who, {"dish_id": dish, "quantity": n})

    async def preview(self, who: dict[str, str]) -> str:
        return (await self.ask("POST", "/api/checkout/preview", who))["confirmation_id"]

    async def at_rest(self) -> None:
        """The threads are done, and places and connections are back."""
        assert await asyncio.to_thread(self.threads.finished)
        assert self.app.state.line.free == PLACES
        await given_back(self.app.state.engine)
        assert self.books.open_transactions() == 0


@pytest.fixture
async def shop(settings: Any, engine: Engine, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Shop]:
    threads, switch = Threads(monkeypatch), Switch()
    genie = genie_with(switch, strict_replies=True)[0]  # type: ignore[arg-type]
    app = create_app(settings, clock=ManualClock(), genie=genie)
    async with app.router.lifespan_context(app):
        s = Shop(app, threads, engine, switch)
        yield s
        s.stops.stop()
        await s.http.aclose()


def new_member() -> dict[str, Any]:
    return {
        "email": f"{uuid.uuid4().hex[:10]}@example.com",
        "password": "correct-horse-battery",
        "display_name": "Test",
        "diet": "veg",
        "allergens": [],
        "default_budget": 5000,
        "address": {"label": "Home", "line1": "1 Test Road", "city": "Bengaluru"},
    }


@pytest.fixture(scope="module")
def dishes(engine: Engine) -> dict[str, str]:
    """Two dishes for a vegetarian from one open restaurant in Bengaluru, and one from another."""
    sql = """SELECT d.restaurant_id, array_agg(d.id ORDER BY d.id) FROM dishes d JOIN restaurants r
             ON r.id = d.restaurant_id WHERE r.city = 'Bengaluru' AND r.is_open AND d.veg_type = 'veg'
             GROUP BY 1 HAVING count(*) > 2 ORDER BY 1 LIMIT 2"""
    with engine.connect() as conn:
        (_, here), (_, there) = conn.execute(text(sql)).all()
    return {"a": here[0], "b": here[1], "elsewhere": there[0]}


# ------------------------------------------------------------------ REST: every change, at every point

Request = tuple[str, str, dict[str, str] | None, Any]  # method, path, headers, body
Setup = Callable[[Shop, dict[str, str]], Awaitable[Request]]


def key(who: dict[str, str]) -> dict[str, str]:
    return who | {"Idempotency-Key": uuid.uuid4().hex}


def cart_change(method: str, path: str, body: Any = None) -> Setup:
    """A change of a cart that holds two of dish a, sent with an idempotency key."""

    async def prepare(s: Shop, d: dict[str, str]) -> Request:
        who = await s.person()
        await s.add(who, d["a"], 2)
        filled = json.loads(json.dumps(body).replace("<b>", d["b"]).replace("<elsewhere>", d["elsewhere"]))
        return method, path.replace("<a>", d["a"]), key(who), filled

    return prepare


async def first_dish(s: Shop, d: dict[str, str]) -> Request:
    return "POST", "/api/cart/items", key(await s.person()), {"dish_id": d["a"]}


async def order(s: Shop, d: dict[str, str]) -> Request:
    who = await s.person()
    await s.add(who, d["a"], 2)
    await s.add(who, d["b"])
    return "POST", "/api/checkout/place", who, {"confirmation_id": await s.preview(who)}


async def order_that_needs_a_yes(s: Shop, d: dict[str, str]) -> Request:
    who = await s.person(budget=1)
    await s.add(who, d["a"])
    return "POST", "/api/checkout/place", who, {"confirmation_id": await s.preview(who)}


async def order_with_the_yes(s: Shop, d: dict[str, str]) -> Request:
    method, path, who, body = await order_that_needs_a_yes(s, d)
    asked = (await s.http.post(path, json=body, headers=who)).json()["error"]["approvals_needed"]
    return method, path, who, body | {"acknowledge": [a["acknowledge_token"] for a in asked]}


async def order_with_an_old_confirmation(s: Shop, d: dict[str, str]) -> Request:
    request = await order(s, d)
    await s.add(request[2] or {}, d["b"])
    return request


async def preview(s: Shop, d: dict[str, str]) -> Request:
    who = await s.person()
    await s.add(who, d["a"])
    await s.preview(who)  # the new one replaces it
    return "POST", "/api/checkout/preview", who, None


async def cancelled_order(s: Shop, d: dict[str, str]) -> Request:
    method, path, who, body = await order(s, d)
    placed = await s.ask(method, path, who, body)
    return "POST", f"/api/orders/{placed['order_id']}/cancel", who, None


async def signup(s: Shop, _: dict[str, str]) -> Request:
    return "POST", "/api/auth/signup", None, new_member()


async def profile(s: Shop, _: dict[str, str]) -> Request:
    return "PATCH", "/api/me/profile", await s.member(), {"allergens": ["peanut"], "default_budget": 700}


async def address(s: Shop, _: dict[str, str]) -> Request:
    who = await s.member()
    body = {"label": "Work", "line1": "2 Test Road", "city": "Mumbai"}
    return "POST", "/api/me/addresses", who, body


CHANGES: dict[str, Setup] = {
    "first dish": first_dish,
    "one more dish": cart_change("POST", "/api/cart/items", {"dish_id": "<b>"}),
    "other restaurant": cart_change(
        "POST", "/api/cart/items", {"dish_id": "<elsewhere>", "replace_existing_restaurant": True}
    ),
    "quantity": cart_change("PATCH", "/api/cart/items/<a>", {"quantity": 5}),
    "removal": cart_change("DELETE", "/api/cart/items/<a>"),
    "replacement": cart_change("POST", "/api/cart/items/<a>/replace", {"dish_id": "<b>"}),
    "empty cart": cart_change("DELETE", "/api/cart"),
    "limits": cart_change("PATCH", "/api/cart/constraints", {"constraints": {"avoid_allergens": ["soy"]}}),
    "preview": preview,
    "order": order,
    "order that needs a yes": order_that_needs_a_yes,
    "order with the yes": order_with_the_yes,
    "order with an old confirmation": order_with_an_old_confirmation,
    "cancelled order": cancelled_order,
    "sign-up": signup,
    "profile": profile,
    "address": address,
}
NOT_REPEATED = {"preview", "address"}  # sent twice, these rightly do something twice


@pytest.mark.parametrize("change", CHANGES)
async def test_a_request_cancelled_by_force_did_all_of_it_or_nothing(
    shop: Shop, dishes: dict[str, str], change: str
) -> None:
    async def prepared() -> Request:
        empty(shop.engine)
        return await CHANGES[change](shop, dishes)

    async def send(r: Request) -> httpx.Response:
        return await shop.http.request(r[0], r[1], json=r[3], headers=r[2])

    befores, afters, points, status = [], [], 0, 0
    for _ in range(2):  # twice, to learn which values vary by nature
        request = await prepared()
        befores.append(shop.books.rows())
        shop.stops.start()
        status = (await send(request)).status_code
        points = shop.stops.stop()
        afters.append(shop.books.rows())
    assert status < 300 or status == 409, status
    shop.books.learn(*befores)
    shop.books.learn(*afters)
    nothing, everything = shop.books.read(befores[0]), shop.books.read(afters[0])
    assert nothing != everything and points > 2

    seen = set()
    for at in range(1, points + 1):
        for wait in (True, False):  # the thread goes on after the request was torn down, or meanwhile
            request = await prepared()
            shop.stops.start(at)
            task = asyncio.create_task(send(request))
            assert await asyncio.to_thread(shop.stops.reached.wait, SOON)
            task.cancel()
            if wait:
                await asyncio.wait([task], timeout=SOON)
                assert task.done()  # the shutdown doesn't wait for the thread
            taken_away, where = shop.stops.taken_away, f"{change}, {at} of {points}: {shop.stops.where}"
            shop.stops.stop()
            await asyncio.wait([task], timeout=SOON)
            assert task.cancelled()
            del task  # it remembers its frames, and with them its session
            assert not taken_away, f"the session was closed under its thread ({where})"
            await shop.at_rest()
            now = shop.books.read()
            assert now in (nothing, everything), f"half of it was done ({where})"
            seen.add(now == everything)
            if change not in NOT_REPEATED:  # the client sends it again, as the web app does
                assert (await send(request)).status_code in (status, 409)
                assert shop.books.read() == everything, f"sent again ({where})"
    assert True in seen  # a thread that had begun to write finished its work
    # and every connection still works, also those that a cancelled request had
    who = await shop.person()
    answers = await asyncio.gather(*(shop.http.get("/api/cart", headers=who) for _ in range(20)))
    assert {a.status_code for a in answers} == {200}
    await shop.at_rest()


async def test_a_crowd_cancelled_by_force_leaves_nothing_behind(shop: Shop, dishes: dict[str, str]) -> None:
    """In the middle of a statement, and in the line: everybody has given everything back, and is served."""
    who = await shop.person()
    shop.stops.start(1)
    body = {"dish_id": dishes["a"]}
    crowd = [
        asyncio.create_task(shop.http.post("/api/cart/items", json=body, headers=who)) for _ in range(40)
    ]
    assert await asyncio.to_thread(shop.stops.reached.wait, SOON)
    while shop.app.state.line.free:
        await asyncio.sleep(0.001)
    for t in crowd:
        t.cancel()
    await asyncio.wait(crowd, timeout=SOON)
    shop.stops.stop()
    assert all(t.cancelled() for t in crowd)
    crowd.clear()  # a cancelled task remembers its frames, and with them its session
    del t
    await shop.at_rest()
    done = (await shop.ask("GET", "/api/cart", who))["items"]
    answers = await asyncio.gather(
        *(shop.http.post("/api/cart/items", json=body, headers=who) for _ in range(9))
    )
    assert {a.status_code for a in answers} == {200}
    assert (await shop.ask("GET", "/api/cart", who))["items"][0]["quantity"] == 9 + sum(
        i["quantity"] for i in done
    )
    await shop.at_rest()


async def test_a_request_that_fails_at_any_point_did_nothing(shop: Shop, dishes: dict[str, str]) -> None:
    """Not cancelled: the database refuses one statement, or the commit."""

    class Broken(Exception):
        pass

    at = 0

    def fail(*_: Any) -> None:
        nonlocal at
        at -= 1
        if at == 0:
            raise Broken

    for name in ("before_cursor_execute", "commit"):
        event.listen(shop.app.state.engine, name, fail)
    for change in ("one more dish", "order"):
        empty(shop.engine)
        request = await CHANGES[change](shop, dishes)
        before, n = shop.books.read(), 0
        while True:
            n += 1
            at = n
            r = await shop.http.request(request[0], request[1], json=request[3], headers=request[2])
            if r.status_code == 200:
                break
            assert r.status_code == 500 and shop.books.read() == before, f"{change}, point {n}"
            await shop.at_rest()
        at = 0
        assert n > 5 and shop.books.read() != before


# ------------------------------------------------------------------ MCP


def tool(name: str, **arguments: Any) -> dict[str, Any]:
    params = {"name": name, "arguments": arguments}
    return {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": params}


MCP = {"Accept": "application/json, text/event-stream", "MCP-Protocol-Version": "2025-06-18"}


@pytest.mark.parametrize(
    "name",
    ["add_to_cart", "update_cart_item", "replace_cart_item", "clear_cart", "place_order", "cancel_order"],
)
async def test_an_mcp_call_cancelled_by_force_did_all_of_it_or_nothing(
    shop: Shop, dishes: dict[str, str], name: str
) -> None:
    async def prepared() -> tuple[dict[str, str], dict[str, Any]]:
        empty(shop.engine)
        who = await shop.person()
        if name != "add_to_cart":
            await shop.add(who, dishes["a"], 2)
        args: dict[str, Any] = {
            "add_to_cart": {"dish_id": dishes["a"]},
            "update_cart_item": {"dish_id": dishes["a"], "quantity": 5},
            "replace_cart_item": {"dish_id": dishes["a"], "new_dish_id": dishes["b"]},
        }.get(name, {})
        if name in ("place_order", "cancel_order"):
            args = {"confirmation_id": await shop.preview(who)}
        if name == "cancel_order":
            args = {"order_id": (await shop.ask("POST", "/api/checkout/place", who, args))["order_id"]}
        return who | MCP, tool(name, **args)

    befores, afters, points = [], [], 0
    for _ in range(2):
        who, call = await prepared()
        befores.append(shop.books.rows())
        shop.stops.start()
        r = await shop.http.post("/mcp", json=call, headers=who)
        points = shop.stops.stop()
        assert r.status_code == 200 and not r.json()["result"].get("isError"), r.text
        afters.append(shop.books.rows())
    shop.books.learn(*befores)
    shop.books.learn(*afters)
    nothing, everything = shop.books.read(befores[0]), shop.books.read(afters[0])
    assert nothing != everything and points > 4
    for at in range(1, points + 1):
        who, call = await prepared()
        shop.stops.start(at)
        task = asyncio.create_task(shop.http.post("/mcp", json=call, headers=who))
        assert await asyncio.to_thread(shop.stops.reached.wait, SOON)
        task.cancel()
        await asyncio.sleep(0)
        taken_away, where = shop.stops.taken_away, f"{name}, {at} of {points}: {shop.stops.where}"
        shop.stops.stop()
        await asyncio.wait([task], timeout=SOON)
        del task
        assert not taken_away, where
        await shop.at_rest()
        assert shop.books.read() in (nothing, everything), where
        r = await shop.http.post("/mcp", json=tool("view_cart"), headers=who)
        assert r.status_code == 200 and not r.json()["result"].get("isError"), where


# ------------------------------------------------------------------ chat


async def test_a_chat_order_cut_off_by_a_shutdown_is_whole_or_absent(shop: Shop) -> None:
    """The turn that places an order, stopped at every write and every commit. Its steps are transactions of
    their own, so what must hold is that the order is whole, and that the conversation goes on."""
    shop.switch.brain = Brain({ONE: ONE_INTENT})
    runner = shop.app.state.runner

    async def say(who: dict[str, str], cid: str, words: str, reply: str | None = None) -> list[Any]:
        body = {"client_message_id": uuid.uuid4().hex, "text": words, "in_reply_to": reply}
        r = await shop.http.post(f"/api/conversations/{cid}/messages", json=body, headers=who)
        assert r.status_code == 200, r.text
        await runner.drain()  # the last event is sent just before the turn is over
        return parse(r.text)

    async def ready() -> tuple[dict[str, str], str, str]:
        empty(shop.engine)
        shop.app.state.genie.llm.pacer.ledger.attempts.clear()  # its limit is 30 such chats a minute
        who = await shop.member()
        cid = (await shop.ask("POST", "/api/conversations", who, {}))["id"]
        question = (await say(who, cid, ONE))[-1]["data"]["prompt_id"]
        return who, cid, question

    def whole() -> int:
        """The number of orders, after checking that everything about them fits together."""
        now = shop.books.rows()
        orders, used = now["orders"], [p for p in now["checkout_previews"] if p["used_at"]]
        assert [o["preview_id"] for o in orders] == [p["id"] for p in used]
        assert (
            bool(now["order_items"]) == bool(now["order_events"]) == bool(orders) != bool(now["cart_items"])
        )
        assert sum(i["quantity"] for i in now["order_items"]) == sum(o["item_count"] for o in orders)
        assert now["carts"][0]["version"] == used[0]["cart_version"] + 1 if used else True
        assert [e["seq"] for e in sorted(now["conversation_events"], key=lambda e: e["seq"])] == list(
            range(1, now["conversations"][0]["next_seq"] + 1)
        )
        return len(orders)

    shop.stops.reads_too = False  # how often a stream looks at the log depends on speed
    who, cid, question = await ready()
    shop.stops.start()
    assert "order.placed" in {e["type"] for e in await say(who, cid, "yes", question)}
    points = shop.stops.stop()
    assert whole() == 1 and points > 20

    seen = set()
    for at in range(1, points + 1):
        who, cid, question = await ready()
        shop.stops.start(at)
        answer = asyncio.create_task(say(who, cid, "yes", question))
        assert await asyncio.to_thread(shop.stops.reached.wait, SOON)
        answer.cancel()
        stopping = asyncio.create_task(runner.shutdown())
        await asyncio.sleep(0)
        where = f"point {at}: {shop.stops.where}"
        assert not shop.stops.taken_away, where
        shop.stops.stop()
        await asyncio.wait_for(stopping, SOON)
        await asyncio.wait([answer], timeout=SOON)
        del answer, stopping
        await shop.at_rest()
        orders = whole()
        seen.add(orders)
        # A turn that was cut off while it was being closed is let go when its lease ends, like after a crash.
        # The next "yes" is an answer to nothing: no second order, and none that nobody was asked about.
        shop.app.state.clock.advance(seconds=LEASE.total_seconds() + 1)
        assert (await say(who, cid, "yes"))[-1]["type"] == "turn.completed", where
        assert whole() == orders, where
        turns = {t["status"] for t in shop.books.rows()["conversation_turns"]}
        assert "running" not in turns, where
        assert not (orders and "failed" in turns), f"told that nothing was changed ({where})"
        await shop.at_rest()
    assert seen == {0, 1}


# ------------------------------------------------------------------ a real server


class Server:
    def __init__(self, settings: Any, grace_s: int) -> None:
        self.app = create_app(settings)
        self.stops = Stops(self.app.state.engine)
        self._sock = socket.socket()
        self._sock.bind(("127.0.0.1", 0))
        self.port = self._sock.getsockname()[1]
        config = uvicorn.Config(self.app, log_level="critical", timeout_graceful_shutdown=grace_s)
        self.uvicorn = uvicorn.Server(config)
        self.thread = threading.Thread(target=self.uvicorn.run, kwargs={"sockets": [self._sock]}, daemon=True)

    @asynccontextmanager
    async def running(self) -> AsyncIterator[httpx.AsyncClient]:
        self.thread.start()
        while not self.uvicorn.started:
            await asyncio.sleep(0.005)
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{self.port}", timeout=SOON) as http:
            try:
                yield http
            finally:
                self.stops.stop()
                self.uvicorn.should_exit = True
        await asyncio.to_thread(self.thread.join, SOON)
        assert not self.thread.is_alive()

    async def send(self, who: dict[str, str], path: str, body: Any) -> asyncio.StreamWriter:
        """A request on a connection of its own, without waiting for the answer."""
        _, w = await asyncio.open_connection("127.0.0.1", self.port)
        data = json.dumps(body).encode()
        head = {"Host": "127.0.0.1", "Content-Type": "application/json", "Content-Length": str(len(data))}
        lines = "".join(f"{k}: {v}\r\n" for k, v in (head | who).items())
        w.write(f"POST {path} HTTP/1.1\r\n{lines}\r\n".encode() + data)
        await w.drain()
        return w


async def ready_to_order(http: httpx.AsyncClient, dish: str) -> tuple[dict[str, str], dict[str, str]]:
    person = {"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 5000}
    who = auth((await http.post("/api/eval/token", json=person)).json()["token"])
    await http.post("/api/cart/items", json={"dish_id": dish}, headers=who)
    shown = (await http.post("/api/checkout/preview", headers=who)).json()
    return who, {"confirmation_id": shown["confirmation_id"]}


async def test_a_visitor_who_disconnects_cancels_nothing(
    settings: Any, engine: Engine, dishes: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A dropped connection at every point of an order: the order is placed as if nothing had happened."""
    threads, books, server = Threads(monkeypatch), Books(engine), Server(settings, grace_s=5)
    async with server.running() as http:
        after, points = [], 0
        for _ in range(2):
            empty(engine)
            who, body = await ready_to_order(http, dishes["a"])
            server.stops.start()
            assert (await http.post("/api/checkout/place", json=body, headers=who)).status_code == 200
            points = server.stops.stop()
            after.append(books.rows())
        books.learn(*after)
        for at in range(1, points + 1):
            empty(engine)
            who, body = await ready_to_order(http, dishes["a"])
            server.stops.start(at)
            w = await server.send(who, "/api/checkout/place", body)
            assert await asyncio.to_thread(server.stops.reached.wait, SOON)
            w.transport.abort()
            assert (await http.get("/nowhere")).status_code == 404  # it has seen that, and goes on
            assert not server.stops.taken_away
            server.stops.stop()
            r = await http.post("/api/checkout/place", json=body, headers=who)  # waits for the same cart
            assert r.status_code == 200 and r.json()["replayed"] is True
            assert await asyncio.to_thread(threads.finished)
            assert books.read() == books.read(after[0]), server.stops.where
            assert server.app.state.engine.pool.checkedout() == 0 and books.open_transactions() == 0
            assert server.app.state.line.free == PLACES


async def test_a_real_shutdown_without_grace_leaves_no_half_order(
    settings: Any, engine: Engine, dishes: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    threads, books = Threads(monkeypatch), Books(engine)
    before, after, points = [], [], 0
    async with (first := Server(settings, grace_s=5)).running() as http:
        for _ in range(2):
            empty(engine)
            who, body = await ready_to_order(http, dishes["a"])
            before.append(books.rows())
            first.stops.start()
            assert (await http.post("/api/checkout/place", json=body, headers=who)).status_code == 200
            points = first.stops.stop()
            after.append(books.rows())
        books.learn(*before)
        books.learn(*after)
    for at in range(3, points + 1, 2):
        empty(engine)
        server = Server(settings, grace_s=0)
        async with server.running() as http:
            who, body = await ready_to_order(http, dishes["a"])
            server.stops.start(at)
            await server.send(who, "/api/checkout/place", body)
            assert await asyncio.to_thread(server.stops.reached.wait, SOON)
            server.uvicorn.should_exit = True
            await asyncio.to_thread(server.thread.join, SOON)  # it ends although the thread is still held
            assert not server.thread.is_alive(), "the shutdown waited for a request it had cancelled"
            assert not server.stops.taken_away, server.stops.where
        assert await asyncio.to_thread(threads.finished)
        await given_back(server.app.state.engine)
        assert books.read() in (books.read(before[0]), books.read(after[0])), server.stops.where
        assert books.open_transactions() == 0
