"""Production configuration checks, run by create_app() before anything starts.

Each problem is described by name only: no URL, token or other value is ever echoed, so the message is
safe in deployment logs. (Pydantic validation errors include the raw input, which is why these checks
live here rather than in a Settings validator.)
"""

from app.core.config import Settings
from app.core.dburl import LOCAL_HOSTS, is_local_database, sslmode
from app.core.visitor import MIN_SECRET

SECURE_SSLMODES = frozenset({"require", "verify-ca", "verify-full"})


class ConfigurationError(RuntimeError):
    pass


def _host_only(entry: str) -> str:
    host = entry.strip().lower()
    if host.startswith("["):  # [::1]:*
        return host[1:].split("]", 1)[0]
    return host.rsplit(":", 1)[0] if host.count(":") == 1 else host


def production_problems(settings: Settings) -> list[str]:
    if settings.app_env != "production":
        return []
    problems: list[str] = []
    for name, secret in (
        ("DATABASE_URL", settings.database_url),
        ("DATABASE_URL_DIRECT", settings.database_url_direct),
    ):
        if secret is None:
            continue
        url = secret.get_secret_value()
        if is_local_database(url):
            problems.append(f"{name} points at a local database.")
        elif sslmode(url) not in SECURE_SSLMODES:
            problems.append(f"{name} must set sslmode=require (or verify-ca / verify-full).")
    if not any(_host_only(h) not in LOCAL_HOSTS for h in settings.mcp_allowed_host_list):
        problems.append(
            "No public host is allowed for /mcp: set MCP_ALLOWED_HOSTS to the public hostname "
            "(Railway sets RAILWAY_PUBLIC_DOMAIN, which is added automatically)."
        )
    if "*" in settings.cors_origin_list:
        problems.append("CORS_ORIGINS must list origins explicitly, not '*'.")
    secret = settings.web_proxy_secret
    if secret is not None and secret.get_secret_value() and len(secret.get_secret_value()) < MIN_SECRET:
        problems.append(f"WEB_PROXY_SECRET must have at least {MIN_SECRET} random characters.")
    if settings.allow_remote_database:
        problems.append("ALLOW_REMOTE_DATABASE is a development override; remove it in production.")
    return problems


def check_production(settings: Settings) -> None:
    problems = production_problems(settings)
    if problems:
        raise ConfigurationError("Refusing to start in production:\n- " + "\n- ".join(problems))
