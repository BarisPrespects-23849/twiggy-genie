# Twiggy API + MCP server. Built by Railway from this directory (service Root Directory: /backend).
# Base images are pinned by digest; dependencies come from uv.lock (--frozen), runtime only (--no-dev).
# The competition dataset is NOT needed here: the app only reads the already-seeded database.

FROM ghcr.io/astral-sh/uv:0.5.26@sha256:a0c0e6aed043f5138957ea89744536eed81f1db633dc9bb3be2b882116060be2 AS uv

FROM python:3.12-slim-bookworm@sha256:632b142d1919e68b62ff253ce73cec78dc0ea7ae7809f096f50e36311ac3d0b2 AS build
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never UV_PROJECT_ENVIRONMENT=/app/.venv
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY alembic.ini ./
COPY alembic ./alembic
COPY app ./app

FROM python:3.12-slim-bookworm@sha256:632b142d1919e68b62ff253ce73cec78dc0ea7ae7809f096f50e36311ac3d0b2
RUN useradd --system --uid 10001 --no-create-home twiggy
WORKDIR /app
COPY --from=build /app /app
ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    APP_ENV=production \
    WEATHER_ENABLED=true
USER 10001
EXPOSE 8000
# Shell form via sh -c so $PORT (injected by Railway) expands; exec keeps uvicorn as PID 1 for signals.
# --proxy-headers: honour X-Forwarded-Proto (https) from the edge. One worker: the rate limiter and the
# MCP session manager are per process; the sync DB work runs in the threadpool.
CMD ["sh", "-c", "exec uvicorn app.main:create_app --factory --host 0.0.0.0 --port \"${PORT:-8000}\" --proxy-headers --forwarded-allow-ips '*' --no-server-header --timeout-graceful-shutdown 20"]
