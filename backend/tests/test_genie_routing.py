"""The router on a virtual clock: 15-second waits pass at once, and to the exact second (Phase 4E.4).

Scripted models answer after a set time. The quota pacer, the circuits and the accounting in `LLMClient` are
the real ones. No network, no threads, no database.
"""

import asyncio
import json
import random
from collections import defaultdict
from concurrent.futures import Future as ThreadFuture
from dataclasses import replace
from typing import Any

import pytest

from app.genie.client import LLMClient
from app.genie.deadline import Deadline
from app.genie.extraction import ExtractionError
from app.genie.health import ModelHealth
from app.genie.llm import LLMRequest, LLMResponse, Message, ProviderError, Usage
from app.genie.models import Quota, spec_for
from app.genie.pacing import Ledger, Pacer
from app.genie.providers.mock import ScriptedProvider
from app.genie.routing import Policy, Reading, Router, is_refusal
from app.genie.telemetry import Telemetry

pytestmark = pytest.mark.anyio
LITE, OLD, OSS = "gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "openai/gpt-oss-120b"
GOOD, JUNK = '{"ok": 1}', "not json"
HANG = 1000.0  # longer than any limit


class VirtualLoop(asyncio.SelectorEventLoop):
    """Time jumps to the next timer whenever nothing else is ready."""

    _virtual = 0.0

    def time(self) -> float:
        return self._virtual

    def _run_once(self) -> None:
        if not self._ready and self._scheduled:  # type: ignore[attr-defined]
            self._virtual = max(self._virtual, self._scheduled[0]._when)  # type: ignore[attr-defined]
        super()._run_once()  # type: ignore[misc]


@pytest.fixture
def anyio_backend() -> tuple[str, dict[str, Any]]:
    return "asyncio", {"loop_factory": VirtualLoop}


class _InFlight(Deadline):
    """The request was sent when it was launched, so its limit is looked at only when the answer arrives."""

    def __init__(self, real: Deadline) -> None:
        self.real, self.arrived = real, False

    def remaining(self) -> float:
        return self.real.remaining() if self.arrived else HANG

    @property
    def expired(self) -> bool:
        return self.real.expired

    def cancel(self) -> None:
        self.real.cancel()


def error(kind: Any, **kw: Any) -> ProviderError:
    return ProviderError(kind, "secret provider text", **kw)


class World:
    """`script`: per model, the answers in order (the last one repeats) as (seconds, text or error)."""

    def __init__(self, script: dict[str, Any], *, quotas: dict[str, Quota] | None = None, **policy: Any):
        self.script = {m: list(x) if isinstance(x, list) else [x] for m, x in script.items()}
        self.loop = asyncio.get_running_loop()
        clock = self.loop.time
        self.health = ModelHealth(clock=clock)
        self.sent: list[tuple[str, float]] = []
        self.out = self.most_out = 0
        free = Quota(10_000, 10**9, 10**6)
        self.client = LLMClient(
            ScriptedProvider(self._answer),
            Pacer(Ledger(None, None), clock=clock, quotas={m: free for m in (LITE, OLD, OSS)}),
            Telemetry(),
            max_retries=0,
            health=self.health,
        )
        self.pacer = Pacer(
            Ledger(None, None), clock=clock, sleep=lambda s: None, max_wait_s=5.0, quotas=quotas
        )
        self.accepted: list[str] = []
        policy = {"order": (LITE, OSS), "last_resort": OLD, **policy}
        self.router = Router(self, Policy(**policy), submit=self._submit)  # type: ignore[arg-type]
        self._now_arriving: Any = None

    def _answer(self, request: LLMRequest) -> LLMResponse:
        request.deadline.arrived = True
        item = self._now_arriving
        if isinstance(item, ProviderError):
            raise item
        return LLMResponse(request.model, text=item, usage=Usage(1000, 100))

    def _submit(self, request: LLMRequest, purpose: str) -> "ThreadFuture[LLMResponse]":
        future: ThreadFuture[LLMResponse] = ThreadFuture()
        try:
            slot = self.pacer.acquire(spec_for(request.model), request, purpose)
        except ProviderError as err:
            future.set_exception(err)
            return future
        items = self.script[request.model]
        seconds, item = items.pop(0) if len(items) > 1 else items[0]
        self.sent.append((request.model, round(self.loop.time(), 3)))
        self.out += 1
        self.most_out = max(self.most_out, self.out)
        future.set_running_or_notify_cancel()  # sent: it can't be recalled
        limit = request.deadline.remaining()
        sent = replace(request, deadline=_InFlight(request.deadline))

        def arrive() -> None:
            self.out -= 1
            self._now_arriving = item if seconds < limit else error("unavailable")  # the client's timeout
            try:
                future.set_result(self.client.generate(sent, purpose=purpose))
            except ProviderError as err:
                future.set_exception(err)

        self.loop.call_later(slot.ts - self.loop.time() + min(seconds, limit), arrive)
        return future

    def accept(self, text: str) -> dict[str, Any]:
        self.accepted.append(text)
        try:
            return json.loads(text)
        except ValueError:
            raise ExtractionError("x") from None

    async def read(self, **kw: Any) -> Reading[dict[str, Any]]:
        def build(model: str) -> LLMRequest:
            return LLMRequest(model, (Message("user", "hi"),), max_output_tokens=600)

        return await self.router.read(build, self.accept, purpose="t", **{"budget": 4, **kw})

    async def drain(self) -> None:
        await asyncio.sleep(60)

    @property
    def order(self) -> list[str]:
        return [m for m, _ in self.sent]

    def outcomes(self, r: Reading[Any]) -> list[tuple[str, str]]:
        return [(a.model, a.outcome) for a in r.attempts]


# ---------------------------------------------------------------- the ordinary cases


async def test_a_quick_first_model_is_the_only_one_asked() -> None:
    w = World({LITE: (1, GOOD)})
    r = await w.read()
    assert (r.value, r.model, r.ms, w.order) == ({"ok": 1}, LITE, 1000, [LITE])


@pytest.mark.parametrize("kind", ["unavailable", "rate_limited", "quota_exhausted", "invalid_request",
                                  "capability", "malformed"])  # fmt: skip
async def test_a_failure_moves_on_at_once(kind: str) -> None:
    w = World({LITE: (0.3, error(kind)), OSS: (1, GOOD)})
    r = await w.read()
    assert (r.model, r.ms) == (OSS, 1300) and w.sent == [(LITE, 0), (OSS, 0.3)] and w.most_out == 1


async def test_a_slow_first_model_is_overtaken_after_eight_seconds() -> None:
    w = World({LITE: (12, GOOD), OSS: (1.4, GOOD)})
    r = await w.read()
    assert (r.model, r.ms) == (OSS, 9400) and w.sent == [(LITE, 0), (OSS, 8)]
    assert w.outcomes(r) == [(LITE, "lost"), (OSS, "won")]


async def test_the_first_model_can_still_win_after_the_second_was_asked() -> None:
    w = World({LITE: (8.5, GOOD), OSS: (3, GOOD)})
    r = await w.read()
    assert (r.model, r.ms) == (LITE, 8500) and w.outcomes(r) == [(LITE, "won"), (OSS, "lost")]


async def test_two_answers_at_the_same_moment_give_one_result() -> None:
    w = World({LITE: (10, '{"from": "first"}'), OSS: (2, '{"from": "second"}')})
    r = await w.read()
    assert r.value == {"from": "first"} and w.accepted == ['{"from": "first"}'] and r.ms == 10_000


async def test_an_unusable_quick_answer_gives_way_to_a_valid_one() -> None:
    w = World({LITE: (1, JUNK), OSS: (1, GOOD)})
    r = await w.read()
    assert r.value == {"ok": 1} and w.outcomes(r) == [(LITE, "invalid"), (OSS, "won")]
    w = World({LITE: (11, GOOD), OSS: (1, JUNK)})  # the second is quick and unusable: wait for the first
    r = await w.read()
    assert (r.model, r.ms) == (LITE, 11_000) and w.outcomes(r) == [(LITE, "won"), (OSS, "invalid")]


# ---------------------------------------------------------------- the limit


async def test_a_reading_ends_at_fifteen_seconds_whatever_hangs() -> None:
    w = World({LITE: (HANG, GOOD), OSS: (HANG, GOOD), OLD: (HANG, GOOD)})
    r = await w.read()
    assert r.value is None and r.ms == 15_000 and w.order == [LITE, OSS]  # no third request
    assert {a.outcome for a in r.attempts} <= {"timeout", "unavailable"}  # whichever is noticed first


async def test_everything_down_is_known_in_moments_and_costs_three_requests() -> None:
    w = World({m: (0.2, error("unavailable")) for m in (LITE, OSS, OLD)})
    r = await w.read()
    assert r.value is None and r.ms == pytest.approx(600) and w.order == [LITE, OSS, OLD]


async def test_the_last_resort_needs_time_to_be_of_use() -> None:
    w = World({LITE: (11.5, error("unavailable")), OSS: (3, error("unavailable")), OLD: (1, GOOD)})
    r = await w.read()
    assert r.value is None and OLD not in w.order and r.skipped == {OLD: "too_little_time"}
    w = World({LITE: (1, error("unavailable")), OSS: (3, error("unavailable")), OLD: (1, GOOD)})
    assert (await w.read()).model == OLD


async def test_an_answer_after_the_end_is_thrown_away_but_counted() -> None:
    w = World({LITE: (9.5, GOOD), OSS: (0.5, GOOD)})
    r = await w.read()
    assert r.model == OSS and w.accepted == [GOOD]
    await w.drain()  # the first model's answer arrives now
    assert w.accepted == [GOOD] and w.out == 0
    assert [(x.model, x.outcome, x.input_tokens) for x in w.client.telemetry.records] == [
        (OSS, "ok", 1000), (LITE, "cancelled", 1000),
    ]  # fmt: skip
    assert w.health.state(LITE) == "closed" and w.health.snapshot()[LITE]["tokens"] == 1100


# ---------------------------------------------------------------- refusals and keys


@pytest.mark.parametrize("answer", [error("blocked"), "I'm sorry, but I can't help.", "I cannot assist."])
async def test_a_refusal_is_final(answer: Any) -> None:
    w = World({LITE: (1, answer), OSS: (1, GOOD), OLD: (1, GOOD)})
    r = await w.read()
    assert r.refused and r.value is None and w.order == [LITE]


async def test_a_refusal_also_ends_a_race() -> None:
    w = World({LITE: (9, error("blocked")), OSS: (3, GOOD)})
    r = await w.read()
    assert r.refused and r.value is None and r.ms == 9000
    w = World({LITE: (13, GOOD), OSS: (1, error("blocked"))})
    r = await w.read()
    assert r.refused and r.value is None and r.ms == 9000


@pytest.mark.parametrize("refusal", [error("blocked"), "I'm sorry, but I can't help."])
@pytest.mark.parametrize("asked_first", [True, False])
async def test_a_refusal_beats_a_valid_answer_that_arrives_with_it(refusal: Any, asked_first: bool) -> None:
    lite, oss = (refusal, GOOD) if asked_first else (GOOD, refusal)
    w = World({LITE: (10, lite), OSS: (2, oss), OLD: (1, GOOD)})
    r = await w.read()
    assert r.refused and r.value is None and w.accepted.count(GOOD) == 0 and OLD not in w.order
    assert sorted(a.outcome for a in r.attempts) == ["blocked", "lost"]


@pytest.mark.parametrize("late", [GOOD, "I'm sorry, but I can't help."])
async def test_nothing_that_arrives_later_changes_a_reading_that_is_over(late: str) -> None:
    refused = World({LITE: (12, late), OSS: (1, error("blocked"))})
    won = World({LITE: (12, late), OSS: (1, GOOD)})
    a, b = await refused.read(), await won.read()
    await refused.drain()
    assert a.refused and a.value is None and refused.accepted == [] and refused.order == [LITE, OSS]
    assert b.value == {"ok": 1} and not b.refused and won.accepted == [GOOD]


def test_only_a_refusal_reads_as_one() -> None:
    assert is_refusal("Sorry, I can’t help.") and is_refusal("I am unable to do that")
    assert not is_refusal('{"intent": "order_food"}') and not is_refusal("Icy dessert") and not is_refusal("")


async def test_a_rejected_key_rules_out_its_provider_and_nothing_else() -> None:
    w = World({LITE: (0.2, error("auth")), OSS: [(0.2, error("unavailable")), (1, GOOD)], OLD: (1, GOOD)})
    r = await w.read()
    assert r.value is None and w.order == [LITE, OSS] and r.skipped == {OLD: "circuit_open"}
    r = await w.read()
    assert r.model == OSS and w.order == [LITE, OSS, OSS]  # no further request with the bad key
    w = World({LITE: (1, GOOD), OSS: (0.2, error("auth"))})
    assert (await w.read()).model == LITE


# ---------------------------------------------------------------- circuits


async def test_a_model_that_is_down_is_left_out_then_tested_once_then_back() -> None:
    down = (0.2, error("unavailable"))
    w = World({LITE: [down, down, down, (1, GOOD)], OSS: (1, GOOD)})
    for _ in range(4):
        assert (await w.read()).model == OSS
    assert w.order.count(LITE) == 2  # then left out: the fallback answers without a detour
    await asyncio.sleep(61)
    together = await asyncio.gather(*(w.read() for _ in range(5)))
    assert w.order.count(LITE) == 3 and all(r.model == OSS for r in together)  # one test request for all five
    await asyncio.sleep(61)
    assert (await w.read()).model == OSS and w.order.count(LITE) == 3  # the rest has doubled
    await asyncio.sleep(61)
    assert (await w.read()).model == LITE and w.health.state(LITE) == "closed"


async def test_a_model_that_is_always_overtaken_is_rested() -> None:
    """Up, but slow for everyone: without this, each message would take 9 s and two requests."""
    w = World({LITE: (12, GOOD), OSS: (1, GOOD)})
    times = []
    for _ in range(5):
        times.append((await w.read()).ms)
        await asyncio.sleep(5)
    assert times == [9000, 9000, 9000, 1000, 1000] and w.order.count(LITE) == 3


async def test_with_every_circuit_open_nothing_is_sent() -> None:
    w = World({m: (0.2, error("quota_exhausted")) for m in (LITE, OSS, OLD)})
    await w.read()
    r = await w.read()
    assert r.ms == 0 and len(w.sent) == 3 and set(r.skipped.values()) == {"circuit_open"}


async def test_a_turn_that_ends_early_gives_its_test_slot_back() -> None:
    down = (0.2, error("unavailable"))
    w = World({LITE: [down, down, (6, GOOD)], OSS: (1, GOOD)})
    await w.read()
    await w.read()
    await asyncio.sleep(61)
    task = asyncio.ensure_future(w.read())
    await asyncio.sleep(1)
    task.cancel()  # the user's turn was interrupted
    with pytest.raises(asyncio.CancelledError):
        await task
    assert not w.health.usable(LITE)  # still being tested
    await asyncio.sleep(10)
    assert (await w.read()).model == LITE


# ---------------------------------------------------------------- quotas


TIGHT = Quota(2, 8000, 100, 200_000, counts_output=True)


async def test_the_fallback_is_not_waited_for_when_its_quota_is_used_up() -> None:
    w = World({LITE: (0.1, error("unavailable")), OSS: (1, GOOD), OLD: (1, GOOD)}, quotas={OSS: TIGHT})
    w.health.trip_after = 99
    got = [(await w.read()) for _ in range(3)]
    assert [r.model for r in got] == [OSS, OSS, OLD] and got[2].skipped == {OSS: "no_free_slot"}


@pytest.mark.parametrize(
    "quota",
    [Quota(10, 8000, 1), Quota(10, 8000, 100, 1500, True), Quota(10, 1500, 100, None, True)],
    ids=["requests a day", "tokens a day", "tokens a minute"],
)
async def test_every_limit_of_the_fallback_is_respected(quota: Quota) -> None:
    w = World({LITE: (HANG, GOOD), OSS: (1, GOOD)}, quotas={OSS: quota}, last_resort=None)
    first, second = await w.read(), await w.read()
    assert first.model == OSS and second.model is None and w.order.count(OSS) == 1
    assert OSS in second.skipped


async def test_a_busy_first_model_hands_over_and_a_free_slot_is_waited_for_only_briefly() -> None:
    one = Quota(1, 250_000, 500)
    w = World({LITE: (1, GOOD), OSS: (1, GOOD)}, quotas={LITE: one, OSS: one}, last_resort=None)
    assert [(await w.read()).model for _ in range(2)] == [LITE, OSS]
    r = await w.read()
    assert r.value is None and r.ms == 0  # the next slot is almost a minute away
    await asyncio.sleep(55)
    r = await w.read()
    assert r.model == LITE and 3000 < r.ms < 5000  # it was 3 s away


# ---------------------------------------------------------------- limits on the number of requests


async def test_the_turns_request_cap_holds() -> None:
    w = World({m: (0.1, error("unavailable")) for m in (LITE, OSS, OLD)})
    for budget in (0, 1, 2):
        w.sent.clear()
        await w.read(budget=budget)
        assert len(w.sent) <= budget


async def test_after_a_change_two_models_never_read_at_once() -> None:
    w = World({LITE: (12, GOOD), OSS: (1, GOOD)})
    r = await w.read(early=False)
    assert (r.model, r.ms) == (OSS, 9000) and w.outcomes(r) == [(LITE, "too_slow"), (OSS, "won")]
    w = World({LITE: (12, GOOD), OSS: (1, GOOD)}, quotas={OSS: Quota(1, 1, 1)})
    r = await w.read(early=False)
    assert (r.model, r.ms) == (LITE, 12_000)  # nobody to hand over to: keep waiting


async def test_early_second_requests_are_capped_across_users() -> None:
    free = Quota(1000, 10**9, 1000)
    w = World({LITE: (HANG, GOOD), OSS: (6, GOOD)}, quotas={LITE: free, OSS: free})
    got = await asyncio.gather(*(w.read() for _ in range(20)))
    assert w.order.count(OSS) == 4 and sum(r.model == OSS for r in got) == 4
    assert w.router._early_out == 0 and all(r.ms <= 15_000 for r in got)


async def test_progress_is_sent_only_while_waiting() -> None:
    w, at = World({LITE: (11, GOOD), OSS: (HANG, GOOD)}), []

    async def progress() -> None:
        at.append(w.loop.time())

    await w.read(progress=progress)
    assert at == [5, 10]
    at.clear()
    w = World({LITE: (1, GOOD)})
    await w.read(progress=progress)
    await w.drain()
    assert at == []


# ---------------------------------------------------------------- one request of an open question


async def test_one_step_of_an_open_question() -> None:
    request = LLMRequest(LITE, (Message("user", "hi"),))
    w = World({LITE: [(3, "hello"), (HANG, "x"), (0.1, error("unavailable"))]})
    answer = await w.router.ask(request, purpose="t", seconds=12)
    assert isinstance(answer, LLMResponse) and answer.text == "hello"
    started = w.loop.time()
    with pytest.raises(ProviderError):
        await w.router.ask(request, purpose="t", seconds=12)
    assert w.loop.time() - started == 12
    with pytest.raises(ProviderError):
        await w.router.ask(request, purpose="t", seconds=12)
    assert await w.router.ask(request, purpose="t", seconds=12) == "circuit_open" and len(w.sent) == 3


# ---------------------------------------------------------------- anything at all


def _random_item(rng: random.Random) -> tuple[float, Any]:
    seconds = rng.choice([0, 0.2, 1, 3, 7, 7.999, 8, 8.001, 9, 11, 14.9, 15, 15.1, HANG])
    kinds = [
        "unavailable",
        "rate_limited",
        "quota_exhausted",
        "auth",
        "blocked",
        "malformed",
        "invalid_request",
    ]
    return seconds, rng.choice([GOOD, GOOD, GOOD, JUNK, "Sorry, I can't.", error(rng.choice(kinds))])


async def test_no_combination_of_failures_breaks_the_rules() -> None:
    seen: dict[str, int] = defaultdict(int)
    for seed in range(4000):
        rng = random.Random(seed)
        w = World(
            {m: [_random_item(rng) for _ in range(4)] for m in (LITE, OSS, OLD)},
            quotas={OSS: rng.choice([TIGHT, Quota(10, 8000, 100)])},
        )
        for _ in range(rng.choice([1, 3])):
            w.accepted.clear()
            w.sent.clear()
            w.most_out = w.out
            before, early = w.out, rng.random() < 0.7
            r = await w.read(early=early, budget=rng.choice([1, 2, 4]))
            where = (seed, r.summary())
            assert r.ms <= 15_000, where
            assert len(w.sent) == len(r.attempts) == len(set(w.order)) <= 3, where
            assert sum(a.outcome == "won" for a in r.attempts) == (r.value is not None), where
            assert w.most_out - before <= 2 and not any(a.outcome == "pending" for a in r.attempts), where
            assert not (r.refused and r.value), where
            if r.value is None and not r.refused:  # it gave up only for a reason
                assert len(r.attempts) + len(r.skipped) >= 2 or r.ms == 15_000 or len(w.sent) >= 1, where
            if early is False:
                assert not any(a.early and a.outcome == "lost" for a in r.attempts), where
            seen["won" if r.value else "refused" if r.refused else "none"] += 1
            seen[f"{len(r.attempts)} requests"] += 1
        await w.drain()
        assert w.out == 0 and w.router._early_out == 0
        assert not any(m.probe_out for m in w.health._models.values()), seed
    assert min(seen.values()) > 20, dict(seen)  # every kind of ending was really reached


def test_the_order_for_an_open_question_starts_with_the_model_that_answered() -> None:
    p = Policy((LITE, OSS), OLD)
    assert p.starting_with(None) == (LITE, OSS, OLD) and p.starting_with(OSS) == (OSS, LITE, OLD)
