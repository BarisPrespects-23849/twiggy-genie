"""What a person sees, and what still works, when a daily limit for the models is reached.

Real uvicorn, SSE, MCP and Postgres; both providers' real SDKs with mocked HTTP. The limits themselves are
tested in test_model_budget.py."""

import json
import re
from collections.abc import Iterator
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from sqlalchemy import Engine

from app.core.clock import ManualClock
from app.genie.health import ModelHealth
from app.genie.models import Quota
from app.genie.pacing import Attempt, Ledger, Shares
from tests.test_chat import (  # noqa: F401
    Server,
    Switch,
    anyio_backend,
    last,
    prompt,
    scalar,
    types,
    user,
)
from tests.test_chat import tools as called
from tests.test_chat_routing import PROVIDER_WORDS
from tests.test_genie_agent import Chat, I, _clean, events, server, token_for, tools  # noqa: F401
from tests.test_genie_routed_turns import DOSA, LITE, OLD, VADA, always, routed
from tests.test_genie_routing import OSS

pytestmark = pytest.mark.anyio
ONE = Quota(100, 10**9, 1)
SEVEN_PM = datetime(
    2026, 12, 24, 13, 30, tzinfo=UTC
).timestamp()  # in India; Google's day ends at 13:30 there
ORDERED = "Order placed"


def limited(genie: Any, shares: Shares | None = None, *, now: float = SEVEN_PM, **quotas: Quota) -> None:
    p = genie.llm.pacer
    names = {"lite": LITE, "old": OLD, "oss": OSS}
    p.shares, p.clock = shares or Shares(), lambda: now
    p.quotas = {names[k]: v for k, v in quotas.items()}


def sent(models: SimpleNamespace) -> int:
    return sum(len(m.bodies) for m in vars(models).values())


async def finish(chat: Chat) -> str:
    """Say yes to everything that is asked."""
    for _ in range(4):
        r = await chat.say("yes")
        if ORDERED in r.reply:
            break
    return r.reply


# ---------------------------------------------------------------- the reply


@pytest.mark.parametrize("routing", [True, False])
async def test_a_used_up_personal_limit_is_explained_and_everything_else_works(
    routing: bool,
    server: SimpleNamespace,  # noqa: F811
    engine: Engine,
) -> None:
    genie, models = routed(always("ok"), always("ok"))
    if not routing:
        genie.router = None
    limited(genie, Shares(per_user=1))
    async with Chat(server, genie, token_for(server)) as chat:
        assert "add_to_cart" in tools(await chat.say(DOSA))
        r = await chat.say(VADA)
        assert "You've used today's messages" in r.reply and "until 13:30 IST tomorrow" in r.reply
        assert "Nothing was added or ordered" in r.reply and "Your cart is saved" in r.reply
        assert tools(r) == [] and "no longer waiting for a yes" in r.reply  # it may have been a change
        assert [e.data["code"] for e in events(r, "error")][-1] in (
            "MODEL_DAILY_LIMIT",
            "MODEL_PERSONAL_LIMIT",
        )
        assert ORDERED not in (await chat.say("yes")).reply
        # without any model: change, look again, approve, order, follow, cancel
        assert tools(await chat.say("make it two")) == ["update_cart_item", "preview_order"]
        assert [i["quantity"] for i in (await chat.tool("view_cart"))["items"]] == [2]
        assert "preview_order" in tools(await chat.say("checkout"))
        assert ORDERED in await finish(chat)
        assert tools(await chat.say("track my order")) == ["track_order"]
        assert tools(await chat.say("cancel my order")) == ["cancel_order"]
        assert sent(models) == 1
    async with Chat(server, genie, token_for(server), owner="user-b") as other:
        assert "add_to_cart" in tools(await other.say(DOSA))
    assert scalar(engine, "SELECT count(*) FROM orders WHERE cancelled_at IS NOT NULL") == 1


async def test_a_used_up_day_is_explained_without_naming_a_provider(server: SimpleNamespace) -> None:  # noqa: F811
    genie, models = routed(always("ok"), always("ok"))
    limited(genie, lite=ONE, old=ONE, oss=ONE)
    genie.llm.pacer.ledger.attempts = [Attempt(SEVEN_PM - 99, m, "t", 1, "x") for m in (LITE, OLD, OSS)]
    async with Chat(server, genie, token_for(server)) as chat:
        r = await chat.say(DOSA)
        assert (
            "The language model is unavailable because today's limit is used up" in r.reply
            and sent(models) == 0
        )
        assert "after 13:30 IST tomorrow" in r.reply and tools(r) == ["get_profile"]
        assert not PROVIDER_WORDS.search(r.reply + str([e.summary for e in r.events]))


async def test_the_part_kept_for_others_is_explained_and_given_to_them(server: SimpleNamespace) -> None:  # noqa: F811
    ten = Quota(100, 10**9, 10)
    genie, models = routed(always("ok"), always("ok"))
    limited(genie, Shares(light_below=3), lite=ten, old=ten, oss=ten, now=SEVEN_PM - 12 * 3600)
    genie.llm.pacer.ledger.attempts = [
        Attempt(SEVEN_PM - 12 * 3600 - 99, m, "t", 1, "user-a") for m in (LITE, OLD, OSS) for _ in range(7)
    ]
    async with Chat(server, genie, token_for(server)) as chat:
        r = await chat.say(DOSA)
        assert "kept for people who have used it less" in r.reply and sent(models) == 0
        assert "until 13:30 IST today" in r.reply
    async with Chat(server, genie, token_for(server), owner="user-b") as other:
        assert "add_to_cart" in tools(await other.say(DOSA))


async def test_hinglish_gets_a_hinglish_answer(server: SimpleNamespace) -> None:  # noqa: F811
    genie, _ = routed(always("ok"), always("ok"))
    limited(genie, Shares(per_user=1))
    async with Chat(server, genie, token_for(server)) as chat:
        await chat.say(DOSA)
        chat.conv.lang = "hinglish"
        r = await chat.say("ek medu vada bhi chahiye bhai")
        assert "khatam ho gaye" in r.reply and "kal 13:30 IST" in r.reply


async def test_a_model_that_may_be_back_in_a_minute_is_not_called_a_daily_limit(
    server: SimpleNamespace,  # noqa: F811
) -> None:
    genie, _ = routed(always(503), always("ok"))
    limited(genie, oss=ONE)
    genie.llm.pacer.ledger.attempts = [Attempt(SEVEN_PM - 99, OSS, "t", 1, "x")]
    async with Chat(server, genie, token_for(server)) as chat:
        assert "in a minute" in (await chat.say(DOSA)).reply


async def test_a_limit_only_the_provider_knows_about_is_explained_too(server: SimpleNamespace) -> None:  # noqa: F811
    """After a restart our own counts are at zero."""
    genie, models = routed(always("ok"), always("ok"))
    limited(genie)
    for model in (LITE, OLD, OSS):
        genie.llm.health.failed(model, _used_up())
    async with Chat(server, genie, token_for(server)) as chat:
        assert (
            "The language model is unavailable because today's limit is used up"
            in (await chat.say(DOSA)).reply
        )
        assert sent(models) == 0


def _used_up() -> Any:
    from app.genie.llm import ProviderError

    return ProviderError("quota_exhausted", "x", status=429)


@pytest.mark.parametrize("routing", [True, False])
async def test_an_open_question_stops_at_the_limit(routing: bool, server: SimpleNamespace) -> None:  # noqa: F811
    asks = json.dumps(I(intent="question"))
    genie, models = routed(always(asks), always(asks))
    if not routing:
        genie.router = None
    async with Chat(server, genie, token_for(server)) as chat:
        limited(genie, Shares(per_user=1))  # the reading is the last request
        r = await chat.say("how does this work?")
        assert "You've used today's messages" in r.reply and sent(models) == 1
        assert set(tools(r)) <= {"get_profile"}
        limited(genie, Shares(per_user=10))
        await chat.say("how does this work?")
    assert sent(models) >= 3
    assert {a.user for a in genie.llm.pacer.ledger.attempts} == {"user-a"}


# ---------------------------------------------------------------- through the app


@pytest.fixture(scope="module")
def app(settings: Any, engine: Engine) -> Iterator[SimpleNamespace]:
    genie, models = routed(always("ok"), always("ok"), strict_replies=True)
    running = Server(settings, ManualClock(datetime.now(UTC)), Switch(), genie=genie).start()
    yield SimpleNamespace(server=running, genie=genie, models=models)
    running.stop()


@pytest.fixture
def fresh(app: SimpleNamespace) -> SimpleNamespace:
    app.genie.llm.health, app.genie.llm.pacer.ledger = ModelHealth(), Ledger(None, None)
    app.genie.llm.pacer.shares, app.genie.llm.pacer.quotas = Shares(per_user=1), {}
    for m in vars(app.models).values():
        m.bodies = []
    return app


async def test_the_limit_counts_accounts_not_conversations(fresh: SimpleNamespace, engine: Engine) -> None:
    async with user(fresh.server) as a, user(fresh.server) as b:
        one, two = await a.new(), await a.new()
        assert "add_to_cart" in called(await a.send(one, DOSA))
        for cid in (one, two):
            ev = await a.send(cid, VADA)
            assert "used today's messages" in last(ev, "assistant.message")["text"]
            assert "error" not in types(ev) and last(ev, "turn.completed")["status"] == "completed"
            notices = [e["data"] for e in ev if e["data"].get("kind") == "notice"]
            assert {"MODEL_UNAVAILABLE"} <= {n["check"] for n in notices} <= {
                "MODEL_UNAVAILABLE",
                "preview_invalidated",
            } and not any(n["details"] for n in notices)
            assert not PROVIDER_WORDS.search(str(ev))
        assert "add_to_cart" in called(await b.send(await b.new(), DOSA))
        me = {(await u.http.get("/api/me")).json()["id"] for u in (a, b)}
    assert {x.user for x in fresh.genie.llm.pacer.ledger.attempts} == me  # every request has its person


async def test_an_expensive_order_still_needs_every_approval(fresh: SimpleNamespace, engine: Engine) -> None:
    """The limit takes away a reader, never a question."""
    async with user(fresh.server) as u:
        cid = await u.new()
        await u.send(cid, DOSA)
        ev = await u.send(cid, "make it 20")
        approvals = 0
        while "order.placed" not in types(ev):
            assert scalar(engine, "SELECT count(*) FROM orders") == 0 and approvals <= 3
            ev = await u.send(cid, "yes", reply=prompt(ev))
            approvals += types(ev).count("approval.requested")
        assert approvals == 2  # the budget of the profile, and the ₹2,000
        assert "cancel_order" in called(await u.send(cid, "cancel my order"))
    assert sent(fresh.models) == 1 and scalar(engine, "SELECT count(*) FROM orders") == 1


async def test_nothing_outside_the_chat_knows_the_limit(fresh: SimpleNamespace) -> None:
    """With no request left for anybody: browsing, the cart, eval tokens and MCP answer as always."""
    fresh.genie.llm.pacer.shares = Shares(per_user=1)
    fresh.genie.llm.pacer.quotas = dict.fromkeys((LITE, OLD, OSS), ONE)
    fresh.genie.llm.pacer.ledger.attempts = [
        Attempt(fresh.genie.llm.pacer.clock(), m, "t", 1, "x") for m in (LITE, OLD, OSS)
    ]
    async with user(fresh.server) as u:
        assert "limit" in last(await u.send(await u.new(), DOSA), "assistant.message")["text"]
        found = await u.http.post("/api/catalogue/search", json={"query": "dosa"})
        assert found.status_code == 200 and "D0001" in found.text
        added = await u.http.post(
            "/api/cart/items", json={"dish_id": "D0001"}, headers={"Idempotency-Key": "budget-test-0001"}
        )
        assert added.status_code in (200, 201), added.text
        assert (await u.http.get("/api/orders")).status_code == 200
    r = httpx.post(f"{fresh.server.base}/api/eval/token", json={"diet": "veg", "city": "Bengaluru"})
    assert r.status_code == 200 and set(r.json()) == {"token"}
    async with Chat(SimpleNamespace(base=fresh.server.base), fresh.genie, r.json()["token"]) as chat:
        await chat.tool("add_to_cart", dish_id="D0001")
        preview = await chat.tool("preview_order")
        order = await chat.tool("place_order", confirmation_id=preview["confirmation_id"])
        assert (await chat.tool("cancel_order", order_id=order["order_id"]))["status"] == "CANCELLED"
    assert sent(fresh.models) == 0


def test_only_genies_own_code_knows_the_limit() -> None:
    from app.core.config import BACKEND_DIR

    names = re.compile(r"personal_limit|Shares\b|genie_user_daily|genie_reserve")
    found = {str(p.relative_to(BACKEND_DIR / "app")) for p in (BACKEND_DIR / "app").rglob("*.py")
             if names.search(p.read_text())}  # fmt: skip
    assert found == {"genie/agent.py", "genie/config.py", "genie/llm.py", "genie/pacing.py"}
