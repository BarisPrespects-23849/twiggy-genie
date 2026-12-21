"""Cart endpoints. Thin wrappers: every rule lives in services/cart.py and domain/cart.py, which the
future MCP tools (add_to_cart, view_cart, update_cart_item, clear_cart) will call directly.

Any token kind may use the cart: an agent acting for the user needs it. Every change accepts an
optional `Idempotency-Key` header and `expected_version`.
"""

from typing import Annotated, Literal

from fastapi import APIRouter, Header, Query

from app.api.deps import DB, AppSettings, CurrentPrincipal
from app.schemas.cart import (
    AddItemIn,
    AlternativesOut,
    CartOut,
    ConstraintsPatchIn,
    ReplaceItemIn,
    UpdateItemIn,
)
from app.services import cart as svc

router = APIRouter(prefix="/api/cart", tags=["cart"])

IdempotencyKey = Annotated[
    str | None,
    Header(
        alias="Idempotency-Key", description="Repeat a request safely: the same key returns the same reply."
    ),
]
ExpectedVersion = Annotated[int | None, Query(ge=0, description="Fail with 409 if the cart changed.")]


@router.get("", response_model=CartOut)
def view_cart(principal: CurrentPrincipal, db: DB, settings: AppSettings) -> CartOut:
    return svc.get_cart(db, principal.user_id, enforce_hours=settings.enforce_opening_hours)


@router.post("/items", response_model=CartOut)
def add_item(
    body: AddItemIn, principal: CurrentPrincipal, db: DB, settings: AppSettings, key: IdempotencyKey = None
) -> CartOut:
    return svc.add_item(
        db,
        principal.user_id,
        body.dish_id,
        body.quantity,
        replace_existing_restaurant=body.replace_existing_restaurant,
        constraints=body.constraints,
        expected_version=body.expected_version,
        idempotency_key=key,
        enforce_hours=settings.enforce_opening_hours,
    )


@router.patch("/items/{ref}", response_model=CartOut)
def update_item(
    ref: str,
    body: UpdateItemIn,
    principal: CurrentPrincipal,
    db: DB,
    settings: AppSettings,
    key: IdempotencyKey = None,
) -> CartOut:
    """`ref` is a dish id or `last` (the most recently added item)."""
    return svc.update_item(
        db,
        principal.user_id,
        ref,
        quantity=body.quantity,
        delta=body.delta,
        expected_version=body.expected_version,
        idempotency_key=key,
        enforce_hours=settings.enforce_opening_hours,
    )


@router.delete("/items/{ref}", response_model=CartOut)
def remove_item(
    ref: str,
    principal: CurrentPrincipal,
    db: DB,
    settings: AppSettings,
    expected_version: ExpectedVersion = None,
    key: IdempotencyKey = None,
) -> CartOut:
    return svc.remove_item(
        db,
        principal.user_id,
        ref,
        expected_version=expected_version,
        idempotency_key=key,
        enforce_hours=settings.enforce_opening_hours,
    )


@router.post("/items/{ref}/replace", response_model=CartOut)
def replace_item(
    ref: str,
    body: ReplaceItemIn,
    principal: CurrentPrincipal,
    db: DB,
    settings: AppSettings,
    key: IdempotencyKey = None,
) -> CartOut:
    return svc.replace_item(
        db,
        principal.user_id,
        ref,
        new_dish_id=body.dish_id,
        strategy=body.strategy,
        quantity=body.quantity,
        expected_version=body.expected_version,
        idempotency_key=key,
        enforce_hours=settings.enforce_opening_hours,
    )


@router.get("/items/{ref}/alternatives", response_model=AlternativesOut)
def alternatives(
    ref: str,
    principal: CurrentPrincipal,
    db: DB,
    settings: AppSettings,
    strategy: Literal["similar", "less_spicy", "cheaper"] = "similar",
) -> AlternativesOut:
    return svc.item_alternatives(
        db, principal.user_id, ref, strategy, enforce_hours=settings.enforce_opening_hours
    )


@router.delete("", response_model=CartOut)
def clear_cart(
    principal: CurrentPrincipal,
    db: DB,
    settings: AppSettings,
    reset_constraints: bool = False,
    expected_version: ExpectedVersion = None,
    key: IdempotencyKey = None,
) -> CartOut:
    return svc.clear_cart(
        db,
        principal.user_id,
        reset_constraints=reset_constraints,
        expected_version=expected_version,
        idempotency_key=key,
        enforce_hours=settings.enforce_opening_hours,
    )


@router.patch("/constraints", response_model=CartOut)
def tighten_constraints(
    body: ConstraintsPatchIn,
    principal: CurrentPrincipal,
    db: DB,
    settings: AppSettings,
    key: IdempotencyKey = None,
) -> CartOut:
    return svc.tighten_constraints(
        db,
        principal.user_id,
        body.constraints,
        expected_version=body.expected_version,
        idempotency_key=key,
        enforce_hours=settings.enforce_opening_hours,
    )


@router.delete("/constraints", response_model=CartOut)
def reset_constraints(
    principal: CurrentPrincipal,
    db: DB,
    settings: AppSettings,
    expected_version: ExpectedVersion = None,
    key: IdempotencyKey = None,
) -> CartOut:
    return svc.reset_constraints(
        db,
        principal.user_id,
        expected_version=expected_version,
        idempotency_key=key,
        enforce_hours=settings.enforce_opening_hours,
    )
