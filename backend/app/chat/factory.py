"""The production Genie for the chat API.

The model is used only when `GENIE_LLM_ENABLED=true` and a key is configured. Otherwise Genie runs
deterministic-only: it reads yes/no, the number of an option, small changes ("make it two", "something
cheaper"), "checkout", "track my order" and "cancel my order". Any new request, also a plain order such as
"one masala dosa please", gets an honest "I can't understand new requests right now". Tests build their own
Genie with a scripted model, so no test can reach a provider through the app.

With `GENIE_FALLBACK_MODEL` and a Groq key, messages are read through `app.genie.routing`: Gemini first, Groq
if Gemini is slow or fails. Without either, Genie uses Gemini alone, as before Phase 4E.4.
"""

import logging
from typing import Any

from app.core.config import Settings
from app.genie.agent import Genie
from app.genie.client import LLMClient
from app.genie.config import GenieSettings, get_genie_settings
from app.genie.llm import ProviderError
from app.genie.models import spec_for
from app.genie.pacing import Ledger, Pacer
from app.genie.providers.dispatch import ByModel
from app.genie.routing import Policy
from app.genie.telemetry import Telemetry

log = logging.getLogger(__name__)


def routing_policy(gs: GenieSettings) -> Policy | None:
    """None: Gemini only. A fallback that can't be used is reported and left out; it never stops the app."""
    fallback = gs.genie_fallback_model.strip()
    if not fallback:
        return None
    try:
        provider = spec_for(fallback).provider
    except ProviderError:
        log.warning("GENIE_FALLBACK_MODEL is not a known model: routing is off")
        return None
    if provider == "groq" and gs.groq_api_key is None:
        log.warning("GENIE_FALLBACK_MODEL needs GROQ_API_KEY: routing is off")
        return None
    last = gs.genie_model_alternative
    return Policy(
        order=tuple(dict.fromkeys((gs.genie_model_primary, fallback))),
        last_resort=None if last in (gs.genie_model_primary, fallback) else last,
        read_deadline_s=gs.genie_read_deadline_s,
        second_after_s=gs.genie_second_after_s,
        assist_deadline_s=gs.genie_assist_deadline_s,
    )


def build_genie(settings: Settings) -> Genie:
    if not settings.genie_llm_enabled:
        return Genie(None, strict_replies=True)
    gs = get_genie_settings()
    if gs.gemini_api_key is None:
        return Genie(None, strict_replies=True)
    from app.genie.providers.gemini import GeminiProvider  # imported only when actually used

    provider: Any = GeminiProvider(gs.gemini_api_key.get_secret_value(), timeout_s=gs.genie_request_timeout_s)
    policy = routing_policy(gs)
    if policy is not None and gs.groq_api_key is not None:
        from app.genie.providers.groq import GroqProvider

        groq = GroqProvider(gs.groq_api_key.get_secret_value(), timeout_s=gs.genie_request_timeout_s)
        provider = ByModel({"google": provider, "groq": groq})
    # max_retries=0: Genie fails over to another model instead of retrying (Phase 4C.1).
    pacer = Pacer(Ledger(None, budget=None), max_wait_s=5.0, quotas=gs.quotas(), shares=gs.shares())
    llm = LLMClient(provider, pacer, Telemetry(keep=1000), max_retries=0)
    return Genie(
        llm,
        models=(gs.genie_model_primary, gs.genie_model_alternative),
        strict_replies=True,
        routing=policy,
        progress_after_s=gs.genie_progress_after_s,
    )
