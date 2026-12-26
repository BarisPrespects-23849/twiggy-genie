"""The chat API while providers are slow or down (Phase 4E.4): real uvicorn, SSE, MCP and Postgres, two
mocked providers. Repeated messages, races for one confirmation, disconnects, many users at once."""

import asyncio
import re
import threading
import time
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from sqlalchemy import Engine, text

from app.core.clock import ManualClock
from app.genie.health import ModelHealth
from app.genie.pacing import Ledger
from tests.test_chat import (  # noqa: F401
    Server,
    Switch,
    User,
    _clean,
    anyio_backend,
    body,
    last,
    parse,
    prompt,
    scalar,
    signup,
    sse,
    switch,
    tools,
    types,
    user,
)
from tests.test_genie_routed_turns import DOSA, VADA, always, routed

pytestmark = pytest.mark.anyio
PROVIDER_WORDS = re.compile(r"gemini|groq|gpt|google|openai|org_|secret|\b(?:403|429|503)\b", re.I)


@pytest.fixture(scope="module")
def running(settings: Any, engine: Engine) -> Iterator[SimpleNamespace]:
    genie, models = routed(always("ok"), always("ok"), strict_replies=True, progress_after_s=0.3)
    server = Server(settings, ManualClock(datetime.now(UTC)), Switch(), genie=genie).start()
    yield SimpleNamespace(server=server, genie=genie, models=models)
    server.stop()


@pytest.fixture
def chat(running: SimpleNamespace) -> SimpleNamespace:
    """Each test sets how the providers behave, starting from closed circuits and unused quotas."""

    def behave(google: Any, groq: Any, last_resort: Any = None) -> None:
        for name, act in (("lite", google), ("old", last_resort or google), ("oss", groq)):
            model = getattr(running.models, name)
            model.act, model.bodies = act, []

    running.genie.llm.health = ModelHealth()
    running.genie.llm.pacer.ledger = Ledger(None, None)
    return SimpleNamespace(server=running.server, behave=behave, models=running.models, genie=running.genie)


async def test_progress_is_streamed_while_a_provider_is_slow_and_names_nobody(
    chat: SimpleNamespace, engine: Engine
) -> None:
    chat.behave(always(1.0, "ok"), always(503))
    async with user(chat.server) as u:
        cid = await u.new()
        t0, seen = time.perf_counter(), []
        async with u.http.stream("POST", f"/api/conversations/{cid}/messages", json=body(DOSA)) as r:
            async for e in sse(r):
                seen.append((time.perf_counter() - t0, e))
        waits = [at for at, e in seen if e["data"].get("details", {}).get("stage") == "waiting"]
        first_tool = [at for at, e in seen if e["type"] == "tool.started"][1]
        assert len(waits) >= 2 and waits[0] < 0.8 < first_tool  # sent during the wait, not after it
        assert not PROVIDER_WORDS.search(str([e for _, e in seen]))
        assert seen[-1][1]["data"]["status"] == "completed"
        assert await u.events(cid, after=0) == [e for _, e in seen]  # the log holds what was streamed


async def test_an_outage_is_reported_without_provider_details(chat: SimpleNamespace) -> None:
    chat.behave(always(403), always(429), always(503))
    async with user(chat.server) as u:
        cid = await u.new()
        ev = await u.send(cid, DOSA)
        assert "error" not in types(ev) and last(ev, "turn.completed")["status"] == "completed"
        assert [e["data"]["check"] for e in ev if e["data"].get("kind") == "notice"] == ["MODEL_UNAVAILABLE"]
        assert not PROVIDER_WORDS.search(str(ev))


async def test_a_message_sent_twice_during_a_race_is_handled_once(
    chat: SimpleNamespace, engine: Engine
) -> None:
    chat.behave(always(0.7, "ok"), always(0.3, "ok"))
    async with user(chat.server) as u:
        cid, mid = await u.new(), uuid.uuid4().hex
        url = f"/api/conversations/{cid}/messages"
        first = asyncio.create_task(u.http.post(url, json=body(DOSA, mid=mid)))
        await asyncio.sleep(0.1)
        again = [asyncio.create_task(u.http.post(url, json=body(DOSA, mid=mid))) for _ in range(4)]
        other = await u.http.post(url, json=body(VADA))
        assert other.status_code == 409  # one turn at a time
        done = await asyncio.gather(first, *again)
        assert all(r.status_code == 200 for r in done)
        assert tools(parse(done[0].text)).count("add_to_cart") == 1
        assert [i["quantity"] for i in (await u.tool("view_cart"))["items"]] == [1]
        await asyncio.sleep(0.5)
        assert [i["quantity"] for i in (await u.tool("view_cart"))["items"]] == [1]
    assert scalar(engine, "SELECT count(*) FROM conversation_turns") == 1
    assert len(chat.models.lite.bodies) == len(chat.models.oss.bodies) == 1


async def test_racing_confirmations_place_one_order(chat: SimpleNamespace, engine: Engine) -> None:
    chat.behave(always(503), always("ok"))
    async with user(chat.server) as u:
        cid = await u.new()
        p = prompt(await u.send(cid, DOSA))
        url = f"/api/conversations/{cid}/messages"
        got = await asyncio.gather(*(u.http.post(url, json=body("yes", p)) for _ in range(6)))
        assert {r.status_code for r in got} <= {200, 409} and any(r.status_code == 200 for r in got)
        placed = sum(types(parse(r.text)).count("order.placed") for r in got if r.status_code == 200)
        assert placed == 1
        ev = await u.send(cid, "yes", reply=p)  # and once more, late
        assert "order.placed" not in types(ev)
    assert scalar(engine, "SELECT count(*) FROM orders") == 1


async def test_a_yes_sent_after_an_unread_message_places_nothing(
    chat: SimpleNamespace, engine: Engine
) -> None:
    """The order waits, the user asks for a change while every model is down, then says yes."""
    chat.behave(lambda n: "ok" if n == 1 else 503, always(503), always(503))
    async with user(chat.server) as u:
        cid = await u.new()
        p = prompt(await u.send(cid, DOSA))
        ev = await u.send(cid, VADA)
        assert last(ev, "turn.completed")["prompt_id"] is None and "confirmation.requested" not in types(ev)
        for reply in (p, None):
            assert "order.placed" not in types(await u.send(cid, "yes", reply=reply))
        assert scalar(engine, "SELECT count(*) FROM orders") == 0
        p = prompt(await u.send(cid, "checkout"))  # still works without a model
        assert "order.placed" in types(await u.send(cid, "yes", reply=p))


async def test_a_browser_that_leaves_during_a_race_changes_nothing(
    chat: SimpleNamespace, engine: Engine
) -> None:
    chat.behave(always(1.0, "ok"), always(0.2, "ok"))
    async with user(chat.server) as u:
        cid = await u.new()
        async with u.http.stream("POST", f"/api/conversations/{cid}/messages", json=body(DOSA)) as r:
            async for e in sse(r):
                if e["type"] == "agent.activity":
                    break
        ev = await u.events(cid, after=0)  # reconnects, and follows the turn to its end
        assert types(ev)[-1] == "turn.completed" and tools(ev).count("add_to_cart") == 1
        await asyncio.sleep(0.5)
        assert [i["quantity"] for i in (await u.tool("view_cart"))["items"]] == [1]


class Hanging:
    """The first provider keeps everybody waiting until all of them wait at once, the second one was asked,
    and the rest of the API answered three times meanwhile. It waits for that state, not for a time: with a
    fixed 1.4 s the answers came 0.1 s before the deadline, and on a slow machine after it. If people have to
    queue, or the API stands still, the state is not reached in time and the test fails."""

    def __init__(self, people: int, longest: float = 2.0) -> None:
        self.people, self.longest = people, longest
        self.asked, self.second, self.others, self.together = 0, False, 0, False
        self._changed = threading.Condition()

    def __call__(self, n: int) -> str:
        with self._changed:
            self.asked += 1
            self._changed.notify_all()
            self.together |= self._changed.wait_for(lambda: self.second and self.others >= 3, self.longest)
        return "ok"

    def other(self, n: int) -> tuple[float, str]:
        with self._changed:
            self.second = True
            self._changed.notify_all()
        return 0.1, "ok"

    def answered(self) -> None:
        """Somebody else's request was answered. Counts once all of them wait."""
        with self._changed:
            self.others += self.asked == self.people
            self._changed.notify_all()


async def test_many_users_while_the_first_provider_hangs(chat: SimpleNamespace, engine: Engine) -> None:
    """Bounded threads, bounded waits, and the rest of the API stays quick."""
    first = Hanging(12)
    chat.behave(first, first.other)
    server = chat.server
    tokens = await asyncio.gather(*(asyncio.to_thread(signup, server.base) for _ in range(12)))
    users = [User(server, t) for t in tokens]
    conversations = await asyncio.gather(*(u.new() for u in users))
    slowest, until_then, stop, peak = 0.0, 0.0, False, 0

    async def watch() -> None:
        nonlocal slowest, until_then, peak
        async with httpx.AsyncClient(base_url=server.base) as http:
            while not stop:
                t0 = time.perf_counter()
                assert (await http.get("/health")).status_code == 200
                slowest = max(slowest, time.perf_counter() - t0)
                if not first.together:
                    until_then = slowest
                first.answered()
                peak = max(peak, sum(t.name.startswith("genie-model") for t in threading.enumerate()))
                await asyncio.sleep(0.05)

    watching = asyncio.create_task(watch())
    t0 = time.perf_counter()
    got = await asyncio.gather(*(u.send(c, DOSA) for u, c in zip(users, conversations, strict=True)))
    took = time.perf_counter() - t0
    stop = True
    await watching
    for u in users:
        await u.close()
    assert all(last(ev, "turn.completed")["status"] == "completed" for ev in got)
    adds = [tools(ev).count("add_to_cart") for ev in got]
    assert first.together  # all twelve were with the first provider in the same moment
    assert max(adds) == 1 and sum(adds) >= 6
    with engine.connect() as conn:
        lines = conn.execute(text("SELECT quantity FROM cart_items")).scalars().all()
    assert lines == [1] * sum(adds)  # one line of one for every user who was answered
    sent = [len(m.bodies) for m in vars(chat.models).values()]
    assert sum(sent) <= 2 * len(users) and peak <= 32 and took < 8
    # Quick until the provider answers. Then twelve orders are worked on in one instant: a slow machine needs
    # a second and a half for that.
    assert until_then < 1.0 and slowest < 3.0
    print(f"\n  12 users in {took:.1f} s, requests {sent}, {peak} model threads")
    until_then, slowest = until_then * 1000, slowest * 1000
    print(f"  slowest /health {until_then:.0f} ms before the first provider answers, {slowest:.0f} ms in all")
