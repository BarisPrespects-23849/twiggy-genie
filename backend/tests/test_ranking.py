"""Ranking: Pareto tiers, sort modes, badges and determinism (pure)."""

import random

from app.domain.ranking import Scored, _dominates, badges, pareto_tiers, rank


def s(id: str, rating: float, eta: int, price: int, quality: int = 1, rr: float = 4.0) -> Scored:
    return Scored(id, quality, rating, eta, price, rr)


def test_domination_needs_at_least_as_good_on_all_and_better_on_one() -> None:
    assert _dominates(s("a", 4.5, 20, 200), s("b", 4.5, 25, 200))
    assert not _dominates(s("a", 4.5, 20, 200), s("b", 4.5, 20, 200))  # identical: neither dominates
    assert not _dominates(s("a", 4.8, 30, 200), s("b", 4.5, 20, 200))  # trade-off


def test_pareto_tiers() -> None:
    items = [
        s("best_rated", 4.9, 40, 300),
        s("fastest", 4.0, 15, 300),
        s("cheapest", 4.0, 40, 100),
        s("dominated", 3.9, 41, 301),  # beaten by every tier-0 item
        s("dominated_twice", 3.8, 45, 350),  # beaten by "dominated" too
    ]
    tiers = pareto_tiers(items)
    assert tiers == {"best_rated": 0, "fastest": 0, "cheapest": 0, "dominated": 1, "dominated_twice": 2}


def test_recommended_puts_query_quality_before_tier() -> None:
    exact = s("exact", 3.5, 60, 500, quality=2)
    via_cuisine = s("via_cuisine", 5.0, 10, 50, quality=1)
    ordered, _ = rank([via_cuisine, exact], "recommended")
    assert [x.id for x in ordered] == ["exact", "via_cuisine"]


def test_recommended_within_a_tier_orders_by_rating_then_eta_then_price() -> None:
    a = s("a", 4.5, 30, 200)
    b = s("b", 4.7, 45, 200)  # tier 0 with a (trade-off), higher rating
    c = s("c", 4.5, 30, 250)  # dominated by a
    ordered, tiers = rank([c, a, b], "recommended")
    assert [x.id for x in ordered] == ["b", "a", "c"]
    assert tiers["c"] == 1


def test_lexicographic_modes() -> None:
    items = [s("a", 4.5, 30, 200), s("b", 4.9, 45, 150), s("c", 4.0, 20, 300)]
    assert [x.id for x in rank(items, "fastest")[0]] == ["c", "a", "b"]
    assert [x.id for x in rank(items, "cheapest")[0]] == ["b", "a", "c"]
    assert [x.id for x in rank(items, "top_rated")[0]] == ["b", "a", "c"]


def test_ties_break_on_id_so_order_never_depends_on_input_order() -> None:
    items = [s(f"D{i:04d}", 4.0 + (i % 3) / 10, 20 + i % 4, 100 + i % 5) for i in range(60)]
    expected = {mode: [x.id for x in rank(items, mode)[0]] for mode in ("recommended", "fastest", "cheapest")}
    rng = random.Random(7)
    for _ in range(20):
        shuffled = items[:]
        rng.shuffle(shuffled)
        for mode, ids in expected.items():
            assert [x.id for x in rank(shuffled, mode)[0]] == ids


def test_badges_are_shared_on_ties() -> None:
    out = badges([s("a", 4.8, 20, 100), s("b", 4.8, 25, 100), s("c", 4.0, 20, 300)])
    assert out == {
        "a": ["highest_rated", "fastest", "cheapest"],
        "b": ["highest_rated", "cheapest"],
        "c": ["fastest"],
    }
    assert badges([]) == {}
