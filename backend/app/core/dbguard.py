"""Fail-closed guard against pointing a development app at a remote database by accident.

`backend/.env` holds the Neon URL (migrations and the smoke test need it), so a bare
`uvicorn app.main:create_app --factory` on a laptop would serve, and write to, Neon. In development
and test, create_app() therefore refuses any non-local database unless ALLOW_REMOTE_DATABASE=true is
set for that run. Production (APP_ENV=production) is where a remote database is expected.

The error names only the host, never the URL, so it is safe to print.
"""

from sqlalchemy.engine import make_url

from app.core.config import Settings, to_sqlalchemy_url

LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


class RemoteDatabaseRefused(RuntimeError):
    pass


def database_host(url: str) -> str | None:
    """The server host, or None for a local Unix socket. libpq's `?host=` overrides the URL host."""
    parsed = make_url(to_sqlalchemy_url(url))
    query_host = parsed.query.get("host")
    host = query_host if isinstance(query_host, str) else parsed.host
    if not host or host.startswith("/"):
        return None
    return host.strip("[]").lower()


def is_local_database(url: str) -> bool:
    host = database_host(url)
    return host is None or host in LOCAL_HOSTS


def check_database_target(settings: Settings) -> None:
    if settings.app_env == "production" or settings.allow_remote_database:
        return
    url = settings.database_url.get_secret_value()
    if is_local_database(url):
        return
    raise RemoteDatabaseRefused(
        f"APP_ENV={settings.app_env} refuses the remote database host {database_host(url)!r}. "
        "Point DATABASE_URL at local Postgres (e.g. DATABASE_URL=postgresql://localhost/twiggy_dev), "
        "or set ALLOW_REMOTE_DATABASE=true for this one run if a remote target is intended."
    )
