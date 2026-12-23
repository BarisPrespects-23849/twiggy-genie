"""Groq behind the provider interface (Phase 4E.3): the real SDK over a mocked HTTP transport, no network.

Also the shared parts it needed: deadlines, model health, quotas that count output, and provider dispatch.
"""

import json
import logging
import threading
import time
from typing import Any

import httpx
import pytest

from app.genie.client import LLMClient
from app.genie.config import GenieSettings
from app.genie.deadline import Deadline
from app.genie.extraction import INTENT_SCHEMA, Context, ExtractionError, build_request, parse
from app.genie.health import ModelHealth
from app.genie.llm import LLMRequest, LLMResponse, Message, ProviderError, ToolCall, ToolSpec, Usage
from app.genie.models import REGISTRY, Quota, estimated_cost_usd, spec_for
from app.genie.pacing import Ledger, Pacer, estimate_tokens
from app.genie.providers.dispatch import ByModel
from app.genie.providers.groq import GroqProvider, _seconds, strict_schema, to_params
from app.genie.providers.mock import ScriptedProvider
from app.genie.telemetry import Telemetry

OSS, QWEN, SMALL = "openai/gpt-oss-120b", "qwen/qwen3.8-27b", "openai/gpt-oss-20b"
KEY = "not-a-real-key"
MENU = ToolSpec("get_menu", "Menu", {"type": "object", "properties": {"restaurant_id": {"type": "string"}}})
CTX = Context(diet="veg", allergens=("peanut",), city="Pune", budget=500)
HEADERS = {
    "x-ratelimit-limit-requests": "100", "x-ratelimit-remaining-requests": "99",
    "x-ratelimit-limit-tokens": "8000", "x-ratelimit-remaining-tokens": "6700",
}  # fmt: skip


def done(content: str | None = "{}", *, calls: list[tuple[str, str]] = (), **message: Any) -> dict[str, Any]:
    msg: dict[str, Any] = {"role": "assistant", "content": content, **message}
    if calls:
        msg["tool_calls"] = [
            {"id": f"c{n}", "type": "function", "function": {"name": name, "arguments": args}}
            for n, (name, args) in enumerate(calls)
        ]
    return {
        "id": "x", "object": "chat.completion", "created": 1, "model": OSS,
        "choices": [{"index": 0, "message": msg, "finish_reason": "stop"}],
        "usage": {
            "prompt_tokens": 1200, "completion_tokens": 100, "total_tokens": 1300, "total_time": 0.4,
            "completion_tokens_details": {"reasoning_tokens": 40},
            "prompt_tokens_details": {"cached_tokens": 1000},
        },
    }  # fmt: skip


class Wire:
    """Groq's endpoint, scripted: (status, body, headers), a body, or an exception. Records what was sent."""

    def __init__(self, *script: Any) -> None:
        self.script, self.seen = list(script), []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.seen.append(request)
        item = self.script.pop(0) if len(self.script) > 1 else self.script[0]
        if isinstance(item, Exception):
            raise item
        status, body, headers = item if isinstance(item, tuple) else (200, item, HEADERS)
        if isinstance(body, str):
            return httpx.Response(status, text=body, headers=headers)
        return httpx.Response(status, json=body, headers=headers)

    @property
    def provider(self) -> GroqProvider:
        return GroqProvider(KEY, http_client=httpx.Client(transport=httpx.MockTransport(self)))


def ask(model: str = OSS, **kw: Any) -> LLMRequest:
    return LLMRequest(model=model, messages=(Message("user", "hi"),), **kw)


def failure(wire: Wire, request: LLMRequest | None = None) -> ProviderError:
    with pytest.raises(ProviderError) as e:
        wire.provider.generate(request or ask())
    return e.value


# ---------------------------------------------------------------- what is sent


def test_reasoning_is_bounded_and_hidden_in_each_models_own_way():
    oss, qwen = to_params(ask(OSS, max_output_tokens=600)), to_params(ask(QWEN, max_output_tokens=600))
    assert (oss["reasoning_effort"], oss["include_reasoning"]) == ("low", False)
    assert "reasoning_format" not in oss  # not supported by GPT-OSS
    assert (qwen["reasoning_effort"], qwen["reasoning_format"]) == ("none", "hidden")
    assert "include_reasoning" not in qwen  # the two are mutually exclusive
    assert oss["max_completion_tokens"] == 1000 and qwen["max_completion_tokens"] == 600


def test_tools_are_declared_for_us_to_run_and_never_in_parallel():
    p = to_params(ask(tools=(MENU,), tool_mode="any"))
    assert [t["type"] for t in p["tools"]] == ["function"]
    assert (p["tool_choice"], p["parallel_tool_calls"], p["stream"]) == ("required", False, False)


def test_the_strict_schema_keeps_the_meaning_of_ours():
    s = strict_schema(INTENT_SCHEMA)
    objects = [s, s["properties"]["items"]["items"], s["properties"]["cart_edit"]["anyOf"][0]]
    for o in objects:
        assert o["required"] == list(o["properties"]) and o["additionalProperties"] is False
    props = s["properties"]
    assert props["intent"]["type"] == "string" and "order_food" in props["intent"]["enum"]
    assert props["max_total"]["type"] == ["integer", "null"] and "minimum" not in props["max_total"]
    assert props["items"]["type"] == "array"  # nothing named is an empty list, not null
    assert {"type": "null"} in props["spice"]["anyOf"]
    assert set(props) == set(INTENT_SCHEMA["properties"])


def test_tool_results_are_sent_back_with_the_id_of_their_call():
    req = LLMRequest(
        model=OSS,
        messages=(
            Message("user", "hi"),
            Message("model", tool_calls=(ToolCall("get_menu", {"restaurant_id": "R1"}, "abc"),)),
            Message("tool", tool_name="get_menu", tool_result={"dishes": []}),
        ),
    )
    sent = to_params(req)["messages"]
    assert sent[1]["tool_calls"][0]["id"] == sent[2]["tool_call_id"] == "abc"
    with pytest.raises(ProviderError) as e:
        to_params(LLMRequest(model=OSS, messages=(Message("tool", tool_name="get_menu"),)))
    assert e.value.kind == "invalid_request"


# ---------------------------------------------------------------- what comes back


def test_nulls_mean_not_said_and_usage_is_split():
    answer = {"intent": "order_food", "items": [{"dish": "dosa", "quantity": None}], "spice": None,
              "cart_edit": None, "max_total": 300}  # fmt: skip
    resp = Wire(done(json.dumps(answer))).provider.generate(build_request(OSS, "dosa", CTX, structured=True))
    intent = parse(resp.text)
    assert (intent.items[0].quantity, intent.spice, intent.max_total) == (None, None, 300)
    assert resp.usage == Usage(1200, 60, 40, 1000) and resp.server_ms == 400.0
    assert resp.limits.requests_day == 100 and resp.limits.tokens_minute == 8000
    # reasoning is billed as output; cached input is counted at the full price, so this is an upper bound
    assert estimated_cost_usd(spec_for(OSS), 1200, 100) == pytest.approx((1200 * 0.33 + 100 * 0.71) / 1e6)


@pytest.mark.parametrize(
    "text",
    ['{"intent": "order_food"', "Sure! Here it is", "[]", '{"intent": "buy_everything"}',
     '{"intent": "order_food", "max_total": -5}', '{"intent": "order_food", "address": "221B"}', ""],
)  # fmt: skip
def test_an_answer_that_breaks_our_schema_is_rejected_locally(text):
    """The provider's strict mode is not trusted: the same check runs on every answer."""
    resp = Wire(done(text)).provider.generate(build_request(OSS, "dosa", CTX, structured=True))
    with pytest.raises(ExtractionError):
        parse(resp.text)


@pytest.mark.parametrize(
    "call",
    [("get_menu", '{"restaurant_id": '), ("get_menu", '["R1"]'), ("place_order", "{}"), ("get_menu", "null")],
)
def test_unusable_tool_calls_never_reach_genie(call):
    assert failure(Wire(done(None, calls=[call])), ask(tools=(MENU,))).kind == "malformed"


def test_a_valid_tool_call_is_returned_not_run():
    wire = Wire(done(None, calls=[("get_menu", '{"restaurant_id": "R1", "diet": null}')]))
    resp = wire.provider.generate(ask(tools=(MENU,)))
    assert resp.tool_calls == (ToolCall("get_menu", {"restaurant_id": "R1"}, "c0"),)
    assert len(wire.seen) == 1


def test_reasoning_is_dropped_wherever_it_appears():
    wire = Wire(done("<think>private plan</think>Hello", reasoning="private plan"))
    resp = wire.provider.generate(ask())
    assert resp.text == "Hello" and "private" not in repr(resp)
    err = failure(Wire(done("<think>private plan, cut off")))
    assert err.kind == "malformed" and "private" not in str(err)


@pytest.mark.parametrize(
    "body", ["<html>gateway</html>", "", {"choices": []}, {"unexpected": 1}, {"choices": [{}]}, []]
)
def test_a_body_that_is_not_a_completion_is_a_typed_failure(body):
    assert failure(Wire((200, body, {}))).kind == "malformed"


# ---------------------------------------------------------------- failures


def err_body(message: str = "nope", **more: Any) -> dict[str, Any]:
    return {"error": {"message": message, "type": "some_error", **more}}


@pytest.mark.parametrize(
    ("status", "body", "headers", "kind", "retry_after"),
    [
        (429, err_body("Limit on tokens per minute (TPM)"), {"retry-after": "7"}, "rate_limited", 7.0),
        (429, err_body("Limit on requests per day (RPD)"), {"retry-after": "864"}, "quota_exhausted", 864.0),
        (429, err_body("Limit on tokens per day (TPD)"), {}, "quota_exhausted", None),
        (429, err_body("slow down"), {"x-ratelimit-remaining-requests": "0"}, "quota_exhausted", None),
        (401, err_body(code="invalid_api_key"), {}, "auth", None),
        (403, err_body(), {}, "auth", None),
        (403, err_body(code="model_permission_blocked_project"), {}, "capability", None),
        (404, err_body(code="model_not_found"), {}, "capability", None),
        (400, err_body(code="model_decommissioned"), {}, "capability", None),
        (413, err_body(code="rate_limit_exceeded"), {}, "capability", None),
        (400, err_body(code="json_validate_failed", failed_generation="{oops"), {}, "malformed", None),
        (400, err_body(code="tool_use_failed", failed_generation="x"), {}, "malformed", None),
        (400, err_body("bad parameter"), {}, "invalid_request", None),
        (422, err_body(), {}, "invalid_request", None),
        (498, err_body(), {}, "unavailable", None),
        (500, err_body(), {}, "unavailable", None),
        (503, err_body(code="model_overloaded"), {"retry-after": "2"}, "unavailable", 2.0),
        (502, "<html>bad gateway</html>", {}, "unavailable", None),
        (400, "not json", {}, "invalid_request", None),
    ],
)  # fmt: skip
def test_every_error_has_a_class_and_is_sent_once(status, body, headers, kind, retry_after):
    wire = Wire((status, body, headers))
    err = failure(wire)
    assert (err.kind, err.retry_after, err.status) == (kind, retry_after, status)
    assert len(wire.seen) == 1  # the SDK's own retries are off


@pytest.mark.parametrize("exc", [httpx.ReadTimeout("t"), httpx.ConnectTimeout("t"), httpx.ConnectError("c")])
def test_timeouts_and_network_errors_are_unavailable_and_not_retried(exc):
    wire = Wire(exc)
    assert failure(wire).kind == "unavailable" and len(wire.seen) == 1


@pytest.mark.parametrize(
    ("text", "seconds"),
    [("7", 7), ("7.66s", 7.66), ("2m59.56s", 179.56), ("120ms", 0.12), ("1h2m", 3720), ("soon", None),
     ("Wed, 21 Oct 2026", None), (None, None)],
)  # fmt: skip
def test_reset_times(text, seconds):
    assert _seconds(text) == (None if seconds is None else pytest.approx(seconds))


# ---------------------------------------------------------------- secrets


def test_neither_the_key_nor_provider_text_gets_out(tmp_path, monkeypatch, caplog):
    """GROQ_LOG=debug would make the SDK log whole requests, and its errors quote the organisation and the
    model's output."""
    monkeypatch.setenv("GROQ_LOG", "debug")
    monkeypatch.setenv("GROQ_BASE_URL", "https://elsewhere.example")
    caplog.set_level(logging.DEBUG)
    body = err_body("org_12345 said: secret words", code="tool_use_failed", failed_generation="secret words")
    wire = Wire((400, body, {}))
    log = tmp_path / "t.jsonl"
    client = LLMClient(wire.provider, Pacer(Ledger(None, budget=None)), Telemetry(log), max_retries=0)
    with pytest.raises(ProviderError) as e:
        client.generate(ask(system="system words"), purpose="t")
    assert wire.seen[0].headers["authorization"] == f"Bearer {KEY}"
    assert wire.seen[0].url.host == "api.groq.com"  # the environment cannot send the key elsewhere
    everything = "".join([str(e.value), repr(e.value), repr(e.value.__context__ and ""), log.read_text(),
                          caplog.text, repr(client.health.snapshot())])  # fmt: skip
    for private in (KEY, "secret words", "org_12345", "system words"):
        assert private not in everything
    assert e.value.__cause__ is None and e.value.__suppress_context__


def test_the_key_is_a_secret_setting_and_limits_are_configurable(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", KEY)
    monkeypatch.setenv("GROQ_TPM", "6000")
    s = GenieSettings(_env_file=None)  # type: ignore[call-arg]
    assert KEY not in repr(s) and KEY not in str(s.model_dump())
    assert set(s.groq_quotas()) == {OSS, QWEN, SMALL}
    assert s.groq_quotas()[QWEN] == Quota(10, 6000, 100, 200_000, counts_output=True)


def test_the_app_itself_still_uses_gemini_only():
    from app.genie.agent import DEFAULT_MODELS

    assert {spec_for(m).provider for m in DEFAULT_MODELS} == {"google"}
    s = GenieSettings(_env_file=None)  # type: ignore[call-arg]
    assert all(REGISTRY[m].provider == "google" for m in (s.genie_model_primary, s.genie_model_alternative))


# ---------------------------------------------------------------- quotas


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def test_groq_limits_reserve_the_answer_and_stop_at_the_daily_tokens():
    clock, slept = Clock(), []

    def sleep(s: float) -> None:
        slept.append(s)
        clock.now += s

    req = ask(max_output_tokens=2600)  # with 400 to think: 3,000 reserved
    pacer = Pacer(Ledger(None, budget=None), clock=clock, sleep=sleep)
    for _ in range(3):
        pacer.acquire(spec_for(OSS), req, "t")
    assert len(slept) == 1 and slept[0] == pytest.approx(60, abs=1)  # the third does not fit in 8,000
    assert pacer.ledger.attempts[0].est_tokens == estimate_tokens(req) + 3000

    small = Pacer(
        Ledger(None, budget=None), clock=clock, sleep=sleep, quotas={OSS: Quota(10, 8000, 100, 5000, True)}
    )
    small.acquire(spec_for(OSS), req, "t")
    with pytest.raises(ProviderError) as e:
        small.acquire(spec_for(OSS), req, "t")
    assert e.value.kind == "quota_exhausted" and small.ledger.count() == 1


# ---------------------------------------------------------------- deadlines


def client_for(provider: Any, **kw: Any) -> LLMClient:
    return LLMClient(provider, Pacer(Ledger(None, budget=None)), Telemetry(), max_retries=0, **kw)


def test_the_time_left_is_the_providers_timeout():
    wire = Wire(done())
    wire.provider.generate(ask(deadline=Deadline(3.0)))
    sent = wire.seen[0].extensions["timeout"]
    assert 2.5 < sent["read"] <= 3.0 and sent["connect"] <= 3.0
    wire.provider.generate(ask())
    assert wire.seen[1].extensions["timeout"]["read"] == 30.0


def test_nothing_is_sent_after_the_deadline_or_a_cancellation():
    gone = Deadline(60)
    gone.cancel()
    for deadline, kind in ((Deadline(0), "late"), (gone, "cancelled")):
        provider = ScriptedProvider(["{}"])
        with pytest.raises(ProviderError) as e:
            client_for(provider).generate(ask(deadline=deadline), purpose="t")
        assert e.value.kind == kind and provider.requests == []


def test_an_answer_after_the_deadline_is_counted_but_never_returned():
    clock = Clock()

    def slow(request: LLMRequest) -> LLMResponse:
        clock.now += 21
        return LLMResponse(request.model, "yes", (ToolCall("add_to_cart", {"dish_id": "D1"}),), Usage(10, 5))

    client = client_for(ScriptedProvider(slow))
    with pytest.raises(ProviderError) as e:
        client.generate(ask(deadline=Deadline(20, clock=clock)), purpose="t")
    assert e.value.kind == "late"
    rec = client.telemetry.records[-1]
    assert (rec.outcome, rec.input_tokens, rec.output_tokens) == ("late", 10, 5)


def test_a_cancelled_request_cannot_deliver_its_answer():
    started, release, out = threading.Event(), threading.Event(), []

    def blocked(request: LLMRequest) -> str:
        started.set()
        release.wait(5)
        return "{}"

    client, deadline = client_for(ScriptedProvider(blocked)), Deadline(60)

    def work() -> None:
        try:
            out.append(client.generate(ask(deadline=deadline), purpose="t"))
        except ProviderError as err:
            out.append(err.kind)

    thread = threading.Thread(target=work)
    thread.start()
    started.wait(5)
    deadline.cancel()
    release.set()
    thread.join(5)
    assert out == ["cancelled"]


def test_waiting_for_a_quota_never_outlasts_the_deadline():
    pacer = Pacer(Ledger(None, budget=None), quotas={OSS: Quota(1, 8000, 100, None, True)})
    client = LLMClient(ScriptedProvider(["{}", "{}"]), pacer, Telemetry(), max_retries=0)
    client.generate(ask(), purpose="t")
    t0 = time.perf_counter()
    with pytest.raises(ProviderError) as e:
        client.generate(ask(deadline=Deadline(5)), purpose="t")
    assert e.value.kind == "rate_limited" and time.perf_counter() - t0 < 1


# ---------------------------------------------------------------- health and dispatch


def test_repeated_capacity_errors_open_the_circuit_and_one_probe_closes_it():
    clock = Clock()
    h = ModelHealth(clock=clock)
    busy = ProviderError("unavailable", "x")
    h.failed(OSS, busy)
    assert h.usable(OSS)
    h.failed(OSS, busy)
    assert h.state(OSS) == "open" and not h.usable(OSS) and h.usable(QWEN)
    clock.now += 61
    assert h.usable(OSS) and not h.usable(OSS)  # one test request at a time
    h.failed(OSS, busy)
    assert h.state(OSS) == "open"  # a failed probe rests again at once, and longer
    clock.now += 121
    assert h.usable(OSS)
    h.ok(OSS, 500, 1300, 0.001)
    assert h.state(OSS) == "closed"
    assert h.snapshot()[OSS] == {
        "state": "closed", "outcomes": {"unavailable": 3, "ok": 1}, "availability": 0.25,
        "latency_ms_p50": 500, "tokens": 1300, "est_cost_usd_if_paid": 0.001,
    }  # fmt: skip


def test_retry_after_and_daily_limits_rest_the_model_and_bad_answers_do_not():
    clock = Clock()
    h = ModelHealth(clock=clock)
    h.failed(OSS, ProviderError("rate_limited", "x", retry_after=7))
    assert not h.usable(OSS)
    clock.now += 8
    assert h.usable(OSS)
    h.failed(QWEN, ProviderError("quota_exhausted", "x", retry_after=900))
    clock.now += 800
    assert not h.usable(QWEN)
    for _ in range(5):
        h.failed(SMALL, ProviderError("malformed", "x"))
    assert h.usable(SMALL)


def test_the_client_reports_every_attempt_to_health():
    wire = Wire((503, err_body(), {}), done())
    client = client_for(wire.provider)
    with pytest.raises(ProviderError):
        client.generate(ask(), purpose="t")
    client.generate(ask(), purpose="t")
    snap = client.health.snapshot()[OSS]
    assert snap["outcomes"] == {"unavailable": 1, "ok": 1} and snap["tokens"] == 1300


def test_each_model_goes_to_its_own_provider():
    google, wire = ScriptedProvider(["from google"]), Wire(done("from groq"))
    both = ByModel({"google": google, "groq": wire.provider})
    assert both.generate(ask("gemini-3.5-flash-lite")).text == "from google"
    assert both.generate(ask(QWEN)).text == "from groq"
    with pytest.raises(ProviderError) as e:
        ByModel({"google": google}).generate(ask(QWEN))
    assert e.value.kind == "capability"
