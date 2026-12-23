"""Quota-aware pacing and a hard request budget.

Every attempt (including retries) is written to a ledger before it is sent. The ledger can live in a
file, so a budget such as "at most 30 model requests" survives restarts and crashes. Per model it keeps
requests/minute, tokens/minute and requests/day under the account's quotas by waiting (up to a bound)
or refusing; it never sends a request it expects to be rejected for quota.

Requests/day is approximated as a rolling 24 hours (Google resets at midnight Pacific), which is
stricter, never looser. Tokens are estimated from request size before sending (chars / 3). Where a quota may
count the answer too (`counts_output`), its longest possible length is reserved as well.

Checking and reserving a slot is one step, so requests sent at the same time cannot exceed a quota together.
Whatever was sent keeps its slot, also if nobody used the answer.
"""

import json
import os
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass
from pathlib import Path

from app.genie.llm import LLMRequest, ProviderError
from app.genie.models import ModelSpec, Quota, output_limit, spec_for


@dataclass(frozen=True)
class Attempt:
    ts: float
    model: str
    purpose: str
    est_tokens: int


class Ledger:
    def __init__(self, path: Path | None = None, budget: int | None = None):
        self.path = path
        self.budget = budget
        self._lock = threading.Lock()
        self.attempts: list[Attempt] = []
        if path and path.exists():
            self.attempts = [Attempt(**a) for a in json.loads(path.read_text())["attempts"]]

    def count(self) -> int:
        return len(self.attempts)

    def remaining(self) -> int | None:
        return None if self.budget is None else max(self.budget - self.count(), 0)

    def record(self, attempt: Attempt) -> None:
        with self._lock:
            if self.budget is not None and self.count() >= self.budget:
                raise ProviderError("quota_exhausted", f"local request budget of {self.budget} is used up")
            if self.path is None and self.budget is None:  # nothing looks further back than a day
                self.attempts = [a for a in self.attempts if a.ts > attempt.ts - 86_400]
            self.attempts.append(attempt)
            self._save()

    def remove(self, attempt: Attempt) -> None:
        """A reserved request that was never sent."""
        with self._lock:
            self.attempts = [a for a in self.attempts if a is not attempt]
            self._save()

    def _save(self) -> None:
        if self.path:
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps({"attempts": [asdict(a) for a in self.attempts]}, indent=1))
            os.replace(tmp, self.path)


def estimate_tokens(request: LLMRequest) -> int:
    size = len(request.system or "")
    for m in request.messages:
        size += (
            len(m.text or "")
            + len(json.dumps(m.tool_result or {}))
            + sum(len(json.dumps(c.args)) for c in m.tool_calls)
        )
    for t in request.tools:
        size += len(t.name) + len(t.description) + len(json.dumps(t.parameters, separators=(",", ":")))
    if request.response_schema:
        size += len(json.dumps(request.response_schema, separators=(",", ":")))
    return size // 3 + 1


class Pacer:
    def __init__(
        self,
        ledger: Ledger,
        *,
        clock: Callable[[], float] = time.time,
        sleep: Callable[[float], None] = time.sleep,
        max_wait_s: float = 65.0,
        quotas: Mapping[str, Quota] | None = None,  # per model, instead of the registry's
    ):
        self.quotas = dict(quotas or {})
        self.ledger, self.clock, self.sleep, self.max_wait_s = ledger, clock, sleep, max_wait_s
        self._lock = threading.Lock()

    def _estimate(self, spec: ModelSpec, request: LLMRequest) -> int:
        room = output_limit(spec, request) if self.quotas.get(spec.id, spec.quota).counts_output else 0
        return estimate_tokens(request) + room

    def wait_for(self, request: LLMRequest) -> float:
        """Seconds until this request would have a slot (0: now). Reserves nothing. Raises if it never will
        today."""
        spec = spec_for(request.model)
        with self._lock:
            return self.wait_needed(spec, self._estimate(spec, request))

    def wait_needed(self, spec: ModelSpec, est_tokens: int) -> float:
        now, quota = self.clock(), self.quotas.get(spec.id, spec.quota)
        mine = sorted((a for a in self.ledger.attempts if a.model == spec.id), key=lambda a: a.ts)
        today = [a for a in mine if a.ts > now - 86_400]
        if len(today) >= quota.rpd:
            raise ProviderError("quota_exhausted", f"{spec.id}: requests/day quota of {quota.rpd} reached")
        if quota.tpd is not None and sum(a.est_tokens for a in today) + est_tokens > quota.tpd:
            raise ProviderError("quota_exhausted", f"{spec.id}: tokens/day quota of {quota.tpd} reached")
        if est_tokens > quota.tpm:
            raise ProviderError(
                "capability", f"{spec.id}: request (~{est_tokens} tokens) exceeds tokens/minute quota"
            )
        minute = [a for a in mine if a.ts > now - 60]
        waits = [0.0]
        if len(minute) >= quota.rpm:
            waits.append(minute[-quota.rpm].ts + 60 - now)
        used, budget = sum(a.est_tokens for a in minute), quota.tpm - est_tokens
        for a in minute:  # tokens free up as old attempts leave the window
            if used <= budget:
                break
            waits.append(a.ts + 60 - now)
            used -= a.est_tokens
        if minute:
            waits.append(minute[-1].ts - now)  # a request already waiting for its slot goes first
        return max(waits)

    def acquire(self, spec: ModelSpec, request: LLMRequest, purpose: str) -> Attempt:
        """Reserve a slot, then wait until it starts. Raises if that is further away than allowed."""
        est = self._estimate(spec, request)
        bound = self.max_wait_s if request.max_slot_wait_s is None else request.max_slot_wait_s
        with self._lock:
            wait = self.wait_needed(spec, est)
            if request.deadline is not None and wait >= request.deadline.remaining():
                raise ProviderError(
                    "rate_limited", f"{spec.id}: no slot before the deadline", retry_after=wait
                )
            if wait > bound:
                raise ProviderError(
                    "rate_limited", f"{spec.id}: next slot in {wait:.0f}s, above the {bound:.0f}s bound"
                )
            slot = Attempt(ts=self.clock() + wait, model=spec.id, purpose=purpose, est_tokens=est)
            self.ledger.record(slot)
        if wait > 0:
            self.sleep(wait)
        return slot

    def give_back(self, slot: Attempt) -> None:
        """The request was called off before it was sent."""
        self.ledger.remove(slot)
