"""Users, profiles, addresses and bearer tokens. Every row here belongs to exactly one user."""

import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.domain.constants import ALLERGENS, DIETS, MAX_BUDGET, TOKEN_KINDS
from app.models.base import Base, created_at_column, sql_in, sql_text_array


class User(Base):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    email: Mapped[str | None] = mapped_column(String(254), unique=True)
    password_hash: Mapped[str | None] = mapped_column(String(255))
    display_name: Mapped[str | None] = mapped_column(String(80))
    # Users created by POST /api/eval/token: no email or password, so they can never log in
    # and can never loosen their own profile.
    is_eval: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    created_at: Mapped[datetime] = created_at_column()

    profile: Mapped["UserProfile"] = relationship(back_populates="user", uselist=False, lazy="joined")
    addresses: Mapped[list["Address"]] = relationship(back_populates="user", order_by="Address.created_at")

    __table_args__ = (
        CheckConstraint(
            "is_eval OR (email IS NOT NULL AND password_hash IS NOT NULL)", name="credentials_required"
        ),
        CheckConstraint("email IS NULL OR email = lower(email)", name="email_lowercase"),
    )


class UserProfile(Base):
    __tablename__ = "user_profiles"

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    diet: Mapped[str] = mapped_column(String(12), nullable=False)
    allergens: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, server_default="{}")
    # Allergens outside the dataset's vocabulary (e.g. "fish"), matched against dish names later.
    extra_allergens: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, server_default="{}")
    default_budget: Mapped[int] = mapped_column(Integer, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )

    user: Mapped[User] = relationship(back_populates="profile")

    __table_args__ = (
        CheckConstraint(f"diet IN {sql_in(DIETS)}", name="diet_valid"),
        CheckConstraint(f"allergens <@ {sql_text_array(ALLERGENS)}", name="allergens_known"),
        CheckConstraint("cardinality(extra_allergens) <= 10", name="extra_allergens_limit"),
        CheckConstraint(f"default_budget BETWEEN 1 AND {MAX_BUDGET}", name="budget_range"),
    )


class Address(Base):
    __tablename__ = "addresses"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    label: Mapped[str] = mapped_column(String(40), nullable=False)
    line1: Mapped[str] = mapped_column(String(200), nullable=False)
    city: Mapped[str] = mapped_column(ForeignKey("cities.name"), nullable=False)
    lat: Mapped[float] = mapped_column(Float, nullable=False)
    lng: Mapped[float] = mapped_column(Float, nullable=False)
    # The default address is the delivery address, and its city is the user's city.
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    created_at: Mapped[datetime] = created_at_column()

    user: Mapped[User] = relationship(back_populates="addresses")

    __table_args__ = (
        CheckConstraint("lat BETWEEN -90 AND 90 AND lng BETWEEN -180 AND 180", name="coordinates_valid"),
        Index(
            "uq_addresses_one_default_per_user", "user_id", unique=True, postgresql_where=text("is_default")
        ),
    )


class AuthToken(Base):
    """Opaque bearer tokens, shared by the REST API and the MCP server. Only the SHA-256 is stored."""

    __tablename__ = "auth_tokens"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    kind: Mapped[str] = mapped_column(String(10), nullable=False)
    name: Mapped[str | None] = mapped_column(String(60))
    created_at: Mapped[datetime] = created_at_column()
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint(f"kind IN {sql_in(TOKEN_KINDS)}", name="kind_valid"),
        CheckConstraint("expires_at > created_at", name="expiry_after_creation"),
    )
