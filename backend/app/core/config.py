"""Application settings, read from environment variables (and backend/.env when present)."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[2]
REPO_ROOT = BACKEND_DIR.parent


def to_sqlalchemy_url(url: str) -> str:
    """Accept the URL exactly as Neon shows it (postgresql://...?sslmode=require) and select psycopg 3."""
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix) :]
    return url


class Settings(BaseSettings):
    # hide_input_in_errors: a missing or malformed setting must not print the other ones, secrets included.
    model_config = SettingsConfigDict(
        env_file=BACKEND_DIR / ".env", extra="ignore", hide_input_in_errors=True
    )

    app_env: Literal["development", "test", "production"] = "development"

    # Neon: DATABASE_URL is the pooled connection string (host contains "-pooler") used by the app.
    # DATABASE_URL_DIRECT is the direct (non-pooled) string, used for migrations when set.
    # SecretStr keeps the embedded password out of repr()/str()/model_dump() and so out of logs.
    database_url: SecretStr
    database_url_direct: SecretStr | None = None
    # Outside production, create_app() refuses a non-local DATABASE_URL unless this is set for the run
    # (app/core/dbguard.py). Use it only for deliberate remote runs such as the Neon smoke test.
    allow_remote_database: bool = False

    dataset_dir: Path = REPO_ROOT / "twiggy_genie_v1"

    session_token_ttl_hours: int = 24 * 7
    eval_token_ttl_hours: int = 24 * 7
    mcp_token_ttl_days: int = 90

    eval_token_enabled: bool = True
    auth_rate_limit_per_minute: int = 20
    eval_token_rate_limit_per_minute: int = 120

    cors_origins: str = "http://localhost:3000"

    # Restaurants' is_open flag is authoritative. When this is on, open_hours (India time) are enforced
    # too. Off by default: enforcing them would make results depend on the time a test runs.
    enforce_opening_hours: bool = False
    # Genie chat (Phase 4D). The model is used only when explicitly enabled: tests and local runs never
    # reach a provider by accident, even with GEMINI_API_KEY in backend/.env.
    genie_llm_enabled: bool = False
    chat_messages_per_minute: int = 20
    # Weather for open suggestions (app/chat/weather.py). Off unless enabled, so no test or local run asks
    # anybody; the production image enables it.
    weather_enabled: bool = False
    # Genie reaches /mcp in-process; this URL only names the path and a Host the allowlist accepts.
    genie_mcp_url: str = "http://127.0.0.1:8000/mcp"

    # Order lifecycle speed. 1.0 = real time (delivery at the quoted ETA); 60 = a 30-minute delivery takes
    # 30 seconds, for demos. Each order stores the speed it was placed with, so changing this never moves
    # existing orders.
    sim_speed: float = Field(default=1.0, gt=0, le=3600)

    # MCP endpoint (/mcp). The SDK rejects any request whose Host header is not listed (DNS-rebinding
    # protection), so a deployment must add its public hostname,
    # e.g. "api.example.com,api.example.com:*".
    mcp_allowed_hosts: str = "127.0.0.1:*,localhost:*,[::1]:*"
    mcp_allowed_origins: str = "http://127.0.0.1:*,http://localhost:*,http://[::1]:*"

    # Set by Railway to the service's generated hostname (e.g. twiggy.up.railway.app). When present it
    # is added to the MCP Host allowlist, so the default domain works without extra configuration.
    railway_public_domain: str | None = None

    # The header that carries the real client IP from a trusted reverse proxy, used to key rate limits.
    # Unset: the socket peer address. On Railway (RAILWAY_PUBLIC_DOMAIN set) it defaults to X-Real-IP,
    # the header Railway's edge documents for the client's IP.
    client_ip_header: str | None = None

    # Shared with the web app's server (its TWIGGY_PROXY_SECRET), which signs the visitor's address with it
    # for log-in and sign-up (app/core/visitor.py). Unset: no such address is ever believed.
    web_proxy_secret: SecretStr | None = None

    # "fast" lowers Argon2 cost so the test suite stays quick. Refused in production.
    password_hash_profile: Literal["default", "fast"] = "default"  # noqa: S105 - a mode name, not a secret

    @model_validator(mode="after")
    def _production_guards(self) -> "Settings":
        if self.app_env == "production" and self.password_hash_profile != "default":  # noqa: S105
            raise ValueError("PASSWORD_HASH_PROFILE=fast is not allowed in production")
        return self

    @property
    def sqlalchemy_url(self) -> str:
        return to_sqlalchemy_url(self.database_url.get_secret_value())

    @property
    def migration_url(self) -> str:
        return to_sqlalchemy_url((self.database_url_direct or self.database_url).get_secret_value())

    @property
    def mcp_allowed_host_list(self) -> list[str]:
        hosts = [h.strip() for h in self.mcp_allowed_hosts.split(",") if h.strip()]
        if self.railway_public_domain:
            domain = self.railway_public_domain.strip().lower()
            hosts += [domain, f"{domain}:*"]
        return list(dict.fromkeys(hosts))

    @property
    def effective_client_ip_header(self) -> str | None:
        if self.client_ip_header:
            return self.client_ip_header
        return "X-Real-IP" if self.railway_public_domain else None

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def mcp_allowed_origin_list(self) -> list[str]:
        return [o.strip() for o in self.mcp_allowed_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]  # values come from the environment
