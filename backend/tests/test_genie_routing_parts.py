"""The shared parts provider routing stands on (Phase 4E.4): cancellation, circuits, quotas, timeouts.

Each of these was a defect or a gap found while planning the routing. No network and no database.
"""

import asyncio
import threading
from concurrent.futures import Future as ThreadFuture
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from app.chat import factory
from app.chat.factory import routing_policy
from app.chat.translate import Translator
from app.genie.client import LLMClient
from app.genie.config import GenieSettings
from app.genie.deadline import Deadline
from app.genie.events import Event
from app.genie.health import ModelHealth
from app.genie.llm import LLMRequest, LLMResponse, Message, ProviderError, Usage
from app.genie.models import Quota, spec_for
from app.genie.pacing import Ledger, Pacer
from app.genie.providers.gemini import GeminiProvider
from app.genie.providers.groq import from_completion
from app.genie.providers.mock import ScriptedProvider
from app.genie.routing import Policy, Router
from app.genie.telemetry import Telemetry

LITE, OLD, OSS = "gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "openai/gpt-oss-120b"
DOWN = ProviderError("unavailable", "x")


def ask(model: str = OSS, **kw: Any) -> LLMRequest:
    return LLMRequest(model=model, messages=(Message("user", "hi"),), **kw)


def client_for(script: Any, pacer: Pacer | None = None, **kw: Any) -> LLMClient:
    return LLMClient(
        ScriptedProvider(script), pacer or Pacer(Ledger(None, None)), Telemetry(), max_retries=0, **kw
    )


def failure(client: LLMClient, request: LLMRequest) -> ProviderError:
    with pytest.raises(ProviderError) as e:
        client.generate(request, purpose="t")
    return e.value


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0
        self.slept: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds


# ---------------------------------------------------------------- lost races are not failures


def test_a_healthy_model_that_loses_races_stays_in_use():
    """Another answer won while this one was still being written: used up, counted, but not a failure."""
    deadline = Deadline(60)

    def answer(request: LLMRequest) -> LLMResponse:
        request.deadline.cancel()
        return LLMResponse(request.model, text="{}", usage=Usage(900, 80))

    client = client_for(answer)
    for _ in range(5):
        assert failure(client, ask(deadline=deadline)).kind == "cancelled"
        deadline = Deadline(60)
    assert client.health.state(OSS) == "closed"
    assert [(r.outcome, r.input_tokens) for r in client.telemetry.records] == [("cancelled", 900)] * 5
    assert client.health.snapshot()[OSS]["tokens"] == 5 * 980  # used up all the same


def test_a_lost_request_that_then_fails_still_counts_against_the_model():
    """A model that hangs until its limit is down, whoever answered meanwhile."""

    def hang(request: LLMRequest) -> LLMResponse:
        request.deadline.cancel()
        raise ProviderError("unavailable", "timeout")

    client = client_for(hang)
    for _ in range(2):
        failure(client, ask(deadline=Deadline(60)))
    assert client.health.state(OSS) == "open"


def test_a_request_nobody_waits_for_is_never_sent_and_gives_its_slot_back():
    clock = Clock()
    pacer = Pacer(Ledger(None, None), clock=clock, sleep=clock.sleep, quotas={OSS: Quota(1, 8000, 100)})
    client = client_for(["{}"] * 3, pacer)
    client.generate(ask(), purpose="t")
    deadline = Deadline(500, clock=clock)

    def sleep(seconds: float) -> None:
        clock.sleep(seconds)
        deadline.cancel()  # the race was decided while this request waited for its slot

    pacer.sleep = sleep
    assert failure(client, ask(deadline=deadline)).kind == "cancelled"
    assert len(client.provider.requests) == 1 and pacer.ledger.count() == 1


# ---------------------------------------------------------------- circuits


def opened(clock: Clock, **kw: Any) -> ModelHealth:
    health = ModelHealth(clock=clock, **kw)
    for _ in range(2):
        health.failed(OSS, DOWN)
    assert health.state(OSS) == "open"
    return health


def test_a_test_request_that_is_never_answered_does_not_lock_the_model_out():
    clock = Clock()
    health = opened(clock)
    clock.now += 61
    assert health.usable(OSS) and not health.usable(OSS)  # one test request at a time
    health.release(OSS)  # cancelled, or never sent
    assert health.usable(OSS)
    health.ok(OSS, 100, 10, None)
    health.release(OSS)
    assert health.state(OSS) == "closed"


def test_the_rest_grows_with_failed_tests_up_to_a_limit():
    clock = Clock()
    health = opened(clock)
    rests = []
    for _ in range(6):
        started = clock.now
        while not health.usable(OSS):
            clock.now += 1
        rests.append(clock.now - started)
        health.failed(OSS, DOWN)
    assert rests == [60, 120, 240, 480, 600, 600]
    clock.now += 600
    assert health.usable(OSS)
    health.ok(OSS, 1, 1, None)
    for _ in range(2):
        health.failed(OSS, DOWN)
    clock.now += 60
    assert health.usable(OSS)  # one success, and the next outage starts from the short rest again


@pytest.mark.parametrize("kind", ["blocked", "invalid_request"])
def test_a_model_that_answers_its_test_request_is_up_whatever_it_says(kind: Any):
    clock = Clock()
    health = opened(clock)
    clock.now += 61
    assert health.usable(OSS)
    health.failed(OSS, ProviderError(kind, "x"))
    assert health.state(OSS) == "closed"


def test_a_rejected_key_rules_out_every_model_of_that_provider_only():
    health = ModelHealth()
    health.failed(LITE, ProviderError("auth", "x"))
    assert not health.usable(LITE) and not health.usable(OLD) and health.usable(OSS)


def test_a_model_that_keeps_writing_unusable_answers_is_rested():
    health = ModelHealth(clock=Clock())
    for valid in (False, False, True, False, False):
        health.judged(OSS, valid)
    assert health.state(OSS) == "closed"  # never three in a row
    health.judged(OSS, False)
    assert health.state(OSS) == "open"


# ---------------------------------------------------------------- quotas


def test_concurrent_requests_cannot_exceed_a_quota_together():
    """Checking and reserving were two steps, so threads could pass the check together."""
    pacer = Pacer(Ledger(None, None), max_wait_s=0.0, quotas={OSS: Quota(10, 1_000_000, 100)})
    inner, start = pacer.wait_needed, threading.Barrier(40)

    def slow_check(*a: Any) -> float:
        wait = inner(*a)
        threading.Event().wait(0.002)
        return wait

    pacer.wait_needed = slow_check  # type: ignore[method-assign]

    def one(_: int) -> str:
        start.wait()
        try:
            pacer.acquire(spec_for(OSS), ask(), "t")
        except ProviderError as err:
            return err.kind
        return "sent"

    with ThreadPoolExecutor(40) as pool:
        out = list(pool.map(one, range(40)))
    assert out.count("sent") == 10 and out.count("rate_limited") == 30


def test_a_small_request_does_not_overtake_one_that_waits_for_tokens():
    clock = Clock()
    pacer = Pacer(Ledger(None, None), clock=clock, sleep=lambda s: None, quotas={OSS: Quota(10, 1000, 100)})
    big, small = ask(system="x" * 2100), ask(system="x" * 300)  # about 700 and 100 tokens
    pacer.acquire(spec_for(OSS), big, "t")
    pacer.acquire(spec_for(OSS), big, "t")  # planned for a minute later
    pacer.acquire(spec_for(OSS), small, "t")
    first, second, third = [a.ts for a in pacer.ledger.attempts]
    assert (first, second) == (1000, 1060) and third >= second


def test_a_request_can_refuse_to_wait_for_a_slot():
    clock = Clock()
    pacer = Pacer(Ledger(None, None), clock=clock, sleep=clock.sleep, quotas={OSS: Quota(1, 8000, 100)})
    client = client_for(["{}"] * 3, pacer)
    assert pacer.wait_for(ask()) == 0
    client.generate(ask(), purpose="t")
    assert pacer.wait_for(ask()) == 60
    assert failure(client, ask(max_slot_wait_s=0)).kind == "rate_limited" and clock.slept == []
    client.generate(ask(), purpose="t")
    assert clock.slept == [60]


def test_a_slot_we_refuse_ourselves_says_nothing_about_the_model():
    pacer = Pacer(Ledger(None, None), max_wait_s=0, quotas={OSS: Quota(1, 8000, 100)})
    client = client_for(["{}"], pacer)
    client.generate(ask(), purpose="t")
    for _ in range(4):
        assert failure(client, ask()).kind == "rate_limited"
    assert client.health.state(OSS) == "closed" and client.health.snapshot()[OSS]["availability"] == 1


def test_an_in_memory_ledger_forgets_what_no_quota_looks_at():
    clock = Clock()
    pacer = Pacer(Ledger(None, None), clock=clock, sleep=clock.sleep)
    for _ in range(5):
        pacer.acquire(spec_for(OSS), ask(), "t")
        clock.now += 80_000
    assert len(pacer.ledger.attempts) <= 2
    kept = Pacer(Ledger(None, 10), clock=clock, sleep=clock.sleep)  # a total budget needs them all
    for _ in range(5):
        kept.acquire(spec_for(OSS), ask(), "t")
        clock.now += 80_000
    assert kept.ledger.count() == 5


def test_telemetry_can_be_bounded():
    client = LLMClient(
        ScriptedProvider(["{}"] * 5), Pacer(Ledger(None, None)), Telemetry(keep=3), max_retries=0
    )
    for _ in range(5):
        client.generate(ask(), purpose="t")
    assert len(client.telemetry.records) == 3


# ---------------------------------------------------------------- adapters


def test_gemini_gets_no_more_time_than_the_deadline_leaves():
    seen: list[int | None] = []

    def generate_content(**kw: Any) -> Any:
        options = kw["config"].http_options
        seen.append(options.timeout if options else None)
        raise httpx.ReadTimeout("x")

    provider = GeminiProvider(
        "unused", client=SimpleNamespace(models=SimpleNamespace(generate_content=generate_content))
    )
    for deadline in (Deadline(7.0), Deadline(100), None):
        with pytest.raises(ProviderError):
            provider.generate(ask(LITE, deadline=deadline))
    assert 6_000 < seen[0] <= 7_000 and seen[1:] == [30_000, None]


def test_the_sdk_really_sends_the_shorter_gemini_timeout():
    """The option must reach the transport: a merge that dropped it would only show in production."""
    from google import genai
    from google.genai import types

    timeouts: list[dict[str, Any]] = []

    def handle(request: httpx.Request) -> httpx.Response:
        timeouts.append(request.extensions["timeout"])
        return httpx.Response(503, json={"error": {"code": 503, "status": "UNAVAILABLE", "message": "x"}})

    sdk = genai.Client(
        api_key="not-a-real-key",
        http_options=types.HttpOptions(
            timeout=30_000,
            retry_options=types.HttpRetryOptions(attempts=1),
            httpx_client=httpx.Client(transport=httpx.MockTransport(handle)),
        ),
    )
    with pytest.raises(ProviderError):
        GeminiProvider("unused", client=sdk).generate(ask(LITE, deadline=Deadline(5)))
    assert len(timeouts) == 1 and 4 < timeouts[0]["read"] <= 5  # and still a single attempt


@pytest.mark.parametrize(
    "choice",
    [
        {"finish_reason": "content_filter", "message": {"content": ""}},
        {"finish_reason": "stop", "message": {"content": "", "refusal": "I can't help with that."}},
    ],
)
def test_a_groq_refusal_is_a_refusal_not_a_broken_answer(choice: dict[str, Any]):
    message = SimpleNamespace(**{"tool_calls": None, "refusal": None, **choice["message"]})
    done = SimpleNamespace(
        choices=[SimpleNamespace(finish_reason=choice["finish_reason"], message=message)], usage=None
    )
    with pytest.raises(ProviderError) as e:
        from_completion(ask(), done, 1.0)
    assert e.value.kind == "blocked"


# ---------------------------------------------------------------- switching it on


def settings(**kw: Any) -> GenieSettings:
    return GenieSettings(_env_file=None, gemini_api_key="g", **kw)  # type: ignore[call-arg]


def test_routing_is_off_by_default_and_never_stops_the_app(monkeypatch: Any, caplog: Any):
    for name in ("GENIE_FALLBACK_MODEL", "GROQ_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    assert routing_policy(settings()) is None
    assert routing_policy(settings(groq_api_key="k")) is None  # a key alone changes nothing
    assert routing_policy(settings(genie_fallback_model=OSS)) is None and "GROQ_API_KEY" in caplog.text
    assert routing_policy(settings(genie_fallback_model="gpt-9", groq_api_key="k")) is None
    policy = routing_policy(settings(genie_fallback_model=OSS, groq_api_key="k"))
    assert policy is not None and policy.order == (LITE, OSS) and policy.last_resort == OLD
    assert (policy.read_deadline_s, policy.second_after_s, policy.assist_deadline_s) == (15, 8, 25)


@pytest.mark.parametrize(
    ("kw", "providers"),
    [({}, None), ({"genie_fallback_model": OSS}, None),
     ({"genie_fallback_model": OSS, "groq_api_key": "secret-groq"}, {"google", "groq"})],
)  # fmt: skip
def test_the_app_builds_only_what_is_configured(kw: Any, providers: Any, monkeypatch: Any):
    monkeypatch.delenv("GENIE_FALLBACK_MODEL", raising=False)
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.setattr(factory, "get_genie_settings", lambda: settings(**kw))
    genie = factory.build_genie(SimpleNamespace(genie_llm_enabled=True))  # type: ignore[arg-type]
    if providers is None:
        assert genie.router is None and isinstance(genie.llm.provider, GeminiProvider)
    else:
        assert genie.router is not None and set(genie.llm.provider.providers) == providers
        assert genie.llm.pacer.quotas[OSS].counts_output
    assert genie.models == (LITE, OLD) and genie.llm.max_retries == 0 and genie.strict_replies
    assert factory.build_genie(SimpleNamespace(genie_llm_enabled=False)).llm is None  # type: ignore[arg-type]


@pytest.mark.parametrize("code", ["MODEL_AUTH", "MODEL_QUOTA_EXHAUSTED", "MODEL_BLOCKED", "MODEL_ERROR"])
def test_the_browser_learns_only_that_a_model_did_not_help(code: str):
    event = Event(1, "error", "The language model didn't give a usable answer.", {"code": code, "model": OSS})
    ((kind, summary, data),) = Translator()(event)
    assert kind == "agent.activity" and data["check"] == "MODEL_UNAVAILABLE" and data["details"] == {}
    assert OSS not in summary + str(data)


def test_a_call_that_ignores_its_own_time_limit_does_not_hold_up_the_reading():
    stuck: list[ThreadFuture[Any]] = []

    def submit(request: LLMRequest, purpose: str) -> "ThreadFuture[Any]":
        stuck.append(ThreadFuture())
        stuck[-1].set_running_or_notify_cancel()
        return stuck[-1]

    async def read() -> Any:
        llm = client_for(ScriptedProvider([]))
        router = Router(llm, Policy((LITE, OSS), OLD, read_deadline_s=0.3, second_after_s=0.1), submit=submit)
        reading = router.read(lambda m: replace(ask(), model=m), lambda t: t, purpose="t", budget=4)
        return await asyncio.wait_for(reading, 3)

    r = asyncio.run(read())
    assert r.value is None and 300 <= r.ms < 1000 and len(stuck) == 2
    assert [a.outcome for a in r.attempts] == ["timeout", "timeout"]
