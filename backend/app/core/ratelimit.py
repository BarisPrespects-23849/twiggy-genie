"""A small in-process sliding-window rate limiter for unauthenticated endpoints.

Trade-off: state lives in one process. That is enough for a single backend instance; with
several instances it would move to Postgres or Redis.
"""

import threading
import time
from collections import defaultdict, deque
from collections.abc import Callable

from fastapi import Request

from app.core.errors import AppError
from app.core.visitor import address_group, signed_visitor


class RateLimiter:
    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()
        self._clock = clock

    def allow(self, key: str, limit: int, window_s: float = 60.0) -> bool:
        now = self._clock()
        with self._lock:
            hits = self._hits[key]
            while hits and hits[0] <= now - window_s:
                hits.popleft()
            if len(hits) >= limit:
                return False
            hits.append(now)
            return True

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


def client_ip(request: Request) -> str:
    """The client address used to key rate limits. Behind a trusted reverse proxy that sets a single
    client-IP header (Railway's edge sets X-Real-IP), that header is used: X-Forwarded-For is not,
    because a client can prepend its own values to it."""
    header = request.app.state.settings.effective_client_ip_header
    if header:
        value = request.headers.get(header, "").strip()
        if value:
            return value[:64]
    return request.client.host if request.client else "unknown"


def visitor_ip(request: Request) -> str:
    """For log-in and sign-up, which people reach through our web server: the visitor's address if that
    server signed it, otherwise the caller's own, exactly as for everybody else."""
    return address_group(signed_visitor(request) or client_ip(request))


def rate_limited(
    bucket: str, setting: str, address: Callable[[Request], str] = client_ip
) -> Callable[[Request], None]:
    def dependency(request: Request) -> None:
        limit = getattr(request.app.state.settings, setting)
        if not request.app.state.rate_limiter.allow(f"{bucket}:{address(request)}", limit):
            raise AppError(429, "RATE_LIMITED", "Too many requests. Try again in a minute.")

    return dependency
