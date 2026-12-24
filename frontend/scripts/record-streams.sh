#!/bin/sh
# Records src/fixtures/streams/*.json from the real backend, on this machine only: an invented catalogue in a
# throwaway local database, a scripted model, no network. Changes nothing in backend/. Needs local Postgres.
set -eu
cd "$(dirname "$0")/.."
out="$PWD/src/fixtures/streams" here="$PWD/scripts/streams" db=twiggy_streams_tmp
data="$(mktemp -d)"
export DATABASE_URL="postgresql://localhost/$db" DATABASE_URL_DIRECT="postgresql://localhost/$db"
export APP_ENV=development GENIE_LLM_ENABLED=false GENIE_FALLBACK_MODEL=
export GEMINI_API_KEY=
export GROQ_API_KEY=
export AUTH_RATE_LIMIT_PER_MINUTE=100 CHAT_MESSAGES_PER_MINUTE=200 PYTHONDONTWRITEBYTECODE=1
export GENIE_MCP_URL="http://127.0.0.1:8124/mcp" PGHOST=localhost
trap 'dropdb --if-exists "$db"; rm -rf "$data"' EXIT
dropdb --if-exists "$db" 2>/dev/null
createdb "$db"
cd ../backend
PYTHONPATH="$here" .venv/bin/python -c "import catalogue, pathlib, sys; catalogue.write(pathlib.Path(sys.argv[1]))" "$data"
.venv/bin/alembic upgrade head 2>/dev/null
.venv/bin/python -m app.seed --dataset "$data"
mkdir -p "$out"
PYTHONPATH="$PWD" .venv/bin/python "$here/record.py" "$out"
