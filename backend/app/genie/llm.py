"""Provider-neutral request and response types. Nothing here knows about a specific SDK."""

from dataclasses import dataclass, field
from typing import Any, Literal

from app.genie.deadline import Deadline

Role = Literal["user", "model", "tool"]
ToolMode = Literal["auto", "any", "none"]
ErrorKind = Literal[
    "rate_limited",  # per-minute limit: retry after a wait
    "quota_exhausted",  # per-day limit or local budget: do not retry
    "personal_limit",  # this person has used their requests for today: never sent
    "reserved",  # what is left of the model's day is kept for people who have used little: never sent
    "unavailable",  # 5xx, timeouts, network: retry
    "invalid_request",  # 400: a bug on our side, do not retry
    "auth",  # missing or rejected key: do not retry
    "blocked",  # safety block or empty candidate
    "capability",  # the request needs something the model does not support
    "malformed",  # the model's own output is unusable: broken JSON or a tool that was not offered
    "late",  # answered after its deadline: never used
    "cancelled",  # nobody waited any more (another answer won, or the turn ended): never used
]


@dataclass(frozen=True)
class ToolCall:
    name: str
    args: dict[str, Any]
    id: str | None = None
    signature: bytes | None = None  # Gemini thought signature: send it back with the call next turn


@dataclass(frozen=True)
class Message:
    role: Role
    text: str | None = None
    tool_calls: tuple[ToolCall, ...] = ()
    tool_name: str | None = None  # role == "tool": which tool produced tool_result
    tool_result: dict[str, Any] | None = None


@dataclass(frozen=True)
class ToolSpec:
    """A function declaration for the model: compact input schema only, never the output schema."""

    name: str
    description: str
    parameters: dict[str, Any]


@dataclass(frozen=True)
class LLMRequest:
    model: str
    messages: tuple[Message, ...]
    system: str | None = None
    tools: tuple[ToolSpec, ...] = ()
    tool_mode: ToolMode = "auto"
    response_schema: dict[str, Any] | None = None  # structured JSON output
    json_in_prompt: bool = False  # ask for JSON in text (models without structured output)
    thinking_level: str | None = None
    max_output_tokens: int = 1024
    temperature: float | None = None
    deadline: Deadline | None = field(default=None, compare=False, repr=False)  # shared time limit
    max_slot_wait_s: float | None = None  # how long to wait for our own quota; None: the pacer's bound
    user: str | None = None  # whose request it is, for our own count only: never sent to a provider


@dataclass(frozen=True)
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    thinking_tokens: int = 0
    cached_tokens: int = 0


@dataclass(frozen=True)
class RateLimits:
    """What the provider's own headers say about the account, if it sends them."""

    requests_day: int | None = None
    remaining_requests_day: int | None = None
    tokens_minute: int | None = None
    remaining_tokens_minute: int | None = None


@dataclass(frozen=True)
class LLMResponse:
    model: str
    text: str = ""
    tool_calls: tuple[ToolCall, ...] = ()
    usage: Usage = field(default_factory=Usage)
    finish_reason: str | None = None
    latency_ms: float = 0.0
    server_ms: float | None = None  # processing time the provider reports itself, if it does
    limits: RateLimits | None = None


class ProviderError(Exception):
    def __init__(
        self,
        kind: ErrorKind,
        message: str,
        *,
        retry_after: float | None = None,
        status: int | None = None,
        sent: bool = True,  # False: an adapter refused it before anything left this machine
    ):
        super().__init__(f"{kind}: {message}")
        self.kind = kind
        self.retry_after = retry_after
        self.status = status
        self.sent = sent

    @property
    def retryable(self) -> bool:
        return self.kind in ("rate_limited", "unavailable")
