"""What each model has been doing lately: availability, latency, tokens and what it would have cost.

This is the memory a circuit breaker needs. It only observes: nothing consults `usable()` to choose a model
yet (automatic routing is Phase 4E.4). State is per process, which fits our single worker.
"""

import statistics
import threading
import time
from collections import Counter, deque
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal

from app.genie.llm import ProviderError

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
    open_until: float = 0.0
    tripped: bool = False
    probe_out: bool = False


class ModelHealth:
    def __init__(
        self,
        *,
        trip_after: int = 2,
        rest_s: float = 60.0,
        day_s: float = 3600.0,  # after a used-up daily quota or a rejected key: look again in an hour
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.trip_after, self.rest_s, self.day_s, self.clock = trip_after, rest_s, day_s, clock
        self._models: dict[str, _Model] = {}
        self._lock = threading.Lock()

    def ok(self, model: str, latency_ms: float, tokens: int, cost_usd: float | None) -> None:
        with self._lock:
            m = self._models.setdefault(model, _Model())
            m.outcomes["ok"] += 1
            m.latencies_ms.append(latency_ms)
            m.tokens += tokens
            m.cost_usd += cost_usd or 0.0
            m.in_a_row, m.tripped, m.probe_out = 0, False, False

    def failed(self, model: str, err: ProviderError) -> None:
        with self._lock:
            m = self._models.setdefault(model, _Model())
            m.outcomes[err.kind] += 1
            rest = 0.0
            if err.kind in CAPACITY:
                m.in_a_row += 1
                if m.in_a_row >= self.trip_after or m.probe_out:
                    rest = self.rest_s
                rest = max(rest, err.retry_after or 0.0)  # the provider said when to come back
            elif err.kind in ("quota_exhausted", "auth"):
                rest = err.retry_after or self.day_s
            m.probe_out = False  # any other failure is about the request, not about the model being up
            if rest:
                m.tripped, m.open_until = True, self.clock() + rest

    def state(self, model: str) -> State:
        with self._lock:
            return self._state(self._models.get(model))

    def _state(self, m: _Model | None) -> State:
        if m is None or not m.tripped:
            return "closed"
        return "open" if self.clock() < m.open_until or m.probe_out else "probing"

    def usable(self, model: str) -> bool:
        """Whether to send this model a request now. After its rest, exactly one caller gets True until that
        request is reported back."""
        with self._lock:
            m = self._models.get(model)
            state = self._state(m)
            if state == "probing" and m is not None:
                m.probe_out = True
            return state != "open"

    def snapshot(self) -> dict[str, dict[str, Any]]:
        with self._lock:
            return {
                name: {
                    "state": self._state(m),
                    "outcomes": dict(m.outcomes),
                    "availability": round(m.outcomes["ok"] / sum(m.outcomes.values()), 3),
                    "latency_ms_p50": round(statistics.median(m.latencies_ms)) if m.latencies_ms else None,
                    "tokens": m.tokens,
                    "est_cost_usd_if_paid": round(m.cost_usd, 6),
                }
                for name, m in self._models.items()
            }
