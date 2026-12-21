"""Deterministic provider for tests and dry runs: no network, no keys, no quota."""

from collections.abc import Callable
from dataclasses import dataclass, field

from app.genie.llm import LLMRequest, LLMResponse, ProviderError, Usage


@dataclass
class ScriptedProvider:
    """Answers from a script: a list consumed in order, or a function of the request.

    Items may be an LLMResponse, a ProviderError (raised) or a str (returned as text). Every request is
    kept in .requests so tests can inspect exactly what would have been sent.
    """

    script: list[LLMResponse | ProviderError | str] | Callable[[LLMRequest], LLMResponse | str] = field(
        default_factory=list
    )
    requests: list[LLMRequest] = field(default_factory=list)

    def generate(self, request: LLMRequest) -> LLMResponse:
        self.requests.append(request)
        item = self.script(request) if callable(self.script) else self.script.pop(0)
        if isinstance(item, ProviderError):
            raise item
        if isinstance(item, str):
            return LLMResponse(
                model=request.model, text=item, usage=Usage(input_tokens=100, output_tokens=20)
            )
        return item
