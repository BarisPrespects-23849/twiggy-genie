"""Checkout previews (confirmation ids), orders, order items and order events.

Orders, items and events are snapshots: the database refuses to change them (triggers in the
migration), apart from recording a cancellation once. An order therefore always shows exactly what
was confirmed, even if the catalogue, the profile or the address change later.
"""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class CheckoutPreview(Base):
    """One preview_order call. The confirmation id itself is never stored, only its SHA-256."""

    __tablename__ = "checkout_previews"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    confirmation_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    cart_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("carts.id", ondelete="CASCADE"), nullable=False)
    cart_version: Mapped[int] = mapped_column(BigInteger, nullable=False)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    total: Mapped[int] = mapped_column(Integer, nullable=False)
    snapshot: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    # Gates this preview needs approved, e.g. {"HIGH_VALUE_CONFIRMATION_REQUIRED"}.
    required_approvals: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, server_default="{}")
    # {code: sha256(one-time acknowledgement token)} issued by place_order's approval challenge.
    challenge: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default="{}")
    # {code: {"via": "agent_acknowledgement" | "signed_in_app", "at": iso time}}
    approvals: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    superseded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint("expires_at > created_at", name="expiry_after_creation"),
        CheckConstraint("total > 0", name="total_positive"),
        # At most one live preview per user: a new preview supersedes the previous one.
        Index(
            "uq_checkout_previews_one_live_per_user",
            "user_id",
            unique=True,
            postgresql_where=text("superseded_at IS NULL AND used_at IS NULL"),
        ),
    )


class Order(Base):
    __tablename__ = "orders"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    # One order per confirmation, enforced by the database as well as by the row lock.
    preview_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("checkout_previews.id", ondelete="CASCADE"), nullable=False, unique=True
    )
    restaurant_id: Mapped[str] = mapped_column(ForeignKey("restaurants.id"), nullable=False)
    restaurant_name: Mapped[str] = mapped_column(String(120), nullable=False)
    placed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    total: Mapped[int] = mapped_column(Integer, nullable=False)
    item_count: Mapped[int] = mapped_column(Integer, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    eta_minutes: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    schedule_seconds: Mapped[list[int]] = mapped_column(ARRAY(Integer), nullable=False)
    sim_speed: Mapped[float] = mapped_column(Float, nullable=False)
    delivery_label: Mapped[str] = mapped_column(String(40), nullable=False)
    delivery_line1: Mapped[str] = mapped_column(String(200), nullable=False)
    delivery_city: Mapped[str] = mapped_column(String(32), nullable=False)
    delivery_lat: Mapped[float] = mapped_column(Float, nullable=False)
    delivery_lng: Mapped[float] = mapped_column(Float, nullable=False)
    diet: Mapped[str] = mapped_column(String(12), nullable=False)
    allergens: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False)
    extra_allergens: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False)
    approvals: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancel_reason: Mapped[str | None] = mapped_column(String(200))

    __table_args__ = (
        CheckConstraint("total > 0 AND item_count > 0", name="amounts_positive"),
        CheckConstraint("cardinality(schedule_seconds) = 4", name="schedule_has_four_steps"),
        CheckConstraint("sim_speed > 0", name="sim_speed_positive"),
        CheckConstraint("cancelled_at IS NULL OR cancelled_at >= placed_at", name="cancel_after_placement"),
        Index("ix_orders_user_placed", "user_id", "placed_at"),
    )


class OrderItem(Base):
    __tablename__ = "order_items"

    order_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("orders.id", ondelete="CASCADE"), primary_key=True)
    position: Mapped[int] = mapped_column(SmallInteger, primary_key=True)
    dish_id: Mapped[str] = mapped_column(ForeignKey("dishes.id"), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    variant: Mapped[str | None] = mapped_column(String(20))
    unit_price: Mapped[int] = mapped_column(Integer, nullable=False)
    quantity: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    line_total: Mapped[int] = mapped_column(Integer, nullable=False)
    veg_type: Mapped[str] = mapped_column(String(8), nullable=False)
    jain_friendly: Mapped[bool] = mapped_column(Boolean, nullable=False)
    spice_level: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    allergens: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False)
    inferred_allergens: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False)

    __table_args__ = (
        CheckConstraint("quantity BETWEEN 1 AND 20", name="quantity_range"),
        CheckConstraint("line_total = unit_price * quantity", name="line_total_consistent"),
    )


class OrderEvent(Base):
    """A status the order reached, with the time it was reached (persisted as the order is observed)."""

    __tablename__ = "order_events"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    order_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("orders.id", ondelete="CASCADE"), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    recorded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (
        UniqueConstraint("order_id", "status", name="uq_order_events_order_status"),
        CheckConstraint(
            "status IN ('PLACED','ACCEPTED','PREPARING','OUT_FOR_DELIVERY','DELIVERED','CANCELLED')",
            name="status_valid",
        ),
    )
