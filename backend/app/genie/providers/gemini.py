"""Gemini (and Gemma) through Google's native SDK, google-genai (pinned in pyproject.toml).

- The SDK's own retries are switched off (attempts=1): LLMClient owns retries so every attempt is
  paced and counted.
- Automatic function calling is off: the model proposes calls, Genie's code decides and executes them.
- Function declarations use parameters_json_schema with our compacted schemas.
- Errors become ProviderError kinds; messages are truncated and never contain the key.
"""

import json
import re
import time
from typing import Any

import httpx
from google import genai
from google.genai import errors, types

from app.genie.llm import LLMRequest, LLMResponse, Message, ProviderError, ToolCall, Usage

_MODES = {"auto": types.FunctionCallingConfigMode.AUTO, "any": types.FunctionCallingConfigMode.ANY,
          "none": types.FunctionCallingConfigMode.NONE}  # fmt: skip
_BLOCKED = {"SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST", "SPII", "RECITATION"}


def to_contents(messages: tuple[Message, ...]) -> list[types.Content]:
    out = []
    for m in messages:
        if m.role == "tool":
            part = types.Part.from_function_response(name=m.tool_name or "", response=m.tool_result or {})
            out.append(types.Content(role="user", parts=[part]))
            continue
        parts = [types.Part(text=m.text)] if m.text else []
        for c in m.tool_calls:
            parts.append(
                types.Part(
                    function_call=types.FunctionCall(name=c.name, args=c.args, id=c.id),
                    thought_signature=c.signature,
                )
            )
        out.append(types.Content(role=m.role, parts=parts))
    return out


def to_config(r: LLMRequest, *, timeout_s: float | None = None) -> types.GenerateContentConfig:
    cfg: dict[str, Any] = {
        "max_output_tokens": r.max_output_tokens,
        "automatic_function_calling": types.AutomaticFunctionCallingConfig(disable=True),
    }
    if timeout_s is not None:  # merged over the client's options: the single attempt set there stays
        cfg["http_options"] = types.HttpOptions(timeout=max(int(timeout_s * 1000), 1))
    if r.system:
        cfg["system_instruction"] = r.system
    if r.temperature is not None:
        cfg["temperature"] = r.temperature
    if r.tools:
        decls = [
            types.FunctionDeclaration(
                name=t.name, description=t.description, parameters_json_schema=t.parameters
            )
            for t in r.tools
        ]
        cfg["tools"] = [types.Tool(function_declarations=decls)]
        cfg["tool_config"] = types.ToolConfig(
            function_calling_config=types.FunctionCallingConfig(mode=_MODES[r.tool_mode])
        )
    if r.response_schema is not None:
        cfg["response_mime_type"] = "application/json"
        cfg["response_json_schema"] = r.response_schema
    if r.thinking_level:
        cfg["thinking_config"] = types.ThinkingConfig(thinking_level=r.thinking_level.upper())
    return types.GenerateContentConfig(**cfg)


def _server_ms(resp: types.GenerateContentResponse) -> float | None:
    """Google's own `server-timing` header ("gfet4t7; dur=1234"): its processing time, without the network.
    None when the header or the SDK's copy of the headers is missing."""
    headers = getattr(getattr(resp, "sdk_http_response", None), "headers", None) or {}
    value = next((v for k, v in dict(headers).items() if k.lower() == "server-timing"), "")
    m = re.search(r"\bdur=(\d+(?:\.\d+)?)", str(value))
    return float(m.group(1)) if m else None


def from_response(model: str, resp: types.GenerateContentResponse, latency_ms: float) -> LLMResponse:
    u = resp.usage_metadata
    usage = Usage(
        input_tokens=(u.prompt_token_count or 0) if u else 0,
        output_tokens=(u.candidates_token_count or 0) if u else 0,
        thinking_tokens=(u.thoughts_token_count or 0) if u else 0,
        cached_tokens=(u.cached_content_token_count or 0) if u else 0,
    )
    if not resp.candidates:
        raise ProviderError("blocked", "no candidate returned (prompt blocked?)")
    cand = resp.candidates[0]
    finish = cand.finish_reason.value if cand.finish_reason else None
    if finish in _BLOCKED:
        raise ProviderError("blocked", f"finish_reason={finish}")
    texts, calls = [], []
    for part in cand.content.parts if cand.content and cand.content.parts else []:
        if part.function_call:
            fc = part.function_call
            calls.append(
                ToolCall(
                    name=fc.name or "", args=dict(fc.args or {}), id=fc.id, signature=part.thought_signature
                )
            )
        elif part.text and not part.thought:
            texts.append(part.text)
    return LLMResponse(model=model, text="".join(texts), tool_calls=tuple(calls), usage=usage,
                       finish_reason=finish, latency_ms=latency_ms, server_ms=_server_ms(resp))  # fmt: skip


def _retry_after(details: Any) -> float | None:
    m = re.search(r'"retryDelay":\s*"(\d+(?:\.\d+)?)s"', json.dumps(details, default=str))
    return float(m.group(1)) if m else None


def classify(err: errors.APIError) -> ProviderError:
    text = f"{err.status or ''} {err.message or ''}"[:200]
    code = err.code or 0
    if code == 429:
        per_day = re.search(r"per ?day|PerDay|daily", json.dumps(err.details, default=str), re.I)
        if per_day:
            return ProviderError("quota_exhausted", text, status=code)
        return ProviderError("rate_limited", text, retry_after=_retry_after(err.details), status=code)
    if code in (401, 403):
        return ProviderError("auth", text, status=code)
    if code == 404:
        return ProviderError("capability", f"model not found: {text}", status=code)
    if code >= 500:
        return ProviderError("unavailable", text, status=code)
    return ProviderError("invalid_request", text, status=code)


class GeminiProvider:
    def __init__(self, api_key: str, *, timeout_s: float = 30.0, client: Any = None):
        self._timeout_s = timeout_s
        self._client = client or genai.Client(
            api_key=api_key,
            http_options=types.HttpOptions(
                timeout=int(timeout_s * 1000), retry_options=types.HttpRetryOptions(attempts=1)
            ),
        )

    def generate(self, request: LLMRequest) -> LLMResponse:
        left = None if request.deadline is None else min(self._timeout_s, request.deadline.remaining())
        config = to_config(request, timeout_s=left)
        t0 = time.perf_counter()
        try:
            resp = self._client.models.generate_content(
                model=request.model, contents=to_contents(request.messages), config=config
            )
        except errors.APIError as err:
            raise classify(err) from None
        except (httpx.TimeoutException, httpx.TransportError) as err:
            raise ProviderError("unavailable", type(err).__name__) from None
        return from_response(request.model, resp, (time.perf_counter() - t0) * 1000)
