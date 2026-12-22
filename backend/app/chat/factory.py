"""The production Genie for the chat API.

The model is used only when `GENIE_LLM_ENABLED=true` and a key is configured. Otherwise Genie runs
deterministic-only: plain orders it can parse, yes/no, numbers, "make it two", track and cancel work, and
open requests get an honest "I can't understand new requests right now". Tests build their own Genie
with a scripted model, so no test can reach a provider through the app.
"""

from app.core.config import Settings
from app.genie.agent import Genie
from app.genie.client import LLMClient
from app.genie.config import get_genie_settings
from app.genie.pacing import Ledger, Pacer
from app.genie.telemetry import Telemetry


def build_genie(settings: Settings) -> Genie:
    if not settings.genie_llm_enabled:
        return Genie(None, strict_replies=True)
    gs = get_genie_settings()
    if gs.gemini_api_key is None:
        return Genie(None, strict_replies=True)
    from app.genie.providers.gemini import GeminiProvider  # imported only when actually used

    provider = GeminiProvider(gs.gemini_api_key.get_secret_value(), timeout_s=gs.genie_request_timeout_s)
    # max_retries=0: Genie fails over to the second model instead of retrying (Phase 4C.1).
    llm = LLMClient(provider, Pacer(Ledger(None, budget=None), max_wait_s=5.0), Telemetry(), max_retries=0)
    return Genie(llm, models=(gs.genie_model_primary, gs.genie_model_alternative), strict_replies=True)
