"""Facts about a database URL that are safe to print: the host and the TLS mode, never credentials."""

from sqlalchemy.engine import URL, make_url

from app.core.config import to_sqlalchemy_url

LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


def _parse(url: str) -> URL:
    return make_url(to_sqlalchemy_url(url))


def database_host(url: str) -> str | None:
    """The server host, or None for a local Unix socket. libpq's `?host=` overrides the URL host."""
    parsed = _parse(url)
    query_host = parsed.query.get("host")
    host = query_host if isinstance(query_host, str) else parsed.host
    if not host or host.startswith("/"):
        return None
    return host.strip("[]").lower()


def is_local_database(url: str) -> bool:
    host = database_host(url)
    return host is None or host in LOCAL_HOSTS


def sslmode(url: str) -> str | None:
    value = _parse(url).query.get("sslmode")
    return value if isinstance(value, str) else None
