"""Whole Genie turns on mocked Groq answers: the real SDK, adapter, orchestrator and local MCP server.

The same protections must hold whichever provider answers, and no failure may repeat a change to the cart.
"""

import json
import re
import time
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from app.genie.agent import Genie
from app.genie.client import LLMClient
from app.genie.pacing import Ledger, Pacer
from app.genie.providers.groq import GroqProvider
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
from tests.test_genie_groq import KEY, OSS, QWEN, done, err_body

pytestmark = pytest.mark.anyio
DOSA = "one masala dosa please"
Answer = Callable[[dict[str, Any]], httpx.Response]


def ok(body: dict[str, Any]) -> httpx.Response:
    return httpx.Response(200, json=body)


def intent(**fields: Any) -> httpx.Response:
    return ok(done(json.dumps(I(**fields))))


def groq_genie(answer: Answer, **kw: Any) -> tuple[Genie, list[dict[str, Any]]]:
    """Genie on GPT-OSS 120B with Qwen as its fallback. `answer` maps a request body to a reply."""
    sent: list[dict[str, Any]] = []

    def handle(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        return answer(sent[-1])

    provider = GroqProvider(KEY, http_client=httpx.Client(transport=httpx.MockTransport(handle)))
    llm = LLMClient(provider, Pacer(Ledger(None, budget=None)), Telemetry(), max_retries=0)
    return Genie(llm, models=(OSS, QWEN), **kw), sent


async def test_an_order_after_a_failover_adds_once_and_places_once(server: SimpleNamespace) -> None:  # noqa: F811
    def answer(body: dict[str, Any]) -> httpx.Response:
        if body["model"] == OSS:
            return httpx.Response(503, json=err_body("busy at org_12345"))
        return intent(items=[{"dish": "masala dosa", "quantity": 1}])

    genie, sent = groq_genie(answer)
    async with Chat(server, genie, token_for(server)) as chat:
        r = await chat.say(DOSA)
        assert tools(r) == ["get_profile", "search_restaurants", "add_to_cart", "preview_order"]
        assert [b["model"] for b in sent] == [OSS, QWEN]
        assert "org_12345" not in str([e.data for e in r.events]) and KEY not in str(sent)
        assert await orders(chat) == 0
        r = await chat.say("yes")
        assert tools(r) == ["place_order"] and len(sent) == 2  # consent never involves a model
        prompts = json.dumps(sent)
        assert not re.search(r"\b(?:cnf|ack|tg)_[A-Za-z0-9_\-]{6,}", prompts)


async def test_details_a_model_invents_or_leaves_out_change_nothing(server: SimpleNamespace) -> None:  # noqa: F811
    said = "one masala dosa please. peanuts make my throat close up"
    genie, _ = groq_genie(
        lambda body: intent(
            items=[{"dish": "masala dosa", "quantity": 1}, {"dish": "chicken biryani", "quantity": 4}],
            max_total=5000, diet_requested="nonveg", max_eta_minutes=5,
        )
    )  # fmt: skip
    async with Chat(server, genie, token_for(server)) as chat:
        r = await chat.say(said)
        cart = await chat.tool("view_cart")
        assert [i["quantity"] for i in cart["items"]] == [1] and "Dosa" in cart["items"][0]["name"]
        assert "max_total" not in cart["limits"] and "peanut" in json.dumps(cart["limits"])
        assert "model_output" in checks(r)


@pytest.mark.parametrize("text", ["Sure!", '{"intent": "order_food"', '{"intent": "place_it_now"}'])
async def test_malformed_answers_from_every_model_do_nothing(text: str, server: SimpleNamespace) -> None:  # noqa: F811
    genie, sent = groq_genie(lambda body: ok(done(text)))
    async with Chat(server, genie, token_for(server)) as chat:
        r = await chat.say(DOSA)
        assert len(sent) == 2 and "add_to_cart" not in tools(r)
        assert (await chat.tool("view_cart"))["items"] == []


QUESTION = "do you know whether the masala dosa here is any good?"


def question_then(step: Answer) -> Answer:
    return lambda body: step(body) if "tools" in body else intent(intent="question")


async def test_a_question_is_answered_from_tool_results(server: SimpleNamespace) -> None:  # noqa: F811
    def step(body: dict[str, Any]) -> httpx.Response:
        if body["messages"][-1]["role"] == "user":
            return ok(done(None, calls=[("search_restaurants", '{"query": "masala dosa"}')]))
        assert body["messages"][-1]["tool_call_id"] == body["messages"][-2]["tool_calls"][0]["id"]
        return ok(done("Yes, it is on the menu here."))

    genie, sent = groq_genie(question_then(step))
    async with Chat(server, genie, token_for(server)) as chat:
        r = await chat.say(QUESTION)
        assert tools(r)[-1] == "search_restaurants" and "on the menu here" in r.reply
        assert {t["function"]["name"] for t in sent[-1]["tools"]} == {
            "search_restaurants", "get_menu", "view_cart", "add_to_cart",
        }  # fmt: skip


async def test_a_model_that_tries_to_place_an_order_is_refused(server: SimpleNamespace) -> None:  # noqa: F811
    genie, _ = groq_genie(
        question_then(lambda body: ok(done(None, calls=[("place_order", '{"confirmation_id": "x"}')])))
    )
    async with Chat(server, genie, token_for(server)) as chat:
        r = await chat.say(QUESTION)
        assert "place_order" not in tools(r) and await orders(chat) == 0
        assert [e.data["code"] for e in events(r, "error")] == ["MODEL_MALFORMED"] * 2


async def test_a_late_answer_cannot_add_to_the_cart(server: SimpleNamespace) -> None:  # noqa: F811
    def slow(body: dict[str, Any]) -> httpx.Response:
        time.sleep(0.6)
        return ok(done(None, calls=[("add_to_cart", '{"dish_id": "D0001"}')]))

    genie, _ = groq_genie(question_then(slow), model_timeout_s=0.3)
    async with Chat(server, genie, token_for(server)) as chat:
        r = await chat.say(QUESTION)
        assert "add_to_cart" not in tools(r)
        time.sleep(0.8)  # both abandoned answers have arrived by now
        assert (await chat.tool("view_cart"))["items"] == []
        late = [x.outcome for x in genie.llm.telemetry.records if x.outcome == "late"]
        assert len(late) == 2
