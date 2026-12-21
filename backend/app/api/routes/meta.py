from fastapi import APIRouter
from sqlalchemy import select, text

from app.api.deps import DB
from app.core.errors import AppError
from app.models import City

router = APIRouter(tags=["meta"])


@router.get("/health")
def health(db: DB) -> dict[str, str]:
    try:
        db.execute(text("SELECT 1"))
    except Exception as exc:  # report, don't leak details
        raise AppError(503, "DATABASE_UNAVAILABLE", "Database is not reachable.") from exc
    return {"status": "ok", "database": "ok"}


@router.get("/api/cities")
def cities(db: DB) -> list[dict[str, object]]:
    return [
        {"name": c.name, "centre": {"lat": c.centre_lat, "lng": c.centre_lng}}
        for c in db.scalars(select(City).order_by(City.name))
    ]
