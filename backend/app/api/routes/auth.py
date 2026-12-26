from fastapi import APIRouter, Depends, Request, Response

from app.api.deps import DB, AppSettings, CurrentPrincipal, PasswordHasher
from app.core.ratelimit import rate_limited, visitor_ip
from app.schemas.user import LoginIn, SessionOut, SignupIn
from app.services import auth as auth_service
from app.services.profile import get_me

router = APIRouter(prefix="/api/auth", tags=["auth"])
_limited = [Depends(rate_limited("auth", "auth_rate_limit_per_minute", visitor_ip))]


@router.post("/signup", status_code=201, response_model=SessionOut, dependencies=_limited)
def signup(
    body: SignupIn, db: DB, settings: AppSettings, passwords: PasswordHasher, response: Response
) -> SessionOut:
    user, raw, token = auth_service.signup(db, settings, passwords, body)
    response.headers["Cache-Control"] = "no-store"
    return SessionOut(token=raw, expires_at=token.expires_at, user=get_me(db, user.id))


@router.post("/login", response_model=SessionOut, dependencies=_limited)
def login(
    body: LoginIn, db: DB, settings: AppSettings, passwords: PasswordHasher, response: Response
) -> SessionOut:
    user, raw, token = auth_service.login(db, settings, passwords, body.email, body.password)
    response.headers["Cache-Control"] = "no-store"
    return SessionOut(token=raw, expires_at=token.expires_at, user=get_me(db, user.id))


@router.post("/logout", status_code=204)
def logout(principal: CurrentPrincipal, db: DB, request: Request, all: bool = False) -> Response:  # noqa: A002
    """Revoke the presented token, or with ?all=true every session token of this user."""
    if all:
        auth_service.revoke_all_tokens(db, principal.user_id, ("session",))
    auth_service.revoke_token(db, principal)
    request.app.state.order_feed.changed(principal.user_id)  # its open streams end now
    return Response(status_code=204)
