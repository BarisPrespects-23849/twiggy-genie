"""LLMClient: capability check → pacing and budget → provider call → bounded retries → telemetry.

Failures surface as ProviderError with a kind the orchestrator can act on (fall back to another model,
ask the user to retry, or carry on without the model for deterministic turns). Nothing is retried
unless the error is transient, and every retry is paced and counted like a first attempt.
"""

import time
from collections.abc import Callable
from typing import Protocol

from app.genie.llm import LLMRequest, LLMResponse, ProviderError
from app.genie.models import validate
from app.genie.pacing import Pacer
from app.genie.telemetry import Telemetry


class Provider(Protocol):
    def generate(self, request: LLMRequest) -> LLMResponse: ...


class LLMClient:
    def __init__(
        self,
        provider: Provider,
        pacer: Pacer,
        telemetry: Telemetry,
        *,
        max_retries: int = 2,
        backoff: Callable[[int], float] = lambda attempt: 2.0 * 2**attempt,
    ):
        self.provider, self.pacer, self.telemetry = provider, pacer, telemetry
        self.max_retries, self.backoff = max_retries, backoff

    def generate(self, request: LLMRequest, *, purpose: str) -> LLMResponse:
        spec = validate(request)
        for attempt in range(self.max_retries + 1):
            waiting = time.perf_counter()
            self.pacer.acquire(spec, request, purpose)
            paced_ms = (time.perf_counter() - waiting) * 1000
            t0 = time.perf_counter()
            try:
                resp = self.provider.generate(request)
            except ProviderError as err:
                self.telemetry.failed(spec, purpose, attempt, err, (time.perf_counter() - t0) * 1000)
                if not err.retryable or attempt == self.max_retries:
                    raise
                wait = err.retry_after if err.retry_after is not None else self.backoff(attempt)
                if wait > self.pacer.max_wait_s:
                    raise
                self.pacer.sleep(wait)
                continue
            self.telemetry.ok(spec, purpose, attempt, resp, paced_ms=paced_ms)
            return resp
        raise AssertionError("unreachable")
