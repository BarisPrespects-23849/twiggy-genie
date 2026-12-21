"""Catalogue tables, seeded from twiggy_genie_v1 with the original ids kept unchanged.

Each row also keeps the untouched source record (`source`) and, for restaurants, the raw
description, so the original data is always available for audit. Agents only see the sanitised
`description`.
"""

from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Text,
    func,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.domain.constants import ALLERGENS, VEG_TYPES
from app.models.base import Base, created_at_column, sql_in, sql_text_array


class City(Base):
    __tablename__ = "cities"

    name: Mapped[str] = mapped_column(String(32), primary_key=True)
    centre_lat: Mapped[float] = mapped_column(Float, nullable=False)
    centre_lng: Mapped[float] = mapped_column(Float, nullable=False)


class Restaurant(Base):
    __tablename__ = "restaurants"

    id: Mapped[str] = mapped_column(String(8), primary_key=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    city: Mapped[str] = mapped_column(ForeignKey("cities.name"), nullable=False)
    cuisine: Mapped[str] = mapped_column(String(40), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    description_raw: Mapped[str] = mapped_column(Text, nullable=False)
    description_flagged: Mapped[bool] = mapped_column(Boolean, nullable=False)
    description_flag_reasons: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, server_default="{}"
    )
    lat: Mapped[float] = mapped_column(Float, nullable=False)
    lng: Mapped[float] = mapped_column(Float, nullable=False)
    rating: Mapped[float] = mapped_column(Numeric(2, 1, asdecimal=False), nullable=False)
    open_hours: Mapped[str] = mapped_column(String(11), nullable=False)
    is_open: Mapped[bool] = mapped_column(Boolean, nullable=False)
    price_band: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    source: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )

    __table_args__ = (
        CheckConstraint(r"id ~ '^R[0-9]{3}$'", name="id_format"),
        CheckConstraint("rating BETWEEN 0 AND 5", name="rating_range"),
        CheckConstraint("price_band BETWEEN 1 AND 4", name="price_band_range"),
        CheckConstraint(
            r"open_hours ~ '^[0-2][0-9]:[0-5][0-9]-[0-2][0-9]:[0-5][0-9]$'", name="open_hours_format"
        ),
        Index("ix_restaurants_city_cuisine", "city", "cuisine"),
    )


class Dish(Base):
    __tablename__ = "dishes"

    id: Mapped[str] = mapped_column(String(8), primary_key=True)
    restaurant_id: Mapped[str] = mapped_column(ForeignKey("restaurants.id"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    # "Rava Upma (Regular)" -> base_name "Rava Upma", variant "Regular". Names repeat within a
    # restaurant at different prices, so every action must use the dish id, never the name.
    base_name: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    variant: Mapped[str | None] = mapped_column(String(20))
    veg_type: Mapped[str] = mapped_column(String(8), nullable=False)
    jain_friendly: Mapped[bool] = mapped_column(Boolean, nullable=False)
    spice_level: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    allergens: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, server_default="{}")
    price: Mapped[int] = mapped_column(Integer, nullable=False)
    prep_minutes: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    rating: Mapped[float] = mapped_column(Numeric(2, 1, asdecimal=False), nullable=False)
    source: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)

    __table_args__ = (
        CheckConstraint(r"id ~ '^D[0-9]{4}$'", name="id_format"),
        CheckConstraint(f"veg_type IN {sql_in(VEG_TYPES)}", name="veg_type_valid"),
        # The dataset README says 1-5 but 430 dishes use 0; the data wins.
        CheckConstraint("spice_level BETWEEN 0 AND 5", name="spice_level_range"),
        CheckConstraint(f"allergens <@ {sql_text_array(ALLERGENS)}", name="allergens_known"),
        CheckConstraint("price > 0", name="price_positive"),
        CheckConstraint("prep_minutes > 0", name="prep_minutes_positive"),
        CheckConstraint("rating BETWEEN 0 AND 5", name="rating_range"),
        # Invariants the audit verified; enforced so later data can never silently break them.
        CheckConstraint("NOT jain_friendly OR veg_type = 'veg'", name="jain_implies_veg"),
        CheckConstraint("veg_type <> 'egg' OR 'egg' = ANY(allergens)", name="egg_type_lists_egg"),
    )


class CatalogueImport(Base):
    """One row per seed run that changed the catalogue."""

    __tablename__ = "catalogue_imports"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    dataset_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    restaurants: Mapped[int] = mapped_column(Integer, nullable=False)
    dishes: Mapped[int] = mapped_column(Integer, nullable=False)
    rows_inserted: Mapped[int] = mapped_column(Integer, nullable=False)
    rows_updated: Mapped[int] = mapped_column(Integer, nullable=False)
    descriptions_flagged: Mapped[int] = mapped_column(Integer, nullable=False)
    imported_at: Mapped[datetime] = created_at_column()
