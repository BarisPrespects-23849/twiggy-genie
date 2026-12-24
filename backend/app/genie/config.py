"""Genie settings. Separate from the API's Settings so tools and benchmarks need no database URL."""

from dataclasses import replace
from functools import lru_cache

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.core.config import BACKEND_DIR
from app.genie.models import REGISTRY, Quota
from app.genie.pacing import Shares


class ModelLimits(BaseModel):
    """The account's limits for one model. What is left out keeps its default."""

    model_config = ConfigDict(extra="forbid")

    rpm: int | None = Field(default=None, ge=1)
    tpm: int | None = Field(default=None, ge=1)
    rpd: int | None = Field(default=None, ge=1)
    tpd: int | None = Field(default=None, ge=1)


class GenieSettings(BaseSettings):
    # hide_input_in_errors: a missing or malformed setting must not print the other ones, secrets included.
    model_config = SettingsConfigDict(
        env_file=BACKEND_DIR / ".env", extra="ignore", hide_input_in_errors=True
    )

    # Google AI Studio key (free tier). Never logged: SecretStr, and telemetry records no request bodies.
    gemini_api_key: SecretStr | None = None

    genie_model_primary: str = "gemini-3.5-flash-lite"
    genie_model_alternative: str = "gemini-3.1-flash-lite"
    genie_model_hard: str = "gemini-3.8-flash"  # 20 requests/day: reserved for genuinely hard turns
    genie_model_extraction_fallback: str = "gemma-4-31b-it"

    # Routing (Phase 4E.4). Empty: Gemini only, one model after the other. To turn it on, name the fallback
    # (openai/gpt-oss-120b) and set GROQ_API_KEY. `genie_model_alternative` is then the last resort.
    genie_fallback_model: str = ""
    # Seconds: a whole reading; when to ask the fallback too; a whole open question; "still working" notices
    # (these also without routing).
    genie_read_deadline_s: float = Field(default=15.0, ge=5, le=60)
    genie_second_after_s: float = Field(default=8.0, ge=1, le=60)
    genie_assist_deadline_s: float = Field(default=25.0, ge=5, le=80)
    genie_progress_after_s: float = Field(default=5.0, ge=1, le=60)

    # Groq. The app calls it only if a fallback model is set (above).
    groq_api_key: SecretStr | None = None
    # The account's limits per model, from console.groq.com/settings/limits. The defaults are the free plan's.
    groq_rpm: int = Field(default=10, ge=1)
    groq_rpd: int = Field(default=100, ge=1)
    groq_tpm: int = Field(default=8_000, ge=1)
    groq_tpd: int = Field(default=200_000, ge=1)

    # Any model's limits, as JSON: {"gemini-3.5-flash-lite": {"rpd": 400}}. They win over the ones above.
    genie_model_limits: dict[str, ModelLimits] = Field(default_factory=dict)

    # Sharing the daily limits between the people who use Genie (`Shares` in pacing.py). Only requests that
    # were really sent to a model count; everything else in the product is outside of this.
    genie_user_daily_requests: int = Field(default=150, ge=0)  # 0: no personal limit
    genie_reserve_share: float = Field(default=0.30, ge=0, le=0.9)  # of each model's day; 0: no reserve
    genie_reserve_for_below: int = Field(default=30, ge=1)  # who may use the reserve: requests used today

    genie_request_timeout_s: float = 30.0
    genie_max_retries: int = 2  # per request, on rate limits and transient errors only
    genie_max_wait_s: float = 65.0  # longest the pacer may wait for a free slot before failing gracefully

    def groq_quotas(self) -> dict[str, Quota]:
        quota = Quota(self.groq_rpm, self.groq_tpm, self.groq_rpd, self.groq_tpd, counts_output=True)
        return {m: quota for m, spec in REGISTRY.items() if spec.provider == "groq"}

    @field_validator("genie_model_limits")
    @classmethod
    def _known_models(cls, limits: dict[str, ModelLimits]) -> dict[str, ModelLimits]:
        if not limits.keys() <= REGISTRY.keys():  # a typing mistake must not leave a limit unnoticed
            raise ValueError("names a model Genie does not know; known: " + ", ".join(sorted(REGISTRY)))
        return limits

    def quotas(self) -> dict[str, Quota]:
        """Every model's limits: the account's as configured, otherwise the registry's."""
        out = {m: spec.quota for m, spec in REGISTRY.items()} | self.groq_quotas()
        for model, limits in self.genie_model_limits.items():
            out[model] = replace(out[model], **limits.model_dump(exclude_none=True))
        return out

    def shares(self) -> Shares:
        return Shares(
            self.genie_user_daily_requests or None, self.genie_reserve_share, self.genie_reserve_for_below
        )


@lru_cache
def get_genie_settings() -> GenieSettings:
    return GenieSettings()
