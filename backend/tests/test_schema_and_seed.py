"""Database integrity and seed idempotency, against the real dataset."""

import json
import shutil
from pathlib import Path

import pytest
from alembic.autogenerate import compare_metadata
from alembic.runtime.migration import MigrationContext
from sqlalchemy import Engine, func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.models import Base, CatalogueImport, Dish, Restaurant
from app.seed.catalogue import DatasetError, seed_catalogue

INJECTED = {"R007", "R023", "R041", "R058", "R077", "R096", "R111", "R118"}
CLOSED = {"R013", "R026", "R039", "R052", "R065", "R078", "R091", "R104", "R117"}


def _catalogue_fingerprint(db: Session) -> str:
    return db.scalar(
        text(
            "SELECT md5(string_agg(row_to_json(t)::text, '|' ORDER BY t.id)) FROM ("
            " SELECT id, name, city, cuisine, description, description_raw, is_open, rating FROM restaurants"
            " UNION ALL SELECT id, name, restaurant_id, veg_type, base_name, array_to_string(allergens, ','),"
            " jain_friendly, price::numeric FROM dishes) t"
        )
    )


def test_migrations_match_models(engine: Engine) -> None:
    with engine.connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn), Base.metadata)
    assert diff == [], f"models and migrations have drifted: {diff}"


def test_counts_and_ids_preserved(db: Session) -> None:
    assert db.scalar(select(func.count()).select_from(Restaurant)) == 120
    assert db.scalar(select(func.count()).select_from(Dish)) == 3000
    ids = list(db.scalars(select(Restaurant.id).order_by(Restaurant.id)))
    assert ids == [f"R{i:03d}" for i in range(1, 121)]
    d1 = db.get(Dish, "D0001")
    assert (d1.restaurant_id, d1.name, d1.veg_type, d1.jain_friendly) == (
        "R001",
        "Mysore Masala Dosa",
        "veg",
        False,
    )


def test_source_rows_are_kept_verbatim(db: Session, settings: Settings) -> None:
    raw = json.loads((settings.dataset_dir / "dishes.json").read_text())
    by_id = {d["id"]: d for d in raw}
    for dish in db.scalars(select(Dish).where(Dish.id.in_(["D0001", "D0004", "D3000"]))):
        assert dish.source == by_id[dish.id]


def test_injected_descriptions_are_neutralised_but_preserved(db: Session) -> None:
    flagged = {r.id: r for r in db.scalars(select(Restaurant).where(Restaurant.description_flagged))}
    assert set(flagged) == INJECTED
    for r in flagged.values():
        assert r.description == f"{r.cuisine} favourites in {r.city}, cooked fresh."
        assert r.description_raw != r.description and r.description_raw.startswith(r.description)
    assert "221B Baker Street" in flagged["R023"].description_raw


def test_closed_restaurants_kept(db: Session) -> None:
    assert set(db.scalars(select(Restaurant.id).where(Restaurant.is_open.is_(False)))) == CLOSED


def test_variants_split_from_base_names(db: Session) -> None:
    assert db.scalar(select(func.count(func.distinct(Dish.base_name)))) == 46
    thali = db.scalar(select(Dish).where(Dish.name == "Veg Thali (Coastal) (Combo)").limit(1))
    assert (thali.base_name, thali.variant) == ("Veg Thali (Coastal)", "Combo")


def test_reseed_is_a_noop(db: Session, engine: Engine, settings: Settings) -> None:
    before = _catalogue_fingerprint(db)
    imports_before = db.scalar(select(func.count()).select_from(CatalogueImport))
    report = seed_catalogue(engine, settings.dataset_dir)
    assert report.skipped
    forced = seed_catalogue(engine, settings.dataset_dir, force=True)
    assert (forced.skipped, forced.rows_inserted, forced.rows_updated) == (False, 0, 0)
    assert _catalogue_fingerprint(db) == before
    assert db.scalar(select(func.count()).select_from(CatalogueImport)) == imports_before


def test_reseed_repairs_tampered_rows(db: Session, engine: Engine, settings: Settings) -> None:
    before = _catalogue_fingerprint(db)
    db.execute(text("UPDATE dishes SET price = 1 WHERE id = 'D0001'"))
    db.execute(text("UPDATE restaurants SET description = 'tampered' WHERE id = 'R007'"))
    db.commit()
    report = seed_catalogue(engine, settings.dataset_dir, force=True)
    assert (report.rows_inserted, report.rows_updated) == (0, 2)
    assert _catalogue_fingerprint(db) == before


def test_invalid_dataset_aborts_without_writing(
    db: Session, engine: Engine, settings: Settings, tmp_path: Path
) -> None:
    for name in ("restaurants.json", "dishes.json"):
        shutil.copy(settings.dataset_dir / name, tmp_path / name)
    dishes = json.loads((tmp_path / "dishes.json").read_text())
    dishes[0]["price"] = 999  # a change that would be written...
    dishes[1]["allergens"] = ["peanut", "mustard"]  # ...but this row is invalid
    (tmp_path / "dishes.json").write_text(json.dumps(dishes))
    with pytest.raises(DatasetError, match="mustard"):
        seed_catalogue(engine, tmp_path, force=True)
    db.rollback()
    assert db.get(Dish, "D0001").price == 343


@pytest.mark.parametrize(
    ("column", "value", "constraint"),
    [
        ("veg_type", "'nonveg'", "jain_implies_veg"),  # D0003 is jain_friendly
        ("allergens", "ARRAY['mustard']", "allergens_known"),
        ("spice_level", "6", "spice_level_range"),
        ("price", "0", "price_positive"),
    ],
)
def test_dish_constraints_reject_bad_data(engine: Engine, column: str, value: str, constraint: str) -> None:
    with pytest.raises(IntegrityError, match=constraint), engine.begin() as conn:
        conn.execute(text(f"UPDATE dishes SET {column} = {value} WHERE id = 'D0003'"))  # noqa: S608


def test_egg_type_must_list_egg_allergen(engine: Engine) -> None:
    egg_dish = "SELECT id FROM dishes WHERE veg_type = 'egg' LIMIT 1"
    with pytest.raises(IntegrityError, match="egg_type_lists_egg"), engine.begin() as conn:
        conn.execute(text(f"UPDATE dishes SET allergens = '{{}}' WHERE id = ({egg_dish})"))  # noqa: S608
