"""One time limit shared by everything that serves the same request, and a way to call it off.

A provider call runs in a worker thread that can't be killed. So a deadline does two things: it bounds how
long the call may take (providers use `remaining()` as their timeout), and it marks an answer that arrives
too late, or that nobody waits for any more, as unusable. `LLMClient` checks it before sending and again
before returning, so such an answer never reaches the code that calls tools.

The two reasons are kept apart, because only one says something about the model: `expired` means it was too
slow, `cancelled` that the turn ended or another model answered first.
"""

import threading
import time
from collections.abc import Callable


class Deadline:
    def __init__(self, seconds: float, *, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._ends = clock() + seconds
        self._cancelled = threading.Event()

    def remaining(self) -> float:
        return 0.0 if self._cancelled.is_set() else max(self._ends - self._clock(), 0.0)

    @property
    def expired(self) -> bool:
        return self._clock() >= self._ends

    @property
    def cancelled(self) -> bool:
        return self._cancelled.is_set()

    @property
    def over(self) -> bool:
        return self.remaining() <= 0

    def cancel(self) -> None:
        """Nobody waits any more: the turn ended, or another answer won. Cannot be undone."""
        self._cancelled.set()
