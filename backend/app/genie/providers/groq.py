"""Groq through its official SDK, `groq` (pinned in pyproject.toml). Docs read 2026-12-22.

- The SDK retries twice by default; `max_retries=0` turns that off, so every attempt is counted.
- Tools are declared, never run: Genie's code decides. Groq's built-in tools (search, code) are not sent.
- Structured output uses strict mode, which needs every field required and closed objects. A field the user
  did not mention is then `null`; nulls are removed here, so all providers return the same shape.
- Reasoning never leaves this module: it is not requested, and dropped if it comes anyway.
- Errors keep only the status and Groq's error code. Its messages can quote the organisation id or the
  model's own output (`failed_generation`).
"""

import contextlib
import json
import logging
import re
import time
from typing import Any

import groq
import httpx

from app.genie.llm import (
    LLMRequest,
    LLMResponse,
    Message,
    ProviderError,
    RateLimits,
    ToolCall,
    Usage,
)
from app.genie.models import output_limit, spec_for

BASE_URL = "https://api.groq.com"  # fixed: an environment variable must not redirect the key
_CHOICE = {"auto": "auto", "any": "required", "none": "none"}
_THINK = re.compile(r"<think>.*?</think>", re.S)


# ---------------------------------------------------------------- request


def strict_schema(node: dict[str, Any], *, optional: bool = False) -> dict[str, Any]:
    """Our compact schema in Groq's strict subset. Number and length bounds are left out, because the docs do
    not list them for strict mode; the answer is checked against them locally (`extraction.parse`)."""
    out: dict[str, Any] = {k: node[k] for k in ("type", "description", "enum") if k in node}
    if node.get("type") == "object":
        needed = set(node.get("required", ()))
        props = node.get("properties", {})
        out["properties"] = {k: strict_schema(v, optional=k not in needed) for k, v in props.items()}
        out["required"] = list(props)
        out["additionalProperties"] = False
    if node.get("type") == "array":
        out["items"] = strict_schema(node["items"])
        return out  # "none" is an empty list
    if not optional:
        return out
    if node.get("type") == "object" or "enum" in node:
        return {"anyOf": [out, {"type": "null"}]}
    return {**out, "type": [node["type"], "null"]}


def to_messages(request: LLMRequest) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = [{"role": "system", "content": request.system}] if request.system else []
    waiting: list[tuple[str, str]] = []  # (tool name, call id) of the calls still without a result
    for n, m in enumerate(request.messages):
        if m.role == "tool":
            out.append(_tool_message(m, waiting))
        elif m.role == "user":
            out.append({"role": "user", "content": m.text or ""})
        else:
            msg: dict[str, Any] = {"role": "assistant", "content": m.text or ""}
            if m.tool_calls:
                ids = [c.id or f"call_{n}_{i}" for i, c in enumerate(m.tool_calls)]
                waiting = [(c.name, i) for c, i in zip(m.tool_calls, ids, strict=True)]
                msg["tool_calls"] = [
                    {
                        "id": i,
                        "type": "function",
                        "function": {"name": c.name, "arguments": json.dumps(c.args)},
                    }
                    for c, i in zip(m.tool_calls, ids, strict=True)
                ]
            out.append(msg)
    return out


def _tool_message(m: Message, waiting: list[tuple[str, str]]) -> dict[str, Any]:
    match = next((w for w in waiting if w[0] == m.tool_name), None)
    if match is None:
        raise ProviderError("invalid_request", f"a result of {m.tool_name} without its call", sent=False)
    waiting.remove(match)
    return {"role": "tool", "tool_call_id": match[1], "content": json.dumps(m.tool_result or {}, default=str)}


def to_params(request: LLMRequest) -> dict[str, Any]:
    spec = spec_for(request.model)
    p: dict[str, Any] = {
        "model": request.model,
        "messages": to_messages(request),
        "max_completion_tokens": output_limit(spec, request),
        "stream": False,
    }
    if request.temperature is not None:
        p["temperature"] = request.temperature
    effort = request.thinking_level or spec.default_thinking
    if effort:
        p["reasoning_effort"] = effort
    if spec.hides_reasoning_with == "include_reasoning":
        p["include_reasoning"] = False
    elif spec.hides_reasoning_with == "reasoning_format":
        p["reasoning_format"] = "hidden"
    if request.tools:
        p["tools"] = [
            {"type": "function",
             "function": {"name": t.name, "description": t.description, "parameters": t.parameters}}
            for t in request.tools
        ]  # fmt: skip
        p["tool_choice"] = _CHOICE[request.tool_mode]
        p["parallel_tool_calls"] = False  # not supported by GPT-OSS; the same for every Groq model
    if request.response_schema is not None:
        p["response_format"] = {
            "type": "json_schema",
            "json_schema": {
                "name": "answer",
                "strict": True,
                "schema": strict_schema(request.response_schema),
            },
        }
    return p


# ---------------------------------------------------------------- response


def _without_nulls(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _without_nulls(v) for k, v in value.items() if v is not None}
    return [_without_nulls(v) for v in value] if isinstance(value, list) else value


def _visible(text: str) -> str:
    text = _THINK.sub("", text)
    if "<think>" in text or "</think>" in text:
        raise ProviderError("malformed", "reasoning mixed into the answer")
    return text.strip()


def _tool_calls(calls: Any, request: LLMRequest) -> tuple[ToolCall, ...]:
    offered = {t.name for t in request.tools}
    out = []
    for c in calls or []:
        try:
            args = json.loads(c.function.arguments or "{}")
        except ValueError:
            raise ProviderError("malformed", "tool arguments are not JSON") from None
        if not isinstance(args, dict) or c.function.name not in offered:
            raise ProviderError("malformed", "a tool that was not offered, or arguments that are no object")
        out.append(ToolCall(name=c.function.name, args=_without_nulls(args), id=c.id))
    return tuple(out)


def _seconds(value: str | None) -> float | None:
    """ "2", "7.66s", "2m59.56s", "120ms" in seconds."""
    if not value:
        return None
    if re.fullmatch(r"\d+(?:\.\d+)?", value):
        return float(value)
    unit = {"ms": 0.001, "s": 1, "m": 60, "h": 3600, "d": 86_400}
    parts = re.findall(r"(\d+(?:\.\d+)?)(ms|s|m|h|d)", value)
    if not parts or "".join(a + b for a, b in parts) != value:
        return None
    return sum(float(n) * unit[u] for n, u in parts)


def rate_limits(headers: Any) -> RateLimits:
    """Groq's headers: "requests" is always per day and "tokens" always per minute."""

    def number(name: str) -> int | None:
        value = str(headers.get(f"x-ratelimit-{name}") or "")
        return int(value) if value.isdigit() else None

    return RateLimits(
        number("limit-requests"), number("remaining-requests"),
        number("limit-tokens"), number("remaining-tokens"),
    )  # fmt: skip


def from_completion(
    request: LLMRequest, done: Any, latency_ms: float, limits: RateLimits | None = None
) -> LLMResponse:
    if not done.choices:
        raise ProviderError("malformed", "no choice in the answer")
    choice, u = done.choices[0], done.usage
    if choice.finish_reason == "content_filter" or getattr(choice.message, "refusal", None):
        raise ProviderError("blocked", "the provider declined to answer")
    text = _visible(choice.message.content or "")
    if request.response_schema is not None:
        # Broken JSON is left as it is: the caller's validation rejects it and reports a malformed answer.
        with contextlib.suppress(ValueError):
            text = json.dumps(_without_nulls(json.loads(text)), ensure_ascii=False)
    details = getattr(u, "completion_tokens_details", None) if u else None
    cached = getattr(u, "prompt_tokens_details", None) if u else None
    thinking = (details.reasoning_tokens or 0) if details else 0
    usage = Usage(
        input_tokens=u.prompt_tokens if u else 0,
        output_tokens=max(u.completion_tokens - thinking, 0) if u else 0,  # Groq counts reasoning in it
        thinking_tokens=thinking,
        cached_tokens=(cached.cached_tokens or 0) if cached else 0,
    )
    total = getattr(u, "total_time", None) if u else None
    return LLMResponse(
        model=request.model, text=text, tool_calls=_tool_calls(choice.message.tool_calls, request),
        usage=usage, finish_reason=choice.finish_reason, latency_ms=latency_ms,
        server_ms=None if total is None else round(total * 1000, 1), limits=limits,
    )  # fmt: skip


# ---------------------------------------------------------------- errors


def classify(err: groq.APIStatusError) -> ProviderError:
    status = err.status_code
    body = err.body if isinstance(err.body, dict) else {}
    detail = body.get("error") if isinstance(body.get("error"), dict) else body
    code = re.sub(r"[^a-z0-9_]", "", str(detail.get("code") or detail.get("type") or "").lower())[:60]
    message = str(detail.get("message") or "")  # read here, never passed on
    said = f"HTTP {status} {code}".strip()

    def error(kind: Any, **more: Any) -> ProviderError:
        return ProviderError(kind, said, status=status, **more)

    if status == 429:
        headers = err.response.headers
        wait = _seconds(headers.get("retry-after"))
        used_up = rate_limits(headers).remaining_requests_day == 0
        if used_up or re.search(r"per day|\b[RT]PD\b", message, re.I):
            return error("quota_exhausted", retry_after=wait)
        return error("rate_limited", retry_after=wait)
    if status == 401:
        return error("auth")
    # The model is unknown, retired, or not enabled for this project.
    if status == 404 or (status in (400, 403) and "model" in code):
        return error("capability")
    if status == 403:
        return error("auth")
    if status == 413:  # larger than the tokens-per-minute limit or the context: waiting does not help
        return error("capability")
    if status in (400, 422) and ("failed_generation" in detail or re.search(r"tool_use|json_validate", code)):
        return error("malformed")  # the model's output, not our request
    if status in (408, 409, 498) or status >= 500:
        return error("unavailable", retry_after=_seconds(err.response.headers.get("retry-after")))
    return error("invalid_request")


class GroqProvider:
    def __init__(self, api_key: str, *, timeout_s: float = 30.0, http_client: httpx.Client | None = None):
        self._timeout_s = timeout_s
        self._client = groq.Groq(
            api_key=api_key, base_url=BASE_URL, max_retries=0, timeout=timeout_s, http_client=http_client
        )
        # At debug level the SDK logs whole requests: GROQ_LOG must not be able to switch that on.
        logging.getLogger("groq").setLevel(logging.WARNING)

    def generate(self, request: LLMRequest) -> LLMResponse:
        params = to_params(request)
        limit = self._timeout_s
        if request.deadline is not None:
            limit = min(limit, request.deadline.remaining())
        t0 = time.perf_counter()
        try:
            raw = self._client.chat.completions.with_raw_response.create(
                **params, timeout=httpx.Timeout(limit, connect=min(limit, 5.0))
            )
            done = raw.parse()
        except groq.APIStatusError as err:
            raise classify(err) from None
        except groq.APIConnectionError as err:  # includes APITimeoutError
            raise ProviderError("unavailable", type(err).__name__) from None
        except (groq.APIError, ValueError) as err:  # a body that is not what the API promises
            raise ProviderError("malformed", type(err).__name__) from None
        latency_ms = (time.perf_counter() - t0) * 1000
        try:
            return from_completion(request, done, latency_ms, rate_limits(raw.headers))
        except (AttributeError, TypeError) as err:  # the SDK does not check the shape of what it parses
            raise ProviderError("malformed", f"unexpected answer shape: {type(err).__name__}") from None
