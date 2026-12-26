"""What a person's own orders say about them, and what they don't.

Pure: a list of past orders in, a few plain facts out. No model, no scores and nothing learned in secret:
every fact is a count that can be said out loud ("3 of your last 5 orders"), and where the orders don't
support one, it is missing. Used by the start page (services/habits.py) and by Genie, so both say the same.

The rules, all counted over delivered orders of the last `DAYS` days, at most `RECENT` of them:

- **last order**: the most recent one that was not cancelled (it may still be on its way).
- **usual order**: the same dishes from the same restaurant, delivered at least `OFTEN` times. Amounts may
  differ between them: the most frequent ones count, then the latest. Two orders repeated equally often are
  a tie, and nobody picks one for the person.
- **usual dish**: a dish (its sizes taken together) in at least `OFTEN` orders, for people who vary the rest.
- **favourite kind of food**: a kitchen in at least `OFTEN` orders and at least as often as any other.
- **typical spend**: the middle order total, and only if most orders come close to it.

One order is a memory, not a habit."""

from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from statistics import median
from typing import Any

DAYS = 90
RECENT = 20
OFTEN = 3
CLOSE = 0.3  # an order total within 30% of the middle one counts as close to it
MOST_CLOSE = 2 / 3


@dataclass(frozen=True, slots=True)
class Line:
    dish_id: str
    name: str
    kind: str  # the dish without its size
    quantity: int
    price: int  # what it cost then


@dataclass(frozen=True, slots=True)
class PastOrder:
    placed_at: datetime
    restaurant_id: str
    restaurant: str
    cuisine: str
    total: int
    status: str
    lines: tuple[Line, ...]

    @property
    def dishes(self) -> frozenset[str]:
        return frozenset(x.dish_id for x in self.lines)


@dataclass(frozen=True, slots=True)
class Repeated:
    """An order or one dish, with how often it came: `times` of the last `of` delivered orders."""

    order: PastOrder  # its most recent occurrence, with the amounts people usually take
    times: int
    of: int


@dataclass(frozen=True, slots=True)
class Habits:
    delivered: int = 0  # how many orders the counts below rest on
    last: PastOrder | None = None
    usual: tuple[Repeated, ...] = ()  # more than one: equally often, so the person has to say which
    dish: tuple[Repeated, ...] = ()
    kitchens: tuple[tuple[str, int], ...] = ()  # every kind of kitchen ordered from, most often first
    favourite: tuple[str, int] | None = None  # None: too few orders, or two kinds level
    spend: int | None = None  # rounded to 10 rupees
    recent_kinds: tuple[str, ...] = ()  # dishes of the last three orders: no fresh ideas
    all_kinds: tuple[str, ...] = ()


def _most(counts: Counter[Any]) -> list[Any]:
    """What comes most often, if often enough. Several of them only if they are level."""
    top = max(counts.values(), default=0)
    return [x for x, n in counts.items() if n == top] if top >= OFTEN else []


def _repeated(
    orders: Sequence[PastOrder], keys: Callable[[PastOrder], list[Any]]
) -> list[tuple[Any, list[PastOrder]]]:
    counts = Counter(k for o in orders for k in dict.fromkeys(keys(o)))  # once per order, in a fixed order
    return [(k, [o for o in orders if k in keys(o)]) for k in _most(counts)]


def _as_usual(orders: Sequence[PastOrder]) -> PastOrder:
    """The latest of these equal orders with the amounts taken most often (then the latest amounts)."""
    amounts = [tuple(sorted((x.dish_id, x.quantity) for x in o.lines)) for o in orders]
    counts = Counter(amounts)
    return orders[max(range(len(orders)), key=lambda i: (counts[amounts[i]], -i))]


def _only(order: PastOrder, lines: Sequence[Line]) -> PastOrder:
    return PastOrder(order.placed_at, order.restaurant_id, order.restaurant, order.cuisine,
                     sum(x.price * x.quantity for x in lines), order.status, tuple(lines))  # fmt: skip


def _usual_dish(kind: str, orders: Sequence[PastOrder]) -> PastOrder:
    """The one dish of this kind they take most often (then the latest): a kind can't be ordered, a dish
    can."""
    ids = Counter(x.dish_id for o in orders for x in o.lines if x.kind == kind)
    for_id = max(
        ids, key=lambda d: ids[d]
    )  # equal counts: the first one met, and the orders are newest first
    order = next(o for o in orders if for_id in o.dishes)
    return _only(order, [next(x for x in order.lines if x.dish_id == for_id)])


def habits(orders: Iterable[PastOrder], now: datetime) -> Habits:
    """`orders`: this person's, newest first (or only those from one restaurant: "my usual from ...")."""
    mine = [o for o in orders if o.lines]
    last = next((o for o in mine if o.status != "CANCELLED"), None)
    done = [o for o in mine if o.status == "DELIVERED" and o.placed_at >= now - timedelta(days=DAYS)][:RECENT]
    n = len(done)
    usual = [
        Repeated(_as_usual(same), len(same), n)
        for _, same in _repeated(done, lambda o: [(o.restaurant_id, o.dishes)])
    ]
    dish = [
        Repeated(_usual_dish(kind, same), len(same), n)
        for kind, same in _repeated(done, lambda o: [x.kind for x in o.lines])
    ]
    kitchens = Counter(o.cuisine for o in done)
    best = _most(kitchens)
    middle = median(o.total for o in done) if n >= OFTEN else 0
    close = sum(abs(o.total - middle) <= CLOSE * middle for o in done)
    return Habits(
        delivered=n,
        last=last,
        usual=tuple(usual),
        dish=tuple(dish),
        kitchens=tuple(kitchens.most_common()),
        favourite=(best[0], kitchens[best[0]]) if len(best) == 1 else None,
        spend=max(10, round(middle / 10) * 10) if n >= OFTEN and close >= MOST_CLOSE * n else None,
        recent_kinds=tuple(dict.fromkeys(x.kind for o in done[:3] for x in o.lines)),
        all_kinds=tuple(dict.fromkeys(x.kind for o in done for x in o.lines)),
    )
