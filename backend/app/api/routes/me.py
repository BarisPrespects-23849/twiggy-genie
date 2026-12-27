"""The signed-in user's profile, addresses and MCP tokens. Reads accept any token kind;
writes need a session token (see app/api/deps.py)."""

import uuid

from fastapi import APIRouter, Request, Response
from fastapi.concurrency import run_in_threadpool

from app.api.deps import DB, AppSettings, CurrentPrincipal, Now, SessionPrincipal, get_principal
from app.schemas.habits import ForYouOut
from app.schemas.right_now import RightNowOut
from app.schemas.user import (
    AddressIn,
    AddressOut,
    AddressPatch,
    MeOut,
    ProfilePatch,
    TokenCreatedOut,
    TokenCreateIn,
    TokenOut,
)
from app.services import auth as auth_service
from app.services import habits as habits_service
from app.services import profile as profile_service
from app.services import right_now as right_now_service

router = APIRouter(prefix="/api/me", tags=["me"])


@router.get("", response_model=MeOut)
def read_me(principal: CurrentPrincipal, db: DB) -> MeOut:
    return profile_service.get_me(db, principal.user_id)


@router.patch("/profile", response_model=MeOut)
def patch_profile(body: ProfilePatch, principal: SessionPrincipal, db: DB) -> MeOut:
    return profile_service.update_profile(db, principal.user_id, body)


@router.get("/for-you", response_model=ForYouOut)
def for_you(principal: CurrentPrincipal, db: DB, settings: AppSettings, now: Now) -> ForYouOut:
    """Your usual order, your last one, and a few ideas in the same direction, from your own orders only."""
    return habits_service.for_you(
        db, principal.user_id, now=now, enforce_hours=settings.enforce_opening_hours
    )


@router.get("/right-now", response_model=RightNowOut)
async def right_now(request: Request, settings: AppSettings, now: Now) -> RightNowOut:
    """A few dishes for this hour and this weather in the city you order to. Reads only, and asks no model."""
    state = request.app.state

    def look() -> right_now_service.Found:
        with state.session_factory() as db:
            who = get_principal(request, db)
            return right_now_service.look(
                db, who.user_id, now=now, enforce_hours=settings.enforce_opening_hours
            )

    async with state.line.place():
        found = await run_in_threadpool(look)
    # The weather may take a moment. By now the place and the connection belong to somebody else.
    weather = state.runner.weather if state.runner else None
    sky = await weather.at(found.city) if weather and found.open_choice else None
    return right_now_service.arrange(found, sky, now)


@router.get("/addresses", response_model=list[AddressOut])
def list_addresses(principal: CurrentPrincipal, db: DB) -> list[AddressOut]:
    return profile_service.get_me(db, principal.user_id).addresses


@router.post("/addresses", status_code=201, response_model=AddressOut)
def create_address(
    body: AddressIn, principal: SessionPrincipal, db: DB, make_default: bool = False
) -> AddressOut:
    return profile_service.add_address(db, principal.user_id, body, make_default)


@router.patch("/addresses/{address_id}", response_model=AddressOut)
def patch_address(
    address_id: uuid.UUID, body: AddressPatch, principal: SessionPrincipal, db: DB
) -> AddressOut:
    return profile_service.update_address(db, principal.user_id, address_id, body)


@router.post("/addresses/{address_id}/default", response_model=AddressOut)
def make_default(address_id: uuid.UUID, principal: SessionPrincipal, db: DB) -> AddressOut:
    return profile_service.set_default_address(db, principal.user_id, address_id)


@router.delete("/addresses/{address_id}", status_code=204)
def remove_address(address_id: uuid.UUID, principal: SessionPrincipal, db: DB) -> Response:
    profile_service.delete_address(db, principal.user_id, address_id)
    return Response(status_code=204)


@router.get("/tokens", response_model=list[TokenOut])
def list_tokens(principal: SessionPrincipal, db: DB) -> list[TokenOut]:
    return [TokenOut.model_validate(t) for t in auth_service.list_tokens(db, principal.user_id)]


@router.post("/tokens", status_code=201, response_model=TokenCreatedOut)
def create_token(
    body: TokenCreateIn, principal: SessionPrincipal, db: DB, settings: AppSettings, response: Response
) -> TokenCreatedOut:
    """Mint a bearer token for an MCP client (Claude, Cursor, Inspector). Shown once."""
    raw, token = auth_service.create_mcp_token(db, settings, principal.user_id, body.name)
    response.headers["Cache-Control"] = "no-store"
    return TokenCreatedOut(token=raw, **TokenOut.model_validate(token).model_dump())


@router.delete("/tokens/{token_id}", status_code=204)
def revoke_token(token_id: uuid.UUID, principal: SessionPrincipal, db: DB) -> Response:
    auth_service.revoke_mcp_token(db, principal.user_id, token_id)
    return Response(status_code=204)
