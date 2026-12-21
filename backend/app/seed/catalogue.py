"""Idempotent catalogue seed from the official twiggy_genie_v1 dataset.

- Every row is validated first; one invalid row aborts the whole seed before any write.
- Original ids are kept unchanged, and each row's untouched source record is stored in `source`.
- Writes are upserts that only touch rows whose values differ, in a single transaction, under an
  advisory lock, so concurrent or repeated runs converge on the same state.
- Rows are never deleted: future orders will reference dishes.
- If the dataset checksum matches the last import and the row counts agree, the run is a no-op
  unless force=True.
"""

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import Engine, func, literal_column, or_, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.domain.catalogue_safety import sanitize_description
from app.domain.constants import ALLERGENS, CITY_CENTRES
from app.models import CatalogueImport, City, Dish, Restaurant

SEED_LOCK_KEY = 4_242_001  # arbitrary constant for pg_advisory_xact_lock
_VARIANT_RE = re.compile(r"^(?P<base>.+?) \((?P<variant>Regular|Large|Special|Combo)\)$")


class RestaurantRow(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    id: str = Field(pattern=r"^R\d{3}$")
    name: str = Field(min_length=1, max_length=120)
    city: str
    cuisine: str = Field(min_length=1, max_length=40)
    description: str
    lat: float
    lng: float
    rating: float = Field(ge=0, le=5)
    open_hours: str = Field(pattern=r"^[0-2]\d:[0-5]\d-[0-2]\d:[0-5]\d$")
    is_open: bool
    price_band: int = Field(ge=1, le=4)

    @field_validator("city")
    @classmethod
    def _known_city(cls, v: str) -> str:
        if v not in CITY_CENTRES:
            raise ValueError(f"unknown city {v!r}")
        return v


class DishRow(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    id: str = Field(pattern=r"^D\d{4}$")
    restaurant_id: str = Field(pattern=r"^R\d{3}$")
    name: str = Field(min_length=1, max_length=120)
    veg_type: Literal["veg", "egg", "nonveg"]
    jain_friendly: bool
    spice_level: int = Field(ge=0, le=5)
    allergens: list[str]
    price: int = Field(gt=0)
    prep_minutes: int = Field(gt=0)
    rating: float = Field(ge=0, le=5)

    @field_validator("allergens")
    @classmethod
    def _known_allergens(cls, v: list[str]) -> list[str]:
        unknown = set(v) - set(ALLERGENS)
        if unknown:
            raise ValueError(f"unknown allergens {sorted(unknown)}")
        return v


class DatasetError(ValueError):
    pass


@dataclass(frozen=True)
class SeedReport:
    dataset_sha256: str
    skipped: bool
    restaurants: int
    dishes: int
    rows_inserted: int
    rows_updated: int
    descriptions_flagged: int


def dataset_checksum(dataset_dir: Path) -> str:
    digest = hashlib.sha256()
    for name in ("restaurants.json", "dishes.json"):
        digest.update((dataset_dir / name).read_bytes())
    return digest.hexdigest()


def load_dataset(dataset_dir: Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Read and validate both files, returning DB-ready rows. Raises DatasetError on any problem."""
    try:
        raw_restaurants = json.loads((dataset_dir / "restaurants.json").read_text(encoding="utf-8"))
        raw_dishes = json.loads((dataset_dir / "dishes.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise DatasetError(f"cannot read dataset in {dataset_dir}: {exc}") from exc

    errors: list[str] = []
    restaurants: list[dict[str, Any]] = []
    for raw in raw_restaurants:
        try:
            r = RestaurantRow.model_validate(raw)
        except ValueError as exc:
            errors.append(f"restaurant {raw.get('id', '?')}: {exc}")
            continue
        safe = sanitize_description(r.description, r.cuisine, r.city)
        restaurants.append(
            {
                "id": r.id,
                "name": r.name,
                "city": r.city,
                "cuisine": r.cuisine,
                "description": safe.text,
                "description_raw": r.description,
                "description_flagged": safe.flagged,
                "description_flag_reasons": list(safe.reasons),
                "lat": r.lat,
                "lng": r.lng,
                "rating": r.rating,
                "open_hours": r.open_hours,
                "is_open": r.is_open,
                "price_band": r.price_band,
                "source": raw,
            }
        )

    restaurant_ids = {r["id"] for r in restaurants}
    dishes: list[dict[str, Any]] = []
    for raw in raw_dishes:
        try:
            d = DishRow.model_validate(raw)
        except ValueError as exc:
            errors.append(f"dish {raw.get('id', '?')}: {exc}")
            continue
        if d.restaurant_id not in restaurant_ids:
            errors.append(f"dish {d.id}: unknown restaurant {d.restaurant_id}")
            continue
        match = _VARIANT_RE.match(d.name)
        dishes.append(
            {
                "id": d.id,
                "restaurant_id": d.restaurant_id,
                "name": d.name,
                "base_name": match["base"] if match else d.name,
                "variant": match["variant"] if match else None,
                "veg_type": d.veg_type,
                "jain_friendly": d.jain_friendly,
                "spice_level": d.spice_level,
                "allergens": sorted(d.allergens),
                "price": d.price,
                "prep_minutes": d.prep_minutes,
                "rating": d.rating,
                "source": raw,
            }
        )

    for label, rows in (("restaurant", restaurants), ("dish", dishes)):
        ids = [row["id"] for row in rows]
        if len(ids) != len(set(ids)):
            errors.append(f"duplicate {label} ids")
    if errors:
        shown = "\n  ".join(errors[:20])
        raise DatasetError(f"{len(errors)} invalid rows (nothing was written):\n  {shown}")
    return restaurants, dishes


def _upsert(session: Session, model: type, rows: list[dict[str, Any]], key: str) -> tuple[int, int]:
    """Insert new rows and update only rows whose values changed. Returns (inserted, updated)."""
    if not rows:
        return 0, 0
    table = model.__table__
    stmt = insert(table).values(rows)
    columns = [c for c in rows[0] if c != key]
    stmt = stmt.on_conflict_do_update(
        index_elements=[key],
        set_={c: stmt.excluded[c] for c in columns},
        where=or_(*(table.c[c].is_distinct_from(stmt.excluded[c]) for c in columns)),
    ).returning(literal_column("(xmax = 0)").label("inserted"))  # xmax = 0 only for fresh inserts
    results = [row.inserted for row in session.execute(stmt)]
    inserted = sum(results)
    return inserted, len(results) - inserted


def seed_catalogue(engine: Engine, dataset_dir: Path, force: bool = False) -> SeedReport:
    """Seed in its own session and transaction; never joins (or commits) a caller's transaction."""
    restaurants, dishes = load_dataset(dataset_dir)
    checksum = dataset_checksum(dataset_dir)
    flagged = sum(r["description_flagged"] for r in restaurants)

    with Session(engine) as session, session.begin():
        session.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": SEED_LOCK_KEY})

        last = session.scalar(select(CatalogueImport).order_by(CatalogueImport.id.desc()).limit(1))
        counts_match = session.scalar(select(func.count()).select_from(Restaurant)) == len(
            restaurants
        ) and session.scalar(select(func.count()).select_from(Dish)) == len(dishes)
        if not force and last is not None and last.dataset_sha256 == checksum and counts_match:
            return SeedReport(checksum, True, len(restaurants), len(dishes), 0, 0, flagged)

        city_rows = [
            {"name": n, "centre_lat": lat, "centre_lng": lng} for n, (lat, lng) in CITY_CENTRES.items()
        ]
        totals = [
            _upsert(session, City, city_rows, "name"),
            _upsert(session, Restaurant, restaurants, "id"),
            _upsert(session, Dish, dishes, "id"),
        ]
        inserted = sum(t[0] for t in totals)
        updated = sum(t[1] for t in totals)

        if inserted or updated or last is None or last.dataset_sha256 != checksum:
            session.add(
                CatalogueImport(
                    dataset_sha256=checksum,
                    restaurants=len(restaurants),
                    dishes=len(dishes),
                    rows_inserted=inserted,
                    rows_updated=updated,
                    descriptions_flagged=flagged,
                )
            )
    return SeedReport(checksum, False, len(restaurants), len(dishes), inserted, updated, flagged)
