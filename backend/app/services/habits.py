"""A person's own past orders, read for the start page and for Genie.

Read-only, and always for one `user_id`. The counting is in domain/habits.py. What can be ordered today is
decided by the same policy and the same messages as the cart (domain/cart.dish_problems): an earlier order
says nothing about today's prices, opening, address, diet or allergies.

Queries: 2 for the orders (the newest `READ`, then their items), 2 to check the dishes, 2 for the
suggestions. None of it is stored or cached, so nothing has to be kept in step and nothing can reach another
account."""

import uuid
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domain.cart import dish_problems
from app.domain.discovery import evaluate, restaurant_name_matches
from app.domain.habits import RECENT, Habits, Line, PastOrder, Repeated, habits
from app.domain.policy import Criteria, build_policy
from app.models import Dish, Order, OrderItem, Restaurant
from app.schemas.catalogue import DishOut
from app.schemas.habits import ForYouOut, IdeasOut, PastLineOut, PastOrderOut
from app.services.catalogue import load_dishes, load_shopper, now_local, search_catalogue
from app.services.orders import order_progress

READ = RECENT + 10  # cancelled orders don't count, so a few more than the counts look at
FEWEST, MOST = 2, 4  # dishes in the row of the start page


def past_orders(db: Session, user_id: uuid.UUID, now: datetime) -> list[PastOrder]:
    """This person's newest orders with their dishes, newest first."""
    rows = db.execute(
        select(Order, Restaurant.cuisine)
        .join(Restaurant, Restaurant.id == Order.restaurant_id)
        .where(Order.user_id == user_id)
        .order_by(Order.placed_at.desc(), Order.id.desc())
        .limit(READ)
    ).all()
    if not rows:
        return []
    lines: dict[uuid.UUID, list[Line]] = {}
    for item, kind in db.execute(
        select(OrderItem, Dish.base_name)
        .join(Dish, Dish.id == OrderItem.dish_id)
        .where(OrderItem.order_id.in_([o.id for o, _ in rows]))
        .order_by(OrderItem.position)
    ):
        lines.setdefault(item.order_id, []).append(
            Line(item.dish_id, item.name, kind, item.quantity, item.unit_price)
        )
    return [
        PastOrder(
            o.placed_at, o.restaurant_id, o.restaurant_name, cuisine, o.total,
            order_progress(o, now).status, tuple(lines.get(o.id, ())),
        )
        for o, cuisine in rows
    ]  # fmt: skip


@dataclass(frozen=True)
class Today:
    """A dish as it can be ordered now. `problem`: why it can't, in the cart's own words."""

    price: int
    problem: str | None


def as_of_today(
    db: Session, user_id: uuid.UUID, dish_ids: Iterable[str], *, enforce_hours: bool
) -> dict[str, Today]:
    ids = sorted(set(dish_ids))
    if not ids:
        return {}
    policy = build_policy(load_shopper(db, user_id), Criteria())
    local = now_local(enforce_hours)
    at = local.time() if local else None
    out = {}
    for did, (r, d) in load_dishes(db, ids).items():
        wrong = dish_problems(policy, evaluate(policy, r, d, enforce_hours=enforce_hours, now=at))
        out[did] = Today(d.price, wrong[0].message if wrong else None)
    return out


def _shown(
    order: PastOrder, today: dict[str, Today], times: int | None = None, of: int | None = None
) -> PastOrderOut:
    lines = [
        PastLineOut(
            dish_id=x.dish_id,
            name=x.name,
            quantity=x.quantity,
            price_then=x.price,
            price=today[x.dish_id].price if x.dish_id in today else None,
            problem=today[x.dish_id].problem if x.dish_id in today else "This dish is no longer on the menu.",
        )
        for x in order.lines
    ]
    fine = all(x.problem is None for x in lines)
    return PastOrderOut(
        restaurant_id=order.restaurant_id,
        restaurant_name=order.restaurant,
        cuisine=order.cuisine,
        placed_at=order.placed_at,
        items=lines,
        total=sum(x.price * x.quantity for x in lines if x.price is not None) if fine else None,
        available=fine,
        times=times,
        of=of,
    )


def _baskets(h: Habits) -> list[PastOrder]:
    return [*([h.last] if h.last else []), *(r.order for r in (*h.usual, *h.dish))]


def for_genie(
    db: Session, user_id: uuid.UUID, *, now: datetime, place: str | None = None, enforce_hours: bool = False
) -> dict[str, object]:
    """The facts Genie may use when somebody mentions an earlier order, as plain data. Genie writes its
    sentences from them itself; no model sees them. `place`: only orders from the restaurant with this
    name."""
    everything = past_orders(db, user_id, now)
    orders = [o for o in everything if place is None or restaurant_name_matches(place, o.restaurant)]
    h = habits(orders, now)
    today = as_of_today(
        db, user_id, (x.dish_id for o in _baskets(h) for x in o.lines), enforce_hours=enforce_hours
    )

    def said(r: Repeated) -> dict[str, object]:
        return _shown(r.order, today, r.times, r.of).model_dump(mode="json")

    return {
        "any": bool(everything),
        "delivered": h.delivered,
        "last": {**_shown(h.last, today).model_dump(mode="json"), "status": h.last.status}
        if h.last
        else None,
        "usual": [said(r) for r in h.usual],
        "dish": [said(r) for r in h.dish],
        "kitchens": [list(k) for k in h.kitchens],
        "favourite": list(h.favourite) if h.favourite else None,
        "spend": h.spend,
        "recent_kinds": list(h.recent_kinds),
        "all_kinds": list(h.all_kinds),
    }


def for_you(db: Session, user_id: uuid.UUID, *, now: datetime, enforce_hours: bool = False) -> ForYouOut:
    """What the start page shows. Every part is missing unless the orders support it."""
    h = habits(past_orders(db, user_id, now), now)
    if h.last is None:
        return ForYouOut()
    # Two orders repeated equally often: neither is "the" usual. The page then offers the last one.
    usual = h.usual[0] if len(h.usual) == 1 else None
    shown = [h.last, *([usual.order] if usual else [])]
    today = as_of_today(db, user_id, (x.dish_id for o in shown for x in o.lines), enforce_hours=enforce_hours)
    return ForYouOut(
        delivered=h.delivered,
        usual=_shown(usual.order, today, usual.times, usual.of) if usual else None,
        last=_shown(h.last, today),
        ideas=_ideas(db, user_id, h, enforce_hours),
    )


def _ideas(db: Session, user_id: uuid.UUID, h: Habits, enforce_hours: bool) -> IdeasOut | None:
    """The best rated dishes of the kind they like that they have not had lately, one of each."""
    if h.favourite is None and h.spend is None:
        return None
    criteria = Criteria(
        cuisines=(h.favourite[0],) if h.favourite else (), max_price=h.spend, sort="top_rated", limit=100
    )
    found = search_catalogue(db, user_id, criteria, enforce_hours=enforce_hours).outcome
    names = {g.restaurant.id: g.restaurant.name for g in found.restaurants}
    fresh = {}
    for d in found.dishes:
        kind = d.name.removesuffix(f" ({d.variant})")
        if kind not in h.recent_kinds:
            fresh.setdefault(kind, d)
    if len(fresh) < FEWEST:
        return None
    return IdeasOut(
        cuisine=h.favourite[0] if h.favourite else None,
        times=h.favourite[1] if h.favourite else None,
        of=h.delivered,
        spend=h.spend,
        dishes=[
            DishOut(**{**asdict(d), "restaurant_name": names.get(d.restaurant_id)})
            for d in list(fresh.values())[:MOST]
        ],
    )
