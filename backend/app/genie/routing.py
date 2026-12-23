"""Which model reads a message, for how long, and what happens when it is slow or fails (Phase 4E.4).

One reading may ask several models but accepts exactly one answer, and only one that passes Genie's own
validation. It has one shared time limit. The order is fixed: the first model; after `second_after_s`
without an answer, or at once if it fails, the fallback; the last resort only when nothing else is left.

- At most two requests are out at a time. Where the caller allows no overlap (the turn has already changed
  something), a slow model is given up when the next one is asked.
- A refusal ends the reading. Another model is never asked to get around it.
- Requests that lost are called off. One that was already sent can't be recalled: its answer is counted and
  thrown away in `LLMClient`, and its thread ends with the shared time limit.
- Nothing here can change a cart: a reading has no tools, and the caller acts on the one accepted answer.
"""

import asyncio
import contextlib
import logging
import re
from collections.abc import Awaitable, Callable
from concurrent.futures import Future as ThreadFuture
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from typing import Any

from app.genie.client import LLMClient
from app.genie.deadline import Deadline
from app.genie.extraction import ExtractionError
from app.genie.llm import LLMRequest, LLMResponse, ProviderError

log = logging.getLogger(__name__)

# A refusal in plain text instead of the JSON asked for. Safety refusals must not look like broken output,
# which would send the message to the next model.
_REFUSAL = re.compile(
    r"^\W*(?:i'?m (?:really |very |so )?sorry|sorry|i'?m (?:unable|not able)|"
    r"i (?:can(?:no|')?t|can not|won'?t|must decline|am unable))\b",
    re.I,
)


def is_refusal(text: str) -> bool:
    return bool(_REFUSAL.match(text.replace("’", "'")))


def _declined(future: asyncio.Future[LLMResponse]) -> bool:
    """Whether a finished request came back as a refusal."""
    err = future.exception()
    if err is not None:
        return isinstance(err, ProviderError) and err.kind == "blocked"
    return is_refusal(future.result().text)


@dataclass(frozen=True)
class Policy:
    """The settings are explained in docs/phase-4e4-routing-plan.md."""

    order: tuple[str, ...]  # first model, fallback
    last_resort: str | None = None
    read_deadline_s: float = 15.0
    second_after_s: float = 8.0
    assist_deadline_s: float = 25.0
    assist_step_s: float = (
        12.0  # one request of an open question, so that a slow model leaves time for another
    )
    last_resort_min_s: float = 4.0  # less time than this is not worth another request
    max_early: int = 4  # early second requests at a time, in the whole process
    max_threads: int = 32

    @property
    def models(self) -> tuple[str, ...]:
        return self.order if self.last_resort is None else (*self.order, self.last_resort)

    def starting_with(self, model: str | None) -> tuple[str, ...]:
        """For an open question: the model that has just read the message is the one known to answer."""
        return self.models if model is None else (model, *(m for m in self.models if m != model))


@dataclass
class Attempt:
    model: str
    started_ms: float
    early: bool = False  # sent while another request was still out
    outcome: str = "pending"  # "won", "lost", "too_slow", "timeout", "invalid" or an error kind
    ms: float = 0.0


@dataclass
class Reading[T]:
    value: T | None = None
    attempts: list[Attempt] = field(default_factory=list)
    skipped: dict[str, str] = field(default_factory=dict)  # model -> why it was not asked
    refused: bool = False
    ms: float = 0.0

    @property
    def model(self) -> str | None:
        return next((a.model for a in self.attempts if a.outcome == "won"), None)

    def summary(self) -> dict[str, Any]:
        """For logs and evaluation traces: models, times and reasons. No message, no provider text."""
        return {
            "answered_by": self.model,
            "refused": self.refused,
            "ms": round(self.ms, 1),
            "attempts": [
                {"model": a.model, "at_ms": round(a.started_ms, 1), "ms": round(a.ms, 1), "early": a.early,
                 "outcome": a.outcome}
                for a in self.attempts
            ],
            "skipped": dict(self.skipped),
        }  # fmt: skip


@dataclass
class _Flight:
    attempt: Attempt
    deadline: Deadline
    started: float


Submit = Callable[[LLMRequest, str], "ThreadFuture[LLMResponse]"]


class Router:
    def __init__(self, llm: LLMClient, policy: Policy, *, submit: Submit | None = None) -> None:
        """`submit` starts one request and returns its future; tests replace it to run on a fake clock."""
        self.llm, self.policy = llm, policy
        self._submit = submit or self._in_thread
        # Its own pool: slow providers must never use up the threads that serve the rest of the API.
        self._pool = ThreadPoolExecutor(policy.max_threads, thread_name_prefix="genie-model")
        self._early_out = 0

    def _in_thread(self, request: LLMRequest, purpose: str) -> "ThreadFuture[LLMResponse]":
        return self._pool.submit(self.llm.generate, request, purpose=purpose)

    # ---------------------------------------------------------------- choosing

    def _why_not(self, request: LLMRequest, wait_s: float) -> str | None:
        """Why this model can't be asked now, or None: then its circuit slot is taken, so send or release."""
        try:
            if self.llm.pacer.wait_for(request) > wait_s:
                return "no_free_slot"
        except ProviderError as err:
            return err.kind
        return None if self.llm.health.usable(request.model) else "circuit_open"

    def start(
        self, request: LLMRequest, purpose: str, deadline: Deadline, *, wait_s: float = 0.0
    ) -> "ThreadFuture[LLMResponse] | str":
        """Send a request if its model is in use and has a free slot; otherwise say why not."""
        why = self._why_not(request, wait_s)
        if why is not None:
            return why
        future = self._submit(replace(request, deadline=deadline, max_slot_wait_s=wait_s), purpose)
        # However it ends, also if it never ran: a circuit's test slot is given back.
        future.add_done_callback(lambda _: self.llm.health.release(request.model))
        return future

    # ---------------------------------------------------------------- one reading

    async def read[T](
        self,
        build: Callable[[str], LLMRequest],
        accept: Callable[[str], T],
        *,
        purpose: str,
        budget: int,
        early: bool = True,
        progress: Callable[[], Awaitable[None]] | None = None,
        progress_after_s: float = 5.0,
    ) -> Reading[T]:
        """`accept` validates an answer's text and raises ExtractionError if it is unusable. `budget`: the
        most requests this turn may still send. `early=False` never has two requests out at once.
        `progress` is awaited every `progress_after_s` while there is no answer."""
        p, loop = self.policy, asyncio.get_running_loop()
        now = loop.time
        started, out = now(), Reading[T]()
        end = started + p.read_deadline_s
        waiting = list(p.models)
        flights: dict[asyncio.Future[LLMResponse], _Flight] = {}
        second_at = started + p.second_after_s
        progress_at = started + progress_after_s if progress is not None else float("inf")
        mine_early = 0

        def launch(*, is_early: bool = False, wait_s: float = 0.0) -> bool:
            """Ask the next model that can be asked now."""
            for model in list(waiting):
                if len(out.attempts) >= budget:
                    return False
                if model == p.last_resort and (is_early or end - now() < p.last_resort_min_s):
                    if not is_early:
                        out.skipped[model] = "too_little_time"
                    return False
                deadline = Deadline(end - now(), clock=now)
                sent = self.start(build(model), purpose, deadline, wait_s=wait_s)
                if isinstance(sent, str):
                    out.skipped[model] = sent
                    if not is_early:
                        waiting.remove(model)
                    continue
                waiting.remove(model)
                out.skipped.pop(model, None)
                attempt = Attempt(model, (now() - started) * 1000, early=is_early)
                out.attempts.append(attempt)
                flights[asyncio.wrap_future(sent)] = _Flight(attempt, deadline, now())
                return True
            return False

        try:
            if not launch() and not out.attempts:
                # Every model is out or busy. One whose slot is free within moments is worth the wait.
                waiting = [m for m in p.models if out.skipped.get(m) == "no_free_slot"]
                launch(wait_s=min(self.llm.pacer.max_wait_s, p.read_deadline_s / 2))
            while flights:
                until = min(end, second_at, progress_at)
                await asyncio.wait(
                    flights, timeout=max(until - now(), 0), return_when=asyncio.FIRST_COMPLETED
                )
                # Two answers at once: a refusal counts before a valid answer, whoever was asked first.
                # Otherwise the one asked first counts, whatever order they are reported in.
                for future in sorted((f for f in flights if f.done()), key=lambda f: not _declined(f)):
                    flight = flights.pop(future)
                    flight.attempt.ms = (now() - flight.started) * 1000
                    value = self._judge(future, flight, accept, out)
                    if value is not None:
                        out.value = value
                        return out
                    if out.refused:
                        return out
                if now() >= end:
                    break
                if not flights and not launch():
                    break
                if now() >= second_at:
                    second_at = float("inf")
                    slow = list(flights.items())
                    if not early:
                        if launch(is_early=True):
                            for old, flight in slow:
                                self._call_off(old, flight, "too_slow")
                                flights.pop(old)
                                self.llm.health.overtaken(flight.attempt.model)
                    elif len(slow) == 1 and self._early_out < p.max_early and launch(is_early=True):
                        self._early_out += 1
                        mine_early += 1
                if now() >= progress_at and progress is not None:
                    progress_at = now() + progress_after_s
                    await progress()
            return out
        finally:
            self._early_out -= mine_early
            for future, flight in flights.items():
                self._call_off(future, flight, "lost" if out.value is not None or out.refused else "timeout")
                if out.value is not None and not flight.attempt.early:
                    self.llm.health.overtaken(flight.attempt.model)  # despite its head start
            out.ms = (now() - started) * 1000
            smooth = len(out.attempts) == 1 and out.value is not None
            log.log(logging.INFO if smooth else logging.WARNING, "genie reading: %s", out.summary())

    @staticmethod
    def _call_off(future: asyncio.Future[LLMResponse], flight: _Flight, why: str) -> None:
        flight.deadline.cancel()
        flight.attempt.outcome = why
        flight.attempt.ms = (asyncio.get_running_loop().time() - flight.started) * 1000
        if not future.cancel():  # not sent yet: it never will be. Already answered: nobody reads it
            with contextlib.suppress(Exception):
                future.exception()

    async def ask(
        self,
        request: LLMRequest,
        *,
        purpose: str,
        seconds: float,
        progress: Callable[[], Awaitable[None]] | None = None,
        progress_after_s: float = 5.0,
    ) -> LLMResponse | str:
        """One step of an open question: a single request, or the reason (a str) why it was not sent."""
        now = asyncio.get_running_loop().time
        end, deadline = now() + seconds, Deadline(seconds, clock=now)
        sent = self.start(request, purpose, deadline)
        if isinstance(sent, str):
            return sent
        future = asyncio.wrap_future(sent)
        try:
            while not future.done():
                if now() >= end:
                    raise ProviderError("late", "no answer in the time it had")
                await asyncio.wait({future}, timeout=max(min(progress_after_s, end - now()), 0))
                if not future.done() and now() < end and progress is not None:
                    await progress()
            return future.result()
        finally:
            deadline.cancel()
            future.cancel()

    def _judge[T](
        self,
        future: asyncio.Future[LLMResponse],
        flight: _Flight,
        accept: Callable[[str], T],
        out: Reading[T],
    ) -> T | None:
        attempt, health = flight.attempt, self.llm.health
        try:
            text = future.result().text
        except ProviderError as err:
            attempt.outcome = err.kind
            if err.kind == "malformed":
                health.judged(attempt.model, False)
            out.refused = out.refused or err.kind == "blocked"
            return None
        except Exception as exc:  # noqa: BLE001 - a bug in an adapter must not end the turn
            log.warning("model layer failed: %s", type(exc).__name__)
            attempt.outcome = "error"
            return None
        try:
            value = accept(text)
        except ExtractionError:
            if is_refusal(text):
                attempt.outcome, out.refused = "blocked", True
            else:
                attempt.outcome = "invalid"
                health.judged(attempt.model, False)
            return None
        health.judged(attempt.model, True)
        attempt.outcome = "won"
        return value
