"""Quota-aware pacing and a hard request budget.

Every attempt (including retries) is written to a ledger before it is sent. The ledger can live in a
file, so a budget such as "at most 30 model requests" survives restarts and crashes. Per model it keeps
requests/minute, tokens/minute and requests/day under the account's quotas by waiting (up to a bound)
or refusing; it never sends a request it expects to be rejected for quota.

A day starts when the provider says it does (`Quota.resets`), otherwise it is the last 24 hours. Tokens are
estimated from the request's size before sending (chars / 3). Where a quota may count the answer too
(`counts_output`), its longest possible length is reserved as well.

Checking and reserving a slot is one step, so requests sent at the same time cannot exceed a quota together.
Whatever was sent keeps its slot, also if nobody used the answer. What never left this machine gives it back.

`Shares` divides the daily limits between the people who use Genie: a most per person, and a part of every
model's day that is kept for people who have used little so far. It is checked in the same step. The chat app
keeps the ledger in memory, so a restart starts all counts at zero; the providers' own limits then still
hold (docs/model-budget.md).
"""

import json
import os
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from app.genie.llm import LLMRequest, ProviderError
from app.genie.models import GOOGLE_DAY, ModelSpec, Quota, output_limit, spec_for

DAY_S = 86_400
KEEP_S = 25 * 3600  # the longest calendar day there is: the one on which the clocks go back


@dataclass(frozen=True)
class Attempt:
    ts: float
    model: str
    purpose: str
    est_tokens: int
    user: str | None = None


@dataclass(frozen=True)
class Shares:
    """How the people who use Genie share the account's daily limits. A person's day starts with Google's,
    because the first model is one of theirs."""

    per_user: int | None = 150  # requests a day, all models together; None: no limit
    reserve: float = 0.30  # the last part of each model's day ...
    light_below: int = 30  # ... is only for people who have used fewer requests than this today


def day_start(now: float, resets: str | None) -> float:
    if resets is None:
        return now - DAY_S
    local = datetime.fromtimestamp(now, ZoneInfo(resets))
    return local.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()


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
                self.attempts = [a for a in self.attempts if a.ts > attempt.ts - KEEP_S]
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
        shares: Shares | None = None,  # None: requests are not divided between people
    ):
        self.shares = shares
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
            return self._wait(spec, self._estimate(spec, request), request.user)

    def _wait(self, spec: ModelSpec, est_tokens: int, user: str | None) -> float:
        """The personal limit, then the model's own limits, then the part of them that is kept for others."""
        s = self.shares
        if s is None or user is None:
            return self.wait_needed(spec, est_tokens)
        now = self.clock()
        start = day_start(now, GOOGLE_DAY)
        used = sum(a.user == user and a.ts >= start for a in self.ledger.attempts)
        if s.per_user is not None and used >= s.per_user:
            raise ProviderError("personal_limit", f"this person has used {s.per_user} requests today")
        wait = self.wait_needed(spec, est_tokens)
        if used >= s.light_below:
            quota = self.quotas.get(spec.id, spec.quota)
            today = self._today(spec, quota, now)
            tokens = sum(a.est_tokens for a in today) + est_tokens
            if len(today) >= quota.rpd - round(quota.rpd * s.reserve) or (
                quota.tpd is not None and tokens > quota.tpd - round(quota.tpd * s.reserve)
            ):
                raise ProviderError("reserved", f"{spec.id}: the rest of today is for people who used less")
        return wait

    def _today(self, spec: ModelSpec, quota: Quota, now: float) -> list[Attempt]:
        start = day_start(now, quota.resets)
        return [a for a in self.ledger.attempts if a.model == spec.id and a.ts >= start]

    def next_day(self) -> float:
        """When a person's requests, and Google's, start again."""
        zone = ZoneInfo(GOOGLE_DAY)
        midnight = datetime.fromtimestamp(day_start(self.clock(), GOOGLE_DAY), zone)
        return (midnight + timedelta(days=1)).timestamp()

    def wait_needed(self, spec: ModelSpec, est_tokens: int) -> float:
        now, quota = self.clock(), self.quotas.get(spec.id, spec.quota)
        mine = sorted((a for a in self.ledger.attempts if a.model == spec.id), key=lambda a: a.ts)
        today = self._today(spec, quota, now)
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
            wait = self._wait(spec, est, request.user)
            if request.deadline is not None and wait >= request.deadline.remaining():
                raise ProviderError(
                    "rate_limited", f"{spec.id}: no slot before the deadline", retry_after=wait
                )
            if wait > bound:
                raise ProviderError(
                    "rate_limited", f"{spec.id}: next slot in {wait:.0f}s, above the {bound:.0f}s bound"
                )
            slot = Attempt(self.clock() + wait, spec.id, purpose, est, request.user)
            self.ledger.record(slot)
        if wait > 0:
            self.sleep(wait)
        return slot

    def give_back(self, slot: Attempt) -> None:
        """The request was called off before it was sent."""
        self.ledger.remove(slot)
