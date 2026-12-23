"""What routing costs, measured without any provider (Phase 4E.4).

    uv run python -m scripts.bench_routing

1. Overhead: one reading through the router against one direct call, with a model that answers at once.
2. Requests and waiting times: the answer times Gemini really had in our live runs (read from the raw reports
   if they are present; they stay private), replayed on a virtual clock with and without routing.
"""

import asyncio
import json
import logging
import random
import statistics
import time
from collections.abc import Iterator
from concurrent.futures import Future as ThreadFuture
from pathlib import Path
from typing import Any

from app.core.config import REPO_ROOT
from app.genie.client import LLMClient
from app.genie.deadline import Deadline
from app.genie.extraction import Context, build_request, parse
from app.genie.health import ModelHealth
from app.genie.llm import LLMRequest, LLMResponse, ProviderError
from app.genie.pacing import Ledger, Pacer
from app.genie.providers.mock import ScriptedProvider
from app.genie.routing import Policy, Router
from app.genie.telemetry import Telemetry

GEMINI, LAST, GROQ = "gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "openai/gpt-oss-120b"
ANSWER = '{"intent": "order_food", "language": "en"}'
CTX = Context(diet="veg", allergens=(), city="Pune", budget=500)
POLICY = Policy((GEMINI, GROQ), LAST)


def build(model: str) -> LLMRequest:
    return build_request(model, "one masala dosa please", CTX, structured=True)


def percentile(xs: list[float], p: float) -> float:
    return sorted(xs)[min(int(len(xs) * p), len(xs) - 1)]


class Free(Pacer):
    def wait_needed(self, spec: Any, est_tokens: int) -> float:
        return 0.0


async def overhead(n: int = 1000) -> None:
    client = LLMClient(
        ScriptedProvider(lambda r: ANSWER), Free(Ledger(None, 10**6)), Telemetry(), max_retries=0
    )
    router = Router(client, POLICY)
    direct, routed = [], []
    for _ in range(n):
        t0 = time.perf_counter()
        parse((await asyncio.to_thread(client.generate, build(GEMINI), purpose="b")).text)
        direct.append((time.perf_counter() - t0) * 1000)
        t0 = time.perf_counter()
        assert (await router.read(build, parse, purpose="b", budget=4)).value is not None
        routed.append((time.perf_counter() - t0) * 1000)
    for name, xs in (("direct call", direct), ("through the router", routed)):
        print(f"  {name:20} p50 {statistics.median(xs):.2f} ms   p95 {percentile(xs, 0.95):.2f} ms")


class VirtualLoop(asyncio.SelectorEventLoop):
    """Time jumps to the next timer whenever nothing else is ready."""

    _virtual = 0.0

    def time(self) -> float:
        return self._virtual

    def _run_once(self) -> None:
        if not self._ready and self._scheduled:  # type: ignore[attr-defined]
            self._virtual = max(self._virtual, self._scheduled[0]._when)  # type: ignore[attr-defined]
        super()._run_once()  # type: ignore[misc]


Outcome = tuple[float, bool]  # seconds, answered


def _requests(report: Path, model: str) -> Iterator[Outcome]:
    def walk(node: Any) -> Iterator[Outcome]:
        if isinstance(node, dict):
            if node.get("model") == model and node.get("latency_ms") and node.get("sent", True):
                yield node["latency_ms"] / 1000, node.get("outcome") in ("ok", "timed_out")
            for v in node.values():
                yield from walk(v)
        elif isinstance(node, list):
            for v in node:
                yield from walk(v)

    yield from walk(json.loads(report.read_text()))


def recorded() -> tuple[list[Outcome], list[float]]:
    """How long Gemini and GPT-OSS 120B took in the live runs."""
    results = REPO_ROOT / "evals" / "results"
    gemini = [x for p in sorted(results.glob("*-phase4e-run?.json")) for x in _requests(p, GEMINI)]
    groq = [x for p in results.glob("*-phase4e3-bench-live.json") for x in _requests(p, GROQ)]
    return gemini, [seconds for seconds, answered in groq if answered]


class Replay:
    """The router's view of a client whose requests take the recorded times."""

    def __init__(self, gemini: list[Outcome], groq: list[float], outage: bool) -> None:
        loop = asyncio.get_running_loop()
        self.loop, self.rng = loop, random.Random(7)  # noqa: S311
        self.gemini, self.groq, self.outage = gemini, groq, outage
        self.health = ModelHealth(clock=loop.time)
        self.pacer = Pacer(Ledger(None, None), clock=loop.time, sleep=lambda s: None, max_wait_s=5.0)
        self.sent = {GEMINI: 0, GROQ: 0, LAST: 0}

    def submit(self, request: LLMRequest, purpose: str) -> "ThreadFuture[LLMResponse]":
        from app.genie.models import spec_for

        future: ThreadFuture[LLMResponse] = ThreadFuture()
        self.pacer.acquire(spec_for(request.model), request, purpose)
        self.sent[request.model] += 1
        seconds, answered = (self.rng.choice(self.groq), True)
        if request.model != GROQ:
            seconds, answered = (0.5, False) if self.outage else self.rng.choice(self.gemini)
        deadline: Deadline = request.deadline  # type: ignore[assignment]
        limit = deadline.remaining()
        future.set_running_or_notify_cancel()

        def arrive() -> None:
            if not answered or seconds >= limit:
                err = ProviderError("unavailable", "x")
                self.health.failed(request.model, err)
                future.set_exception(err)
            else:
                if not deadline.over:
                    self.health.ok(request.model, seconds * 1000, 0, None)
                future.set_result(LLMResponse(request.model, ANSWER))

        self.loop.call_later(min(seconds, limit), arrive)
        return future


async def replay(gemini: list[Outcome], groq: list[float], every_s: float, outage: bool) -> str:
    world = Replay(gemini, groq, outage)
    router = Router(world, POLICY, submit=world.submit)  # type: ignore[arg-type]
    n, waits, unread = 90, [], 0

    async def one(at: float) -> None:
        nonlocal unread
        await asyncio.sleep(at)
        reading = await router.read(build, parse, purpose="b", budget=4)
        waits.append(reading.ms / 1000)
        unread += reading.value is None

    await asyncio.gather(*(one(i * every_s) for i in range(n)))
    sent = world.sent
    return row(waits, sum(sent.values()) / n, sent[GROQ] / n, unread / n)


def row(waits: list[float], requests: float, groq: float, unread: float) -> str:
    return (
        f"p50 {statistics.median(waits):4.1f} s   p95 {percentile(waits, 0.95):4.1f} s"
        f"   max {max(waits):4.1f} s"
        f"   requests/message {requests:.2f} (Groq {groq:.2f})   unread {unread:.1%}"
    )


def without(gemini: list[Outcome], n: int = 5000) -> str:
    """Today: two Gemini models one after the other, up to 20 s each."""
    rng, waits, unread, requests = random.Random(7), [], 0, 0  # noqa: S311
    for _ in range(n):
        total, ok = 0.0, False
        for _model in range(2):
            seconds, answered = rng.choice(gemini)
            requests += 1
            total += min(seconds, 20.0)
            if answered and seconds < 20:
                ok = True
                break
        waits.append(total)
        unread += not ok
    return row(waits, requests / n, 0, unread / n)


def main() -> None:
    logging.disable(logging.WARNING)  # one line per reading that was not smooth
    print("Overhead of one reading (no provider, real threads)")
    asyncio.run(overhead())
    gemini, groq = recorded()
    if not gemini or not groq:
        print("The raw live reports are not here (they are private), so the replay is skipped.")
        return
    slow = sum(s > 8 for s, _ in gemini) / len(gemini)
    failed = sum(not ok for _, ok in gemini) / len(gemini)
    print(f"\nReplay of {len(gemini)} recorded Gemini requests ({slow:.0%} over 8 s, {failed:.0%} failed)")
    print(f"and {len(groq)} recorded Groq requests (longest {max(groq):.1f} s)")
    print(f"  Gemini only               {without(gemini)}")
    for name, every, outage in (
        ("routed, 6 a minute", 10, False),
        ("routed, 12 a minute", 5, False),
        ("Gemini down, 2 a minute", 30, True),
        ("Gemini down, 6 a minute", 10, True),
    ):
        with asyncio.Runner(loop_factory=VirtualLoop) as runner:
            print(f"  {name:24}  {runner.run(replay(gemini, groq, every, outage))}")


if __name__ == "__main__":
    main()
