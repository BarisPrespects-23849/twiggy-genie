"""Explainable ranking with no hand-tuned weights.

Mandatory constraints are applied first; ranking only orders what is already allowed.

"recommended" (default) orders by:
  1. how well the dish matches the query text: every word in the dish name beats a match through
     the cuisine ("biryani" ranks Paneer Biryani above an unrelated dish from a Biryani restaurant);
  2. Pareto tier on (dish rating up, ETA down, price down). Tier 1 holds options that no other match
     beats on all three at once; tier 2 is what remains after removing tier 1, and so on. This says
     "never recommend X when Y is at least as good on rating, time and price", without weights;
  3. within a tier: rating, then ETA, then price, then restaurant rating, then id (fully deterministic).

The other modes are plain lexicographic orders the user can ask for: fastest, cheapest, top_rated.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Scored:
    id: str
    query_quality: int  # 2 = all query words in the dish name, 1 = matched via cuisine, 0 = no query
    rating: float
    eta: int
    price: int
    restaurant_rating: float


def _dominates(a: Scored, b: Scored) -> bool:
    better_or_equal = a.rating >= b.rating and a.eta <= b.eta and a.price <= b.price
    strictly = a.rating > b.rating or a.eta < b.eta or a.price < b.price
    return better_or_equal and strictly


def pareto_tiers(items: Sequence[Scored]) -> dict[str, int]:
    """Tier per id (0 = not dominated by anything). Sorting by rating first means a dish can only be
    dominated by one earlier in the order, so each dish is checked against the tiers built so far."""
    order = sorted(items, key=lambda s: (-s.rating, s.eta, s.price, s.id))
    tiers: list[list[Scored]] = []
    result: dict[str, int] = {}
    for item in order:
        placed = False
        for level, members in enumerate(tiers):
            if not any(_dominates(m, item) for m in members):
                members.append(item)
                result[item.id] = level
                placed = True
                break
        if not placed:
            tiers.append([item])
            result[item.id] = len(tiers) - 1
    return result


def sort_key(mode: str, tiers: dict[str, int]) -> Callable[[Scored], tuple]:
    if mode == "fastest":
        return lambda s: (s.eta, -s.rating, s.price, s.id)
    if mode == "cheapest":
        return lambda s: (s.price, -s.rating, s.eta, s.id)
    if mode == "top_rated":
        return lambda s: (-s.rating, -s.restaurant_rating, s.eta, s.price, s.id)
    return lambda s: (-s.query_quality, tiers[s.id], -s.rating, s.eta, s.price, -s.restaurant_rating, s.id)


def rank(items: Sequence[Scored], mode: str) -> tuple[list[Scored], dict[str, int]]:
    tiers = pareto_tiers(items) if mode == "recommended" else {}
    return sorted(items, key=sort_key(mode, tiers)), tiers


def badges(items: Sequence[Scored]) -> dict[str, list[str]]:
    """Facts relative to the other matches (ties share the badge)."""
    out: dict[str, list[str]] = {s.id: [] for s in items}
    if not items:
        return out
    best_rating = max(s.rating for s in items)
    fastest = min(s.eta for s in items)
    cheapest = min(s.price for s in items)
    for s in items:
        if s.rating == best_rating:
            out[s.id].append("highest_rated")
        if s.eta == fastest:
            out[s.id].append("fastest")
        if s.price == cheapest:
            out[s.id].append("cheapest")
    return out
