"""Authentication dependencies.

Every bearer token kind (session, mcp, eval) identifies a user. Changes that could loosen safety
(diet, allergens, budget, addresses, tokens) need a *session* token, which only comes from a
password login. So an agent holding an MCP or eval token can never weaken the profile it acts for.
"""

from datetime import datetime
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.db import get_db
from app.core.errors import AppError
from app.core.security import Passwords
from app.services.auth import Principal, resolve_token

_UNAUTHENTICATED = AppError(
    401, "UNAUTHENTICATED", "A valid bearer token is required.", headers={"WWW-Authenticate": "Bearer"}
)


def bearer_token(request: Request) -> str:
    scheme, _, value = request.headers.get("Authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not value.strip():
        raise _UNAUTHENTICATED
    return value.strip()


def get_principal(request: Request, db: Annotated[Session, Depends(get_db)]) -> Principal:
    principal = resolve_token(db, bearer_token(request))
    if principal is None or principal.kind == "genie":  # Genie's per-turn credential is for /mcp only
        raise _UNAUTHENTICATED
    request.state.principal = principal
    return principal


def require_session(principal: Annotated[Principal, Depends(get_principal)]) -> Principal:
    if principal.kind != "session":
        raise AppError(403, "SESSION_REQUIRED", "Sign in to the Twiggy app to change this.")
    return principal


def get_settings_dep(request: Request) -> Settings:
    return request.app.state.settings


def get_passwords(request: Request) -> Passwords:
    return request.app.state.passwords


def get_now(request: Request) -> datetime:
    """The current time from the app's clock (injectable in tests)."""
    return request.app.state.clock.now()


DB = Annotated[Session, Depends(get_db)]
CurrentPrincipal = Annotated[Principal, Depends(get_principal)]
SessionPrincipal = Annotated[Principal, Depends(require_session)]
AppSettings = Annotated[Settings, Depends(get_settings_dep)]
PasswordHasher = Annotated[Passwords, Depends(get_passwords)]
Now = Annotated[datetime, Depends(get_now)]
