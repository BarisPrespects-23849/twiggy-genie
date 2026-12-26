"""Catalogue discovery service: loads rows from Postgres and runs the pure engine (domain/discovery.py).

Query budget per call (verified by tests):
- search: 2 queries (shopper context and the delivery city's catalogue); +1 only when a requested
  restaurant name matches nothing in the city, to suggest similar names elsewhere.
- menu:   2 queries (shopper context, and one restaurant with its dishes).

Each city has at most 500 dishes, so all safety checks run in Python on one result set. That keeps a
single implementation of every rule, shared with the future cart, instead of a SQL copy that could
drift. If the catalogue grows by orders of magnitude, push the city/open/price predicates into SQL.
"""

import uuid
from dataclasses import dataclass, replace
from datetime import datetime
from zoneinfo import ZoneInfo

from sqlalchemy import and_, column, func, literal, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.domain.constants import CITY_CENTRES
from app.domain.discovery import (
    DishRow,
    DishView,
    Outcome,
    RestaurantRow,
    RestaurantView,
    dish_view,
    evaluate,
    restaurant_name_matches,
    restaurant_view,
    search,
    similar_names,
)
from app.domain.policy import Criteria, Note, Policy, Shopper, build_policy, with_restrictions
from app.models import Address, ChatRestriction, Conversation, Dish, Restaurant, UserProfile

INDIA_TZ = ZoneInfo("Asia/Kolkata")

RESTAURANT_COLUMNS = (
    Restaurant.id,
    Restaurant.name,
    Restaurant.city,
    Restaurant.cuisine,
    Restaurant.description_raw,
    Restaurant.rating,
    Restaurant.price_band,
    Restaurant.open_hours,
    Restaurant.is_open,
    Restaurant.lat,
    Restaurant.lng,
)
DISH_COLUMNS = (
    Dish.id,
    Dish.restaurant_id,
    Dish.name,
    Dish.base_name,
    Dish.variant,
    Dish.veg_type,
    Dish.jain_friendly,
    Dish.spice_level,
    Dish.allergens,
    Dish.price,
    Dish.prep_minutes,
    Dish.rating,
)


def for_others():  # type: ignore[no-untyped-def]
    """What the user confirmed in any chat for somebody who eats with them (`Conversation.theirs`, true). It
    stays in the conversations: it is nobody's saved allergy, and it ends with the next order."""
    entry = (
        func.jsonb_each(Conversation.state["theirs"])
        .table_valued("key", column("value", JSONB))
        .alias("entry")
    )
    return (
        select(func.array_agg(entry.c.key.distinct()))
        .select_from(Conversation)
        .join(entry, entry.c.value == literal(True, JSONB))
        .where(Conversation.user_id == UserProfile.user_id)
        .correlate(UserProfile)
        .scalar_subquery()
    )


def load_shopper(db: Session, user_id: uuid.UUID) -> Shopper:
    """Everything that decides about a dish starts here: search, menus, the cart, checkout and the MCP tools.
    What the user said in a chat is therefore read here too, about themselves and about whoever eats with
    them. Genie also copies their own onto the cart, but that copy can be missing, and then a button or an
    agent would add the dish."""
    row = db.execute(
        select(
            UserProfile.diet,
            UserProfile.allergens,
            UserProfile.extra_allergens,
            UserProfile.default_budget,
            Address.city,
            Address.lat,
            Address.lng,
            ChatRestriction.diet.label("said_diet"),
            ChatRestriction.allergens.label("said_allergens"),
            for_others().label("for_others"),
        )
        .join(Address, and_(Address.user_id == UserProfile.user_id, Address.is_default))
        .outerjoin(ChatRestriction, ChatRestriction.user_id == UserProfile.user_id)
        .where(UserProfile.user_id == user_id)
    ).one_or_none()
    if row is None:
        raise AppError(409, "NO_DELIVERY_ADDRESS", "Set a default delivery address first.")
    centre = CITY_CENTRES[row.city]
    at_centre = abs(row.lat - centre[0]) < 1e-6 and abs(row.lng - centre[1]) < 1e-6
    shopper = Shopper(
        diet=row.diet,
        allergens=frozenset(row.allergens),
        extra_allergens=frozenset(row.extra_allergens),
        default_budget=row.default_budget,
        city=row.city,
        lat=row.lat,
        lng=row.lng,
        eta_basis="city_centre" if at_centre else "address",
        for_others=frozenset(row.for_others or ()),
    )
    said = {*(row.said_allergens or ()), *shopper.for_others}
    return with_restrictions(shopper, row.said_diet, sorted(said))


def split_row(row, offset: int = 0) -> tuple[RestaurantRow, DishRow | None]:  # type: ignore[no-untyped-def]
    """Rows selected as (..., *RESTAURANT_COLUMNS, *DISH_COLUMNS), starting at `offset`."""
    n = len(RESTAURANT_COLUMNS)
    r = RestaurantRow(*row[offset : offset + n])
    d = row[offset + n :]
    return r, (DishRow(*d[:8], tuple(d[8]), *d[9:]) if d[0] is not None else None)


def rows_to_catalogue(result) -> tuple[dict[str, RestaurantRow], list[DishRow]]:  # type: ignore[no-untyped-def]
    restaurants: dict[str, RestaurantRow] = {}
    dishes: list[DishRow] = []
    for row in result:
        r, d = split_row(row)
        restaurants.setdefault(r.id, r)
        if d is not None:
            dishes.append(d)
    return restaurants, dishes


def load_dishes(db: Session, dish_ids: list[str]) -> dict[str, tuple[RestaurantRow, DishRow]]:
    """Dishes with their restaurants, in one query. Unknown ids are simply absent."""
    if not dish_ids:
        return {}
    restaurants, dishes = rows_to_catalogue(
        db.execute(
            select(*RESTAURANT_COLUMNS, *DISH_COLUMNS)
            .join(Dish, Dish.restaurant_id == Restaurant.id)
            .where(Dish.id.in_(dish_ids))
        )
    )
    return {d.id: (restaurants[d.restaurant_id], d) for d in dishes}


def load_restaurant_dishes(db: Session, restaurant_id: str) -> tuple[RestaurantRow | None, list[DishRow]]:
    restaurants, dishes = rows_to_catalogue(
        db.execute(
            select(*RESTAURANT_COLUMNS, *DISH_COLUMNS)
            .outerjoin(Dish, Dish.restaurant_id == Restaurant.id)
            .where(Restaurant.id == restaurant_id)
            .order_by(Dish.base_name, Dish.price, Dish.id)
        )
    )
    return restaurants.get(restaurant_id), dishes


def load_city_catalogue(db: Session, city: str) -> tuple[list[RestaurantRow], list[DishRow]]:
    result = db.execute(
        select(*RESTAURANT_COLUMNS, *DISH_COLUMNS)
        .join(Dish, Dish.restaurant_id == Restaurant.id)
        .where(Restaurant.city == city)
        .order_by(Restaurant.id, Dish.id)
    )
    restaurants, dishes = rows_to_catalogue(result)
    return list(restaurants.values()), dishes


def now_local(enforce_hours: bool) -> datetime | None:
    return datetime.now(INDIA_TZ) if enforce_hours else None


@dataclass(frozen=True)
class SearchResult:
    outcome: Outcome
    shopper: Shopper


def search_catalogue(
    db: Session, user_id: uuid.UUID, criteria: Criteria, *, enforce_hours: bool = False
) -> SearchResult:
    shopper = load_shopper(db, user_id)
    policy = build_policy(shopper, criteria)
    restaurants, dishes = ([], []) if policy.outside_delivery_area else load_city_catalogue(db, shopper.city)
    now = now_local(enforce_hours)
    outcome = search(
        restaurants, dishes, policy, enforce_hours=enforce_hours, now=now.time() if now else None
    )

    name_missing = bool(criteria.restaurant_name) and not any(
        restaurant_name_matches(criteria.restaurant_name or "", r.name) for r in restaurants
    )
    id_missing = bool(criteria.restaurant_id) and all(r.id != criteria.restaurant_id for r in restaurants)
    if outcome.diagnosis is not None and id_missing and not name_missing:
        row = db.execute(select(Restaurant.city).where(Restaurant.id == criteria.restaurant_id)).one_or_none()
        where = f"is in {row.city}; it cannot deliver to you in {shopper.city}" if row else "does not exist"
        note = f"Restaurant {criteria.restaurant_id} {where}."
        reason = "out_of_delivery_area" if row else "restaurant_not_found"
        outcome = _restaurant_missing(outcome, [], note, reason)
    if outcome.diagnosis is not None and name_missing:
        everywhere = [RestaurantRow(*row) for row in db.execute(select(*RESTAURANT_COLUMNS))]
        suggestions = similar_names(criteria.restaurant_name or "", everywhere, shopper.city)
        elsewhere = [x for x in suggestions if x["similarity"] == 1 and not x["in_your_delivery_area"]]
        if elsewhere:
            cities = " and ".join(sorted({x["city"] for x in elsewhere}))
            note = f"{elsewhere[0]['name']} is in {cities}; it cannot deliver to you in {shopper.city}."
            outcome = _restaurant_missing(outcome, suggestions, note, "out_of_delivery_area")
        else:
            note = f"No restaurant called '{criteria.restaurant_name}' delivers to {shopper.city}."
            outcome = _restaurant_missing(outcome, suggestions, note, "restaurant_not_found")
    return SearchResult(outcome, shopper)


def _restaurant_missing(outcome: Outcome, suggestions: list[dict], message: str, reason: str) -> Outcome:
    """The named restaurant can't serve this address: say only that, with similar names if there are any."""
    assert outcome.diagnosis is not None
    similar = tuple(suggestions)
    found = replace(outcome.diagnosis, summary=message, reason=reason, similar_restaurants=similar)
    return replace(outcome, diagnosis=found)


@dataclass(frozen=True)
class MenuResult:
    restaurant: RestaurantView
    shopper: Shopper
    policy: Policy
    unavailable_reasons: tuple[Note, ...]
    dishes: tuple[DishView, ...]
    blocked: tuple[tuple[DishView, tuple[str, ...]], ...]  # (dish, reasons), only if include_blocked
    blocked_summary: dict[str, int]


def get_menu(
    db: Session,
    user_id: uuid.UUID,
    restaurant_id: str,
    criteria: Criteria | None = None,
    *,
    include_blocked: bool = False,
    enforce_hours: bool = False,
) -> MenuResult:
    shopper = load_shopper(db, user_id)
    policy = build_policy(shopper, criteria or Criteria())
    r, dishes = load_restaurant_dishes(db, restaurant_id)
    if r is None:
        raise AppError(404, "NOT_FOUND", f"No restaurant with id {restaurant_id}.")
    now = now_local(enforce_hours)
    view = restaurant_view(policy, r, enforce_hours, now.time() if now else None)

    unavailable: list[Note] = []
    if r.city != shopper.city:
        unavailable.append(
            Note(
                "OUT_OF_DELIVERY_AREA",
                f"{view.name} is in {r.city}; it cannot deliver to your address in {shopper.city}.",
            )
        )
    if not r.is_open:
        unavailable.append(Note("RESTAURANT_CLOSED", f"{view.name} is closed and cannot take orders."))
    elif not view.accepting_orders and r.city == shopper.city:
        unavailable.append(Note("OUTSIDE_OPENING_HOURS", f"{view.name} is open {r.open_hours} (India time)."))

    shown: list[DishView] = []
    blocked: list[tuple[DishView, tuple[str, ...]]] = []
    summary: dict[str, int] = {}
    for d in dishes:
        e = evaluate(policy, r, d, enforce_hours=enforce_hours, now=now.time() if now else None)
        # Availability is reported once for the restaurant; per dish, only safety and preferences matter.
        reasons = [f for f in e.failures if f.category != "availability"]
        if not reasons:
            shown.append(dish_view(policy, e))
            continue
        for f in reasons:
            key = f"{f.code}:{f.detail}" if f.code == "ALLERGEN_CONFLICT" else f.code
            summary[key] = summary.get(key, 0) + 1
        if include_blocked:
            blocked.append(
                (
                    dish_view(policy, e),
                    tuple(f"{f.code}: {f.detail}" if f.detail else f.code for f in reasons),
                )
            )
    return MenuResult(
        view, shopper, policy, tuple(unavailable), tuple(shown), tuple(blocked), dict(sorted(summary.items()))
    )
