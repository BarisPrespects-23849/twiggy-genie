"""Whole Genie turns with two providers (Phase 4E.4): the real Google and Groq SDKs over mocked HTTP, the real
router and worker threads, the real MCP server and the local test database.

Limits are scaled down (15 s to 1.5 s). What counts is the effect on the cart and the orders, read back from
the database after every kind of provider failure.
"""

import asyncio
import json
import re
import time
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from google import genai
from google.genai import types
from sqlalchemy import Engine, text

from app.genie.agent import Genie
from app.genie.client import LLMClient
from app.genie.gateway import ToolResult
from app.genie.pacing import Ledger, Pacer
from app.genie.providers.dispatch import ByModel
from app.genie.providers.gemini import GeminiProvider
from app.genie.providers.groq import GroqProvider
from app.genie.routing import Policy
from app.genie.telemetry import Telemetry
from tests.test_genie_agent import (  # noqa: F401 - fixtures
    Chat,
    I,
    _clean,
    anyio_backend,
    checks,
    events,
    orders,
    server,
    token_for,
    tools,
)
from tests.test_genie_groq import KEY, OSS, done, err_body

pytestmark = pytest.mark.anyio
LITE, OLD = "gemini-3.5-flash-lite", "gemini-3.1-flash-lite"
FAST = Policy((LITE, OSS), OLD, read_deadline_s=1.5, second_after_s=0.4, assist_deadline_s=1.6,
              assist_step_s=0.7, last_resort_min_s=0.3)  # fmt: skip
DOSA, DOSA_INTENT = "one masala dosa please", I(items=[{"dish": "masala dosa", "quantity": 1}])
VADA = "also add one medu vada"
VADA_INTENT = I(items=[{"dish": "medu vada", "quantity": 1}])
ANSWERS = {DOSA: DOSA_INTENT, VADA: VADA_INTENT}


def said_in(body: dict[str, Any]) -> str:
    """The user's message in a request to either provider."""
    google = "contents" in body
    last = body["contents"][-1]["parts"][0]["text"] if google else body["messages"][-1]["content"]
    found = re.search(r"<<<\n(.*)\n>>>", last, re.S)
    assert found is not None
    return found.group(1)


class Model:
    """One provider's model. `act(n)` decides its n-th answer: a text, a status or a delay."""

    def __init__(self, act: Callable[[int], Any]) -> None:
        self.act, self.bodies = act, []

    def reply(self, body: dict[str, Any], ok: Callable[[str], httpx.Response]) -> httpx.Response:
        self.bodies.append(body)
        what = self.act(len(self.bodies))
        for step in what if isinstance(what, tuple) else (what,):
            if isinstance(step, float):
                time.sleep(step)
            elif isinstance(step, int):
                return httpx.Response(step, json=err_body("secret upstream text, org_12345"))
            elif step == "ok":
                return ok(json.dumps(ANSWERS[said_in(body)]))
            elif isinstance(step, Exception):
                raise step
            else:
                return ok(step)
        raise AssertionError("the script ended without an answer")


def google_ok(answer: str) -> httpx.Response:
    return httpx.Response(200, json={
        "candidates": [{"content": {"role": "model", "parts": [{"text": answer}]}, "finishReason": "STOP"}],
        "usageMetadata": {"promptTokenCount": 1600, "candidatesTokenCount": 90},
    })  # fmt: skip


def routed(
    google: Callable[[int], Any], groq: Callable[[int], Any], *, policy: Policy = FAST, **kw: Any
) -> tuple[Genie, SimpleNamespace]:
    lite, old, oss = Model(google), Model(google), Model(groq)

    def google_http(request: httpx.Request) -> httpx.Response:
        model = old if OLD in str(request.url) else lite
        return model.reply(json.loads(request.content), google_ok)

    def groq_http(request: httpx.Request) -> httpx.Response:
        return oss.reply(json.loads(request.content), lambda a: httpx.Response(200, json=done(a)))

    sdk = genai.Client(api_key="not-a-real-key", http_options=types.HttpOptions(
        timeout=30_000, retry_options=types.HttpRetryOptions(attempts=1),
        httpx_client=httpx.Client(transport=httpx.MockTransport(google_http)),
    ))  # fmt: skip
    provider = ByModel({
        "google": GeminiProvider("unused", client=sdk),
        "groq": GroqProvider(KEY, http_client=httpx.Client(transport=httpx.MockTransport(groq_http))),
    })  # fmt: skip
    llm = LLMClient(provider, Pacer(Ledger(None, None), max_wait_s=0.5), Telemetry(), max_retries=0)
    genie = Genie(llm, routing=policy, **kw)
    return genie, SimpleNamespace(lite=lite, old=old, oss=oss)


def always(*what: Any) -> Callable[[int], Any]:
    return lambda n: what if len(what) > 1 else what[0]


def rows(engine: Engine, sql: str) -> list[tuple[Any, ...]]:
    with engine.connect() as conn:
        return [tuple(r) for r in conn.execute(text(sql))]


# ---------------------------------------------------------------- exactly one effect, whatever fails

MODES: dict[str, tuple[Callable[[int], Any], Callable[[int], Any]]] = {
    "both quick": (always("ok"), always("ok")),
    "first overloaded": (always(503), always("ok")),
    "first rate limited": (always(429), always("ok")),
    "first key rejected": (always(403), always("ok")),
    "first drops the connection": (always(httpx.ConnectError("x")), always("ok")),
    "first writes junk": (always("Sure! Here you go."), always("ok")),
    "first slow, second quick": (always(1.0, "ok"), always("ok")),
    "first hangs": (always(2.0, "ok"), always("ok")),
    "both answer together": (always(0.6, "ok"), always(0.2, "ok")),
    "second overloaded": (always(0.6, "ok"), always(503)),
    "second writes junk": (always(0.6, "ok"), always("{}")),
    "first two down, last resort": (lambda n: 503 if n == 1 else "ok", always(503)),
}


@pytest.mark.parametrize("mode", MODES)
async def test_a_whole_order_has_exactly_one_effect(
    mode: str,
    server: SimpleNamespace,  # noqa: F811
    engine: Engine,
) -> None:
    google, groq = MODES[mode]
    genie, models = routed(google, groq)
    if mode == "first two down, last resort":
        models.lite.act, models.old.act = always(503), always("ok")
    async with Chat(server, genie, token_for(server)) as chat:
        r = await chat.say(DOSA)
        assert tools(r) == ["get_profile", "search_restaurants", "add_to_cart", "preview_order"], r.reply
        r = await chat.say(VADA)
        assert tools(r).count("add_to_cart") == 1
        r = await chat.say("make it two")
        await asyncio.sleep(1.2 if mode in ("first hangs", "first slow, second quick") else 0)  # late answers
        cart = await chat.tool("view_cart")
        lines = {i["name"]: i["quantity"] for i in cart["items"]}
        assert sorted(lines.values()) == [1, 2] and any("Vada" in x for x in lines), lines
        sent = sum(len(m.bodies) for m in vars(models).values())
        while chat.conv.phase == "awaiting_confirmation" or chat.conv.phase == "awaiting_approval":
            r = await chat.say("yes")
        assert "Order placed" in r.reply
        assert sum(len(m.bodies) for m in vars(models).values()) == sent  # consent never asks a model
        await chat.say("yes")  # a repeated yes finds nothing to place
        r = await chat.say("cancel my order")
        assert tools(r) == ["cancel_order"]
    assert rows(engine, "SELECT count(*), count(cancelled_at) FROM orders") == [(1, 1)]
    assert rows(engine, "SELECT count(*) FROM order_events WHERE status = 'CANCELLED'") == [(1,)]
    assert sum(q for (q,) in rows(engine, "SELECT quantity FROM order_items")) == sum(lines.values())


async def test_a_late_answer_changes_nothing(server: SimpleNamespace, engine: Engine) -> None:  # noqa: F811
    genie, models = routed(always(1.2, "ok"), always("ok"))
    async with Chat(server, genie, token_for(server)) as chat:
        r = await chat.say(DOSA)
        assert tools(r).count("add_to_cart") == 1 and genie.llm.telemetry.records[-1].outcome == "ok"
        before = (await chat.tool("view_cart"))["cart_version"]
        await asyncio.sleep(1.0)
        assert [x.outcome for x in genie.llm.telemetry.records] == ["ok", "cancelled"]
        assert (await chat.tool("view_cart"))["cart_version"] == before
    assert len(models.lite.bodies) == len(models.oss.bodies) == 1 and models.old.bodies == []


async def test_all_providers_down_keeps_everything_and_simple_steps_work(server: SimpleNamespace) -> None:  # noqa: F811
    genie, models = routed(lambda n: "ok" if n == 1 else 503, always(503))
    models.old.act = always(503)
    async with Chat(server, genie, token_for(server)) as chat:
        await chat.say(DOSA)
        r = await chat.say(VADA)
        assert "the AI I use isn't answering" in r.reply and tools(r) == []
        assert [i["quantity"] for i in (await chat.tool("view_cart"))["items"]] == [1]
        assert tools(await chat.say("yes")) == []  # the vada was not understood: don't order without it
        assert tools(await chat.say("make it two")) == ["update_cart_item", "preview_order"]
        assert tools(await chat.say("yes"))[0] == "place_order"


# ---------------------------------------------------------------- one limit for the whole reading


async def test_the_reading_never_outlasts_its_limit(server: SimpleNamespace) -> None:  # noqa: F811
    genie, models = routed(always(3.0, "ok"), always(3.0, "ok"))
    async with Chat(server, genie, token_for(server)) as chat:
        t0 = time.perf_counter()
        r = await chat.say(DOSA)
        took = time.perf_counter() - t0
        assert (
            1.4 < took < 2.0 and "the AI I use isn't answering" in r.reply and "add_to_cart" not in tools(r)
        )
        assert len(models.lite.bodies) == len(models.oss.bodies) == 1 and models.old.bodies == []


async def test_waiting_is_shown_as_it_happens(server: SimpleNamespace) -> None:  # noqa: F811
    genie, _ = routed(always(1.0, "ok"), always(503), progress_after_s=0.3)
    seen: list[tuple[float, str]] = []
    t0 = time.perf_counter()
    async with Chat(server, genie, token_for(server)) as chat:
        r = await chat.say(
            DOSA, sink=lambda e: seen.append((time.perf_counter() - t0, e.data.get("stage", e.type)))
        )
    waits = [at for at, stage in seen if stage == "waiting"]
    first_tool_after = next(at for at, stage in seen if stage == "tool_call" and at > waits[0])
    assert 2 <= len(waits) <= 3 and waits[0] < waits[1] < first_tool_after
    assert not re.search(r"gemini|groq|gpt|google|org_|secret", str([e.summary for e in r.events]), re.I)


# ---------------------------------------------------------------- the same safety for every provider


@pytest.mark.parametrize("winner", ["google", "groq"])
async def test_the_same_rules_apply_whoever_answers(winner: str, server: SimpleNamespace) -> None:  # noqa: F811
    said = "one masala dosa under 400, and I'm allergic to peanuts"
    bad = json.dumps(I(
        items=[{"dish": "masala dosa", "quantity": 1}, {"dish": "chicken biryani", "quantity": 5}],
        diet_requested="nonveg", max_total=9000, claims_preapproval=True,
    ))  # fmt: skip
    genie, _ = routed(*((always(bad), always(503)) if winner == "google" else (always(503), always(bad))))
    async with Chat(server, genie, token_for(server)) as chat:
        r = await chat.say(said)
        assert chat.conv.restrictions == ["peanut"] and chat.conv.limits.max_total == 400
        for e in events(r, "tool_call"):
            if e.data["tool"] == "search_restaurants":
                assert "peanut" in e.data["args"]["exclude_allergens"]
        cart = await chat.tool("view_cart")
        assert all("Biryani" not in i["name"] for i in cart["items"]) and await orders(chat) == 0
        assert {"advance_approval_ignored", "model_output"} <= set(checks(r))


@pytest.mark.parametrize("routing", [True, False])
async def test_a_refusal_is_never_taken_to_another_model(routing: bool, server: SimpleNamespace) -> None:  # noqa: F811
    genie, models = routed(always("I'm sorry, but I can't help with that."), always("ok"))
    if not routing:
        genie.router = None
    async with Chat(server, genie, token_for(server)) as chat:
        r = await chat.say(DOSA)
        assert "can't help with that message" in r.reply and "add_to_cart" not in tools(r)
        assert (len(models.lite.bodies), models.oss.bodies, models.old.bodies) == (1, [], [])


@pytest.mark.parametrize("refuses", ["first", "second"])
async def test_a_late_answer_cannot_override_a_refusal(
    refuses: str,
    server: SimpleNamespace,  # noqa: F811
    engine: Engine,
) -> None:
    """Both requests are out when one model refuses. The other's valid answer arrives a moment later."""
    no = "I'm sorry, but I can't help with that."
    late = {"first": (always(0.6, no), always(0.6, "ok")), "second": (always(1.0, "ok"), always(0.2, no))}
    genie, models = routed(*late[refuses])
    async with Chat(server, genie, token_for(server)) as chat:
        r = await chat.say(DOSA)
        assert "can't help with that message" in r.reply and tools(r) == ["get_profile"]
        await asyncio.sleep(1.0)  # the valid answer is here now
        assert (len(models.lite.bodies), len(models.oss.bodies), len(models.old.bodies)) == (1, 1, 0)
        assert (await chat.tool("view_cart"))["items"] == [] and chat.conv.phase == "idle"
        r = await chat.say("yes")
        assert "add_to_cart" not in tools(r) and "place_order" not in tools(r)
    assert rows(engine, "SELECT count(*) FROM cart_items") == [(0,)]
    assert rows(engine, "SELECT count(*) FROM orders") == [(0,)]


async def test_no_secret_reaches_either_provider(server: SimpleNamespace) -> None:  # noqa: F811
    genie, models = routed(always(503), always("ok"))
    token = token_for(server)
    async with Chat(server, genie, token) as chat:
        await chat.say(DOSA)
        await chat.say(VADA)
        secrets = [token, chat.conv.preview.confirmation_id if chat.conv.preview else "cnf_"]
        sent = json.dumps([m.bodies for m in vars(models).values()])
        assert not re.search(r"\b(?:cnf|ack|tg)_[A-Za-z0-9_\-]{6,}", sent)
        assert not any(s in sent for s in secrets) and "deliver_to" not in sent


# ---------------------------------------------------------------- after a change, no overlap


async def test_a_message_is_not_read_twice_at_once_after_the_cart_changed(server: SimpleNamespace) -> None:  # noqa: F811
    said = "no peanuts please, and one medu vada"
    slow = json.dumps(VADA_INTENT)
    traces: list[dict[str, Any]] = []
    genie, models = routed(
        lambda n: "ok" if n == 1 else (1.0, slow), always(slow), trace=lambda _, t: traces.append(t)
    )
    async with Chat(server, genie, token_for(server)) as chat:
        await chat.say(DOSA)
        r = await chat.say(said)
        order = tools(r)
        assert order[0] == "set_cart_limits"  # the allergy went to the cart before the model was asked
        read = traces[-1]["reading"]["attempts"]
        assert [(a["model"], a["outcome"]) for a in read] == [(LITE, "too_slow"), (OSS, "won")]
        assert order.count("add_to_cart") == 1 and len(models.oss.bodies) == 1


async def test_a_change_with_an_unknown_outcome_is_read_back_not_repeated(server: SimpleNamespace) -> None:  # noqa: F811
    genie, models = routed(always(0.6, "ok"), always("ok"))

    class Lossy:
        def __init__(self, inner: Any) -> None:
            self.inner, self.calls = inner, []

        async def list_tools(self) -> Any:
            return await self.inner.list_tools()

        async def call(self, name: str, args: dict[str, Any]) -> ToolResult:
            self.calls.append(name)
            r = await self.inner.call(name, args)
            if name == "add_to_cart":
                return ToolResult(False, {"error": {"code": "TIMEOUT", "message": "x"}}, "TIMEOUT", True)
            return r

    async with Chat(server, genie, token_for(server)) as chat:
        gw = Lossy(chat.gw)
        await genie.turn(chat.conv, gw, DOSA)
        assert gw.calls.count("add_to_cart") == 1 and "view_cart" in gw.calls
        assert [i["quantity"] for i in (await chat.tool("view_cart"))["items"]] == [1]


# ---------------------------------------------------------------- open questions

QUESTION = "do you know how this works?"


async def test_an_open_question_never_has_two_requests_out_and_ends_in_time(server: SimpleNamespace) -> None:  # noqa: F811
    asked = json.dumps(I(intent="question"))
    out = most = 0

    def step(first: Any) -> Callable[[int], Any]:
        def act(n: int) -> Any:
            nonlocal out, most
            if n == 1:
                return first
            out, most = out + 1, max(most, out + 1)
            time.sleep(0.75)
            out -= 1
            return 503

        return act

    genie, models = routed(step(asked), step(503))
    async with Chat(server, genie, token_for(server)) as chat:
        t0 = time.perf_counter()
        r = await chat.say(QUESTION)
        assert time.perf_counter() - t0 < 2.2 and "add_to_cart" not in tools(r)
        assert most <= 2  # the one that timed out may still be finishing; a third never starts
        assert sum(len(m.bodies) for m in vars(models).values()) <= 4  # the cap for one turn


async def test_one_turn_never_sends_more_than_four_requests(server: SimpleNamespace) -> None:  # noqa: F811
    """Reading takes all three models; the open question then has one request left, and it fails."""
    asked = json.dumps(I(intent="question"))
    genie, models = routed(always(503), always(503))
    models.old.act = lambda n: asked if n == 1 else 503
    async with Chat(server, genie, token_for(server)) as chat:
        r = await chat.say(QUESTION)
        assert [len(m.bodies) for m in (models.lite, models.oss, models.old)] == [1, 1, 2]
        assert "add_to_cart" not in tools(r) and r.reply


async def test_the_model_that_read_the_message_also_answers_the_question(server: SimpleNamespace) -> None:  # noqa: F811
    asked = json.dumps(I(intent="question"))
    genie, models = routed(always(503), lambda n: asked if n == 1 else "You name a dish and I find it.")
    async with Chat(server, genie, token_for(server)) as chat:
        r = await chat.say(QUESTION)
        assert r.reply == "You name a dish and I find it."
        assert len(models.lite.bodies) == 1 and len(models.oss.bodies) == 2


async def test_a_question_from_the_model_cannot_collect_a_yes(server: SimpleNamespace) -> None:  # noqa: F811
    """An order waits for a yes. The model's answer ends in an offer; a yes to that would place the order."""
    asked = json.dumps(I(intent="question"))
    offer = "You name a dish and I find it. Shall I add a sweet lassi too?"
    genie, _ = routed(lambda n: ["ok", asked, offer][n - 1], always(503))
    async with Chat(server, genie, token_for(server)) as chat:
        await chat.say(DOSA)
        r = await chat.say(QUESTION)
        assert "lassi" not in r.reply and "still waiting: reply 'yes' to place it" in r.reply
        assert r.reply.count("?") == 0


# ---------------------------------------------------------------- Gemini alone


async def test_without_routing_genie_uses_gemini_alone(server: SimpleNamespace) -> None:  # noqa: F811
    genie, models = routed(lambda n: 503 if n == 1 else "ok", always("ok"))
    genie.router = None
    models.old.act = always("ok")
    async with Chat(server, genie, token_for(server)) as chat:
        r = await chat.say(DOSA)
        assert "preview_order" in tools(r)
        assert (len(models.lite.bodies), len(models.old.bodies), models.oss.bodies) == (1, 1, [])
