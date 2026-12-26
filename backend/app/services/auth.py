"""Accounts and bearer tokens. This module is the single authority on who a request belongs to:
the REST dependencies and the future MCP server both call `resolve_token`.
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.errors import AppError
from app.core.security import Passwords, generate_token, hash_token
from app.domain.constants import CITY_CENTRES
from app.domain.normalize import Allergens
from app.models import Address, AuthToken, User, UserProfile
from app.schemas.user import AddressIn, EvalTokenIn, SignupIn
from app.services.profile import validate_coordinates

LAST_USED_RESOLUTION = timedelta(minutes=5)


@dataclass(frozen=True)
class Principal:
    """The authenticated caller. Every user-owned query must be scoped by `user_id`."""

    user_id: uuid.UUID
    token_id: uuid.UUID
    kind: str  # "session" | "mcp" | "eval"


def _now() -> datetime:
    return datetime.now(UTC)


def issue_token(
    db: Session, user_id: uuid.UUID, kind: str, ttl: timedelta, name: str | None = None
) -> tuple[str, AuthToken]:
    raw = generate_token()
    now = _now()
    token = AuthToken(
        user_id=user_id,
        token_hash=hash_token(raw),
        kind=kind,
        name=name,
        created_at=now,
        expires_at=now + ttl,
    )
    db.add(token)
    db.flush()
    return raw, token


def resolve_token(db: Session, raw: str) -> Principal | None:
    """Return the principal for a live (unrevoked, unexpired) token, or None."""
    if not raw or len(raw) > 200:
        return None
    now = _now()
    token = db.scalar(
        select(AuthToken).where(
            AuthToken.token_hash == hash_token(raw),
            AuthToken.revoked_at.is_(None),
            AuthToken.expires_at > now,
        )
    )
    if token is None:
        return None
    if token.last_used_at is None or now - token.last_used_at > LAST_USED_RESOLUTION:
        token.last_used_at = now
        db.commit()
    return Principal(user_id=token.user_id, token_id=token.id, kind=token.kind)


def _create_user(
    db: Session,
    *,
    email: str | None,
    password_hash: str | None,
    display_name: str | None,
    is_eval: bool,
    diet: str,
    allergens: Allergens,
    budget: int,
    address: AddressIn,
) -> User:
    if address.lat is None or address.lng is None:
        lat, lng = CITY_CENTRES[address.city]
    else:
        lat, lng = address.lat, address.lng
        validate_coordinates(address.city, lat, lng)
    user = User(email=email, password_hash=password_hash, display_name=display_name, is_eval=is_eval)
    db.add(user)
    db.flush()
    db.add(
        UserProfile(
            user_id=user.id,
            diet=diet,
            allergens=allergens.canonical,
            extra_allergens=allergens.extra,
            default_budget=budget,
        )
    )
    db.add(
        Address(
            user_id=user.id,
            label=address.label,
            line1=address.line1,
            city=address.city,
            lat=lat,
            lng=lng,
            is_default=True,
        )
    )
    db.flush()
    return user


def signup(
    db: Session, settings: Settings, passwords: Passwords, data: SignupIn
) -> tuple[User, str, AuthToken]:
    email = data.email.lower()
    if db.scalar(select(User.id).where(User.email == email)) is not None:
        raise AppError(409, "EMAIL_TAKEN", "An account with this email already exists.")
    try:
        user = _create_user(
            db,
            email=email,
            password_hash=passwords.hash(data.password),
            display_name=data.display_name,
            is_eval=False,
            diet=data.diet,
            allergens=data.allergens,
            budget=data.default_budget,
            address=data.address,
        )
        raw, token = issue_token(db, user.id, "session", timedelta(hours=settings.session_token_ttl_hours))
        db.commit()
    except IntegrityError as exc:  # lost a race on the unique email
        db.rollback()
        raise AppError(409, "EMAIL_TAKEN", "An account with this email already exists.") from exc
    return user, raw, token


def login(
    db: Session, settings: Settings, passwords: Passwords, email: str, password: str
) -> tuple[User, str, AuthToken]:
    user = db.scalar(select(User).where(User.email == email.lower()))
    # verify() runs against a dummy hash when the user is missing, so timing does not reveal accounts.
    if not passwords.verify(user.password_hash if user else None, password) or user is None:
        raise AppError(401, "INVALID_CREDENTIALS", "Email or password is incorrect.")
    if user.password_hash and passwords.needs_rehash(user.password_hash):
        user.password_hash = passwords.hash(password)
    raw, token = issue_token(db, user.id, "session", timedelta(hours=settings.session_token_ttl_hours))
    db.commit()
    return user, raw, token


def create_eval_user(db: Session, settings: Settings, data: EvalTokenIn) -> str:
    """A fresh, isolated user per call, delivering to the city centre. Returns its bearer token."""
    user = _create_user(
        db,
        email=None,
        password_hash=None,
        display_name="Eval user",
        is_eval=True,
        diet=data.diet,
        allergens=data.allergens,
        budget=data.default_budget,
        address=AddressIn(label="Home", line1=f"{data.city} city centre", city=data.city),
    )
    raw, _ = issue_token(db, user.id, "eval", timedelta(hours=settings.eval_token_ttl_hours))
    db.commit()
    return raw


def still_signed_in(db: Session, principal: Principal) -> bool:
    """For what outlasts the request whose token was checked: whether that token still counts."""
    return (
        db.scalar(
            select(AuthToken.id).where(
                AuthToken.id == principal.token_id,
                AuthToken.user_id == principal.user_id,
                AuthToken.revoked_at.is_(None),
                AuthToken.expires_at > _now(),
            )
        )
        is not None
    )


def revoke_token(db: Session, principal: Principal) -> None:
    db.execute(
        update(AuthToken)
        .where(AuthToken.id == principal.token_id, AuthToken.user_id == principal.user_id)
        .values(revoked_at=_now())
    )
    db.commit()


def revoke_all_tokens(db: Session, user_id: uuid.UUID, kinds: tuple[str, ...]) -> None:
    db.execute(
        update(AuthToken)
        .where(AuthToken.user_id == user_id, AuthToken.kind.in_(kinds), AuthToken.revoked_at.is_(None))
        .values(revoked_at=_now())
    )
    db.commit()


def create_mcp_token(db: Session, settings: Settings, user_id: uuid.UUID, name: str) -> tuple[str, AuthToken]:
    raw, token = issue_token(db, user_id, "mcp", timedelta(days=settings.mcp_token_ttl_days), name=name)
    db.commit()
    return raw, token


GENIE_TOKEN_TTL = timedelta(minutes=5)  # longer than a turn (90 s); revoked as soon as the turn ends


def mint_genie_token(db: Session, user_id: uuid.UUID) -> tuple[str, uuid.UUID]:
    """A credential for one Genie turn: kind `genie`, accepted only at /mcp (REST refuses it), never shown
    to anyone. The raw value is returned to the caller's memory; only its SHA-256 is stored."""
    raw, token = issue_token(db, user_id, "genie", GENIE_TOKEN_TTL, name="genie-turn")
    db.commit()
    return raw, token.id


def revoke_genie_token(db: Session, user_id: uuid.UUID, token_id: uuid.UUID) -> None:
    db.execute(
        update(AuthToken)
        .where(
            AuthToken.id == token_id,
            AuthToken.user_id == user_id,
            AuthToken.kind == "genie",
            AuthToken.revoked_at.is_(None),
        )
        .values(revoked_at=_now())
    )
    db.commit()


def list_tokens(db: Session, user_id: uuid.UUID) -> list[AuthToken]:
    return list(
        db.scalars(
            select(AuthToken)
            .where(
                AuthToken.user_id == user_id,
                AuthToken.kind == "mcp",
                AuthToken.revoked_at.is_(None),
                AuthToken.expires_at > _now(),
            )
            .order_by(AuthToken.created_at)
        )
    )


def revoke_mcp_token(db: Session, user_id: uuid.UUID, token_id: uuid.UUID) -> None:
    result = db.execute(
        update(AuthToken)
        .where(
            AuthToken.id == token_id,
            AuthToken.user_id == user_id,
            AuthToken.kind == "mcp",
            AuthToken.revoked_at.is_(None),
        )
        .values(revoked_at=_now())
    )
    if result.rowcount == 0:
        raise AppError(404, "NOT_FOUND", "Token not found.")
    db.commit()
