"""Facts about a database URL that are safe to print: the host and the TLS mode, never credentials."""

import os

from sqlalchemy.engine import URL, make_url

from app.core.config import to_sqlalchemy_url

LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


def _parse(url: str) -> URL:
    return make_url(to_sqlalchemy_url(url))


def _hosts(url: str) -> list[str]:
    """Every server libpq might use: from the URL, or from its environment variables where the URL is
    silent. `hostaddr` is what it really connects to, whatever `host` says."""
    parsed = _parse(url)

    def given(name: str, variable: str) -> list[str]:
        value = parsed.query.get(name) or os.environ.get(variable) or ()
        return [h for v in ([value] if isinstance(value, str) else value) for h in v.split(",") if h]

    named = given("host", "PGHOST") if parsed.query.get("host") or not parsed.host else parsed.host.split(",")
    if not named:  # a service file may name any server; its contents are not read here
        named = [f"service {s}" for s in given("service", "PGSERVICE")]
    hosts = [h.strip("[]").lower() for h in [*named, *given("hostaddr", "PGHOSTADDR")]]
    return [h for h in hosts if not h.startswith("/")]


def database_host(url: str) -> str | None:
    """The server host, or None for a local Unix socket. Of several, one that is not local."""
    hosts = _hosts(url)
    return next((h for h in hosts if h not in LOCAL_HOSTS), hosts[0] if hosts else None)


def is_local_database(url: str) -> bool:
    return all(h in LOCAL_HOSTS for h in _hosts(url))


def sslmode(url: str) -> str | None:
    value = _parse(url).query.get("sslmode")
    return value if isinstance(value, str) else None
