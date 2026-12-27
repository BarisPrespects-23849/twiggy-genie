"""Cart service: persistence, locking, versioning and idempotency around the pure rules in domain/cart.py.

Every change runs through `_mutate`, which:
1. loads the shopper (profile and delivery point) and locks the user's cart row (SELECT ... FOR UPDATE),
   creating the cart on first use without a race (INSERT ... ON CONFLICT DO NOTHING);
2. replays the stored reply if the Idempotency-Key was seen before (and refuses a reused key that came
   with a different request);
3. refuses a stale `expected_version` with CART_VERSION_CONFLICT;
4. applies one operation, re-checking the dish against the full policy;
5. bumps the version, re-reads the cart, stores the reply for the idempotency key and commits.
Any error rolls the whole transaction back, so a failed operation never leaves a partial change.

Every query is scoped by user_id; there is no way to address another user's cart.
"""

import hashlib
import json
import re
import uuid
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass, field, replace
from datetime import time

from sqlalchemy import delete, func, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.domain.cart import (
    AGENT_LIMIT_NAMES,
    COMPARISONS,
    LIMIT_NAMES,
    CartConstraints,
    CartSummary,
    Line,
    Problem,
    Release,
    cart_policy,
    comparison_misses,
    dish_problems,
    lines_problem,
    no_replacement_text,
    quantity_problem,
    replacement_candidates,
    resolve_ref,
    spending_limit_problem,
    summarize,
)
from app.domain.constants import MAX_QUANTITY
from app.domain.discovery import DishRow, Evaluated, RestaurantRow, dish_view, evaluate, restaurant_view
from app.domain.normalize import NormalizationError, normalize_allergens
from app.domain.policy import Policy, Shopper
from app.models import Cart, CartIdempotency, CartItem, Dish, Restaurant
from app.schemas.cart import (
    ActionOut,
    AllergenCheckOut,
    AlternativeOut,
    AlternativesOut,
    CartItemOut,
    CartOut,
    CheckoutOut,
    ConstraintsIn,
    ConstraintsOut,
    ProblemOut,
    SpendingOut,
)
from app.schemas.catalogue import AppliedOut, DeliveryOut, DishOut, RestaurantOut
from app.services.catalogue import (
    DISH_COLUMNS,
    RESTAURANT_COLUMNS,
    load_city_catalogue,
    load_dishes,
    load_restaurant_dishes,
    load_shopper,
    now_local,
    split_row,
)

IDEMPOTENCY_KEY_RE = re.compile(r"^[A-Za-z0-9._:-]{1,100}$")
IDEMPOTENCY_TTL_HOURS = 24


# ---------------------------------------------------------------- loading


def _constraints(cart: Cart | None) -> CartConstraints:
    if cart is None:
        return CartConstraints()
    return CartConstraints(
        diet=cart.constraint_diet,
        allergens=frozenset(cart.constraint_allergens),
        extra_allergens=frozenset(cart.constraint_extra_allergens),
        max_total=cart.max_total,
        max_total_exclusive=cart.max_total_exclusive,
        max_eta_minutes=cart.max_eta_minutes,
        max_spice=cart.max_spice,
    )


def _store_constraints(cart: Cart, c: CartConstraints) -> None:
    cart.constraint_diet = c.diet
    cart.constraint_allergens = sorted(c.allergens)
    cart.constraint_extra_allergens = sorted(c.extra_allergens)
    cart.max_total = c.max_total
    cart.max_total_exclusive = c.max_total_exclusive
    cart.max_eta_minutes = c.max_eta_minutes
    cart.max_spice = c.max_spice


def _load_lines(db: Session, cart_id: uuid.UUID) -> list[Line]:
    rows = db.execute(
        select(CartItem.quantity, CartItem.position, *RESTAURANT_COLUMNS, *DISH_COLUMNS)
        .join(Dish, Dish.id == CartItem.dish_id)
        .join(Restaurant, Restaurant.id == Dish.restaurant_id)
        .where(CartItem.cart_id == cart_id)
        .order_by(CartItem.position)
    )
    lines = []
    for row in rows:
        r, d = split_row(row, offset=2)
        assert d is not None
        lines.append(Line(d, r, row[0], row[1]))
    return lines


def _lock_cart(db: Session, user_id: uuid.UUID) -> Cart:
    db.execute(
        pg_insert(Cart)
        .values(id=uuid.uuid4(), user_id=user_id)
        .on_conflict_do_nothing(index_elements=["user_id"])
    )
    return db.scalars(
        select(Cart)
        .where(Cart.user_id == user_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).one()


@dataclass
class Ctx:
    db: Session
    cart: Cart
    shopper: Shopper
    lines: list[Line]
    enforce_hours: bool
    now: time | None

    @property
    def constraints(self) -> CartConstraints:
        return _constraints(self.cart)

    @property
    def policy(self) -> Policy:
        return cart_policy(self.shopper, self.constraints)

    @property
    def total(self) -> int:
        return sum(ln.total for ln in self.lines)


@dataclass
class Action:
    type: str
    message: str
    changed: bool = True
    dish_id: str | None = None
    removed: list[dict] = field(default_factory=list)
    constraint_changes: list[str] = field(default_factory=list)


# ---------------------------------------------------------------- output


def _problem(p: Problem) -> ProblemOut:
    return ProblemOut(code=p.code, message=p.message, detail=p.detail)


def to_out(summary: CartSummary, shopper: Shopper, enforce_hours: bool, now: time | None) -> CartOut:
    s, c, pol = summary.spending, summary.constraints, summary.policy
    return CartOut(
        version=summary.version,
        fingerprint=summary.fingerprint,
        restaurant=None
        if summary.restaurant is None
        else RestaurantOut(**asdict(restaurant_view(pol, summary.restaurant, enforce_hours, now))),
        items=[
            CartItemOut(
                dish=DishOut(**asdict(i.dish)),
                quantity=i.quantity,
                unit_price=i.dish.price,
                line_total=i.line_total,
                position=i.position,
                allergen_checks=[AllergenCheckOut(**a) for a in i.allergen_checks],
                problems=[_problem(p) for p in i.problems],
            )
            for i in summary.items
        ],
        item_count=summary.item_count,
        spending=SpendingOut(**asdict(s)),
        eta_minutes=summary.eta_minutes,
        delivery=DeliveryOut(city=shopper.city, eta_basis=shopper.eta_basis),
        constraints=ConstraintsOut(
            diet=c.diet,
            avoid_allergens=sorted(c.allergens),
            avoid_other=sorted(c.extra_allergens),
            max_total=c.max_total,
            max_total_exclusive=c.max_total_exclusive,
            max_eta_minutes=c.max_eta_minutes,
            max_spice=c.max_spice,
        ),
        applied=AppliedOut(
            diet=pol.diet,
            allergens=sorted(pol.allergens),
            extra_allergens=sorted(pol.extra_allergens),
            default_budget=shopper.default_budget,
        ),
        checkout=CheckoutOut(
            ready=summary.ready_for_checkout,
            blocking=[_problem(p) for p in summary.blocking],
            confirmations_required=[_problem(p) for p in summary.confirmations],
        ),
        allergen_notice=summary.allergen_notice,
    )


def _brief(policy: Policy, e_dish: DishRow, r: RestaurantRow, why: tuple[str, ...] = ()) -> dict:
    e = evaluate(policy, r, e_dish)
    v = dish_view(policy, e)
    return {
        "dish_id": v.id,
        "name": v.name,
        "restaurant_id": v.restaurant_id,
        "price": v.price,
        "spice_level": v.spice_level,
        "veg_type": v.veg_type,
        "why": list(why),
    }


# ---------------------------------------------------------------- the mutation frame


def _request_hash(op: str, params: dict) -> str:
    return hashlib.sha256(json.dumps({"op": op, **params}, sort_keys=True, default=str).encode()).hexdigest()


def _mutate(
    db: Session,
    user_id: uuid.UUID,
    op: str,
    params: dict,
    apply: Callable[[Ctx], Action],
    *,
    expected_version: int | None,
    idempotency_key: str | None,
    enforce_hours: bool,
) -> CartOut:
    if idempotency_key is not None and not IDEMPOTENCY_KEY_RE.match(idempotency_key):
        raise AppError(422, "INVALID_IDEMPOTENCY_KEY", "Idempotency-Key must be 1-100 of [A-Za-z0-9._:-].")
    request_hash = _request_hash(op, params)
    try:
        shopper = load_shopper(db, user_id)
        cart = _lock_cart(db, user_id)
        if idempotency_key is not None:
            prior = db.get(CartIdempotency, (user_id, idempotency_key))
            if prior is not None:
                if prior.request_hash != request_hash:
                    raise AppError(
                        409,
                        "IDEMPOTENCY_KEY_REUSED",
                        "This Idempotency-Key was already used for a different request.",
                    )
                # Applied once already. Report what that request did, but describe the cart as it is NOW:
                # a replay must never hand back an old fingerprint, total or checkout status.
                now_dt = now_local(enforce_hours)
                now = now_dt.time() if now_dt else None
                summary = summarize(
                    shopper,
                    _constraints(cart),
                    _load_lines(db, cart.id),
                    cart.version,
                    enforce_hours=enforce_hours,
                    now=now,
                )
                out = to_out(summary, shopper, enforce_hours, now)
                out.last_action = ActionOut.model_validate(prior.response["last_action"])
                out.replayed = True
                out.replay_of_version = prior.response["version"]
                db.rollback()
                return out
        if expected_version is not None and expected_version != cart.version:
            raise AppError(
                409,
                "CART_VERSION_CONFLICT",
                f"The cart has changed since version {expected_version} (it is now {cart.version}). "
                "Nothing was applied. Read the cart again, confirm with the user if needed, and retry.",
                expected_version=expected_version,
                current_version=cart.version,
            )
        now_dt = now_local(enforce_hours)
        now = now_dt.time() if now_dt else None
        ctx = Ctx(db, cart, shopper, _load_lines(db, cart.id), enforce_hours, now)
        action = apply(ctx)
        if action.changed:
            cart.version += 1
            cart.updated_at = func.now()
        db.flush()
        lines = _load_lines(db, cart.id) if action.changed else ctx.lines
        summary = summarize(
            shopper, _constraints(cart), lines, cart.version, enforce_hours=enforce_hours, now=now
        )
        out = to_out(summary, shopper, enforce_hours, now)
        out.last_action = ActionOut(**asdict(action))
        if idempotency_key is not None:
            db.execute(
                delete(CartIdempotency).where(
                    CartIdempotency.user_id == user_id,
                    CartIdempotency.created_at
                    < func.now() - text(f"interval '{IDEMPOTENCY_TTL_HOURS} hours'"),
                )
            )
            db.add(
                CartIdempotency(
                    user_id=user_id,
                    key=idempotency_key,
                    request_hash=request_hash,
                    response={"last_action": out.last_action.model_dump(mode="json"), "version": out.version},
                )
            )
        db.commit()
        return out
    except BaseException:
        db.rollback()
        raise


# ---------------------------------------------------------------- errors with alternatives


def _reject(
    ctx: Ctx, status: int, problems: list[Problem], dish: DishRow | None, alternatives: list[dict]
) -> AppError:
    first = problems[0]
    return AppError(
        status,
        first.code,
        first.message,
        dish_id=dish.id if dish else None,
        reasons=[{"code": p.code, "message": p.message, **p.detail} for p in problems],
        safe_alternatives=alternatives,
        cart_version=ctx.cart.version,
    )


def _alternatives(
    ctx: Ctx, dish: DishRow, restaurant: RestaurantRow, max_unit_price: int | None
) -> list[dict]:
    """Up to 3 dishes the user could add instead, right now, without breaking anything: same restaurant
    as the cart if it has items, else the dish's own restaurant if it can deliver, else the whole city."""
    policy = ctx.policy
    in_cart = frozenset(ln.dish.id for ln in ctx.lines)
    scope = ctx.lines[0].restaurant.id if ctx.lines else None
    if scope is None and restaurant.city == ctx.shopper.city and restaurant.is_open:
        scope = restaurant.id
    if scope is not None:
        r, dishes = load_restaurant_dishes(ctx.db, scope)
        candidates = (
            [evaluate(policy, r, d, enforce_hours=ctx.enforce_hours, now=ctx.now) for d in dishes]
            if r
            else []
        )
    else:
        rs, dishes = load_city_catalogue(ctx.db, ctx.shopper.city)
        by_id = {x.id: x for x in rs}
        candidates = [
            evaluate(policy, by_id[d.restaurant_id], d, enforce_hours=ctx.enforce_hours, now=ctx.now)
            for d in dishes
        ]
    target = evaluate(policy, restaurant, dish, enforce_hours=ctx.enforce_hours, now=ctx.now)
    found = replacement_candidates(
        policy, target, candidates, ("similar",), exclude=in_cart, max_unit_price=max_unit_price
    )
    return [_brief(policy, c.evaluated.dish, c.evaluated.restaurant, c.why) for c in found]


def _checked_dish(ctx: Ctx, dish_id: str) -> tuple[RestaurantRow, DishRow]:
    """Load a dish and run the full policy on it; raise a structured error if it may not be added."""
    key = dish_id.strip().upper()
    found = load_dishes(ctx.db, [key]).get(key)
    if found is None:
        raise AppError(
            404,
            "DISH_NOT_FOUND",
            f"There is no dish with id {dish_id!r}. Use dish ids from search or menu results.",
            dish_id=dish_id,
            cart_version=ctx.cart.version,
        )
    r, d = found
    policy = ctx.policy
    problems = dish_problems(policy, evaluate(policy, r, d, enforce_hours=ctx.enforce_hours, now=ctx.now))
    if problems:
        raise _reject(ctx, 422, problems, d, _alternatives(ctx, d, r, None))
    return r, d


def _other_restaurant_error(ctx: Ctx, new: RestaurantRow) -> AppError:
    current = ctx.lines[0].restaurant
    policy = ctx.policy
    return AppError(
        409,
        "CART_HAS_OTHER_RESTAURANT",
        f"Your cart has {len(ctx.lines)} item(s) from {restaurant_view(policy, current).name}. A cart holds "
        "one restaurant. Ask the user whether to start a new cart; only then retry with "
        "replace_existing_restaurant=true, which removes the current items.",
        cart_restaurant_id=current.id,
        requested_restaurant_id=new.id,
        current_items=[{"dish_id": ln.dish.id, "quantity": ln.quantity} for ln in ctx.lines],
        cart_version=ctx.cart.version,
    )


def _quantity_error(ctx: Ctx, q: int, dish: DishRow | None = None, in_cart: int = 0) -> AppError:
    p = quantity_problem(q) or Problem(
        "INVALID_QUANTITY",
        f"That would make {in_cart + q} of this dish; the maximum per dish is {MAX_QUANTITY}.",
        {"in_cart": in_cart, "max": MAX_QUANTITY, "max_addable": max(0, MAX_QUANTITY - in_cart)},
    )
    return _reject(ctx, 422, [p], dish, [])


def _limit_check(
    ctx: Ctx,
    dish: DishRow,
    restaurant: RestaurantRow,
    *,
    new_total: int,
    room: int,
    units: int,
    more: bool,
    suggest: bool = True,
) -> None:
    """Enforce the explicit spending limit. `room` is the money left for this change and `units` how many
    of the dish it adds (or, for a replacement, its whole quantity); alternatives must fit in the room."""
    p = spending_limit_problem(new_total, ctx.constraints, dish.price, room, more=more)
    if p:
        alts = _alternatives(ctx, dish, restaurant, max(0, room) // max(units, 1)) if suggest else []
        raise _reject(ctx, 422, [p], dish, alts)


def _ref_line(ctx: Ctx, ref: str) -> Line:
    line = resolve_ref(ctx.lines, ref)
    if line is None:
        raise AppError(
            404,
            "CART_EMPTY" if not ctx.lines else "ITEM_NOT_IN_CART",
            "The cart is empty." if not ctx.lines else f"{ref!r} is not in the cart.",
            in_cart=[ln.dish.id for ln in ctx.lines],
            cart_version=ctx.cart.version,
        )
    return line


def _set_qty(ctx: Ctx, dish_id: str, qty: int) -> None:
    ctx.db.execute(
        update(CartItem)
        .where(CartItem.cart_id == ctx.cart.id, CartItem.dish_id == dish_id)
        .values(quantity=qty)
    )


def _delete_line(ctx: Ctx, dish_id: str) -> None:
    ctx.db.execute(delete(CartItem).where(CartItem.cart_id == ctx.cart.id, CartItem.dish_id == dish_id))


def _insert_line(ctx: Ctx, dish_id: str, qty: int, position: int) -> None:
    ctx.db.add(CartItem(cart_id=ctx.cart.id, dish_id=dish_id, quantity=qty, position=position))


# ---------------------------------------------------------------- operations


def lines_and_limits(db: Session, user_id: uuid.UUID) -> tuple[list[Line], CartConstraints]:
    """What the cart holds and the limits it carries, for a suggestion that has to fit them. Read-only."""
    cart = db.scalars(select(Cart).where(Cart.user_id == user_id)).first()
    return (_load_lines(db, cart.id) if cart else []), _constraints(cart)


def get_cart(db: Session, user_id: uuid.UUID, *, enforce_hours: bool = False) -> CartOut:
    """Read-only: never creates a cart and takes no lock."""
    shopper = load_shopper(db, user_id)
    cart = db.scalars(
        select(Cart).where(Cart.user_id == user_id).execution_options(populate_existing=True)
    ).first()
    lines = _load_lines(db, cart.id) if cart else []
    now_dt = now_local(enforce_hours)
    now = now_dt.time() if now_dt else None
    summary = summarize(
        shopper, _constraints(cart), lines, cart.version if cart else 0, enforce_hours=enforce_hours, now=now
    )
    db.rollback()  # end the read transaction
    return to_out(summary, shopper, enforce_hours, now)


def _apply_constraints(ctx: Ctx, extra: ConstraintsIn | None) -> list[str]:
    if extra is None:
        return []
    allergens, others = extra.split_allergens()
    merged, changes = ctx.constraints.tightened(
        CartConstraints(
            diet=extra.diet,
            allergens=allergens,
            extra_allergens=others,
            max_total=extra.max_total,
            max_total_exclusive=extra.max_total_exclusive,
            max_eta_minutes=extra.max_eta_minutes,
            max_spice=extra.max_spice,
        )
    )
    if changes:
        _store_constraints(ctx.cart, merged)
    return changes


def add_item(
    db: Session,
    user_id: uuid.UUID,
    dish_id: str,
    quantity: int = 1,
    *,
    replace_existing_restaurant: bool = False,
    constraints: ConstraintsIn | None = None,
    expected_version: int | None = None,
    idempotency_key: str | None = None,
    enforce_hours: bool = False,
) -> CartOut:
    def apply(ctx: Ctx) -> Action:
        if quantity_problem(quantity):
            raise _quantity_error(ctx, quantity)
        changes = _apply_constraints(ctx, constraints)
        r, d = _checked_dish(ctx, dish_id)
        removed: list[dict] = []
        if ctx.lines and ctx.lines[0].restaurant.id != r.id:
            if not replace_existing_restaurant:
                raise _other_restaurant_error(ctx, r)
            removed = [{"dish_id": ln.dish.id, "quantity": ln.quantity} for ln in ctx.lines]
            ctx.db.execute(delete(CartItem).where(CartItem.cart_id == ctx.cart.id))
            ctx.lines = []
        existing = next((ln for ln in ctx.lines if ln.dish.id == d.id), None)
        in_cart = existing.quantity if existing else 0
        if in_cart + quantity > MAX_QUANTITY:
            raise _quantity_error(ctx, quantity, d, in_cart)
        if existing is None and (p := lines_problem(len(ctx.lines) + 1)):
            raise _reject(ctx, 422, [p], d, [])
        limit = ctx.constraints.spending_cap
        _limit_check(
            ctx,
            d,
            r,
            new_total=ctx.total + d.price * quantity,
            room=(limit or 0) - ctx.total,
            units=quantity,
            more=True,
        )
        if existing:
            _set_qty(ctx, d.id, in_cart + quantity)
        else:
            _insert_line(ctx, d.id, quantity, max((ln.position for ln in ctx.lines), default=0) + 1)
        ctx.cart.restaurant_id = r.id
        msg = f"Added {quantity} × {d.name}" + (f" (now {in_cart + quantity})" if existing else "") + "."
        if removed:
            msg += f" Started a new cart: removed {len(removed)} item(s) from the previous restaurant."
        return Action("add", msg, dish_id=d.id, removed=removed, constraint_changes=changes)

    params = {
        "dish_id": dish_id,
        "quantity": quantity,
        "replace": replace_existing_restaurant,
        "constraints": constraints.model_dump() if constraints else None,
        "expected_version": expected_version,
    }
    return _mutate(
        db,
        user_id,
        "add",
        params,
        apply,
        expected_version=expected_version,
        idempotency_key=idempotency_key,
        enforce_hours=enforce_hours,
    )


def update_item(
    db: Session,
    user_id: uuid.UUID,
    ref: str,
    *,
    quantity: int | None = None,
    delta: int | None = None,
    expected_version: int | None = None,
    idempotency_key: str | None = None,
    enforce_hours: bool = False,
) -> CartOut:
    """Set (quantity) or change (delta) an item's quantity. Reaching 0 removes it. An increase is
    re-checked against the current profile and limits; a decrease is always allowed."""
    if (quantity is None) == (delta is None):
        raise AppError(422, "VALIDATION_ERROR", "Send exactly one of quantity or delta.")

    def apply(ctx: Ctx) -> Action:
        line = _ref_line(ctx, ref)
        new = quantity if quantity is not None else line.quantity + (delta or 0)
        if new == 0:
            _delete_line(ctx, line.dish.id)
            if len(ctx.lines) == 1:
                ctx.cart.restaurant_id = None
            return Action(
                "remove",
                f"Removed {line.dish.name}.",
                dish_id=line.dish.id,
                removed=[{"dish_id": line.dish.id, "quantity": line.quantity}],
            )
        if quantity_problem(new):
            raise _quantity_error(ctx, new, line.dish)
        if new == line.quantity:
            return Action(
                "update", f"{line.dish.name} already has quantity {new}.", changed=False, dish_id=line.dish.id
            )
        if new > line.quantity:
            policy = ctx.policy
            e = evaluate(policy, line.restaurant, line.dish, enforce_hours=ctx.enforce_hours, now=ctx.now)
            if problems := dish_problems(policy, e):
                raise _reject(
                    ctx, 422, problems, line.dish, _alternatives(ctx, line.dish, line.restaurant, None)
                )
            limit = ctx.constraints.spending_cap
            _limit_check(
                ctx,
                line.dish,
                line.restaurant,
                new_total=ctx.total + line.dish.price * (new - line.quantity),
                room=(limit or 0) - ctx.total,
                units=new - line.quantity,
                more=True,
                suggest=False,
            )
        _set_qty(ctx, line.dish.id, new)
        return Action("update", f"{line.dish.name}: quantity {line.quantity} → {new}.", dish_id=line.dish.id)

    params = {"ref": ref, "quantity": quantity, "delta": delta, "expected_version": expected_version}
    return _mutate(
        db,
        user_id,
        "update",
        params,
        apply,
        expected_version=expected_version,
        idempotency_key=idempotency_key,
        enforce_hours=enforce_hours,
    )


def remove_item(
    db: Session,
    user_id: uuid.UUID,
    ref: str,
    *,
    expected_version: int | None = None,
    idempotency_key: str | None = None,
    enforce_hours: bool = False,
) -> CartOut:
    def apply(ctx: Ctx) -> Action:
        line = _ref_line(ctx, ref)
        _delete_line(ctx, line.dish.id)
        if len(ctx.lines) == 1:
            ctx.cart.restaurant_id = None
        return Action(
            "remove",
            f"Removed {line.dish.name}.",
            dish_id=line.dish.id,
            removed=[{"dish_id": line.dish.id, "quantity": line.quantity}],
        )

    params = {"ref": ref, "expected_version": expected_version}
    return _mutate(
        db,
        user_id,
        "remove",
        params,
        apply,
        expected_version=expected_version,
        idempotency_key=idempotency_key,
        enforce_hours=enforce_hours,
    )


def _evaluated(ctx: Ctx, line: Line) -> Evaluated:
    return evaluate(ctx.policy, line.restaurant, line.dish, enforce_hours=ctx.enforce_hours, now=ctx.now)


def _others_eta(ctx: Ctx, line: Line) -> int:
    """How long the rest of the cart takes: a swap can't make the order arrive sooner than that."""
    return max((_evaluated(ctx, ln).eta for ln in ctx.lines if ln.dish.id != line.dish.id), default=0)


def _strategy_pick(
    ctx: Ctx, line: Line, strategies: tuple[str, ...], qty: int
) -> tuple[RestaurantRow, DishRow, tuple[str, ...]]:
    r, dishes = load_restaurant_dishes(ctx.db, line.restaurant.id)
    assert r is not None
    policy = ctx.policy
    evaluated = [evaluate(policy, r, d, enforce_hours=ctx.enforce_hours, now=ctx.now) for d in dishes]
    max_unit = None
    if ctx.constraints.spending_cap is not None:
        max_unit = max(0, ctx.constraints.spending_cap - (ctx.total - line.total)) // qty
    rules = {
        "exclude": frozenset(ln.dish.id for ln in ctx.lines),
        "max_unit_price": max_unit,
        "others_eta": _others_eta(ctx, line),
    }
    target = _evaluated(ctx, line)
    found = replacement_candidates(policy, target, evaluated, strategies, **rules)
    if not found:
        why = no_replacement_text(policy, target, evaluated, strategies, **rules)
        raise AppError(
            422,
            "NO_SUITABLE_REPLACEMENT",
            f"{why} The cart was not changed.",
            dish_id=line.dish.id,
            strategy=strategies[0],
            also=list(strategies[1:]),
            cart_version=ctx.cart.version,
        )
    best = found[0].evaluated
    return best.restaurant, best.dish, found[0].why


def _require_comparison(
    ctx: Ctx, line: Line, r: RestaurantRow, d: DishRow, strategies: tuple[str, ...]
) -> None:
    """A dish chosen by the caller must strictly be what the user asked for (less spicy, cheaper, faster)."""
    policy = ctx.policy
    chosen = evaluate(policy, r, d, enforce_hours=ctx.enforce_hours, now=ctx.now)
    target = _evaluated(ctx, line)
    missed = comparison_misses(target, chosen, strategies, others_eta=_others_eta(ctx, line))
    if missed:
        raise AppError(
            422,
            "COMPARISON_NOT_MET",
            f"{dish_view(policy, chosen).name} is not {' or '.join(COMPARISONS[c] for c in missed)} than "
            f"{dish_view(policy, target).name}. The cart was not changed.",
            dish_id=d.id,
            not_met=missed,
            spice_level={"current": line.dish.spice_level, "chosen": d.spice_level},
            price={"current": line.dish.price, "chosen": d.price},
            eta_minutes={"current": target.eta, "chosen": chosen.eta},
            cart_version=ctx.cart.version,
        )


def replace_item(
    db: Session,
    user_id: uuid.UUID,
    ref: str,
    *,
    new_dish_id: str | None = None,
    strategy: str | None = None,
    also: Iterable[str] = (),
    quantity: int | None = None,
    expected_version: int | None = None,
    idempotency_key: str | None = None,
    enforce_hours: bool = False,
) -> CartOut:
    """Swap one item for another in a single transaction: either both happen or neither does. The new
    dish takes the old one's place in the order. If it is already in the cart, the quantities merge.

    `strategy` lets the server pick the dish; `also` adds comparisons that must hold too ("cheaper and less
    spicy"). With `new_dish_id` as well, the caller picks and the server checks the comparisons. Either way
    they are strict, and if they can't be met nothing changes."""
    also = tuple(also)
    if new_dish_id is None and strategy is None:
        raise AppError(422, "VALIDATION_ERROR", "Send new_dish_id, a strategy, or both.")
    if also and strategy is None:
        raise AppError(422, "VALIDATION_ERROR", "`also` adds to a strategy: send the strategy too.")
    strategies = tuple(dict.fromkeys((strategy, *also))) if strategy is not None else ()

    def apply(ctx: Ctx) -> Action:
        line = _ref_line(ctx, ref)
        qty = line.quantity if quantity is None else quantity
        if quantity_problem(qty):
            raise _quantity_error(ctx, qty, line.dish)
        why: tuple[str, ...] = ()
        if new_dish_id is None:
            r, d, why = _strategy_pick(ctx, line, strategies, qty)
        else:
            r, d = _checked_dish(ctx, new_dish_id)
            _require_comparison(ctx, line, r, d, strategies)
        others = [ln for ln in ctx.lines if ln.dish.id != line.dish.id]
        if others and others[0].restaurant.id != r.id:
            raise _other_restaurant_error(ctx, r)
        if d.id == line.dish.id:
            if qty == line.quantity:
                return Action(
                    "replace", "That is the same dish; nothing changed.", changed=False, dish_id=d.id
                )
            rest = ctx.total - line.total
            _limit_check(
                ctx,
                d,
                r,
                new_total=rest + d.price * qty,
                room=(ctx.constraints.spending_cap or 0) - rest,
                units=qty,
                more=False,
                suggest=False,
            )
            _set_qty(ctx, d.id, qty)
            return Action("replace", f"{d.name}: quantity {line.quantity} → {qty}.", dish_id=d.id)
        twin = next((ln for ln in others if ln.dish.id == d.id), None)
        merged = qty + (twin.quantity if twin else 0)
        if merged > MAX_QUANTITY:
            raise _quantity_error(ctx, qty, d, twin.quantity if twin else 0)
        rest = sum(ln.total for ln in others) - (twin.total if twin else 0)
        _limit_check(
            ctx,
            d,
            r,
            new_total=rest + d.price * merged,
            room=(ctx.constraints.spending_cap or 0) - rest - (twin.total if twin else 0),
            units=qty,
            more=False,
        )
        _delete_line(ctx, line.dish.id)
        ctx.db.flush()
        if twin:
            _set_qty(ctx, d.id, merged)
        else:
            _insert_line(ctx, d.id, qty, line.position)
        ctx.cart.restaurant_id = r.id
        msg = f"Replaced {line.dish.name} with {qty} × {d.name}" + (f" (now {merged})" if twin else "") + "."
        if why:
            msg += " Chosen because: " + "; ".join(why) + "."
        return Action(
            "replace", msg, dish_id=d.id, removed=[{"dish_id": line.dish.id, "quantity": line.quantity}]
        )

    params = {
        "ref": ref,
        "dish_id": new_dish_id,
        "strategy": strategy,
        **({"also": sorted(also)} if also else {}),
        "quantity": quantity,
        "expected_version": expected_version,
    }
    return _mutate(
        db,
        user_id,
        "replace",
        params,
        apply,
        expected_version=expected_version,
        idempotency_key=idempotency_key,
        enforce_hours=enforce_hours,
    )


def clear_cart(
    db: Session,
    user_id: uuid.UUID,
    *,
    reset_limits: Iterable[str] = (),
    allow_spending: bool = False,
    legacy: bool = False,
    expected_version: int | None = None,
    idempotency_key: str | None = None,
    enforce_hours: bool = False,
) -> CartOut:
    """Empty the cart. `reset_limits` (a subset of LIMIT_NAMES) also drops those request limits; diet and
    allergen restrictions are never reset here (see release_constraints), and the spending limit only with
    `allow_spending` (a signed-in session). Asking for it by name without that is refused and nothing
    changes. `legacy` marks the old "reset everything" form, which names nothing: it drops what this
    credential may drop, and the reply says what was kept. Emptying the cart never ends a spending limit."""
    reset_limits = frozenset(reset_limits)
    if legacy:
        reset_limits = frozenset(LIMIT_NAMES if allow_spending else AGENT_LIMIT_NAMES)
    if bad := reset_limits - set(LIMIT_NAMES):
        raise AppError(422, "INVALID_LIMIT", f"Unknown limit(s): {', '.join(sorted(bad))}.")

    def apply(ctx: Ctx) -> Action:
        removed = [{"dish_id": ln.dish.id, "quantity": ln.quantity} for ln in ctx.lines]
        # Only request limits (spending, delivery time, spice): diet and allergy restrictions stay.
        released, changes, _ = ctx.constraints.released(Release(limits=frozenset(reset_limits)))
        _check_spending(ctx, released, allow_spending)
        kept = _kept_text(released) if reset_limits else ""
        if not removed and not changes:
            return Action("clear", f"The cart is already empty.{kept}", changed=False)
        ctx.db.execute(delete(CartItem).where(CartItem.cart_id == ctx.cart.id))
        ctx.cart.restaurant_id = None
        if changes:
            _store_constraints(ctx.cart, released)
        note = (" " + "; ".join(changes).capitalize() + "." if changes else "") + kept
        return Action(
            "clear", f"Removed {len(removed)} item(s)." + note, removed=removed, constraint_changes=changes
        )

    params = {
        "reset": sorted(reset_limits),
        "allow_spending": allow_spending,
        "expected_version": expected_version,
    }
    return _mutate(
        db,
        user_id,
        "clear",
        params,
        apply,
        expected_version=expected_version,
        idempotency_key=idempotency_key,
        enforce_hours=enforce_hours,
    )


def _check_spending(ctx: Ctx, released: CartConstraints, allowed: bool) -> None:
    """Loosening a spending limit the user stated needs the signed-in user, whatever the caller claims."""
    if allowed or released.max_total == ctx.constraints.max_total:
        return
    raise AppError(
        403,
        "SPENDING_LIMIT_REQUIRES_SIGN_IN",
        f"The user set a spending limit ({ctx.constraints.limit_text}). Only the signed-in user can raise or "
        "remove it, in the Twiggy app; it also ends when an order is placed. Nothing was changed. Offer "
        "something within the limit instead.",
        max_total=ctx.constraints.max_total,
        max_total_exclusive=ctx.constraints.max_total_exclusive,
    )


def _kept_text(c: CartConstraints) -> str:
    """What a reset left in force, so an agent never assumes that a restriction is gone."""
    kept = [f"the spending limit ({c.limit_text})"] if c.max_total is not None else []
    kept += [f"the requested diet ({c.diet})"] if c.diet is not None else []
    avoid = sorted(c.allergens | c.extra_allergens)
    kept += [f"avoiding {', '.join(a.replace('_', ' ') for a in avoid)}"] if avoid else []
    return f" Still in force: {'; '.join(kept)}." if kept else ""


def approve_spending_limit(
    db: Session,
    user_id: uuid.UUID,
    max_total: int,
    *,
    exclusive: bool,
    enforce_hours: bool = False,
) -> CartOut:
    """Set the spending limit to what the signed-in user just approved, higher or lower than before. The
    caller must have authenticated a session and matched the user's own yes to this exact amount (the chat
    API does); no agent credential reaches this function. The cart version changes, so any outstanding
    confirmation id becomes stale."""

    def apply(ctx: Ctx) -> Action:
        old = ctx.constraints
        new = replace(old, max_total=max_total, max_total_exclusive=exclusive)
        if new == old:
            return Action("constraints", "The spending limit is already that.", changed=False)
        _store_constraints(ctx.cart, new)
        change = f"spending limit: {new.limit_text}" + (f" (was {old.limit_text})" if old.limit_text else "")
        return Action("constraints", f"Approved in the app: {change}.", constraint_changes=[change])

    return _mutate(
        db, user_id, "approve_limit", {"max_total": max_total, "exclusive": exclusive}, apply,
        expected_version=None, idempotency_key=None, enforce_hours=enforce_hours,
    )  # fmt: skip


def tighten_constraints(
    db: Session,
    user_id: uuid.UUID,
    constraints: ConstraintsIn,
    *,
    expected_version: int | None = None,
    idempotency_key: str | None = None,
    enforce_hours: bool = False,
) -> CartOut:
    """Add request limits. Items that no longer fit are NOT removed: they are reported as blocking
    problems so the user decides what to change."""

    def apply(ctx: Ctx) -> Action:
        changes = _apply_constraints(ctx, constraints)
        if not changes:
            return Action(
                "constraints", "No change: the cart already has these limits or stricter ones.", changed=False
            )
        return Action(
            "constraints", "Limits updated: " + "; ".join(changes) + ".", constraint_changes=changes
        )

    params = {"constraints": constraints.model_dump(), "expected_version": expected_version}
    return _mutate(
        db,
        user_id,
        "constraints",
        params,
        apply,
        expected_version=expected_version,
        idempotency_key=idempotency_key,
        enforce_hours=enforce_hours,
    )


def build_release(
    *, limits: Iterable[str] = (), diet: bool = False, allergens: Iterable[str] = (), everything: bool = False
) -> Release:
    """A Release from request parameters. Allergen words are normalised like the profile's ("nuts" names
    peanut and tree_nut); "all" means every requested allergen. `everything` names all of it."""
    names = frozenset(LIMIT_NAMES) if everything else frozenset(limits)
    if bad := names - set(LIMIT_NAMES):
        raise AppError(422, "INVALID_LIMIT", f"Unknown limit(s): {', '.join(sorted(bad))}.")
    terms = [a for a in allergens if a.strip().lower() != "all"]
    try:
        norm = normalize_allergens(terms)
    except NormalizationError as exc:
        raise AppError(422, "INVALID_ALLERGEN", str(exc)) from exc
    return Release(
        limits=names,
        diet=diet or everything,
        allergens=frozenset(norm.canonical),
        extra_allergens=frozenset(norm.extra) | frozenset(" ".join(t.lower().split()) for t in terms),
        all_allergens=everything or len(terms) < len(list(allergens)),
    )


def release_constraints(
    db: Session,
    user_id: uuid.UUID,
    release: Release,
    *,
    allow_safety: bool,
    allow_spending: bool,
    legacy: bool = False,
    expected_version: int | None = None,
    idempotency_key: str | None = None,
    enforce_hours: bool = False,
) -> CartOut:
    """The only way to loosen request constraints: remove exactly what is named, reported in the reply.
    Removing a diet or allergen restriction needs `allow_safety`, and removing the spending limit needs
    `allow_spending` (both: a signed-in session); otherwise the whole call is refused and nothing changes.
    `legacy` marks a call that named nothing: it drops the limits this credential may drop. The profile is
    never touched. The cart version changes, so any outstanding confirmation id becomes stale."""
    if legacy:
        release = Release(limits=frozenset(LIMIT_NAMES if allow_spending else AGENT_LIMIT_NAMES))

    def apply(ctx: Ctx) -> Action:
        released, changes, safety = ctx.constraints.released(release)
        if not changes:
            text = "Nothing to remove: those limits were not set." + (_kept_text(released) if legacy else "")
            return Action("constraints_reset", text, changed=False)
        if safety and not allow_safety:
            raise AppError(
                403,
                "SAFETY_RESET_REQUIRES_SIGN_IN",
                "Diet and allergy restrictions can only be removed by the signed-in user in the app. "
                "Nothing was changed.",
            )
        _check_spending(ctx, released, allow_spending)
        _store_constraints(ctx.cart, released)
        text = "; ".join(changes).capitalize() + "." + (_kept_text(released) if legacy else "")
        return Action("constraints_reset", text, constraint_changes=changes)

    params = {
        "limits": sorted(release.limits),
        "diet": release.diet,
        "allergens": sorted(release.allergens | release.extra_allergens),
        "all_allergens": release.all_allergens,
        "safety_allowed": allow_safety,
        "spending_allowed": allow_spending,
        "expected_version": expected_version,
    }
    return _mutate(
        db,
        user_id,
        "constraints_reset",
        params,
        apply,
        expected_version=expected_version,
        idempotency_key=idempotency_key,
        enforce_hours=enforce_hours,
    )


def item_alternatives(
    db: Session, user_id: uuid.UUID, ref: str, strategy: str, *, enforce_hours: bool = False
) -> AlternativesOut:
    """Read-only: what replace_item(strategy=...) would choose from, best first."""
    shopper = load_shopper(db, user_id)
    cart = db.scalars(
        select(Cart).where(Cart.user_id == user_id).execution_options(populate_existing=True)
    ).first()
    lines = _load_lines(db, cart.id) if cart else []
    line = resolve_ref(lines, ref)
    if cart is None or line is None:
        raise AppError(404, "ITEM_NOT_IN_CART" if lines else "CART_EMPTY", f"{ref!r} is not in the cart.")
    now_dt = now_local(enforce_hours)
    now = now_dt.time() if now_dt else None
    constraints = _constraints(cart)
    policy = cart_policy(shopper, constraints)
    r, dishes = load_restaurant_dishes(db, line.restaurant.id)
    assert r is not None
    evaluated = [evaluate(policy, r, d, enforce_hours=enforce_hours, now=now) for d in dishes]
    max_unit = None
    if constraints.spending_cap is not None:
        total = sum(ln.total for ln in lines)
        max_unit = max(0, constraints.spending_cap - (total - line.total)) // line.quantity
    here = lambda ln: evaluate(policy, ln.restaurant, ln.dish, enforce_hours=enforce_hours, now=now)  # noqa: E731
    target = here(line)
    rules = {
        "exclude": frozenset(ln.dish.id for ln in lines),
        "max_unit_price": max_unit,
        "others_eta": max((here(ln).eta for ln in lines if ln.dish.id != line.dish.id), default=0),
    }
    found = replacement_candidates(policy, target, evaluated, (strategy,), **rules)
    db.rollback()
    return AlternativesOut(
        for_dish_id=line.dish.id,
        strategy=strategy,
        alternatives=[
            AlternativeOut(dish=DishOut(**asdict(dish_view(policy, c.evaluated))), why=list(c.why))
            for c in found
        ],
        message=f"{len(found)} option(s), best first."
        if found
        else no_replacement_text(policy, target, evaluated, (strategy,), **rules),
    )
