import logging

from alembic.config import Config
from alembic.script import ScriptDirectory
from fastapi import APIRouter, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.api.deps import DB
from app.core.config import BACKEND_DIR
from app.core.errors import AppError
from app.models import ChatRestriction, City, Dish, Restaurant

log = logging.getLogger(__name__)
router = APIRouter(tags=["meta"])


@router.get("/health")
def health(db: DB) -> dict[str, str]:
    try:
        db.execute(text("SELECT 1"))
    except Exception as exc:  # report, don't leak details
        raise AppError(503, "DATABASE_UNAVAILABLE", "Database is not reachable.") from exc
    return {"status": "ok", "database": "ok"}


def _expected_revision() -> str | None:
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    return ScriptDirectory.from_config(cfg).get_current_head()


EXPECTED_REVISION = _expected_revision()


def check_readiness(db: Session) -> dict[str, str]:
    """What this build needs from its database, by name: it answers, its schema is at the migration head this
    build expects (migrations are applied deliberately, never at start-up), this role may read what every
    search and cart needs (grants are a second manual step after a migration), and the catalogue is seeded."""
    checks: dict[str, str] = {}
    try:
        db.execute(text("SELECT 1"))
        checks["database"] = "ok"
    except Exception:  # noqa: BLE001 - report, don't leak details
        return {"database": "unreachable"}
    try:
        current = db.scalar(text("SELECT version_num FROM alembic_version"))
    except Exception:  # noqa: BLE001
        db.rollback()
        current = None
    checks["schema"] = "ok" if current == EXPECTED_REVISION else "migration_pending"
    try:
        db.execute(select(ChatRestriction.user_id).limit(1))
        checks["access"] = "ok"
    except Exception:  # noqa: BLE001
        db.rollback()
        checks["access"] = "grants_missing" if checks["schema"] == "ok" else "unknown"
    try:
        seeded = db.scalar(select(func.count()).select_from(Restaurant)) and db.scalar(
            select(func.count()).select_from(Dish)
        )
        checks["catalogue"] = "ok" if seeded else "empty"
    except Exception:  # noqa: BLE001
        db.rollback()
        checks["catalogue"] = "unreadable"
    return checks


def _report(checks: dict[str, str]) -> JSONResponse:
    healthy = all(v == "ok" for v in checks.values())
    return JSONResponse(
        {"status": "ok" if healthy else "unavailable", "checks": checks}, 200 if healthy else 503
    )


@router.get("/ready")
def ready(db: DB) -> JSONResponse:
    """Whether the server can do its work now. Asks the database at every call and never remembers an
    answer. Any failure is 503 with named checks only. Not for frequent polling: every call wakes a sleeping
    database."""
    return _report(check_readiness(db))


@router.get("/startup")
async def startup(request: Request) -> JSONResponse:
    """The path for the platform's healthcheck, which gates a deployment and then goes on being called for as
    long as the server runs. Until this process has passed the complete readiness check once, this *is* that
    check, so a build without its migration or grants never takes traffic. From then on it only says that the
    process answers: no database, so Neon can sleep, and trouble there never restarts a healthy server.
    It says nothing about the database now; `/ready` does."""
    state = request.app.state
    if state.started_at is None:

        def look() -> dict[str, str]:
            with state.session_factory() as db:
                return check_readiness(db)

        checks = await run_in_threadpool(look)
        if any(v != "ok" for v in checks.values()):
            log.warning("not started up yet: %s", checks)  # nobody can call a deployment that never went live
            return _report(checks)
        state.started_at = state.clock.now()
    return JSONResponse({"status": "ok", "checked_at": state.started_at.isoformat()})


@router.get("/api/cities")
def cities(db: DB) -> list[dict[str, object]]:
    return [
        {"name": c.name, "centre": {"lat": c.centre_lat, "lng": c.centre_lng}}
        for c in db.scalars(select(City).order_by(City.name))
    ]
