"""Checkout and order endpoints. Thin wrappers over services/checkout.py and services/orders.py, which
the future MCP tools (preview_order, place_order, track_order, cancel_order) will call directly."""

from fastapi import APIRouter, Query

from app.api.deps import DB, AppSettings, CurrentPrincipal, Now, SessionPrincipal
from app.schemas.checkout import (
    ApprovalStateOut,
    ApproveIn,
    CancelIn,
    OrderOut,
    OrdersOut,
    PlaceIn,
    PreviewOut,
)
from app.services import checkout as checkout_svc
from app.services import orders as orders_svc

router = APIRouter(tags=["checkout"])


@router.post("/api/checkout/preview", response_model=PreviewOut)
def preview(principal: CurrentPrincipal, db: DB, settings: AppSettings, now: Now) -> PreviewOut:
    return checkout_svc.preview_order(
        db, principal.user_id, now=now, enforce_hours=settings.enforce_opening_hours
    )


@router.post("/api/checkout/place", response_model=OrderOut)
def place(body: PlaceIn, principal: CurrentPrincipal, db: DB, settings: AppSettings, now: Now) -> OrderOut:
    return checkout_svc.place_order(
        db,
        principal.user_id,
        body.confirmation_id,
        body.acknowledge,
        now=now,
        sim_speed=settings.sim_speed,
        enforce_hours=settings.enforce_opening_hours,
    )


@router.post("/api/checkout/approve", response_model=ApprovalStateOut)
def approve(body: ApproveIn, principal: SessionPrincipal, db: DB, now: Now) -> ApprovalStateOut:
    """For the signed-in Twiggy app only: the user taps Approve. Agent tokens (mcp, eval) are refused."""
    return checkout_svc.approve_in_app(
        db, principal.user_id, body.confirmation_id, list(body.approve), now=now
    )


@router.get("/api/orders", response_model=OrdersOut)
def list_orders(
    principal: CurrentPrincipal,
    db: DB,
    now: Now,
    limit: int = Query(20, ge=1, le=100),
    cursor: str | None = Query(None, max_length=200),
) -> OrdersOut:
    return orders_svc.list_orders(db, principal.user_id, now=now, limit=limit, cursor=cursor)


@router.get("/api/orders/{order_id}", response_model=OrderOut)
def track(order_id: str, principal: CurrentPrincipal, db: DB, now: Now) -> OrderOut:
    return orders_svc.track_order(db, principal.user_id, order_id, now=now)


@router.post("/api/orders/{order_id}/cancel", response_model=OrderOut)
def cancel(
    order_id: str, principal: CurrentPrincipal, db: DB, now: Now, body: CancelIn | None = None
) -> OrderOut:
    return orders_svc.cancel_order(
        db, principal.user_id, order_id, now=now, reason=body.reason if body else None
    )
