"""Checkout: preview_order -> (approval) -> place_order. The service layer the MCP tools will call.

How a confirmation id protects an order
---------------------------------------
preview_order re-checks the cart (summarize) and, only if nothing blocks it, creates a confirmation:
- the id is 192 random bits ("cnf_..."); only its SHA-256 is stored, with the user, cart version,
  checkout fingerprint (items, prices, total, diet, allergens, budget, address, limits), total and
  expires_at = now + 10 minutes;
- it supersedes the user's previous unused confirmation (at most one is live; a database index
  enforces this).

place_order(confirmation_id) locks the user's cart row (the lock every cart change takes), then the
confirmation row, and refuses unless the id exists for THIS user, is unused, not superseded, not
expired, and the cart version and freshly recomputed fingerprint both still match. It then re-runs
every check (safety, availability, limits) and the approval gates. Only then, in the same transaction,
it writes the order snapshot, marks the confirmation used, empties the cart and ends the spending
limit that applied to this order. The same id again
returns the same order; it can never create a second one (also enforced by a unique key).

Approvals (default budget, and above ₹2,000)
--------------------------------------------
The server cannot see a human. What it enforces is a STAGE: approval is a separate round trip that
happens after the server has stated the amount, and that cannot be skipped by a flag:
1. place_order without approval answers HIGH_VALUE_CONFIRMATION_REQUIRED / OVER_BUDGET_CONFIRMATION_
   REQUIRED with the exact question to ask and a fresh one-time acknowledgement token per gate.
2. The agent should ask the user and, only on an explicit yes, call place_order again with those tokens.
Tokens exist only after step 1, are bound to one confirmation (so one cart and one amount), are
single use, and one gate's token cannot approve the other. Codes or booleans are refused.
A returned token proves only that the caller completed the stage, NOT that a person agreed: an agent
can send it straight back. The record says exactly that ("via": "agent_acknowledgement").
A signed-in user can instead approve in the Twiggy app ("via": "signed_in_app"). That needs a password
session, which agent tokens never have: a stronger signal, still not proof of a human.
Genuine consent comes from the client: Genie's state machine (yes in the next user turn), or MCP
elicitation where the client supports it (the question goes to the user, not the model).
"""

import secrets
import uuid
from datetime import datetime, time
from zoneinfo import ZoneInfo

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.core.security import hash_token
from app.domain.cart import CartSummary, summarize
from app.domain.checkout import (
    PREVIEW_TTL,
    DeliveryAddress,
    approval_question,
    build_schedule,
    checkout_fingerprint,
    constraint_checks,
)
from app.domain.constants import CURRENCY
from app.domain.discovery import restaurant_view
from app.models import Address, Cart, CartItem, CheckoutPreview, Order, OrderEvent, OrderItem
from app.schemas.checkout import (
    ApprovalOut,
    ApprovalStateOut,
    CheckOut,
    DeliveryAddressOut,
    OrderOut,
    PreviewItemOut,
    PreviewOut,
    RestaurantRefOut,
)
from app.services.cart import _constraints, _load_lines, _lock_cart
from app.services.catalogue import load_shopper
from app.services.conversations import end_for_others
from app.services.orders import order_out

INDIA_TZ = ZoneInfo("Asia/Kolkata")
CONFIRMATION_PREFIX = "cnf_"
ACK_PREFIX = "ack_"


def _local_time(now: datetime, enforce_hours: bool) -> time | None:
    return now.astimezone(INDIA_TZ).time() if enforce_hours else None


def _address(db: Session, user_id: uuid.UUID) -> DeliveryAddress:
    a = db.scalars(select(Address).where(Address.user_id == user_id, Address.is_default)).one()
    return DeliveryAddress(str(a.id), a.label, a.line1, a.city, a.lat, a.lng)


def _summary(db: Session, cart: Cart, shopper, now: datetime, enforce_hours: bool) -> CartSummary:  # type: ignore[no-untyped-def]
    return summarize(
        shopper,
        _constraints(cart),
        _load_lines(db, cart.id),
        cart.version,
        enforce_hours=enforce_hours,
        now=_local_time(now, enforce_hours),
    )


def _blocked(summary: CartSummary, status: int) -> AppError:
    codes = [p.code for p in summary.blocking]
    empty = codes == ["CART_EMPTY"]
    return AppError(
        status,
        "CART_EMPTY" if empty else "CHECKOUT_BLOCKED",
        "The cart is empty."
        if empty
        else "The cart cannot be ordered yet: " + " ".join(p.message for p in summary.blocking),
        blocking=[{"code": p.code, "message": p.message, **p.detail} for p in summary.blocking],
        cart_version=summary.version,
    )


def _approvals_view(required: list[str], approvals: dict, total: int, budget: int) -> list[ApprovalOut]:
    return [
        ApprovalOut(
            code=code,  # type: ignore[arg-type]
            question=approval_question(code, total, budget),
            approved=code in approvals,
            via=approvals.get(code, {}).get("via"),
        )
        for code in required
    ]


# ---------------------------------------------------------------- preview


def preview_order(
    db: Session, user_id: uuid.UUID, *, now: datetime, enforce_hours: bool = False
) -> PreviewOut:
    try:
        shopper = load_shopper(db, user_id)
        address = _address(db, user_id)
        cart = _lock_cart(db, user_id)
        summary = _summary(db, cart, shopper, now, enforce_hours)
        if summary.blocking:
            raise _blocked(summary, 422)
        assert summary.restaurant is not None and summary.eta_minutes is not None

        db.execute(
            update(CheckoutPreview)
            .where(
                CheckoutPreview.user_id == user_id,
                CheckoutPreview.superseded_at.is_(None),
                CheckoutPreview.used_at.is_(None),
            )
            .values(superseded_at=now)
        )
        token = CONFIRMATION_PREFIX + secrets.token_urlsafe(24)
        required = [p.code for p in summary.confirmations]
        expires = now + PREVIEW_TTL
        r = restaurant_view(summary.policy, summary.restaurant)
        out = PreviewOut(
            confirmation_id=token,
            expires_at=expires,
            expires_in_seconds=int(PREVIEW_TTL.total_seconds()),
            cart_version=cart.version,
            restaurant=RestaurantRefOut(id=r.id, name=r.name),
            items=[
                PreviewItemOut(
                    dish_id=i.dish.id,
                    name=i.dish.name,
                    variant=i.dish.variant,
                    quantity=i.quantity,
                    unit_price=i.dish.price,
                    line_total=i.line_total,
                    veg_type=i.dish.veg_type,
                    spice_level=i.dish.spice_level,
                    allergens=list(i.dish.allergens),
                    inferred_allergens=list(i.dish.inferred_allergens),
                )
                for i in summary.items
            ],
            item_count=summary.item_count,
            subtotal=summary.spending.subtotal,
            total=summary.spending.total,
            eta_minutes=summary.eta_minutes,
            delivery_address=DeliveryAddressOut(label=address.label, line1=address.line1, city=address.city),
            constraint_checks=[CheckOut(**c) for c in constraint_checks(summary)],
            approvals_required=_approvals_view(required, {}, summary.spending.total, shopper.default_budget),
            allergen_notice=summary.allergen_notice,
            next_step=(
                "Show this summary to the user and ask them to confirm. Only after an explicit yes, call "
                "place_order with this confirmation_id."
                + (
                    " This order also needs the separate approval(s) listed in approvals_required: "
                    "place_order will ask for them."
                    if required
                    else ""
                )
            ),
        )
        db.add(
            CheckoutPreview(
                user_id=user_id,
                confirmation_hash=hash_token(token),
                cart_id=cart.id,
                cart_version=cart.version,
                fingerprint=checkout_fingerprint(summary.fingerprint, address),
                total=summary.spending.total,
                snapshot=out.model_dump(mode="json", exclude={"confirmation_id"}),
                required_approvals=required,
                created_at=now,
                expires_at=expires,
            )
        )
        db.commit()
        return out
    except BaseException:
        db.rollback()
        raise


# ---------------------------------------------------------------- shared confirmation lookup


def _not_found() -> AppError:
    return AppError(
        404,
        "CONFIRMATION_NOT_FOUND",
        "That confirmation id is not valid for this account. Call preview_order, show the user the "
        "summary, and use the confirmation_id it returns.",
    )


def _locked_preview(db: Session, user_id: uuid.UUID, confirmation_id: str) -> CheckoutPreview:
    preview = db.scalars(
        select(CheckoutPreview)
        .where(
            CheckoutPreview.confirmation_hash == hash_token(confirmation_id.strip()),
            CheckoutPreview.user_id == user_id,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    ).first()
    if preview is None:
        raise _not_found()
    return preview


def _require_live(preview: CheckoutPreview, now: datetime) -> None:
    if preview.superseded_at is not None:
        raise AppError(
            409,
            "CONFIRMATION_SUPERSEDED",
            "This confirmation was replaced by a newer preview or invalidated by a change. "
            "Use the latest preview, or call preview_order again.",
        )
    if now >= preview.expires_at:
        raise AppError(
            410,
            "CONFIRMATION_EXPIRED",
            "This confirmation expired (they last 10 minutes). Call preview_order again and re-confirm "
            "with the user.",
        )


def _changes(snapshot: dict, summary: CartSummary) -> list[str]:
    before = {i["dish_id"]: (i["quantity"], i["unit_price"]) for i in snapshot["items"]}
    after = {i.dish.id: (i.quantity, i.dish.price) for i in summary.items}
    out = []
    for dish_id in sorted(before.keys() | after.keys()):
        b, a = before.get(dish_id), after.get(dish_id)
        if b is None:
            out.append(f"{dish_id} was added")
        elif a is None:
            out.append(f"{dish_id} was removed")
        elif b[0] != a[0]:
            out.append(f"{dish_id} quantity {b[0]} → {a[0]}")
        elif b[1] != a[1]:
            out.append(f"{dish_id} price ₹{b[1]} → ₹{a[1]}")
    if not out:
        out.append("your profile, delivery address or limits changed")
    return out


# ---------------------------------------------------------------- approval in the signed-in app


def approve_in_app(
    db: Session, user_id: uuid.UUID, confirmation_id: str, codes: list[str], *, now: datetime
) -> ApprovalStateOut:
    """Called by the Twiggy web app when the signed-in user taps "Approve" (session token only)."""
    try:
        _lock_cart(db, user_id)
        preview = _locked_preview(db, user_id, confirmation_id)
        if preview.used_at is not None:
            raise AppError(409, "CONFIRMATION_USED", "This order has already been placed.")
        _require_live(preview, now)
        unknown = set(codes) - set(preview.required_approvals)
        if unknown:
            raise AppError(
                422,
                "APPROVAL_NOT_REQUIRED",
                f"This order does not need: {', '.join(sorted(unknown))}.",
                required=preview.required_approvals,
            )
        approvals = dict(preview.approvals)
        for code in codes:
            approvals[code] = {"via": "signed_in_app", "at": now.isoformat()}
        preview.approvals = approvals
        budget = load_shopper(db, user_id).default_budget
        out = ApprovalStateOut(
            approvals=_approvals_view(preview.required_approvals, approvals, preview.total, budget),
            message="Approved in the app. The order can now be placed with its confirmation id.",
        )
        db.commit()
        return out
    except BaseException:
        db.rollback()
        raise


# ---------------------------------------------------------------- place


def place_order(
    db: Session,
    user_id: uuid.UUID,
    confirmation_id: str | None,
    acknowledge: list[str] | None = None,
    *,
    now: datetime,
    sim_speed: float = 1.0,
    enforce_hours: bool = False,
) -> OrderOut:
    if not confirmation_id or not confirmation_id.strip():
        raise AppError(
            422,
            "CONFIRMATION_REQUIRED",
            "place_order needs the confirmation_id from preview_order. Call preview_order, show the user "
            "the summary and get an explicit yes first.",
        )
    if not confirmation_id.strip().startswith(CONFIRMATION_PREFIX):
        raise _not_found()
    try:
        shopper = load_shopper(db, user_id)
        address = _address(db, user_id)
        cart = _lock_cart(db, user_id)  # same lock as every cart change: the cart cannot move under us
        preview = _locked_preview(db, user_id, confirmation_id)

        if preview.used_at is not None:  # a retry or duplicate: return the order it already created
            order = db.scalars(select(Order).where(Order.preview_id == preview.id)).one()
            out = order_out(db, order, now, message="This confirmation already placed this order.")
            out.replayed = True
            db.rollback()
            return out
        _require_live(preview, now)

        summary = _summary(db, cart, shopper, now, enforce_hours)
        fingerprint = checkout_fingerprint(summary.fingerprint, address)
        if cart.version != preview.cart_version or fingerprint != preview.fingerprint:
            preview.superseded_at = now
            changes = _changes(preview.snapshot, summary)
            db.commit()
            raise AppError(
                409,
                "CONFIRMATION_STALE",
                "Something changed since the preview (" + "; ".join(changes) + "). Nothing was ordered. "
                "Call preview_order again and confirm the new summary with the user.",
                changes=changes,
            )
        if summary.blocking:  # e.g. the restaurant closed since the preview
            raise _blocked(summary, 409)

        approvals = dict(preview.approvals)
        challenge = dict(preview.challenge)
        by_hash = {h: code for code, h in challenge.items()}
        for token in acknowledge or []:
            code = by_hash.get(hash_token(token.strip()))
            if code is None:
                raise AppError(
                    422,
                    "INVALID_ACKNOWLEDGEMENT",
                    "An acknowledgement token is not valid for this order. Tokens come only from this "
                    "order's approval request, are single use, and cannot be invented or replaced by codes.",
                )
            approvals[code] = {"via": "agent_acknowledgement", "at": now.isoformat()}
            del challenge[code]
        missing = [c for c in preview.required_approvals if c not in approvals]
        if missing:
            tokens = {code: ACK_PREFIX + secrets.token_urlsafe(16) for code in missing}
            challenge.update({code: hash_token(t) for code, t in tokens.items()})
            preview.challenge, preview.approvals = challenge, approvals
            db.commit()
            questions = [
                {
                    "code": c,
                    "question": approval_question(c, preview.total, shopper.default_budget),
                    "acknowledge_token": tokens[c],
                }
                for c in missing
            ]
            raise AppError(
                409,
                missing[0],
                "This order needs the user's explicit approval before it can be placed. Ask the user each "
                "question below. Only if they clearly say yes, call place_order again with the same "
                "confirmation_id and acknowledge set to those tokens. If they say no, do not place "
                "the order.",
                approvals_needed=questions,
                total=preview.total,
            )

        order = _create_order(db, user_id, preview, summary, address, approvals, now, sim_speed)
        preview.used_at = now
        preview.approvals = approvals
        db.execute(delete(CartItem).where(CartItem.cart_id == cart.id))
        cart.restaurant_id = None
        # Spending, delivery time and spice limits were stated for this order and end with it, in the same
        # transaction. Diet and allergens stay; the profile budget and the high-value gate never depended
        # on them. What was left out for somebody else at the table ends too: exactly what this order was
        # checked for.
        cart.max_total, cart.max_total_exclusive = None, False
        cart.max_eta_minutes = cart.max_spice = None
        if shopper.for_others:
            end_for_others(db, user_id, shopper.for_others)
        cart.version += 1
        db.flush()
        out = order_out(db, order, now, message="Order placed.")
        db.commit()
        return out
    except BaseException:
        db.rollback()
        raise


def _create_order(
    db: Session,
    user_id: uuid.UUID,
    preview: CheckoutPreview,
    summary: CartSummary,
    address: DeliveryAddress,
    approvals: dict,
    now: datetime,
    sim_speed: float,
) -> Order:
    assert summary.restaurant is not None and summary.eta_minutes is not None
    pol = summary.policy
    prep = max(i.dish.prep_minutes for i in summary.items)
    order = Order(
        user_id=user_id,
        preview_id=preview.id,
        restaurant_id=summary.restaurant.id,
        restaurant_name=restaurant_view(pol, summary.restaurant).name,
        placed_at=now,
        total=summary.spending.total,
        item_count=summary.item_count,
        currency=CURRENCY,
        eta_minutes=summary.eta_minutes,
        schedule_seconds=list(build_schedule(prep, summary.eta_minutes, sim_speed).offsets),
        sim_speed=sim_speed,
        delivery_label=address.label,
        delivery_line1=address.line1,
        delivery_city=address.city,
        delivery_lat=address.lat,
        delivery_lng=address.lng,
        diet=pol.diet,
        allergens=sorted(pol.allergens),
        extra_allergens=sorted(pol.extra_allergens),
        approvals=approvals,
    )
    db.add(order)
    db.flush()
    for n, i in enumerate(summary.items, start=1):
        db.add(
            OrderItem(
                order_id=order.id,
                position=n,
                dish_id=i.dish.id,
                name=i.dish.name,
                variant=i.dish.variant,
                unit_price=i.dish.price,
                quantity=i.quantity,
                line_total=i.line_total,
                veg_type=i.dish.veg_type,
                jain_friendly=i.dish.jain_friendly,
                spice_level=i.dish.spice_level,
                allergens=list(i.dish.allergens),
                inferred_allergens=list(i.dish.inferred_allergens),
            )
        )
    db.add(OrderEvent(order_id=order.id, status="PLACED", at=now))
    db.flush()
    return order
