from alembic.config import Config
from alembic.script import ScriptDirectory
from fastapi import APIRouter
from fastapi.responses import JSONResponse
from sqlalchemy import func, select, text

from app.api.deps import DB
from app.core.config import BACKEND_DIR
from app.core.errors import AppError
from app.models import ChatRestriction, City, Dish, Restaurant, UserProfile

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


@router.get("/ready")
def ready(db: DB) -> JSONResponse:
    """Readiness for the platform's deploy healthcheck: the database answers, its schema is at the
    migration head this build expects (migrations are applied deliberately, never at start-up), this role may
    read what every search and cart needs (grants are a second manual step after a migration), and the
    catalogue is seeded. Any failure is 503 with named checks only, so a bad deploy never takes traffic."""
    checks: dict[str, str] = {}
    try:
        db.execute(text("SELECT 1"))
        checks["database"] = "ok"
    except Exception:  # noqa: BLE001 - report, don't leak details
        return JSONResponse({"status": "unavailable", "checks": {"database": "unreachable"}}, 503)
    try:
        current = db.scalar(text("SELECT version_num FROM alembic_version"))
    except Exception:  # noqa: BLE001
        db.rollback()
        current = None
    checks["schema"] = "ok" if current == EXPECTED_REVISION else "migration_pending"
    try:
        db.execute(select(UserProfile.user_id, ChatRestriction.user_id).limit(1))
        checks["access"] = "ok"
    except Exception:  # noqa: BLE001
        db.rollback()
        checks["access"] = "grants_missing" if checks["schema"] == "ok" else "unknown"
    seeded = db.scalar(select(func.count()).select_from(Restaurant)) and db.scalar(
        select(func.count()).select_from(Dish)
    )
    checks["catalogue"] = "ok" if seeded else "empty"
    healthy = all(v == "ok" for v in checks.values())
    return JSONResponse(
        {"status": "ok" if healthy else "unavailable", "checks": checks}, 200 if healthy else 503
    )


@router.get("/api/cities")
def cities(db: DB) -> list[dict[str, object]]:
    return [
        {"name": c.name, "centre": {"lat": c.centre_lat, "lng": c.centre_lng}}
        for c in db.scalars(select(City).order_by(City.name))
    ]
