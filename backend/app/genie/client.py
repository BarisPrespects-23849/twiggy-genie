"""LLMClient: capability check → pacing and budget → provider call → bounded retries → telemetry.

Failures surface as ProviderError with a kind the orchestrator can act on (fall back to another model,
ask the user to retry, or carry on without the model for deterministic turns). Nothing is retried
unless the error is transient, and every retry is paced and counted like a first attempt.

A request may carry a deadline. It is not sent once that has passed or was cancelled, and an answer that
arrives later is counted but raised as `late` or `cancelled`, so nothing downstream can act on it. Only
`late` counts against the model: losing a race says nothing about its health.
"""

import time
from collections.abc import Callable
from typing import Protocol

from app.genie.deadline import Deadline
from app.genie.health import ModelHealth
from app.genie.llm import LLMRequest, LLMResponse, ProviderError
from app.genie.models import validate
from app.genie.pacing import Pacer
from app.genie.telemetry import Telemetry


class Provider(Protocol):
    def generate(self, request: LLMRequest) -> LLMResponse: ...


def _over(deadline: Deadline | None) -> ProviderError | None:
    """Why nobody can use an answer any more, or None. Too slow is too slow, also if it was cancelled then."""
    if deadline is None or not deadline.over:
        return None
    if deadline.expired:
        return ProviderError("late", "the deadline has passed")
    return ProviderError("cancelled", "nobody waits for this answer any more")


class LLMClient:
    def __init__(
        self,
        provider: Provider,
        pacer: Pacer,
        telemetry: Telemetry,
        *,
        max_retries: int = 2,
        backoff: Callable[[int], float] = lambda attempt: 2.0 * 2**attempt,
        health: ModelHealth | None = None,
    ):
        self.health = health or ModelHealth()
        self.provider, self.pacer, self.telemetry = provider, pacer, telemetry
        self.max_retries, self.backoff = max_retries, backoff

    def generate(self, request: LLMRequest, *, purpose: str) -> LLMResponse:
        spec, deadline = validate(request), request.deadline
        for attempt in range(self.max_retries + 1):
            if (over := _over(deadline)) is not None:
                raise over
            waiting = time.perf_counter()
            slot = self.pacer.acquire(spec, request, purpose)
            if (over := _over(deadline)) is not None:  # it ended while this request waited for its slot
                self.pacer.give_back(slot)
                raise over
            paced_ms = (time.perf_counter() - waiting) * 1000
            t0 = time.perf_counter()
            try:
                resp = self.provider.generate(request)
            except ProviderError as err:
                self.telemetry.failed(spec, purpose, attempt, err, (time.perf_counter() - t0) * 1000)
                self.health.failed(spec.id, err)
                if not err.sent:  # nothing reached the provider, so it costs nobody anything
                    self.pacer.give_back(slot)
                if not err.retryable or attempt == self.max_retries:
                    raise
                wait = err.retry_after if err.retry_after is not None else self.backoff(attempt)
                if wait > self.pacer.max_wait_s or (deadline is not None and wait >= deadline.remaining()):
                    raise
                self.pacer.sleep(wait)
                continue
            over = _over(deadline)
            rec = self.telemetry.ok(
                spec, purpose, attempt, resp, paced_ms=paced_ms, unused=over.kind if over else None
            )
            u = resp.usage
            tokens = u.input_tokens + u.output_tokens + u.thinking_tokens
            if over is not None:
                self.health.discarded(spec.id, over, tokens, rec.est_cost_usd_if_paid)
                raise over
            self.health.ok(spec.id, resp.latency_ms, tokens, rec.est_cost_usd_if_paid)
            return resp
        raise AssertionError("unreachable")
