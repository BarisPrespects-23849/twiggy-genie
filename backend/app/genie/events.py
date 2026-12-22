"""Frontend-ready events for one Genie turn.

Each event has a type the UI can switch on, a one-sentence `summary` a person can read, and `data` for
richer rendering (tool chips, the cart panel, the preview card, order status). Phase 4D streams them as
Server-Sent Events (`Event.sse()`); Phase 4C collects them per turn.

Secrets never leave through events: confirmation ids, acknowledge tokens and bearer tokens are replaced
before an event is stored or sent, whatever the caller passed. Model reasoning is never included (the
provider drops thought parts; only tool calls, results and Genie's own text become events).
"""

import inspect
import json
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Literal

EventType = Literal[
    "turn_started",
    "activity",
    "safety",
    "clarification",
    "tool_call",
    "tool_result",
    "options",
    "cart",
    "preview",
    "confirmation_request",
    "approval_request",
    "order_status",
    "notice",
    "error",
    "message",
    "turn_finished",
]

HIDDEN = "[hidden]"
SECRET_KEYS = frozenset({"confirmation_id", "acknowledge", "acknowledge_token", "token", "authorization"})
_SECRET_VALUE = re.compile(r"\b(?:cnf|ack|tg)_[A-Za-z0-9_\-]{6,}")


def redact(value: Any) -> Any:
    """A copy with every secret replaced: by key, and by value wherever a token-shaped string appears."""
    if isinstance(value, dict):
        return {k: (HIDDEN if str(k).lower() in SECRET_KEYS else redact(v)) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [redact(v) for v in value]
    if isinstance(value, str):
        return _SECRET_VALUE.sub(HIDDEN, value)
    return value


@dataclass(frozen=True)
class Event:
    seq: int
    type: EventType
    summary: str
    data: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {"seq": self.seq, "type": self.type, "summary": self.summary, "data": self.data}

    def sse(self) -> str:
        """One Server-Sent Event frame (Phase 4D)."""
        body = json.dumps(self.to_dict(), ensure_ascii=False, separators=(",", ":"))
        return f"id: {self.seq}\nevent: {self.type}\ndata: {body}\n\n"


Sink = Callable[[Event], Awaitable[None] | None]


class Emitter:
    """Collects a turn's events and forwards each one to an optional sink (an SSE stream in 4D)."""

    def __init__(self, sink: Sink | None = None):
        self.events: list[Event] = []
        self._sink = sink

    async def emit(self, type_: EventType, summary: str, **data: Any) -> Event:
        event = Event(len(self.events) + 1, type_, redact(summary), redact(data))
        self.events.append(event)
        if self._sink is not None:
            result = self._sink(event)
            if inspect.isawaitable(result):
                await result
        return event
