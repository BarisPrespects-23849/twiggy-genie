"""One record per model attempt: no prompt or response text, no keys, only what we need to measure."""

import json
import time
from dataclasses import asdict, dataclass
from pathlib import Path

from app.genie.llm import LLMResponse, ProviderError
from app.genie.models import ModelSpec, estimated_cost_usd


@dataclass(frozen=True)
class CallRecord:
    ts: float
    purpose: str
    model: str
    attempt: int
    outcome: str  # "ok", "late" or an error kind
    latency_ms: float
    input_tokens: int = 0
    output_tokens: int = 0
    thinking_tokens: int = 0
    cached_tokens: int = 0
    est_cost_usd_if_paid: float | None = None
    finish_reason: str | None = None
    http_status: int | None = None
    paced_ms: float = 0.0  # waited for our own quota before sending; not part of latency_ms
    server_ms: float | None = None  # the provider's own processing time, if it reports one


class Telemetry:
    def __init__(self, path: Path | None = None):
        self.path = path
        self.records: list[CallRecord] = []

    def _write(self, rec: CallRecord) -> CallRecord:
        self.records.append(rec)
        if self.path:
            with self.path.open("a") as f:
                f.write(json.dumps(asdict(rec)) + "\n")
        return rec

    def ok(
        self,
        spec: ModelSpec,
        purpose: str,
        attempt: int,
        resp: LLMResponse,
        *,
        paced_ms: float = 0.0,
        late: bool = False,  # answered, and used up tokens, but too late to be used
    ) -> CallRecord:
        u = resp.usage
        cost = estimated_cost_usd(spec, u.input_tokens, u.output_tokens + u.thinking_tokens)
        return self._write(
            CallRecord(
                time.time(),
                purpose,
                spec.id,
                attempt,
                "late" if late else "ok",
                round(resp.latency_ms, 1),
                u.input_tokens,
                u.output_tokens,
                u.thinking_tokens,
                u.cached_tokens,
                cost,
                resp.finish_reason,
                paced_ms=round(paced_ms, 1),
                server_ms=resp.server_ms,
            )
        )

    def failed(
        self, spec: ModelSpec, purpose: str, attempt: int, err: ProviderError, latency_ms: float
    ) -> None:
        self._write(
            CallRecord(
                time.time(), purpose, spec.id, attempt, err.kind, round(latency_ms, 1), http_status=err.status
            )
        )
