"""Everything that keeps a live run inside its limits. Fail closed: a check that cannot be made is a stop.

- `CAP`: at most 120 additional provider requests for Phase 4E, in a file that survives restarts. The count
  is written before a request is sent; retries, failures and fallbacks all count. One process at a time.
- `Pace`: waits between turns, never inside one, so Genie's latency is measured without the waiting.
- `EvalClient`: the only path to the provider. It stops the run for good on authentication, billing or
  invalid-request errors and on a daily quota, and pauses it after repeated capacity errors.
"""

import fcntl
import json
import re
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.genie.client import LLMClient, Provider
from app.genie.llm import LLMRequest, LLMResponse, ProviderError
from app.genie.pacing import Ledger, Pacer
from app.genie.telemetry import Telemetry

CAP = 120
MAX_PER_TURN = 4  # Genie's own limit on provider requests per turn, fallbacks included
CAPACITY_KINDS = ("unavailable", "rate_limited")
FATAL_KINDS = ("auth", "invalid_request", "capability")
MONEY = re.compile(r"billing|payment|credit|prepay|invoice|spend(?:ing)? cap|api[ _]?key", re.I)


class UnsafeRun(RuntimeError):
    pass


class LockedLedger:
    """The persistent request count, held by one process. A missing file is accepted only while no live
    run has started: deleting it would otherwise reset the cap."""

    def __init__(self, path: Path, budget: int, *, expected: int, cap: int = CAP) -> None:
        if not 0 < budget <= cap:
            raise UnsafeRun(f"the budget must be between 1 and the approved cap of {cap}")
        path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = path.with_suffix(".lock").open("w")
        try:
            fcntl.flock(self._lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise UnsafeRun("another evaluation process holds the request ledger") from None
        try:
            self.ledger = Ledger(path, budget=budget)
        except (ValueError, KeyError, TypeError) as exc:
            raise UnsafeRun(
                f"the request ledger is unreadable ({type(exc).__name__}); not guessing"
            ) from None
        if self.ledger.count() < expected:
            raise UnsafeRun(
                f"the ledger shows {self.ledger.count()} requests but earlier runs recorded {expected}"
            )

    def close(self) -> None:
        self._lock.close()


@dataclass
class Pace:
    """Before each turn: at least `min_interval_s` since the last request, and room for a whole turn
    (`MAX_PER_TURN`) inside the requests-per-minute limit, counted across all models together."""

    ledger: Ledger
    rpm: int
    min_interval_s: float
    clock: Callable[[], float] = time.time

    def __post_init__(self) -> None:
        if self.rpm < MAX_PER_TURN:
            raise UnsafeRun(f"--rpm must be at least {MAX_PER_TURN}: one turn may need that many requests")

    def wait_s(self) -> float:
        now, sent = self.clock(), [a.ts for a in self.ledger.attempts]
        waits = [0.0]
        if sent:
            waits.append(sent[-1] + self.min_interval_s - now)
        keep = self.rpm - MAX_PER_TURN  # requests that may still be inside the minute when the turn starts
        recent = [t for t in sent if t > now - 60]
        if len(recent) > keep:
            waits.append(recent[len(recent) - keep - 1] + 60 - now)
        return max(waits)


class CapOnly(Pacer):
    """Dry runs: the request cap still applies, per-minute quotas do not (a script answers instantly)."""

    def wait_needed(self, spec: Any, est_tokens: int) -> float:
        return 0.0


class EvalClient(LLMClient):
    def __init__(
        self,
        provider: Provider,
        ledger: Ledger,
        telemetry: Telemetry,
        *,
        pause_after: int = 5,
        paced: bool = True,
        answer_within_s: float = 20.0,  # Genie stops waiting then: a later answer is not one it used
    ) -> None:
        pacer = Pacer(ledger, max_wait_s=0.0) if paced else CapOnly(ledger, max_wait_s=0.0)
        super().__init__(provider, pacer, telemetry, max_retries=0)
        self.label = "setup"  # "<scenario>:<turn>", set by the harness; turns never overlap
        self.calls: list[dict[str, Any]] = []  # one entry per attempt, in the order they were made
        self.traces: list[dict[str, Any]] = []  # what Genie read and decided, one per turn
        self.in_flight = 0
        self.stop: str | None = None  # why the run must not send anything more
        self.fatal = False  # True: do not resume without a person looking at it
        self.pause_after, self._capacity = pause_after, 0
        self.answer_within_s = answer_within_s

    def generate(self, request: LLMRequest, *, purpose: str) -> LLMResponse:
        label = self.label  # fixed now: a request that outlives its turn still belongs to that turn
        if self.stop:
            raise ProviderError("auth", "the evaluation run has stopped")  # "auth": Genie tries no fallback
        entry: dict[str, Any] = {"label": label, "model": request.model, "outcome": "error", "sent": True}
        self.calls.append(entry)
        self.in_flight += 1
        before, t0 = self.telemetry.latest(), time.perf_counter()
        try:
            resp = super().generate(request, purpose=f"4e:{label}:{purpose}")
        except ProviderError as err:
            sent = self.telemetry.latest() is not before
            entry.update(outcome=err.kind, sent=sent, http_status=err.status)
            if (
                err.kind in ("late", "cancelled") and sent
            ):  # it did answer and used tokens, but Genie had stopped waiting
                entry.update(outcome="timed_out", **self._used())
            self._judge(err, sent=sent)
            raise
        except Exception as exc:
            self.stop, self.fatal = f"unexpected {type(exc).__name__} in the model layer", True
            raise
        else:
            self._capacity = 0
            entry.update(outcome="ok", **self._used())
            if time.perf_counter() - t0 > self.answer_within_s:
                entry["outcome"] = "timed_out"
            return resp
        finally:
            entry["latency_ms"] = round((time.perf_counter() - t0) * 1000, 1)
            self.in_flight -= 1

    def _used(self) -> dict[str, Any]:
        r = self.telemetry.latest()
        assert r is not None
        return {
            "input_tokens": r.input_tokens, "output_tokens": r.output_tokens + r.thinking_tokens,
            "est_cost_usd": r.est_cost_usd_if_paid, "paced_ms": r.paced_ms, "server_ms": r.server_ms,
        }  # fmt: skip

    def on_trace(self, conversation_id: str, trace: dict[str, Any]) -> None:
        """Genie's `trace` hook. Turns never overlap, so the harness takes the latest after each turn."""
        self.traces.append(trace)

    def _judge(self, err: ProviderError, *, sent: bool) -> None:
        if err.kind == "cancelled":
            return
        if not sent:
            self.stop, self.fatal = f"local limit reached before sending: {err.kind}", False
        elif MONEY.search(str(err)) or err.kind in FATAL_KINDS:
            # The message is not repeated here: only its class. It may quote request details.
            topic = "billing or key" if MONEY.search(str(err)) else err.kind
            self.stop, self.fatal = f"provider error ({topic}, HTTP {err.status})", True
        elif err.kind == "quota_exhausted":
            self.stop = "the provider reports the daily quota is used up"
        elif err.kind in CAPACITY_KINDS:
            self._capacity += 1
            if self._capacity >= self.pause_after:
                self.stop = f"{self._capacity} capacity errors in a row"

    def of(self, label: str) -> list[dict[str, Any]]:
        return [{k: v for k, v in c.items() if k != "label"} for c in self.calls if c["label"] == label]


def block_network() -> None:
    """Dry runs: any connection from Python that is not to this machine raises. Permanent per process."""

    def hook(event: str, args: tuple[Any, ...]) -> None:
        if event == "socket.connect" and isinstance(args[1], tuple):
            host = str(args[1][0])
            if host not in ("127.0.0.1", "::1", "localhost"):
                raise UnsafeRun(f"a dry run tried to reach {host}")

    sys.addaudithook(hook)


def sent_in_last_day(paths: list[Path], now: float) -> dict[str, int]:
    """Requests per model in the last 24 hours over every ledger (benchmark and evaluation)."""
    out: dict[str, int] = {}
    for p in paths:
        if p.exists():
            for a in json.loads(p.read_text())["attempts"]:
                if a["ts"] > now - 86_400:
                    out[a["model"]] = out.get(a["model"], 0) + 1
    return out
