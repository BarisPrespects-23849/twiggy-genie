"""Sends a request to the provider that serves its model. It does not choose the model."""

from collections.abc import Mapping

from app.genie.client import Provider
from app.genie.llm import LLMRequest, LLMResponse, ProviderError
from app.genie.models import spec_for


class ByModel:
    def __init__(self, providers: Mapping[str, Provider]) -> None:
        self.providers = dict(providers)

    def generate(self, request: LLMRequest) -> LLMResponse:
        name = spec_for(request.model).provider
        if name not in self.providers:
            raise ProviderError("capability", f"no {name} provider is configured", sent=False)
        return self.providers[name].generate(request)
