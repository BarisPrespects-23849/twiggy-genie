"""Genie settings. Separate from the API's Settings so tools and benchmarks need no database URL."""

from functools import lru_cache

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.core.config import BACKEND_DIR
from app.genie.models import REGISTRY, Quota


class GenieSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=BACKEND_DIR / ".env", extra="ignore")

    # Google AI Studio key (free tier). Never logged: SecretStr, and telemetry records no request bodies.
    gemini_api_key: SecretStr | None = None

    genie_model_primary: str = "gemini-3.5-flash-lite"
    genie_model_alternative: str = "gemini-3.1-flash-lite"
    genie_model_hard: str = "gemini-3.8-flash"  # 20 requests/day: reserved for genuinely hard turns
    genie_model_extraction_fallback: str = "gemma-4-31b-it"

    # Groq (Phase 4E.3). Not used by the app yet: only the provider benchmark reads the key.
    groq_api_key: SecretStr | None = None
    # The account's limits per model, from console.groq.com/settings/limits. The defaults are the free plan's.
    groq_rpm: int = Field(default=10, ge=1)
    groq_rpd: int = Field(default=100, ge=1)
    groq_tpm: int = Field(default=8_000, ge=1)
    groq_tpd: int = Field(default=200_000, ge=1)

    genie_request_timeout_s: float = 30.0
    genie_max_retries: int = 2  # per request, on rate limits and transient errors only
    genie_max_wait_s: float = 65.0  # longest the pacer may wait for a free slot before failing gracefully

    def groq_quotas(self) -> dict[str, Quota]:
        quota = Quota(self.groq_rpm, self.groq_tpm, self.groq_rpd, self.groq_tpd, counts_output=True)
        return {m: quota for m, spec in REGISTRY.items() if spec.provider == "groq"}


@lru_cache
def get_genie_settings() -> GenieSettings:
    return GenieSettings()
