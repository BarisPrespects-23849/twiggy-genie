"""Cart rules as pure functions. No database, no I/O.

The cart adds no safety rule of its own. Every dish check goes through `discovery.evaluate`, the same
function search and menus use, with a policy built by `policy.build_policy` from the profile plus the
cart's persisted request constraints. What lives here is what only a cart has:

- request constraints that persist across edits and only tighten (`CartConstraints`);
- quantities, integer totals and the three independent spending gates;
- the checkout status and a fingerprint that Phase 2C's preview will bind to;
- item references ("last") and deterministic replacement candidates ("less spicy", "cheaper", "faster").

Money is integer rupees throughout (the catalogue has no paise). There are no fees or taxes: the
total is the sum of the lines, computed from current catalogue prices, never from client input.
"""

import hashlib
import json
from collections.abc import Collection, Sequence
from dataclasses import dataclass, field, replace
from datetime import time
from typing import Literal

from app.domain.constants import HIGH_VALUE_THRESHOLD, MAX_CART_LINES, MAX_QUANTITY, MIN_QUANTITY
from app.domain.discovery import DishRow, DishView, Evaluated, RestaurantRow, dish_view, evaluate
from app.domain.eta import distance_km, eta_minutes
from app.domain.policy import Criteria, Policy, Shopper, build_policy, stricter_diet, words

# ---------------------------------------------------------------- persisted request constraints


@dataclass(frozen=True, slots=True)
class CartConstraints:
    """Limits the user stated during the conversation. They narrow the profile and never loosen it."""

    diet: str | None = None
    allergens: frozenset[str] = frozenset()
    extra_allergens: frozenset[str] = frozenset()
    # Strict spending limit, as the user said it. "up to ₹700" -> max_total=700 (total ≤ 700);
    # "under ₹700" -> max_total=700, max_total_exclusive=True (total < 700). Money is whole rupees,
    # so the effective cap is exact either way (see spending_cap).
    max_total: int | None = None
    max_total_exclusive: bool = False
    max_eta_minutes: int | None = None
    max_spice: int | None = None

    def tightened(self, other: "CartConstraints") -> tuple["CartConstraints", list[str]]:
        """Merge, keeping the stricter value of each field. Returns the new constraints and what changed."""
        changes: list[str] = []
        diet = self.diet
        if other.diet is not None:
            diet = other.diet if diet is None else stricter_diet(diet, other.diet)
            if diet != self.diet:
                changes.append(f"diet: {diet}")
        allergens = self.allergens | other.allergens
        extra = self.extra_allergens | other.extra_allergens
        if new := (allergens - self.allergens) | (extra - self.extra_allergens):
            changes.append(f"also avoiding: {', '.join(sorted(new))}")

        def lower(a: int | None, b: int | None, label: str) -> int | None:
            value = b if a is None else a if b is None else min(a, b)
            if value != a:
                changes.append(f"{label}: {value}")
            return value

        # The spending limit with the lower effective cap wins; on a tie the existing one is kept.
        limit_from = self
        if other.spending_cap is not None and (
            self.spending_cap is None or other.spending_cap < self.spending_cap
        ):
            limit_from = other
            changes.append(f"spending limit: {other.limit_text}")
        merged = CartConstraints(
            diet=diet,
            allergens=allergens,
            extra_allergens=extra,
            max_total=limit_from.max_total,
            max_total_exclusive=limit_from.max_total_exclusive,
            max_eta_minutes=lower(self.max_eta_minutes, other.max_eta_minutes, "delivery within minutes"),
            max_spice=lower(self.max_spice, other.max_spice, "maximum spice"),
        )
        return merged, changes

    @property
    def spending_cap(self) -> int | None:
        """The highest total allowed, in whole rupees."""
        if self.max_total is None:
            return None
        return self.max_total - 1 if self.max_total_exclusive else self.max_total

    @property
    def limit_text(self) -> str:
        return (
            ""
            if self.max_total is None
            else f"{'under' if self.max_total_exclusive else 'up to'} ₹{self.max_total}"
        )

    def to_criteria(self) -> Criteria:
        return Criteria(
            diet=self.diet,
            exclude_allergens=tuple(sorted(self.allergens)),
            exclude_extra_allergens=tuple(sorted(self.extra_allergens)),
            max_eta_minutes=self.max_eta_minutes,
            max_spice=self.max_spice,
        )

    def is_empty(self) -> bool:
        return self == CartConstraints()

    def released(self, r: "Release") -> tuple["CartConstraints", list[str], bool]:
        """Remove exactly what `r` names and nothing else. Returns the new constraints, what changed, and
        whether a safety restriction (diet or allergen) was removed: that part needs a signed-in session,
        and so does removing the spending limit (the caller compares `max_total`).
        The profile is never involved: it stays the safety floor whatever is released here."""
        new, changes = self, []
        if "max_total" in r.limits and self.max_total is not None:
            new = replace(new, max_total=None, max_total_exclusive=False)
            changes.append(f"spending limit removed ({self.limit_text})")
        if "max_eta_minutes" in r.limits and self.max_eta_minutes is not None:
            new = replace(new, max_eta_minutes=None)
            changes.append(f"delivery-time limit removed ({self.max_eta_minutes} min)")
        if "max_spice" in r.limits and self.max_spice is not None:
            new = replace(new, max_spice=None)
            changes.append(f"spice limit removed ({self.max_spice})")
        safety = False
        if r.diet and self.diet is not None:
            new, safety = replace(new, diet=None), True
            changes.append(f"requested diet removed ({self.diet}); your profile diet still applies")
        drop = self.allergens if r.all_allergens else self.allergens & r.allergens
        drop_extra = self.extra_allergens if r.all_allergens else self.extra_allergens & r.extra_allergens
        if drop or drop_extra:
            new = replace(
                new, allergens=self.allergens - drop, extra_allergens=self.extra_allergens - drop_extra
            )
            safety = True
            names = ", ".join(sorted(drop | drop_extra))
            changes.append(f"no longer avoiding (request only): {names}; your profile allergens still apply")
        return new, changes, safety


LIMIT_NAMES = ("max_total", "max_eta_minutes", "max_spice")  # request limits: never safety restrictions
# What an agent credential may release on its own. The spending limit is the user's word about their money:
# only the signed-in user loosens it, or it ends when the order it was stated for is placed.
AGENT_LIMIT_NAMES = ("max_eta_minutes", "max_spice")


@dataclass(frozen=True, slots=True)
class Release:
    """What to remove from the cart's request constraints. Each item is independent: removing an
    allergen never touches the diet or any limit, and removing a limit never touches safety."""

    limits: frozenset[str] = frozenset()  # a subset of LIMIT_NAMES
    diet: bool = False
    allergens: frozenset[str] = frozenset()  # canonical allergens
    extra_allergens: frozenset[str] = frozenset()  # custom terms ("fish", "sesame")
    all_allergens: bool = False

    def is_empty(self) -> bool:
        return not (self.limits or self.diet or self.allergens or self.extra_allergens or self.all_allergens)


def cart_policy(shopper: Shopper, constraints: CartConstraints) -> Policy:
    return build_policy(shopper, constraints.to_criteria())


# ---------------------------------------------------------------- lines and problems


@dataclass(frozen=True, slots=True)
class Line:
    dish: DishRow
    restaurant: RestaurantRow
    quantity: int
    position: int

    @property
    def total(self) -> int:
        return self.dish.price * self.quantity


@dataclass(frozen=True, slots=True)
class Problem:
    """A structured, explainable reason. `code` is stable for agents; `message` is for people."""

    code: str
    message: str
    detail: dict = field(default_factory=dict)


# Order in which reasons are reported: safety first, then availability, then the user's limits.
PROBLEM_ORDER = (
    "ALLERGEN_CONFLICT",
    "DIET_CONFLICT",
    "OUT_OF_DELIVERY_AREA",
    "RESTAURANT_CLOSED",
    "OUTSIDE_OPENING_HOURS",
    "ETA_LIMIT_EXCEEDED",
    "SPICE_LIMIT_EXCEEDED",
)


def dish_problems(policy: Policy, e: Evaluated) -> list[Problem]:
    """Why this dish cannot be in this user's cart (empty = it can)."""
    d, r, c = e.dish, e.restaurant, policy.criteria
    name = dish_view(policy, e).name
    out: list[Problem] = []
    for f in e.failures:
        if f.code == "ALLERGEN_CONFLICT":
            found = f.detail.split(",")
            sources = {
                a: "declared" if a in e.allergens.declared else "inferred from the name" for a in found
            }
            out.append(
                Problem(
                    "ALLERGEN_CONFLICT",
                    f"{name} contains {', '.join(f'{a} ({s})' for a, s in sources.items())}, "
                    "which you need to avoid.",
                    {"allergens": found, "sources": sources},
                )
            )
        elif f.code == "DIET_CONFLICT":
            out.append(
                Problem(
                    "DIET_CONFLICT",
                    f"{name} is {d.veg_type}{'' if d.jain_friendly else ' (not Jain)'}; "
                    f"your diet is {policy.diet}.",
                    {"veg_type": d.veg_type, "jain_friendly": d.jain_friendly, "diet": policy.diet},
                )
            )
        elif f.code == "OUT_OF_DELIVERY_AREA":
            out.append(
                Problem(
                    "OUT_OF_DELIVERY_AREA",
                    f"This restaurant is in {r.city}; your delivery address is in {policy.shopper.city}.",
                    {"restaurant_city": r.city, "delivery_city": policy.shopper.city},
                )
            )
        elif f.code == "RESTAURANT_CLOSED":
            out.append(Problem("RESTAURANT_CLOSED", "This restaurant is closed and cannot take orders."))
        elif f.code == "OUTSIDE_OPENING_HOURS":
            out.append(
                Problem("OUTSIDE_OPENING_HOURS", f"This restaurant is open {r.open_hours} (India time).")
            )
        elif f.code == "MAX_ETA" and r.city == policy.shopper.city:
            out.append(
                Problem(
                    "ETA_LIMIT_EXCEEDED",
                    f"About {e.eta} min to you, over your {c.max_eta_minutes}-minute limit.",
                    {"eta_minutes": e.eta, "max_eta_minutes": c.max_eta_minutes},
                )
            )
        elif f.code == "MAX_SPICE":
            out.append(
                Problem(
                    "SPICE_LIMIT_EXCEEDED",
                    f"Spice level {d.spice_level}, above your maximum of {c.max_spice}.",
                    {"spice_level": d.spice_level, "max_spice": c.max_spice},
                )
            )
    return sorted(out, key=lambda p: PROBLEM_ORDER.index(p.code))


def quantity_problem(quantity: int) -> Problem | None:
    if isinstance(quantity, bool) or not MIN_QUANTITY <= quantity <= MAX_QUANTITY:
        return Problem(
            "INVALID_QUANTITY",
            f"Quantity must be a whole number from {MIN_QUANTITY} to {MAX_QUANTITY}.",
            {"min": MIN_QUANTITY, "max": MAX_QUANTITY, "requested": quantity},
        )
    return None


def spending_limit_problem(
    new_total: int, limit: "CartConstraints", unit_price: int, room: int, *, more: bool
) -> Problem | None:
    """`room` is the money left for this change under the limit; `more` says whether units would be added
    to what is already in the cart (add, increase) or replace it (replace)."""
    cap = limit.spending_cap
    if cap is None or new_total <= cap:
        return None
    fit = max(0, room) // unit_price
    what = "more of this dish" if more else "of this dish"
    return Problem(
        "SPENDING_LIMIT_EXCEEDED",
        f"That would make the total ₹{new_total}, which breaks your limit ({limit.limit_text}). "
        + (f"At most {fit} {what} fit{'s' if fit == 1 else ''}." if fit else "No more of this dish fits."),
        {
            "max_total": limit.max_total,
            "max_total_exclusive": limit.max_total_exclusive,
            "attempted_total": new_total,
            "max_affordable_quantity": fit,
        },
    )


def lines_problem(line_count: int) -> Problem | None:
    if line_count > MAX_CART_LINES:
        return Problem(
            "CART_FULL",
            f"A cart can hold at most {MAX_CART_LINES} different dishes.",
            {"max": MAX_CART_LINES},
        )
    return None


# ---------------------------------------------------------------- allergen honesty


AllergenStatus = Literal["contains_declared", "contains_inferred", "not_listed", "not_tracked"]


def allergen_checks(policy: Policy, e: Evaluated) -> list[dict]:
    """Per avoided allergen, what the data says. "not_listed" means the restaurant's data does not list
    it, which is not a guarantee; "not_tracked" means our data has no field for it at all (e.g. fish),
    so only the dish name was checked."""
    out = []
    for a in sorted(policy.allergens):
        status: AllergenStatus = (
            "contains_declared"
            if a in e.allergens.declared
            else "contains_inferred"
            if a in e.allergens.inferred
            else "not_listed"
        )
        out.append({"allergen": a, "status": status})
    name_words = set(words(e.dish.name))
    for a in sorted(policy.extra_allergens):
        hit = a in e.allergens.all or a in name_words
        out.append({"allergen": a, "status": "contains_inferred" if hit else "not_tracked"})
    return out


ALLERGEN_NOTICE = (
    "Allergen information comes from restaurant data. A dish that does not list an allergen is not "
    "guaranteed free of it, and cross-contamination is not recorded. Check with the restaurant if an "
    "allergy is severe."
)


# ---------------------------------------------------------------- the cart as a whole


@dataclass(frozen=True, slots=True)
class ItemView:
    dish: DishView
    quantity: int
    line_total: int
    position: int
    allergen_checks: tuple[dict, ...]
    problems: tuple[Problem, ...]


@dataclass(frozen=True, slots=True)
class Spending:
    subtotal: int
    total: int
    default_budget: int
    over_default_budget: bool
    spending_limit: int | None
    spending_limit_exclusive: bool
    over_spending_limit: bool
    high_value_threshold: int
    high_value: bool


@dataclass(frozen=True, slots=True)
class CartSummary:
    version: int
    fingerprint: str
    restaurant: RestaurantRow | None
    items: tuple[ItemView, ...]
    item_count: int
    spending: Spending
    eta_minutes: int | None
    constraints: CartConstraints
    policy: Policy
    blocking: tuple[Problem, ...]
    confirmations: tuple[Problem, ...]
    allergen_notice: str | None

    @property
    def ready_for_checkout(self) -> bool:
        return not self.blocking


def spending(total: int, shopper: Shopper, constraints: CartConstraints) -> Spending:
    return Spending(
        subtotal=total,
        total=total,
        default_budget=shopper.default_budget,
        over_default_budget=total > shopper.default_budget,
        spending_limit=constraints.max_total,
        spending_limit_exclusive=constraints.max_total_exclusive,
        over_spending_limit=constraints.spending_cap is not None and total > constraints.spending_cap,
        high_value_threshold=HIGH_VALUE_THRESHOLD,
        high_value=total > HIGH_VALUE_THRESHOLD,
    )


def fingerprint(
    shopper: Shopper, policy: Policy, constraints: CartConstraints, lines: Sequence[Line], total: int
) -> str:
    """Everything checkout depends on. Phase 2C's preview stores it; placing the order recomputes it,
    so a change to the items, a price, the profile's diet, allergens or budget, the delivery point or the
    request constraints all invalidate an earlier confirmation."""
    payload = {
        "lines": sorted((ln.dish.id, ln.quantity, ln.dish.price) for ln in lines),
        "total": total,
        "diet": policy.diet,
        "allergens": sorted(policy.allergens),
        "extra_allergens": sorted(policy.extra_allergens),
        "budget": shopper.default_budget,
        "delivery": [shopper.city, round(shopper.lat, 6), round(shopper.lng, 6)],
        "max_total": constraints.max_total,
        "max_total_exclusive": constraints.max_total_exclusive,
        "max_eta": constraints.max_eta_minutes,
        "max_spice": constraints.max_spice,
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def summarize(
    shopper: Shopper,
    constraints: CartConstraints,
    lines: Sequence[Line],
    version: int,
    *,
    enforce_hours: bool = False,
    now: time | None = None,
) -> CartSummary:
    """The authoritative cart: re-checks every line against the CURRENT profile, constraints and
    catalogue, so a profile change or a restaurant closing shows up here and blocks checkout."""
    policy = cart_policy(shopper, constraints)
    ordered = sorted(lines, key=lambda ln: ln.position)
    items = []
    for ln in ordered:
        e = evaluate(policy, ln.restaurant, ln.dish, enforce_hours=enforce_hours, now=now)
        items.append(
            ItemView(
                dish=dish_view(policy, e),
                quantity=ln.quantity,
                line_total=ln.total,
                position=ln.position,
                allergen_checks=tuple(allergen_checks(policy, e)),
                problems=tuple(dish_problems(policy, e)),
            )
        )
    total = sum(ln.total for ln in ordered)
    money = spending(total, shopper, constraints)

    blocking: list[Problem] = []
    if not ordered:
        blocking.append(Problem("CART_EMPTY", "The cart is empty."))
    for item in items:
        for p in item.problems:
            blocking.append(replace(p, detail={**p.detail, "dish_id": item.dish.id}))
    if len({ln.restaurant.id for ln in ordered}) > 1:  # defensive: the service never allows this
        blocking.append(Problem("MULTIPLE_RESTAURANTS", "A cart can only hold dishes from one restaurant."))
    if money.over_spending_limit:
        blocking.append(
            Problem(
                "SPENDING_LIMIT_EXCEEDED",
                f"The total ₹{total} breaks your limit ({constraints.limit_text}). Remove or reduce items.",
                {
                    "max_total": constraints.max_total,
                    "max_total_exclusive": constraints.max_total_exclusive,
                    "total": total,
                },
            )
        )

    confirmations: list[Problem] = []
    if money.over_default_budget:
        confirmations.append(
            Problem(
                "OVER_BUDGET_CONFIRMATION_REQUIRED",
                f"The total ₹{total} is above your usual budget of ₹{shopper.default_budget}. "
                "Ask the user to approve it; the approval applies only to the preview it was given for.",
                {"total": total, "default_budget": shopper.default_budget},
            )
        )
    if money.high_value:
        confirmations.append(
            Problem(
                "HIGH_VALUE_CONFIRMATION_REQUIRED",
                f"The total ₹{total} is above ₹{HIGH_VALUE_THRESHOLD}. This needs an extra confirmation "
                "from the user at checkout, separate from any budget approval.",
                {"total": total, "threshold": HIGH_VALUE_THRESHOLD},
            )
        )

    eta = None
    if ordered:
        r = ordered[0].restaurant
        if r.city == shopper.city:  # a restaurant in another city never delivers: no time to give
            eta = eta_minutes(
                [ln.dish.prep_minutes for ln in ordered],
                distance_km(shopper.lat, shopper.lng, r.lat, r.lng),
            )
    return CartSummary(
        version=version,
        fingerprint=fingerprint(shopper, policy, constraints, ordered, total),
        restaurant=ordered[0].restaurant if ordered else None,
        items=tuple(items),
        item_count=sum(ln.quantity for ln in ordered),
        spending=money,
        eta_minutes=eta,
        constraints=constraints,
        policy=policy,
        blocking=tuple(blocking),
        confirmations=tuple(confirmations),
        allergen_notice=ALLERGEN_NOTICE if (policy.allergens or policy.extra_allergens) else None,
    )


# ---------------------------------------------------------------- references and replacements


def resolve_ref(lines: Sequence[Line], ref: str) -> Line | None:
    """A line by dish id, or "last" for the most recently added line (replacements keep their place)."""
    key = ref.strip()
    if key.lower() == "last":
        return max(lines, key=lambda ln: ln.position, default=None)
    return next((ln for ln in lines if ln.dish.id == key.upper()), None)


Strategy = Literal["similar", "less_spicy", "cheaper", "faster"]
STRATEGIES: tuple[str, ...] = ("similar", "less_spicy", "cheaper", "faster")
COMPARISONS = {"less_spicy": "less spicy", "cheaper": "cheaper", "faster": "faster to arrive"}


@dataclass(frozen=True, slots=True)
class Candidate:
    evaluated: Evaluated
    why: tuple[str, ...]


def comparison_misses(
    target: Evaluated, candidate: Evaluated, comparisons: Collection[str], *, others_eta: int = 0
) -> list[str]:
    """Which of the requested comparisons the candidate does not strictly meet (empty = all met). The only
    place "less spicy", "cheaper" and "faster" are defined: equal is never enough. Faster is about the
    delivery: with a slower dish still in the cart (`others_eta`), no swap makes the order arrive sooner."""
    d, t = candidate.dish, target.dish
    met = {
        "less_spicy": d.spice_level < t.spice_level,
        "cheaper": d.price < t.price,
        "faster": max(candidate.eta, others_eta) < max(target.eta, others_eta),
    }
    return [c for c in COMPARISONS if c in comparisons and not met[c]]


def replacement_candidates(
    policy: Policy,
    target: Evaluated,
    evaluated: Sequence[Evaluated],
    strategies: Collection[str],
    *,
    exclude: frozenset[str],
    max_unit_price: int | None,
    others_eta: int = 0,
    limit: int = 3,
) -> list[Candidate]:
    """Deterministic alternatives for one dish, all of which could be added right now.

    Every candidate passes the full policy (diet, allergens, availability, persisted limits), fits the
    spending limit and strictly meets every requested comparison; there is no fallback to a weaker one.
    Ordering has no weights: shared name words first (a "paneer" dish for a paneer dish), then price
    (closest), then rating, then dish id; "cheaper" puts rating before price.
    - similar: any other dish.
    - less_spicy, faster: a different dish, not another size of the same one.
    - cheaper: a smaller size of the same dish is a valid answer.
    """
    if unknown := set(strategies) - set(STRATEGIES):
        raise ValueError(f"unknown strategy {sorted(unknown)}")
    t = target.dish
    target_words = set(words(t.base_name))
    out = []
    for e in evaluated:
        d = e.dish
        if d.id == t.id or d.id in exclude or not e.ok:
            continue
        if max_unit_price is not None and d.price > max_unit_price:
            continue
        if comparison_misses(target, e, strategies, others_eta=others_eta):
            continue
        if {"less_spicy", "faster"} & set(strategies) and d.base_name == t.base_name:
            continue
        shared = len(target_words & set(words(d.base_name)))
        if "cheaper" in strategies:
            key = (-shared, -d.rating, t.price - d.price, d.id)
        else:
            key = (-shared, abs(d.price - t.price), -d.rating, d.id)
        why = [f"spice {d.spice_level} (was {t.spice_level})"] if "less_spicy" in strategies else []
        if "faster" in strategies:
            why.append(f"about {e.eta} min (was {target.eta})")
        diff = d.price - t.price
        sign = "+" if diff > 0 else "−" if diff < 0 else "±"
        why += [f"₹{d.price} ({sign}₹{abs(diff)})", f"rated {d.rating}"]
        if shared:
            why.insert(0, "similar dish")
        out.append((key, Candidate(e, tuple(why))))
    out.sort(key=lambda x: x[0])
    return [c for _, c in out[:limit]]


def no_replacement_text(
    policy: Policy,
    target: Evaluated,
    evaluated: Sequence[Evaluated],
    strategies: Collection[str],
    *,
    exclude: frozenset[str],
    max_unit_price: int | None,
    others_eta: int = 0,
) -> str:
    """Why `replacement_candidates` found nothing: nothing here compares that way, or what does is ruled
    out by the user's diet, allergens or limits."""
    name = dish_view(policy, target).name
    asked = " and ".join(COMPARISONS[c] for c in COMPARISONS if c in strategies)
    if "faster" in strategies and others_eta >= target.eta:
        return f"Swapping {name} can't make the order faster: another dish in the cart takes as long."
    better = [
        e
        for e in evaluated
        if e.dish.id != target.dish.id
        and e.dish.id not in exclude
        and not comparison_misses(target, e, strategies, others_eta=others_eta)
        and not ({"less_spicy", "faster"} & set(strategies) and e.dish.base_name == target.dish.base_name)
    ]
    if not better:
        return (
            f"Nothing at this restaurant is {asked} than {name}." if asked else "There is no other dish here."
        )
    reasons = []
    if any(f.code == "ALLERGEN_CONFLICT" for e in better for f in e.failures):
        reasons.append("your allergens")
    if any(f.code == "DIET_CONFLICT" for e in better for f in e.failures):
        reasons.append(f"your {policy.diet} diet")
    if any(f.category == "availability" for e in better for f in e.failures):
        reasons.append("the restaurant being closed")
    if any(f.code in ("MAX_ETA", "MAX_SPICE") for e in better for f in e.failures):
        reasons.append("your delivery-time or spice limit")
    if max_unit_price is not None and any(e.ok and e.dish.price > max_unit_price for e in better):
        reasons.append("your spending limit")
    ruled_out = ", ".join(reasons) or "your limits"
    what = f"dish that is {asked} than {name}" if asked else "other dish"
    return f"Every {what} at this restaurant is ruled out by {ruled_out}."
