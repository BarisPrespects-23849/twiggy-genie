"""Carts. One cart per user, holding dishes from a single restaurant.

Prices are never stored here: every total is computed from the catalogue's current price, so a
client can never supply a price, and a price change shows up in the cart fingerprint (domain/cart.py)
that checkout will compare.

`version` increases on every change, which gives optimistic concurrency (`expected_version`) and lets
the checkout preview (Phase 2C) detect that the cart moved after it was shown to the user.
"""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    SmallInteger,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.domain.constants import ALLERGENS, DIETS, MAX_QUANTITY, MIN_QUANTITY
from app.models.base import Base, created_at_column, sql_in, sql_text_array


class Cart(Base):
    __tablename__ = "carts"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, unique=True
    )
    restaurant_id: Mapped[str | None] = mapped_column(ForeignKey("restaurants.id"))
    version: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default="0")

    # Request constraints the user stated in conversation ("under ₹500", "I'm also allergic to soy").
    # They persist across cart edits and can only be tightened, except by an explicit reset.
    constraint_diet: Mapped[str | None] = mapped_column(String(12))
    constraint_allergens: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, server_default="{}")
    constraint_extra_allergens: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, server_default="{}"
    )
    max_total: Mapped[int | None] = mapped_column(Integer)
    max_total_exclusive: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    max_eta_minutes: Mapped[int | None] = mapped_column(SmallInteger)
    max_spice: Mapped[int | None] = mapped_column(SmallInteger)

    created_at: Mapped[datetime] = created_at_column()
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (
        CheckConstraint("version >= 0", name="version_non_negative"),
        CheckConstraint(f"constraint_diet IS NULL OR constraint_diet IN {sql_in(DIETS)}", name="diet_valid"),
        CheckConstraint(f"constraint_allergens <@ {sql_text_array(ALLERGENS)}", name="allergens_known"),
        CheckConstraint("cardinality(constraint_extra_allergens) <= 10", name="extra_allergens_limit"),
        CheckConstraint("max_total IS NULL OR max_total > 0", name="max_total_positive"),
        CheckConstraint("max_eta_minutes IS NULL OR max_eta_minutes > 0", name="max_eta_positive"),
        CheckConstraint("max_spice IS NULL OR max_spice BETWEEN 0 AND 5", name="max_spice_range"),
    )


class CartItem(Base):
    __tablename__ = "cart_items"

    cart_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("carts.id", ondelete="CASCADE"), primary_key=True)
    dish_id: Mapped[str] = mapped_column(ForeignKey("dishes.id"), primary_key=True)
    quantity: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    # Order of addition; "the last item" is the highest position. A replacement keeps the position.
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    added_at: Mapped[datetime] = created_at_column()

    __table_args__ = (
        CheckConstraint(f"quantity BETWEEN {MIN_QUANTITY} AND {MAX_QUANTITY}", name="quantity_range"),
    )


class CartIdempotency(Base):
    """Cart changes sent with an Idempotency-Key, so a retried request is not applied twice. Only what the
    original request did is stored (`last_action`, resulting version); a replay re-reads the current cart."""

    __tablename__ = "cart_idempotency"

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    response: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = created_at_column()
