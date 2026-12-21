"""ETA formula and its boundaries (pure, no database)."""

import pytest

from app.domain.eta import AVERAGE_SPEED_KMH, ROAD_FACTOR, distance_km, eta_minutes, travel_minutes


def km_for_travel(minutes: float) -> float:
    """Straight-line distance that the formula turns into exactly `minutes` of travel."""
    return minutes * AVERAGE_SPEED_KMH / 60 / ROAD_FACTOR


def test_formula_constants_are_documented_values() -> None:
    assert ROAD_FACTOR == 1.3
    assert AVERAGE_SPEED_KMH == 25.0


def test_zero_distance_is_prep_time_only() -> None:
    assert travel_minutes(0) == 0
    assert eta_minutes([20], 0) == 20


def test_travel_is_linear_in_distance() -> None:
    # 10 km * 1.3 / 25 km/h = 0.52 h = 31.2 min
    assert travel_minutes(10) == pytest.approx(31.2)


def test_exact_whole_minute_does_not_round_up_from_float_noise() -> None:
    # 20 min prep + exactly 10.0 min travel must be 30, not 31.
    assert eta_minutes([20], km_for_travel(10)) == 30


def test_any_fraction_of_a_minute_rounds_up() -> None:
    assert eta_minutes([20], km_for_travel(10.01)) == 31
    assert eta_minutes([20], km_for_travel(9.99)) == 30


def test_items_cook_in_parallel_so_the_slowest_prep_counts() -> None:
    assert eta_minutes([10, 25, 15], 0) == 25


def test_empty_cart_has_no_eta() -> None:
    with pytest.raises(ValueError):
        eta_minutes([], 1.0)


def test_distance_is_symmetric_and_zero_at_the_same_point() -> None:
    a, b = (12.9716, 77.5946), (12.9352, 77.6245)  # Bengaluru centre, Koramangala
    assert distance_km(*a, *a) == 0
    assert distance_km(*a, *b) == pytest.approx(distance_km(*b, *a))
    assert 4 < distance_km(*a, *b) < 6
