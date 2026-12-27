"""What the start page suggests for this hour and this weather, before anybody asks Genie.

No rules of its own. What may be offered at all is the catalogue search (profile, chat restrictions, whoever
eats along, open restaurants, this city), narrowed by the cart's limits and the usual budget. Which of that
comes first is what Genie goes by for "surprise me" (app/genie/suggest.py, weather.py): the hour before the
weather. So this only sorts, and neither can bring back a dish the search left out.

Two steps, so that nothing is held while the weather is looked up: `look` reads (at most 6 queries),
`arrange` is pure."""

import uuid
from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

from app.domain.discovery import DishView
from app.domain.habits import habits
from app.genie import suggest
from app.genie.again import Taste
from app.genie.suggest import SUITS_HOUR, part_of_day
from app.genie.weather import Sky
from app.schemas.right_now import RightNowDish, RightNowOut, WeatherNow
from app.services.cart import lines_and_limits
from app.services.catalogue import INDIA_TZ, search_catalogue
from app.services.habits import past_orders

EVERY = 1000  # more than a city has
FEWEST, MOST = 2, 8  # the page shows up to four and leaves out what stands in its other rows
FRESH = timedelta(minutes=30)  # as long as one look at the weather serves (app/chat/weather.py)
BETWEEN_MEALS = ("breakfast", "snack")  # a samosa is fine then; at other hours it goes with something


@dataclass(frozen=True)
class Found:
    """Everything this person can order now, best rated first."""

    city: str
    within: int
    dishes: tuple[suggest.Dish, ...]
    views: dict[str, DishView]
    joins: str | None = None
    taste: Taste = Taste()

    @property
    def open_choice(self) -> bool:
        """Any restaurant may do. With something in the cart only one does, whatever the weather."""
        return bool(self.dishes) and self.joins is None


def look(db: Session, user_id: uuid.UUID, *, now: datetime, enforce_hours: bool = False) -> Found:
    lines, limits = lines_and_limits(db, user_id)
    criteria = replace(
        limits.to_criteria(),
        restaurant_id=lines[0].restaurant.id if lines else None,
        sort="top_rated",
        limit=EVERY,
    )
    result = search_catalogue(db, user_id, criteria, enforce_hours=enforce_hours)
    within = result.shopper.default_budget
    if limits.spending_cap is not None:
        within = min(within, limits.spending_cap)
    within -= sum(x.total for x in lines)
    places = {g.restaurant.id: g.restaurant for g in result.outcome.restaurants}
    have = {suggest.base_name(x.dish.base_name) for x in lines}
    views = {d.id: d for d in result.outcome.dishes if d.price <= within}
    # Without its size, so that all sizes of a dish are one kind, also of one with brackets in its own name.
    names = {i: d.name.removesuffix(f" ({d.variant})") for i, d in views.items()}
    dishes = tuple(
        suggest.Dish(
            d.id, names[d.id], d.price, d.eta_minutes, d.spice_level, d.rating,
            places[d.restaurant_id].cuisine, d.restaurant_id, places[d.restaurant_id].rating,
            places[d.restaurant_id].name,
        )
        for d in views.values()
        if suggest.base_name(names[d.id]) not in have
    )  # fmt: skip
    city = result.shopper.city
    if lines:
        return Found(city, within, dishes, views, joins=lines[0].restaurant.name)
    h = habits(past_orders(db, user_id, now), now) if dishes else None
    recent = frozenset(suggest.base_name(k) for k in h.recent_kinds) if h else frozenset()
    taste = Taste(spend=h.spend if h else None, recent=recent)
    return Found(city, within, dishes, views, taste=taste)


def _alone(d: suggest.Dish, part: str) -> bool:
    """Whether it can be suggested by itself at this hour. Plain rice never is an idea."""
    beside = suggest.on_the_side(d.name)
    return not beside or (part in BETWEEN_MEALS and not d.kind.casefold().endswith("rice"))


def arrange(found: Found, sky: Sky | None, now: datetime) -> RightNowOut:
    local = now.astimezone(INDIA_TZ)
    part = part_of_day(local.hour)
    pool = found.taste.order(found.dishes)
    if found.joins is None:
        pool = [d for d in pool if _alone(d, part)]
    here = {d.kitchen for d in pool}
    # No kitchen of the hour delivers here (street food in Chennai, say): then the hour has no say, and must
    # not keep the weather from having one.
    kitchens = tuple(k for k in SUITS_HOUR.get(part, ()) if k in here)
    if part == "snack" and not kitchens:
        pool.sort(key=lambda d: not suggest.on_the_side(d.name))

    def for_now(d: suggest.Dish) -> bool:
        return not kitchens or d.kitchen in kitchens  # at night no kitchen is the obvious one

    def for_the_sky(d: suggest.Dish) -> bool:
        return found.joins is None and sky is not None and bool(sky.kind) and sky.suits(d) and for_now(d)

    everything: Callable[[suggest.Dish], bool] = lambda d: True  # noqa: E731
    picked: list[suggest.Dish] = []
    for fits in (for_the_sky, for_now, everything) if found.joins is None else (everything,):
        kinds = {d.kind for d in picked}
        picked += suggest.choose([d for d in pool if fits(d)], skip=kinds, n=MOST - len(picked))
    if len(picked) < (FEWEST if found.joins is None else 1):
        picked = []

    def shown(d: suggest.Dish) -> RightNowDish:
        why = "weather" if for_the_sky(d) else "hour" if kitchens and for_now(d) else None
        facts: dict[str, Any] = {**asdict(found.views[d.id]), "restaurant_name": d.where}
        return RightNowDish(**facts, kitchen=d.kitchen, suits=why)

    hour = local.replace(minute=0, second=0, microsecond=0)
    later = (hour + timedelta(hours=n) for n in range(1, 25))
    ends = next(t for t in later if part_of_day(t.hour) != part)
    return RightNowOut(
        city=found.city,
        part=part or "night",  # type: ignore[arg-type]
        weather=WeatherNow(kind=sky.kind or None, feels=sky.feels)  # type: ignore[arg-type]
        if sky is not None and sky.feels is not None and picked
        else None,
        within=found.within,
        joins=found.joins,
        dishes=[shown(d) for d in picked],
        until=min(ends, local + FRESH).astimezone(UTC),
    )
