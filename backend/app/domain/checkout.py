"""Checkout and order lifecycle rules as pure functions.

Confirmation (what is bound to a confirmation id):
    checkout_fingerprint = sha256(cart fingerprint, delivery address id, label, line)
The cart fingerprint (domain/cart.fingerprint) already covers the items, quantities, current prices,
total, effective diet and allergens, default budget, delivery coordinates and request limits. The
confirmation also stores the cart version. Placing an order recomputes both; any difference means
the user confirmed something other than what would be ordered.

Approvals: the gates come from cart.summarize ("confirmations"). Each needs its own approval, bound
to one preview. See services/checkout.py for how an approval is obtained.

Lifecycle: status is derived from the time since placed_at and a schedule fixed at placement, so it
needs no background worker and survives restarts. The schedule ends exactly at the quoted ETA.
"""

import hashlib
import math
from dataclasses import dataclass
from datetime import datetime, timedelta

from app.domain.cart import CartSummary

PREVIEW_TTL = timedelta(minutes=10)

STATUSES: tuple[str, ...] = ("PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED")
CANCELLED = "CANCELLED"
CANCELLABLE: frozenset[str] = frozenset({"PLACED", "ACCEPTED"})

GATE_QUESTIONS = {
    "OVER_BUDGET_CONFIRMATION_REQUIRED": "This order is ₹{total}, above your usual budget of ₹{budget}. "
    "Do you want to go ahead at ₹{total}?",
    "HIGH_VALUE_CONFIRMATION_REQUIRED": "This order is ₹{total}, which is above ₹2,000. "
    "Please confirm you want to place a ₹{total} order.",
}


@dataclass(frozen=True, slots=True)
class DeliveryAddress:
    id: str
    label: str
    line1: str
    city: str
    lat: float
    lng: float


def checkout_fingerprint(cart_fingerprint: str, address: DeliveryAddress) -> str:
    raw = "|".join((cart_fingerprint, address.id, address.label, address.line1))
    return hashlib.sha256(raw.encode()).hexdigest()


def approval_question(code: str, total: int, budget: int) -> str:
    return GATE_QUESTIONS[code].format(total=total, budget=budget)


def constraint_checks(summary: CartSummary) -> list[dict]:
    """What was checked, in words a user can read back. Statuses never overclaim: allergens that the data
    does not list are "not_guaranteed", never "safe"."""
    pol, s, c = summary.policy, summary.spending, summary.constraints
    item_problems = {p.code for i in summary.items for p in i.problems}
    checks = [
        {
            "check": "diet",
            "status": "fail" if "DIET_CONFLICT" in item_problems else "ok",
            "detail": f"every item fits a {pol.diet} diet"
            if "DIET_CONFLICT" not in item_problems
            else f"an item does not fit a {pol.diet} diet",
        }
    ]
    avoided = sorted(pol.allergens | pol.extra_allergens)
    if avoided:
        statuses = {a["status"] for i in summary.items for a in i.allergen_checks}
        failed = "ALLERGEN_CONFLICT" in item_problems
        checks.append(
            {
                "check": "allergens",
                "status": "fail" if failed else "not_guaranteed",
                "detail": f"avoiding {', '.join(avoided)}: "
                + (
                    "an item contains one"
                    if failed
                    else "no item lists them"
                    + ("; some are not tracked by our data" if "not_tracked" in statuses else "")
                    + ". Restaurant data is not a guarantee."
                ),
            }
        )
    checks.append(
        {
            "check": "delivery_area",
            "status": "fail" if "OUT_OF_DELIVERY_AREA" in item_problems else "ok",
            "detail": f"delivers to {pol.shopper.city}",
        }
    )
    closed = item_problems & {"RESTAURANT_CLOSED", "OUTSIDE_OPENING_HOURS"}
    checks.append({"check": "restaurant_open", "status": "fail" if closed else "ok", "detail": ""})
    if c.max_total is not None:
        checks.append(
            {
                "check": "spending_limit",
                "status": "fail" if s.over_spending_limit else "ok",
                "detail": f"₹{s.total} against your limit ({c.limit_text})",
            }
        )
    for code, label in (
        ("ETA_LIMIT_EXCEEDED", "delivery_time_limit"),
        ("SPICE_LIMIT_EXCEEDED", "spice_limit"),
    ):
        limit = c.max_eta_minutes if code == "ETA_LIMIT_EXCEEDED" else c.max_spice
        if limit is not None:
            checks.append({"check": label, "status": "fail" if code in item_problems else "ok", "detail": ""})
    checks.append(
        {
            "check": "default_budget",
            "status": "needs_approval" if s.over_default_budget else "ok",
            "detail": f"₹{s.total} against your usual ₹{s.default_budget}",
        }
    )
    checks.append(
        {
            "check": "high_value",
            "status": "needs_approval" if s.high_value else "ok",
            "detail": f"₹{s.total} against the ₹{s.high_value_threshold} extra-confirmation threshold",
        }
    )
    return checks


# ---------------------------------------------------------------- lifecycle simulator


@dataclass(frozen=True, slots=True)
class Schedule:
    """Seconds after placed_at at which ACCEPTED, PREPARING, OUT_FOR_DELIVERY and DELIVERED happen."""

    offsets: tuple[int, int, int, int]


def build_schedule(prep_minutes: int, eta_minutes: int, sim_speed: float) -> Schedule:
    """Real-time plan: accepted after 1 min, cooking from 2 min, out for delivery when the slowest dish is
    ready, delivered at the quoted ETA. Divided by sim_speed, rounded up, and kept strictly increasing."""
    real = [60, 120, max(prep_minutes * 60, 180), max(eta_minutes * 60, prep_minutes * 60 + 60, 240)]
    out: list[int] = []
    for seconds in real:
        scaled = max(1, math.ceil(seconds / sim_speed))
        out.append(max(scaled, out[-1] + 1) if out else scaled)
    return Schedule((out[0], out[1], out[2], out[3]))


@dataclass(frozen=True, slots=True)
class Progress:
    status: str
    reached: tuple[tuple[str, datetime], ...]  # in order, with the time each status began
    upcoming: tuple[tuple[str, datetime], ...]  # scheduled, not yet reached (empty once final)
    cancellable: bool

    @property
    def next_change_at(self) -> datetime | None:
        return self.upcoming[0][1] if self.upcoming else None


def progress(
    placed_at: datetime, schedule: Schedule, now: datetime, cancelled_at: datetime | None = None
) -> Progress:
    """The order's state at `now`. Deterministic: same inputs, same answer, on any server, after any
    restart. A cancelled order stops at the moment of cancellation."""
    times = [placed_at] + [placed_at + timedelta(seconds=s) for s in schedule.offsets]
    horizon = min(now, cancelled_at) if cancelled_at else now
    # An order is PLACED from the moment it exists, even if a clock reads slightly earlier.
    reached = [(st, at) for st, at in zip(STATUSES, times, strict=True) if at <= horizon] or [
        ("PLACED", placed_at)
    ]
    if cancelled_at is not None:
        return Progress(CANCELLED, (*reached, (CANCELLED, cancelled_at)), (), False)
    upcoming = tuple((st, at) for st, at in zip(STATUSES, times, strict=True) if at > now)
    status = reached[-1][0]
    return Progress(status, tuple(reached), upcoming, status in CANCELLABLE)
