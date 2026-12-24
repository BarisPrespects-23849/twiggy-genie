"""What each model has been doing lately: availability, latency, tokens and what it would have cost.

It is also the circuit breaker the router asks (`usable`). A model that keeps failing is left out for a
while; then exactly one real request tests it, and only its result lets the others back in. Without routing
(`GENIE_FALLBACK_MODEL` empty) nothing asks, and this only observes. State is per process, which fits our
single worker.
"""

import statistics
import threading
import time
from collections import Counter, deque
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal

from app.genie.llm import ProviderError
from app.genie.models import REGISTRY

State = Literal["closed", "open", "probing"]  # closed: in use; open: left out; probing: one test request
# "late" is a capacity signal too: the model was too slow for the time it had.
CAPACITY = ("unavailable", "rate_limited", "late")


@dataclass
class _Model:
    outcomes: Counter[str] = field(default_factory=Counter)
    latencies_ms: deque[float] = field(default_factory=lambda: deque(maxlen=50))
    tokens: int = 0
    cost_usd: float = 0.0
    in_a_row: int = 0
    unusable_in_a_row: int = 0
    overtaken_in_a_row: int = 0
    failed_tests: int = 0
    open_until: float = 0.0
    tripped: bool = False
    probe_out: bool = False
    used_up: bool = False  # the provider said its daily quota is gone

    def close(self) -> None:
        self.in_a_row, self.overtaken_in_a_row, self.failed_tests = 0, 0, 0
        self.tripped, self.probe_out, self.used_up = False, False, False


class ModelHealth:
    def __init__(
        self,
        *,
        trip_after: int = 2,
        rest_s: float = 60.0,
        max_rest_s: float = 600.0,  # the rest doubles with every failed test request, up to this
        day_s: float = 3600.0,  # after a used-up daily quota or a rejected key: look again in an hour
        unusable_after: int = 3,
        overtaken_after: int = 3,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.trip_after, self.rest_s, self.max_rest_s, self.day_s = trip_after, rest_s, max_rest_s, day_s
        self.unusable_after, self.overtaken_after, self.clock = unusable_after, overtaken_after, clock
        self._models: dict[str, _Model] = {}
        self._lock = threading.Lock()

    def _of(self, model: str) -> _Model:
        return self._models.setdefault(model, _Model())

    def _rest(self, m: _Model, seconds: float) -> None:
        m.tripped, m.open_until = True, max(m.open_until, self.clock() + seconds)

    def _trip(self, m: _Model) -> None:
        m.failed_tests += m.probe_out
        self._rest(m, min(self.rest_s * 2**m.failed_tests, self.max_rest_s))
        m.probe_out = False

    def ok(self, model: str, latency_ms: float, tokens: int, cost_usd: float | None) -> None:
        with self._lock:
            m = self._of(model)
            m.outcomes["ok"] += 1
            m.latencies_ms.append(latency_ms)
            m.tokens += tokens
            m.cost_usd += cost_usd or 0.0
            m.close()

    def failed(self, model: str, err: ProviderError) -> None:
        with self._lock:
            m = self._of(model)
            m.outcomes[err.kind] += 1
            if err.kind in CAPACITY:
                m.in_a_row += 1
                if m.in_a_row >= self.trip_after or m.probe_out:
                    self._trip(m)
                if err.retry_after:  # the provider said when to come back
                    self._rest(m, err.retry_after)
            elif err.kind in ("quota_exhausted", "auth"):
                m.used_up = err.kind == "quota_exhausted"
                self._rest(m, err.retry_after or self.day_s)
                if err.kind == "auth":  # one key serves all models of a provider
                    for other in self._same_provider(model):
                        self._rest(self._of(other), self.day_s)
            elif err.kind not in ("cancelled", "capability"):  # it answered: about the request, not the model
                m.close()
            m.probe_out = False

    @staticmethod
    def _same_provider(model: str) -> list[str]:
        spec = REGISTRY.get(model)
        return [] if spec is None else [k for k, v in REGISTRY.items() if v.provider == spec.provider]

    def discarded(self, model: str, why: ProviderError, tokens: int, cost_usd: float | None) -> None:
        """An answer nobody could use. It used up tokens; only a late one counts against the model."""
        with self._lock:
            m = self._of(model)
            m.tokens += tokens
            m.cost_usd += cost_usd or 0.0
        self.failed(model, why)

    def overtaken(self, model: str) -> None:
        """Another model, asked later, answered first. Once is chance. If it keeps happening, every message
        waits for this model in vain and costs two requests, so it rests like a model that is down."""
        with self._lock:
            m = self._of(model)
            m.overtaken_in_a_row += 1
            if m.overtaken_in_a_row >= self.overtaken_after or m.probe_out:
                m.overtaken_in_a_row = 0
                self._trip(m)

    def judged(self, model: str, valid: bool) -> None:
        """Whether an answer passed Genie's own validation. A model that keeps failing it only costs time."""
        with self._lock:
            m = self._of(model)
            m.unusable_in_a_row = 0 if valid else m.unusable_in_a_row + 1
            if m.unusable_in_a_row >= self.unusable_after:
                m.unusable_in_a_row = 0
                self._rest(m, self.rest_s)

    def state(self, model: str) -> State:
        with self._lock:
            return self._state(self._models.get(model))

    def _state(self, m: _Model | None) -> State:
        if m is None or not m.tripped:
            return "closed"
        return "open" if self.clock() < m.open_until or m.probe_out else "probing"

    def usable(self, model: str) -> bool:
        """Whether to send this model a request now. After its rest, exactly one caller gets True until that
        request is reported back (`ok`, `failed`) or given up (`release`)."""
        with self._lock:
            m = self._models.get(model)
            state = self._state(m)
            if state == "probing" and m is not None:
                m.probe_out = True
            return state != "open"

    def used_up(self, model: str) -> bool:
        """Whether the provider itself said that today's quota is gone. Our own count may not know: it starts
        at zero with every restart."""
        with self._lock:
            m = self._models.get(model)
            return m is not None and m.used_up

    def release(self, model: str) -> None:
        """The test request ended without a verdict: cancelled, or never sent. The next one may try."""
        with self._lock:
            self._of(model).probe_out = False

    def snapshot(self) -> dict[str, dict[str, Any]]:
        with self._lock:
            return {
                name: {
                    "state": self._state(m),
                    "outcomes": dict(m.outcomes),
                    "availability": self._availability(m),
                    "latency_ms_p50": round(statistics.median(m.latencies_ms)) if m.latencies_ms else None,
                    "tokens": m.tokens,
                    "est_cost_usd_if_paid": round(m.cost_usd, 6),
                }
                for name, m in self._models.items()
            }

    @staticmethod
    def _availability(m: _Model) -> float | None:
        judged = sum(m.outcomes.values()) - m.outcomes["cancelled"]
        return round(m.outcomes["ok"] / judged, 3) if judged else None
