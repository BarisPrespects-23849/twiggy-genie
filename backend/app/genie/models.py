"""What each candidate model can do, what it may cost if paid, and the quotas it runs under.

Capabilities come from Google's model pages (aistudio.google.com/docs/models/<id>, and
gemma.ai/deployment/gemini-api/ for Gemma), read 2026-12-21. Quotas are ACCOUNT-SPECIFIC: the free-tier
values the team read in Google AI Studio for this project on 2026-12-21; Google publishes none for these
models and says limits are not guaranteed. Prices are the paid Standard tier, used only to report what a
run would have cost; we run on the free tier.

Groq models: console.groq.com/docs (model, reasoning, structured-outputs, rate-limits), read 2026-12-22. The
quotas are the free-plan values the team read in its Groq dashboard, the same as on Groq's rate-limit page.
They can be overridden (GROQ_RPM, ...), because they belong to the account, not to the model.
"""

from dataclasses import dataclass

from app.genie.llm import LLMRequest, ProviderError


@dataclass(frozen=True)
class Quota:
    rpm: int
    tpm: int
    rpd: int
    tpd: int | None = None  # tokens per day
    counts_output: bool = False  # reserve room for the longest possible answer in the token limits
    # The time zone at whose midnight the daily limits start again. None: a rolling 24 hours, which is
    # stricter than any fixed time and right where the provider does not say.
    resets: str | None = None


@dataclass(frozen=True)
class Price:
    input_per_m: float
    output_per_m: float  # thinking tokens are billed as output
    source: str  # "verbatim" or "summary": how the number was read from the pricing page


@dataclass(frozen=True)
class ModelSpec:
    id: str
    function_calling: bool
    structured_output: bool  # response_json_schema
    system_instruction: bool
    thinking_levels: frozenset[str]  # levels the model accepts; empty = never send thinking config
    input_token_limit: int
    output_token_limit: int
    quota: Quota
    price: Price | None
    notes: str = ""
    # Gemini 3 rejects (HTTP 400) a function call in the history without the signature its own response
    # carried. Measured in benchmark run 2: a hand-written prior call cost two requests.
    requires_thought_signatures: bool = False
    provider: str = "google"  # which adapter in app/genie/providers serves it
    default_thinking: str | None = None  # sent when the request names no level
    # Reasoning is counted inside the output limit, so a reasoning model needs this much more room.
    thinking_room: int = 0
    hides_reasoning_with: str | None = None  # the Groq parameter that keeps reasoning out of the answer


# "Requests per day (RPD) quotas reset at midnight Pacific time" (aistudio.google.com/docs/rate-limits, read
# 2026-12-24). Each Gemini model has a quota of its own. Groq documents no time, so its day is rolling.
GOOGLE_DAY = "America/Los_Angeles"
_GROQ_QUOTA = Quota(rpm=10, tpm=8_000, rpd=100, tpd=200_000, counts_output=True)
_GPT_OSS = {
    "function_calling": True,
    "structured_output": True,
    "system_instruction": True,
    "thinking_levels": frozenset({"low", "medium", "high"}),
    "input_token_limit": 131_072,
    "output_token_limit": 65_536,
    "quota": _GROQ_QUOTA,
    "provider": "groq",
    "default_thinking": "low",
    "thinking_room": 400,
    "hides_reasoning_with": "include_reasoning",
}
_FLASH_LIMITS = {"input_token_limit": 1_048_576, "output_token_limit": 65_536}

REGISTRY: dict[str, ModelSpec] = {
    spec.id: spec
    for spec in [
        ModelSpec(
            "gemini-3.5-flash-lite",
            True,
            True,
            True,
            frozenset(),
            **_FLASH_LIMITS,
            quota=Quota(rpm=15, tpm=250_000, rpd=500, resets=GOOGLE_DAY),
            price=Price(0.30, 2.50, "summary"),
            notes="Thinking supported; levels not documented, so none are sent.",
            requires_thought_signatures=True,
        ),
        ModelSpec(
            "gemini-3.1-flash-lite",
            True,
            True,
            True,
            frozenset(),
            **_FLASH_LIMITS,
            quota=Quota(rpm=15, tpm=250_000, rpd=500, resets=GOOGLE_DAY),
            price=Price(0.25, 1.50, "summary"),
            notes="Thinking supported; levels not documented, so none are sent.",
            requires_thought_signatures=True,
        ),
        ModelSpec(
            "gemini-3.8-flash",
            True,
            True,
            True,
            frozenset({"low", "medium", "high"}),
            **_FLASH_LIMITS,
            quota=Quota(rpm=5, tpm=250_000, rpd=20, resets=GOOGLE_DAY),
            price=Price(0.75, 3.75, "verbatim"),
            notes="'minimal' thinking returns an error. Price doubles on 2027-01-01.",
            requires_thought_signatures=True,
        ),
        ModelSpec(
            "gemini-3.6-flash",
            True,
            True,
            True,
            frozenset(),
            **_FLASH_LIMITS,
            quota=Quota(rpm=5, tpm=250_000, rpd=20, resets=GOOGLE_DAY),
            price=Price(0.75, 3.75, "verbatim"),
            requires_thought_signatures=True,
        ),
        ModelSpec(
            "gemma-4-31b-it",
            True,
            False,
            True,
            frozenset({"minimal", "high"}),
            input_token_limit=256_000,
            output_token_limit=8_192,
            quota=Quota(rpm=30, tpm=16_000, rpd=14_400, resets=GOOGLE_DAY),
            price=None,
            notes=(
                "Structured output is not documented for Gemma on the Gemini API, so JSON is requested "
                "in the prompt and validated here. 256K context is from the model card; the API output "
                "limit is not published (8,192 is our own cap). Thinking: minimal = off, high = on."
            ),
        ),
        ModelSpec("openai/gpt-oss-120b", **_GPT_OSS, price=Price(0.33, 0.71, "verbatim")),
        ModelSpec("openai/gpt-oss-20b", **_GPT_OSS, price=Price(0.17, 0.36, "verbatim")),
        ModelSpec(
            "qwen/qwen3.8-27b",
            True,
            True,
            True,
            frozenset({"none", "low", "medium", "high"}),
            input_token_limit=131_072,
            output_token_limit=16_384,
            quota=_GROQ_QUOTA,
            price=Price(0.80, 4.00, "verbatim"),
            notes=(
                "Preview: Groq says not for production, may be withdrawn at short notice. Strict structured "
                "output: listed as supported on the docs page, but left out of its comparison table."
            ),
            provider="groq",
            default_thinking="none",
            hides_reasoning_with="reasoning_format",
        ),
    ]
}


class CapabilityError(ProviderError):
    def __init__(self, message: str):
        super().__init__("capability", message)


def spec_for(model: str) -> ModelSpec:
    try:
        return REGISTRY[model]
    except KeyError:
        raise CapabilityError(f"model {model!r} is not in the registry; add its capabilities first") from None


def validate(request: LLMRequest) -> ModelSpec:
    """Refuse a request the model cannot serve, before spending a request on it."""
    spec = spec_for(request.model)
    if request.tools and not spec.function_calling:
        raise CapabilityError(f"{spec.id} does not support function calling")
    if request.response_schema is not None and not spec.structured_output:
        raise CapabilityError(f"{spec.id} has no documented structured output; use json_in_prompt")
    if request.response_schema is not None and request.tools:
        raise CapabilityError("structured output and tools in one request are not used by Genie")
    if request.system and not spec.system_instruction:
        raise CapabilityError(f"{spec.id} does not accept a system instruction")
    if request.thinking_level is not None and request.thinking_level not in spec.thinking_levels:
        raise CapabilityError(f"{spec.id} does not accept thinking level {request.thinking_level!r}")
    if request.max_output_tokens > spec.output_token_limit:
        raise CapabilityError(f"max_output_tokens above {spec.id}'s limit")
    if spec.requires_thought_signatures and any(
        c.signature is None for m in request.messages if m.role == "model" for c in m.tool_calls
    ):
        raise CapabilityError(
            f"{spec.id} needs the thought signature of every earlier function call; replay the model's "
            "own call, never a hand-written one"
        )
    return spec


def output_limit(spec: ModelSpec, request: LLMRequest) -> int:
    """The most tokens the model may write: the answer, plus room to think if it does."""
    thinks = (request.thinking_level or spec.default_thinking) != "none"
    room = spec.thinking_room if thinks else 0
    return min(request.max_output_tokens + room, spec.output_token_limit)


def estimated_cost_usd(spec: ModelSpec, input_tokens: int, output_tokens: int) -> float | None:
    """What these tokens would cost on the paid tier (None when Google publishes no price)."""
    if spec.price is None:
        return None
    return (input_tokens * spec.price.input_per_m + output_tokens * spec.price.output_per_m) / 1_000_000
