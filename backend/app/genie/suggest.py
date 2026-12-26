"""Choosing what to suggest, and saying why, from what the menus record: price, rating, time, spice,
kitchen.

Pure: no I/O, no model. Whatever is chosen here already fits the person: diet, allergies, city and limits
are the server's work. The menus hold no portions, calories, ingredients or sales figures, so nothing here
speaks of them, and where a wish can't be looked up ("light") the reply says what Genie went by instead."""

import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass

from app.genie.references import base_name

KITCHENS = (
    "North Indian",
    "South Indian",
    "Chinese",
    "Biryani",
    "Seafood",
    "Street Food",
    "Healthy",
    "Desserts",
)

# Where to look for a wish when the model has not said which kitchens suit it. All of them are tried
# together, so a city without one of them is no problem.
SUITS: dict[str, tuple[str, ...]] = {
    "light": ("Healthy", "South Indian"),
    "healthy": ("Healthy",),
    "filling": ("Biryani", "North Indian", "South Indian"),
    "comfort": ("North Indian", "South Indian", "Biryani"),
    "sweet": ("Desserts",),
}
# The catalogue marks no dish as breakfast or lunch. The hour only decides which kitchens are looked at
# first when somebody asks for nothing in particular; the rest follows, and nothing is hidden or called a
# breakfast dish.
SUITS_HOUR: dict[str, tuple[str, ...]] = {
    "breakfast": ("South Indian", "Street Food", "Healthy"),
    "lunch": ("North Indian", "South Indian", "Biryani", "Chinese", "Seafood", "Healthy"),
    "snack": ("Street Food",),
    "dinner": ("North Indian", "South Indian", "Biryani", "Chinese", "Seafood", "Healthy"),
}
_HOURS = ((5, "breakfast"), (11, "lunch"), (16, "snack"), (19, "dinner"), (23, ""))


def part_of_day(hour: int) -> str:
    """The meal an hour in India usually belongs to; "" at night, when no kitchen is the obvious one."""
    return next((part for start, part in reversed(_HOURS) if hour >= start), "")


_CALLED = {
    "Healthy": "healthy food",
    "Seafood": "seafood",
    "Street Food": "street food",
    "Desserts": "desserts",
    "Biryani": "biryani",
}


# What people name, by the kind of kitchen that makes it, and which kinds come closest to that one. Used only
# when a city has nothing of what was asked for and the model named no kitchen.
_MADE_BY = {
    "Biryani": r"biryanis?|biriyani|pulao",
    "Seafood": r"sea ?food|fish|prawns?|shrimps?|crabs?|lobster|squid",
    "Chinese": r"chinese|noodles?|manchurian|fried rice|momos?|dumplings?|chow ?mein|sushi|ramen|thai|asian",
    "Street Food": r"street food|chaat|vada pav|puri|rolls?",
}
_CLOSEST = {
    "Biryani": ("North Indian",),
    "Seafood": ("South Indian", "North Indian"),
    "Chinese": ("Street Food", "North Indian"),
    "Street Food": ("South Indian", "North Indian"),
}


def near(wanted: str) -> tuple[str, ...]:
    """The kitchens to look in for the closest thing to a dish or cuisine that can't be had."""
    made = next((k for k, rx in _MADE_BY.items() if re.search(rf"\b(?:{rx})\b", wanted.casefold())), "")
    return (made, *_CLOSEST[made]) if made else ()


def food_of(kitchen: str) -> str:
    """A kind of kitchen as the food people ask for."""
    return _CALLED.get(kitchen, f"{kitchen} food")


# Dishes people order beside a meal or between meals, by what they are called. Only their order in a
# suggestion depends on it, and nothing is said about the size of a portion: no menu records one.
_ON_THE_SIDE = re.compile(
    r"^(?:(?:plain|steamed|boiled|white|jeera|cumin) )?rice$|\b(?:raita|papad|pickle|achaar|chutney|curd|dahi|lassi|chaas|"  # noqa: E501
    r"buttermilk|juice|tea|chai|coffee|soda|shake|salad|soup|chikki|vada|samosa|pakora|bhajiya|cutlet|puri|chaat|naan|roti|"
    r"kulcha|bread|fries)s?\b",
    re.IGNORECASE,
)
MEALS = frozenset({"filling", "comfort"})  # wishes for a meal


def on_the_side(name: str) -> bool:
    return bool(_ON_THE_SIDE.search(base_name(name)))


SORT = {"cheap": "cheapest", "quick": "fastest", "top_rated": "top_rated", "hidden_gem": "top_rated"}
BY_KITCHEN = frozenset({"light", "filling", "comfort", "healthy"})  # wishes no menu records


@dataclass(frozen=True)
class Dish:
    """A dish the server has offered, with the facts its result gave."""

    id: str
    name: str
    price: int
    eta: int
    spice: int
    rating: float
    kitchen: str
    place: str  # restaurant id
    place_rating: float
    where: str = ""  # its name

    @property
    def kind(self) -> str:
        return base_name(self.name)


def choose(
    found: Sequence[Dish],
    wishes: Sequence[str] = (),
    *,
    skip: Iterable[str] = (),
    avoid: Iterable[str] = (),
    n: int = 3,
    named: bool = False,
) -> list[Dish]:
    """Up to `n` dishes that differ from each other, best first: rather two different ones than the same dish
    three times, unless that dish was asked for (`named`). `found` is in the server's order. `skip`:
    kinds of dish shown before. `avoid`: kitchens to leave out while there is anything else."""
    seen, away = set(skip), set(avoid)
    pool = [d for d in found if d.kind not in seen]
    if away and any(d.kitchen not in away for d in pool):
        pool = [d for d in pool if d.kitchen not in away]
    if "hidden_gem" in wishes:  # a dish rated above the restaurant it comes from
        pool.sort(key=lambda d: (-(d.rating - d.place_rating) if d.rating >= 4 else 9, -d.rating, d.price))
    if "sweet" not in wishes:  # asked for a meal or for nothing in particular: dessert is the last idea
        pool.sort(key=lambda d: d.kitchen == "Desserts")
    if MEALS & set(wishes) and not named:  # somebody very hungry is not helped by a bowl of plain rice
        pool.sort(key=lambda d: on_the_side(d.name))
    ranked = any(w in SORT for w in wishes)  # "the cheapest": then the order counts more than variety
    rules: list[Callable[[Dish, list[Dish]], bool]] = [
        lambda d, out: all(d.kind != x.kind and d.kitchen != x.kitchen and d.place != x.place for x in out),
        lambda d, out: all(d.kind != x.kind and d.place != x.place for x in out),
        lambda d, out: all(d.kind != x.kind for x in out),
    ]
    if named:
        rules.append(lambda d, out: all(d.kind != x.kind or d.place != x.place for x in out))
    out: list[Dish] = []
    for fits in rules[2:] if ranked else rules:
        for d in pool:
            if len(out) < n and d not in out and fits(d, out):
                out.append(d)
    return out


def winners(dishes: Sequence[Dish], on: str) -> list[int]:
    """The places of the best ones: on price, eta_minutes, rating, mild or spicy."""
    value: Callable[[Dish], float] = {
        "price": lambda d: d.price, "eta_minutes": lambda d: d.eta, "rating": lambda d: -d.rating,
        "mild": lambda d: d.spice, "spicy": lambda d: -d.spice,
    }[on]  # fmt: skip
    best = min(value(d) for d in dishes)
    return [i for i, d in enumerate(dishes) if value(d) == best]


def balance(dishes: Sequence[Dish], *, time: bool = True) -> int:
    """The best all-rounder: for each of rating, price and time, count the others that beat a dish; fewest
    wins. No weights. A tie goes to the higher rating, then the lower price."""
    by: list[Callable[[Dish], float]] = [lambda d: -d.rating, lambda d: d.price]
    if time:
        by.append(lambda d: d.eta)
    behind = [sum(v(x) < v(d) for v in by for x in dishes) for d in dishes]
    return min(range(len(dishes)), key=lambda i: (behind[i], -dishes[i].rating, dishes[i].price, i))


def pick(dishes: Sequence[Dish], wishes: Sequence[str] = ()) -> int:
    """The one Genie would take: the best all-rounder, for a meal among the dishes that are one."""
    idx = list(range(len(dishes)))
    if MEALS & set(wishes):
        idx = [i for i in idx if not on_the_side(dishes[i].name)] or idx
    some = [dishes[i] for i in idx]
    return idx[balance(some) if all(d.rating for d in dishes) else winners(some, "price")[0]]


def ahead(dishes: Sequence[Dish], i: int, *, clearly: bool = False) -> list[tuple[str, int]]:
    """What another option does better than `i`: ("eta_minutes", 2) means that option 2 is the fastest. Biggest
    difference first. `clearly`: only differences worth a sentence of their own: a quarter of an hour, a third
    and ₹80 of the price, 0.4 of the rating."""  # noqa: E501
    d, found = dishes[i], []
    gap: dict[str, Callable[[Dish], float]] = {
        "rating": lambda x: (x.rating - d.rating) / 0.4 if x.rating and d.rating else 0,
        "price": lambda x: min((d.price - x.price) / 80, (d.price - x.price) / max(d.price, 1) / 0.3),
        "eta_minutes": lambda x: (d.eta - x.eta) / 15 if x.eta and d.eta else 0,
    }
    for on, by in gap.items():
        k = winners(dishes, on)[0]
        size = round(by(dishes[k]), 6)
        if size >= 1 or (size > 0 and not clearly):
            found.append((size, on, k))
    return [(on, k) for size, on, k in sorted(found, key=lambda x: -x[0])]


def strengths(dishes: Sequence[Dish], i: int) -> list[str]:
    """What a dish alone leads on among these: rating, price, eta_minutes."""
    return [on for on in ("rating", "price", "eta_minutes") if winners(dishes, on) == [i]]
