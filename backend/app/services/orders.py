"""Orders after placement: tracking, history and cancellation.

Two different things, kept apart on purpose:
- The STATUS is calculated, never stored: progress(placed_at, schedule, now). Every reply (track,
  history, cancel) calculates it at the request's own time, so it is always current, even for an order
  nobody has tracked, and it survives restarts with no background worker.
- ORDER_EVENTS are a durable audit trail of that calculation. track_order and cancel_order write the
  transitions reached so far (idempotently, at their scheduled times; recorded_at says when the server
  noticed). History lists only read. Events can therefore lag the status; nothing reads status from them.
Another user's order is NOT_FOUND.
"""

import base64
import binascii
import uuid
from datetime import datetime, timedelta

from sqlalchemy import func, select, tuple_
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.domain.checkout import CANCELLED, Progress, Schedule, progress
from app.models import Order, OrderEvent, OrderItem
from app.schemas.checkout import (
    DeliveryAddressOut,
    OrderApprovalOut,
    OrderItemOut,
    OrderOut,
    OrdersOut,
    OrderSummaryOut,
    RestaurantRefOut,
    TimelineOut,
)

STATUS_MESSAGES = {
    "PLACED": "Order placed; waiting for the restaurant to accept it.",
    "ACCEPTED": "The restaurant accepted the order.",
    "PREPARING": "The restaurant is preparing the food.",
    "OUT_FOR_DELIVERY": "The order is on its way.",
    "DELIVERED": "Delivered. Enjoy your meal!",
    CANCELLED: "This order was cancelled.",
}


def order_progress(order: Order, now: datetime) -> Progress:
    return progress(order.placed_at, Schedule(tuple(order.schedule_seconds)), now, order.cancelled_at)  # type: ignore[arg-type]


def _record_events(db: Session, order: Order, prog: Progress) -> None:
    rows = [{"order_id": order.id, "status": st, "at": at} for st, at in prog.reached]
    db.execute(
        pg_insert(OrderEvent).values(rows).on_conflict_do_nothing(constraint="uq_order_events_order_status")
    )


def _parse_id(order_id: str) -> uuid.UUID:
    try:
        return uuid.UUID(str(order_id).strip())
    except ValueError as exc:
        raise AppError(404, "NOT_FOUND", "Order not found.") from exc


def _owned(db: Session, user_id: uuid.UUID, order_id: str, *, lock: bool = False) -> Order:
    stmt = select(Order).where(Order.id == _parse_id(order_id), Order.user_id == user_id)
    if lock:
        stmt = stmt.with_for_update()
    order = db.scalars(stmt.execution_options(populate_existing=True)).first()
    if order is None:
        raise AppError(404, "NOT_FOUND", "Order not found.")
    return order


def order_out(db: Session, order: Order, now: datetime, *, message: str | None = None) -> OrderOut:
    prog = order_progress(order, now)
    items = db.scalars(
        select(OrderItem).where(OrderItem.order_id == order.id).order_by(OrderItem.position)
    ).all()
    delivered_at = order.placed_at + timedelta(seconds=order.schedule_seconds[-1])
    timeline = [TimelineOut(status=s, at=at, reached=True) for s, at in prog.reached] + [
        TimelineOut(status=s, at=at, reached=False) for s, at in prog.upcoming
    ]
    return OrderOut(
        order_id=str(order.id),
        status=prog.status,  # type: ignore[arg-type]
        cancellable=prog.cancellable,
        placed_at=order.placed_at,
        restaurant=RestaurantRefOut(id=order.restaurant_id, name=order.restaurant_name),
        items=[
            OrderItemOut(
                dish_id=i.dish_id,
                name=i.name,
                variant=i.variant,
                unit_price=i.unit_price,
                quantity=i.quantity,
                line_total=i.line_total,
                veg_type=i.veg_type,
                spice_level=i.spice_level,
                allergens=i.allergens,
                inferred_allergens=i.inferred_allergens,
            )
            for i in items
        ],
        item_count=order.item_count,
        currency=order.currency,
        total=order.total,
        eta_minutes=order.eta_minutes,
        estimated_delivery_at=None if order.cancelled_at else delivered_at,
        delivery_address=DeliveryAddressOut(
            label=order.delivery_label, line1=order.delivery_line1, city=order.delivery_city
        ),
        timeline=timeline,
        next_update_at=prog.next_change_at,
        approvals=[
            OrderApprovalOut(code=code, via=a["via"], at=datetime.fromisoformat(a["at"]))
            for code, a in sorted(order.approvals.items())
        ],
        cancelled_at=order.cancelled_at,
        cancel_reason=order.cancel_reason,
        message=message or STATUS_MESSAGES[prog.status],
    )


def track_order(db: Session, user_id: uuid.UUID, order_id: str, *, now: datetime) -> OrderOut:
    try:
        order = _owned(db, user_id, order_id)
        _record_events(db, order, order_progress(order, now))
        out = order_out(db, order, now)
        db.commit()
        return out
    except BaseException:
        db.rollback()
        raise


def on_the_way(db: Session, user_id: uuid.UUID, *, now: datetime, since: datetime) -> list[OrderOut]:
    """This person's orders that are still under way, and those that ended after `since`. Like track_order,
    it writes down the steps reached so far."""
    delivered = Order.placed_at + func.make_interval(0, 0, 0, 0, 0, 0, Order.schedule_seconds[4])
    stmt = (
        select(Order)
        .where(Order.user_id == user_id, func.coalesce(Order.cancelled_at, delivered) > since)
        .order_by(Order.placed_at.desc())
        .limit(20)
    )
    try:
        orders = db.scalars(stmt).all()
        for order in orders:
            _record_events(db, order, order_progress(order, now))
        out = [order_out(db, order, now) for order in orders]
        db.commit()
        return out
    except BaseException:
        db.rollback()
        raise


def _encode_cursor(order: Order) -> str:
    return base64.urlsafe_b64encode(f"{order.placed_at.isoformat()}|{order.id}".encode()).decode()


def _decode_cursor(cursor: str) -> tuple[datetime, uuid.UUID]:
    try:
        at, oid = base64.urlsafe_b64decode(cursor.encode()).decode().split("|")
        return datetime.fromisoformat(at), uuid.UUID(oid)
    except (ValueError, binascii.Error, UnicodeDecodeError) as exc:
        raise AppError(422, "INVALID_CURSOR", "Use the next_cursor from the previous page.") from exc


def list_orders(
    db: Session, user_id: uuid.UUID, *, now: datetime, limit: int = 20, cursor: str | None = None
) -> OrdersOut:
    """Newest first. The cursor is (placed_at, id), so orders placed at the same instant are never
    skipped or repeated across pages. Read-only: the status is calculated, no events are written."""
    stmt = select(Order).where(Order.user_id == user_id)
    if cursor:
        stmt = stmt.where(tuple_(Order.placed_at, Order.id) < tuple_(*_decode_cursor(cursor)))
    orders = db.scalars(stmt.order_by(Order.placed_at.desc(), Order.id.desc()).limit(limit + 1)).all()
    page = orders[:limit]
    db.rollback()
    return OrdersOut(
        orders=[
            OrderSummaryOut(
                order_id=str(o.id),
                status=order_progress(o, now).status,
                placed_at=o.placed_at,
                restaurant=RestaurantRefOut(id=o.restaurant_id, name=o.restaurant_name),
                total=o.total,
                item_count=o.item_count,
                estimated_delivery_at=None
                if o.cancelled_at
                else o.placed_at + timedelta(seconds=o.schedule_seconds[-1]),
            )
            for o in page
        ],
        next_cursor=_encode_cursor(page[-1]) if len(orders) > limit else None,
    )


def cancel_order(
    db: Session, user_id: uuid.UUID, order_id: str, *, now: datetime, reason: str | None = None
) -> OrderOut:
    """Allowed while PLACED or ACCEPTED, judged at `now` under a row lock, so a cancellation racing the
    restaurant starting to cook has exactly one outcome. Cancelling twice is harmless."""
    try:
        order = _owned(db, user_id, order_id, lock=True)
        if order.cancelled_at is not None:
            out = order_out(db, order, now, message="This order was already cancelled.")
            db.rollback()
            return out
        prog = order_progress(order, now)
        if not prog.cancellable:
            raise AppError(
                409,
                "CANCEL_NOT_ALLOWED",
                f"The order is {prog.status.replace('_', ' ').lower()}; it can only be cancelled before the "
                "restaurant starts preparing it.",
                order_status=prog.status,
                order_id=str(order.id),
            )
        order.cancelled_at = now
        order.cancel_reason = reason
        db.flush()
        _record_events(db, order, order_progress(order, now))
        out = order_out(db, order, now, message="Order cancelled. You will not be charged.")
        db.commit()
        return out
    except BaseException:
        db.rollback()
        raise
