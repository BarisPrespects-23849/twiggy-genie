"""Pure checkout rules: the lifecycle schedule, progress at any instant, and the checkout fingerprint."""

from datetime import UTC, datetime, timedelta

import pytest

from app.domain.checkout import (
    STATUSES,
    DeliveryAddress,
    build_schedule,
    checkout_fingerprint,
    progress,
)

T0 = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)


def at(seconds: float) -> datetime:
    return T0 + timedelta(seconds=seconds)


def test_real_time_schedule() -> None:
    assert build_schedule(prep_minutes=20, eta_minutes=35, sim_speed=1).offsets == (60, 120, 1200, 2100)
    # Quick dishes still take a believable minimum; delivery is always after cooking.
    assert build_schedule(prep_minutes=1, eta_minutes=1, sim_speed=1).offsets == (60, 120, 180, 240)
    assert build_schedule(prep_minutes=40, eta_minutes=30, sim_speed=1).offsets == (60, 120, 2400, 2460)


@pytest.mark.parametrize("speed", [1, 1.5, 7, 60, 600, 3600])
@pytest.mark.parametrize(("prep", "eta"), [(5, 10), (20, 35), (45, 30), (90, 120)])
def test_schedule_is_strictly_increasing_at_every_speed(speed: float, prep: int, eta: int) -> None:
    offsets = build_schedule(prep, eta, speed).offsets
    assert len(offsets) == 4 and offsets[0] >= 1
    assert all(a < b for a, b in zip(offsets, offsets[1:], strict=False))


def test_speed_divides_time_and_rounds_up() -> None:
    assert build_schedule(20, 35, 60).offsets == (1, 2, 20, 35)
    assert build_schedule(20, 35, 7).offsets == (9, 18, 172, 300)
    assert build_schedule(20, 35, 3600).offsets == (1, 2, 3, 4)  # collapsed, still ordered


def test_status_changes_exactly_at_each_offset() -> None:
    sched = build_schedule(20, 35, 1)
    expected = dict(zip(sched.offsets, STATUSES[1:], strict=True))
    for offset, status in expected.items():
        assert progress(T0, sched, at(offset - 0.001)).status != status
        assert progress(T0, sched, at(offset)).status == status
    assert progress(T0, sched, at(0)).status == "PLACED"


def test_progress_reports_timeline_and_next_change() -> None:
    sched = build_schedule(20, 35, 1)
    p = progress(T0, sched, at(150))
    assert p.status == "PREPARING" and not p.cancellable
    assert [s for s, _ in p.reached] == ["PLACED", "ACCEPTED", "PREPARING"]
    assert [s for s, _ in p.upcoming] == ["OUT_FOR_DELIVERY", "DELIVERED"]
    assert p.next_change_at == at(1200)
    done = progress(T0, sched, at(10**6))
    assert done.status == "DELIVERED" and done.next_change_at is None and done.upcoming == ()


def test_only_placed_and_accepted_are_cancellable() -> None:
    sched = build_schedule(20, 35, 1)
    assert [progress(T0, sched, at(s)).cancellable for s in (0, 60, 120, 1200, 2100)] == [
        True,
        True,
        False,
        False,
        False,
    ]


def test_a_clock_slightly_behind_still_reports_placed() -> None:
    p = progress(T0, build_schedule(20, 35, 1), at(-5))
    assert p.status == "PLACED" and p.reached == (("PLACED", T0),)


def test_cancellation_freezes_the_timeline() -> None:
    sched = build_schedule(20, 35, 1)
    p = progress(T0, sched, now=at(10**6), cancelled_at=at(90))
    assert p.status == "CANCELLED" and not p.cancellable and p.upcoming == ()
    assert [s for s, _ in p.reached] == ["PLACED", "ACCEPTED", "CANCELLED"]


def test_same_inputs_same_answer() -> None:
    sched = build_schedule(17, 41, 3)
    assert progress(T0, sched, at(500)) == progress(T0, sched, at(500))


ADDR = DeliveryAddress(id="a1", label="Home", line1="1 MG Road", city="Bengaluru", lat=12.97, lng=77.59)


@pytest.mark.parametrize(
    "changed",
    [
        DeliveryAddress("a2", "Home", "1 MG Road", "Bengaluru", 12.97, 77.59),
        DeliveryAddress("a1", "Office", "1 MG Road", "Bengaluru", 12.97, 77.59),
        DeliveryAddress("a1", "Home", "221B Baker Street", "Bengaluru", 12.97, 77.59),
    ],
    ids=["address id", "label", "line1"],
)
def test_fingerprint_covers_the_address(changed: DeliveryAddress) -> None:
    assert checkout_fingerprint("cart", ADDR) != checkout_fingerprint("cart", changed)


def test_fingerprint_covers_the_cart() -> None:
    assert checkout_fingerprint("cart-a", ADDR) != checkout_fingerprint("cart-b", ADDR)
    assert checkout_fingerprint("cart-a", ADDR) == checkout_fingerprint("cart-a", ADDR)
