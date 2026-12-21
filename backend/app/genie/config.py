"""Genie settings. Separate from the API's Settings so tools and benchmarks need no database URL."""

from functools import lru_cache

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.core.config import BACKEND_DIR


class GenieSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=BACKEND_DIR / ".env", extra="ignore")

    # Google AI Studio key (free tier). Never logged: SecretStr, and telemetry records no request bodies.
    gemini_api_key: SecretStr | None = None

    genie_model_primary: str = "gemini-3.5-flash-lite"
    genie_model_alternative: str = "gemini-3.1-flash-lite"
    genie_model_hard: str = "gemini-3.8-flash"  # 20 requests/day: reserved for genuinely hard turns
    genie_model_extraction_fallback: str = "gemma-4-31b-it"

    genie_request_timeout_s: float = 30.0
    genie_max_retries: int = 2  # per request, on rate limits and transient errors only
    genie_max_wait_s: float = 65.0  # longest the pacer may wait for a free slot before failing gracefully


@lru_cache
def get_genie_settings() -> GenieSettings:
    return GenieSettings()
