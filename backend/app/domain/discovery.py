"""The discovery engine: pure functions over catalogue rows. No database, no I/O.

    search(restaurants, dishes, policy) -> Outcome

1. Every dish is checked against the policy: safety (diet, allergens), availability (open, in the
   delivery city) and preferences (query, cuisine, price, rating, spice, ETA). Hard constraints are
   applied before ranking; ranking never sees a disallowed dish.
2. Matches are ranked (see ranking.py) and grouped by restaurant.
3. With no match, `diagnose` explains which constraints blocked results and offers the closest
   options. Those options may miss *preferences*, but they never break safety or availability.

The service layer loads rows from Postgres and calls this; MCP tools and Genie will do the same.
"""

import difflib
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace
from datetime import time

from app.domain.catalogue_safety import safe_label, sanitize_description
from app.domain.eta import distance_km, eta_minutes, travel_minutes
from app.domain.hours import within_hours
from app.domain.policy import (
    DishAllergens,
    Failure,
    Note,
    Policy,
    dish_allergens,
    safety_failures,
    words,
)
from app.domain.ranking import Scored, badges, rank

# Query words that name a cuisine rather than a dish ("chinese", "dessert", "sweets").
CUISINE_ALIASES: dict[str, str] = {
    "chinese": "Chinese",
    "indochinese": "Chinese",
    "dessert": "Desserts",
    "sweet": "Desserts",
    "mithai": "Desserts",
    "biryani": "Biryani",
    "healthy": "Healthy",
    "salad": "Healthy",
    "seafood": "Seafood",
    "street": "Street Food",
    "chaat": "Street Food",
    "south": "South Indian",
    "north": "North Indian",
}


@dataclass(frozen=True, slots=True)
class RestaurantRow:
    id: str
    name: str
    city: str
    cuisine: str
    description_raw: str
    rating: float
    price_band: int
    open_hours: str
    is_open: bool
    lat: float
    lng: float


@dataclass(frozen=True, slots=True)
class DishRow:
    id: str
    restaurant_id: str
    name: str
    base_name: str
    variant: str | None
    veg_type: str
    jain_friendly: bool
    spice_level: int
    allergens: tuple[str, ...]
    price: int
    prep_minutes: int
    rating: float


@dataclass(slots=True)
class Evaluated:
    dish: DishRow
    restaurant: RestaurantRow
    allergens: DishAllergens
    eta: int
    query_quality: int
    query_overlap: int  # query words found in the dish name or cuisine (for closest-option ordering)
    failures: list[Failure]

    @property
    def ok(self) -> bool:
        return not self.failures

    def fails(self, category: str) -> bool:
        return any(f.category == category for f in self.failures)


@dataclass(frozen=True, slots=True)
class RestaurantView:
    id: str
    name: str
    name_flagged: bool
    cuisine: str
    city: str
    rating: float
    price_band: int
    open_hours: str
    accepting_orders: bool
    distance_km: float
    travel_minutes: int
    description: str
    description_flagged: bool


@dataclass(frozen=True, slots=True)
class DishView:
    id: str
    restaurant_id: str
    name: str
    name_flagged: bool
    variant: str | None
    price: int
    veg_type: str
    jain_friendly: bool
    spice_level: int
    allergens: tuple[str, ...]
    inferred_allergens: tuple[str, ...]
    rating: float
    prep_minutes: int
    eta_minutes: int
    exceeds_default_budget: bool
    badges: tuple[str, ...] = ()
    why: tuple[str, ...] = ()
    misses: tuple[str, ...] = ()  # only for "closest options": the preferences it does not meet
    restaurant_name: str | None = None  # only for "closest options", which come without a restaurant card


@dataclass(frozen=True, slots=True)
class RestaurantGroup:
    restaurant: RestaurantView
    matching_dishes: int
    eta_range: tuple[int, int]
    dishes: tuple[DishView, ...]


@dataclass(frozen=True, slots=True)
class Diagnosis:
    summary: str
    conflicts: tuple[Note, ...]
    blocked_by_safety: dict[str, int]  # e.g. {"ALLERGEN_CONFLICT:egg": 3, "DIET_CONFLICT": 2}
    blocked_by_availability: dict[str, int]
    preference_blockers: dict[str, int]  # how many safe dishes each preference excluded
    single_relaxations: tuple[dict, ...]  # {"constraint", "would_match", "nearest_value"}
    closest_options: tuple[DishView, ...]
    similar_restaurants: tuple[dict, ...] = ()
    reason: str = ""  # one of NO_MATCH_REASONS: the first thing that stopped the request
    facts: dict = field(default_factory=dict)  # what `summary` is built from, for other languages


@dataclass(frozen=True, slots=True)
class Outcome:
    policy: Policy
    total_matches: int
    dishes: tuple[DishView, ...]
    restaurants: tuple[RestaurantGroup, ...]
    diagnosis: Diagnosis | None
    ranking: str
    notes: tuple[Note, ...] = field(default_factory=tuple)
    query_cuisine: str | None = None  # the query words name a kind of food ("dessert"), not a dish


# ---------------------------------------------------------------- helpers


def _norm_name(text: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", text.lower()))


def restaurant_name_matches(query: str, name: str) -> bool:
    q, n = _norm_name(query), _norm_name(name)
    return bool(q) and (q == n or set(q.split()) <= set(n.split()))


def similar_names(
    query: str, restaurants: list[RestaurantRow], delivery_city: str, limit: int = 3
) -> list[dict]:
    q = _norm_name(query)
    scored = []
    for r in restaurants:
        ratio = difflib.SequenceMatcher(None, q, _norm_name(r.name)).ratio()
        if ratio >= 0.6:
            scored.append((-ratio, r.city != delivery_city, r.id, r))
    scored.sort(key=lambda t: t[:3])
    return [
        {
            "id": r.id,
            "name": safe_label(r.name, f"Restaurant {r.id}")[0],
            "city": r.city,
            "in_your_delivery_area": r.city == delivery_city,
            "similarity": round(-neg, 2),
        }
        for neg, _, _, r in scored[:limit]
    ]


def _query_match(policy: Policy, dish: DishRow, restaurant: RestaurantRow) -> tuple[int, int]:
    """(quality, overlap). Quality 2 = every query word is in the dish name; 1 = matched with help from
    the cuisine; 0 = no match. Overlap = how many query words were found anywhere. No query -> (1, 0)."""
    if not policy.query_words:
        return 1, 0
    name_words = set(words(dish.name))
    cuisine_words = set(words(restaurant.cuisine)) | {
        w for w, c in CUISINE_ALIASES.items() if c == restaurant.cuisine
    }
    overlap = sum(1 for w in policy.query_words if w in name_words or w in cuisine_words)
    if all(w in name_words for w in policy.query_words):
        return 2, overlap
    if overlap == len(policy.query_words):
        return 1, overlap
    return 0, overlap


def query_cuisine(policy: Policy, dishes: list[DishRow]) -> str | None:
    """The cuisine the whole query names ("dessert", "south indian food"), if it is one and no dish name
    uses those words: "salad" also names dishes, so it stays a dish search."""
    if not policy.query_words:
        return None
    named = [
        c
        for c in sorted(set(CUISINE_ALIASES.values()))
        if set(policy.query_words) <= set(words(c)) | {w for w, x in CUISINE_ALIASES.items() if x == c}
    ]
    if len(named) != 1 or any(set(policy.query_words) & set(words(d.name)) for d in dishes):
        return None
    return named[0]


def _accepting(restaurant: RestaurantRow, enforce_hours: bool, now: time | None) -> bool:
    if not restaurant.is_open:
        return False
    return not (enforce_hours and now is not None and not within_hours(restaurant.open_hours, now))


def evaluate(
    policy: Policy,
    restaurant: RestaurantRow,
    dish: DishRow,
    *,
    enforce_hours: bool = False,
    now: time | None = None,
) -> Evaluated:
    """Run every check on one dish. Shared by search and menus (and, later, the cart)."""
    c, s = policy.criteria, policy.shopper
    allergens = dish_allergens(dish.name, dish.allergens, dish.veg_type)
    dist = distance_km(s.lat, s.lng, restaurant.lat, restaurant.lng)
    eta = eta_minutes([dish.prep_minutes], dist)
    quality, overlap = _query_match(policy, dish, restaurant)

    failures = safety_failures(policy, dish.name, dish.veg_type, dish.jain_friendly, allergens)
    if restaurant.city != s.city:
        failures.append(Failure("OUT_OF_DELIVERY_AREA", "availability", restaurant.city))
    if not restaurant.is_open:
        failures.append(Failure("RESTAURANT_CLOSED", "availability"))
    elif not _accepting(restaurant, enforce_hours, now):
        failures.append(Failure("OUTSIDE_OPENING_HOURS", "availability", restaurant.open_hours))

    def pref(code: str, detail: str = "") -> None:
        failures.append(Failure(code, "preference", detail))

    if policy.query_words and quality == 0:
        pref("QUERY", " ".join(policy.query_words))
    if c.cuisines and restaurant.cuisine not in c.cuisines:
        pref("CUISINE", restaurant.cuisine)
    if c.restaurant_id and restaurant.id != c.restaurant_id:
        pref("RESTAURANT", restaurant.id)
    if c.restaurant_name and not restaurant_name_matches(c.restaurant_name, restaurant.name):
        pref("RESTAURANT_NAME", restaurant.name)
    if c.max_price is not None and dish.price > c.max_price:
        pref("MAX_PRICE", str(dish.price))
    if c.min_price is not None and dish.price < c.min_price:
        pref("MIN_PRICE", str(dish.price))
    if c.min_rating is not None and restaurant.rating < c.min_rating:
        pref("MIN_RATING", str(restaurant.rating))
    if c.min_dish_rating is not None and dish.rating < c.min_dish_rating:
        pref("MIN_DISH_RATING", str(dish.rating))
    if c.max_spice is not None and dish.spice_level > c.max_spice:
        pref("MAX_SPICE", str(dish.spice_level))
    if c.min_spice is not None and dish.spice_level < c.min_spice:
        pref("MIN_SPICE", str(dish.spice_level))
    if c.max_eta_minutes is not None and eta > c.max_eta_minutes:
        pref("MAX_ETA", str(eta))
    return Evaluated(dish, restaurant, allergens, eta, quality, overlap, failures)


def restaurant_view(
    policy: Policy, r: RestaurantRow, enforce_hours: bool = False, now: time | None = None
) -> RestaurantView:
    s = policy.shopper
    dist = distance_km(s.lat, s.lng, r.lat, r.lng)
    name, name_flagged = safe_label(r.name, f"Restaurant {r.id}")
    # Re-sanitise from the raw text at read time: defence in depth against rows written outside the seed.
    desc = sanitize_description(r.description_raw, r.cuisine, r.city)
    return RestaurantView(
        id=r.id,
        name=name,
        name_flagged=name_flagged,
        cuisine=r.cuisine,
        city=r.city,
        rating=r.rating,
        price_band=r.price_band,
        open_hours=r.open_hours,
        accepting_orders=_accepting(r, enforce_hours, now) and r.city == s.city,
        distance_km=round(dist, 1),
        travel_minutes=round(travel_minutes(dist)),
        description=desc.text,
        description_flagged=desc.flagged,
    )


_PREF_LABELS = {
    "QUERY": "your search words",
    "CUISINE": "cuisine",
    "RESTAURANT": "restaurant",
    "RESTAURANT_NAME": "restaurant name",
    "MAX_PRICE": "maximum price",
    "MIN_PRICE": "minimum price",
    "MIN_RATING": "minimum restaurant rating",
    "MIN_DISH_RATING": "minimum dish rating",
    "MAX_SPICE": "maximum spice level",
    "MIN_SPICE": "minimum spice level",
    "MAX_ETA": "delivery time limit",
}


def _miss_text(f: Failure, policy: Policy) -> str:
    c = policy.criteria
    return {
        "MAX_PRICE": f"₹{f.detail} is over your ₹{c.max_price} limit",
        "MIN_PRICE": f"₹{f.detail} is under your ₹{c.min_price} minimum",
        "MAX_ETA": f"about {f.detail} min, over your {c.max_eta_minutes} min limit",
        "MAX_SPICE": f"spice {f.detail}, above your maximum of {c.max_spice}",
        "MIN_SPICE": f"spice {f.detail}, below your minimum of {c.min_spice}",
        "MIN_RATING": f"restaurant rated {f.detail}, below {c.min_rating}",
        "MIN_DISH_RATING": f"dish rated {f.detail}, below {c.min_dish_rating}",
        "QUERY": f"does not match '{c.query}'",
        "CUISINE": f"{f.detail}, not {', '.join(c.cuisines)}",
        "RESTAURANT": "a different restaurant",
        "RESTAURANT_NAME": f"from {f.detail}, not '{c.restaurant_name}'",
    }.get(f.code, f.code)


def dish_view(
    policy: Policy,
    e: Evaluated,
    *,
    badge_list: tuple[str, ...] = (),
    why: tuple[str, ...] = (),
    misses: tuple[str, ...] = (),
) -> DishView:
    d = e.dish
    name, flagged = safe_label(d.name, f"Dish {d.id}")
    return DishView(
        id=d.id,
        restaurant_id=d.restaurant_id,
        name=name,
        name_flagged=flagged,
        variant=d.variant,
        price=d.price,
        veg_type=d.veg_type,
        jain_friendly=d.jain_friendly,
        spice_level=d.spice_level,
        allergens=tuple(sorted(e.allergens.declared)),
        inferred_allergens=tuple(sorted(e.allergens.inferred)),
        rating=d.rating,
        prep_minutes=d.prep_minutes,
        eta_minutes=e.eta,
        exceeds_default_budget=d.price > policy.shopper.default_budget,
        badges=badge_list,
        why=why,
        misses=misses,
    )


def _scored(e: Evaluated) -> Scored:
    return Scored(e.dish.id, e.query_quality, e.dish.rating, e.eta, e.dish.price, e.restaurant.rating)


def _why(e: Evaluated, tier: int | None, mode: str) -> tuple[str, ...]:
    reasons = [f"rated {e.dish.rating}", f"about {e.eta} min to you", f"₹{e.dish.price}"]
    if mode == "recommended" and tier is not None:
        reasons.insert(
            0,
            "no other match is better on rating, time and price at once"
            if tier == 0
            else f"tier {tier + 1}: other matches beat it on rating, time and price together",
        )
    if e.query_quality == 2 and mode == "recommended":
        reasons.insert(0, "name matches your search")
    return tuple(reasons)


# ---------------------------------------------------------------- search

_CLOSED_CODES = frozenset({"RESTAURANT_CLOSED", "OUTSIDE_OPENING_HOURS"})


def search(
    restaurants: list[RestaurantRow],
    dishes: list[DishRow],
    policy: Policy,
    *,
    enforce_hours: bool = False,
    now: time | None = None,
) -> Outcome:
    c = policy.criteria
    by_id = {r.id: r for r in restaurants}
    if policy.outside_delivery_area or policy.conflicts:
        diagnosis = Diagnosis(
            summary=(
                policy.conflicts[0].message
                if policy.conflicts
                else f"No restaurant in {c.city} can deliver to you in {policy.shopper.city}."
            ),
            conflicts=policy.conflicts,
            blocked_by_safety={},
            blocked_by_availability={},
            preference_blockers={},
            single_relaxations=(),
            closest_options=(),
            reason="conflicting_limits" if policy.conflicts else "out_of_delivery_area",
            facts={"city": policy.shopper.city},
        )
        return Outcome(policy, 0, (), (), diagnosis, c.sort, policy.notes)

    evaluated = [
        evaluate(policy, by_id[d.restaurant_id], d, enforce_hours=enforce_hours, now=now)
        for d in dishes
        if d.restaurant_id in by_id
    ]
    matches = [e for e in evaluated if e.ok]
    # include_closed: also show matches whose ONLY problem is that the restaurant is not taking orders.
    # They are ranked after every orderable match and their restaurant reports accepting_orders=false.
    closed_matches = (
        [e for e in evaluated if e.failures and all(f.code in _CLOSED_CODES for f in e.failures)]
        if c.include_closed
        else []
    )
    kind = query_cuisine(policy, dishes)
    if not matches and not closed_matches:
        return Outcome(policy, 0, (), (), diagnose(evaluated, policy, kind), c.sort, policy.notes, kind)

    ordered, tiers = rank([_scored(e) for e in matches], c.sort)
    ordered_closed, closed_tiers = rank([_scored(e) for e in closed_matches], c.sort)
    tiers = {**closed_tiers, **tiers}
    ordered = ordered + ordered_closed
    matches = matches + closed_matches
    by_dish = {e.dish.id: e for e in matches}
    badge_map = badges([_scored(e) for e in matches])
    views = [
        dish_view(
            policy,
            by_dish[s.id],
            badge_list=tuple(badge_map[s.id]),
            why=_why(by_dish[s.id], tiers.get(s.id), c.sort),
        )
        for s in ordered
    ]

    groups: dict[str, list[DishView]] = defaultdict(list)
    for v in views:
        groups[v.restaurant_id].append(v)
    restaurant_groups = []
    for rid, items in groups.items():  # insertion order = rank of each restaurant's best dish
        distinct: list[DishView] = []
        seen: set[str] = set()
        for v in items:  # show distinct dish names first; same-name variants differ only in price
            if v.name not in seen:
                distinct.append(v)
                seen.add(v.name)
        etas = [v.eta_minutes for v in items]
        restaurant_groups.append(
            RestaurantGroup(
                restaurant_view(policy, by_id[rid], enforce_hours, now),
                len(items),
                (min(etas), max(etas)),
                tuple(distinct[:3]),
            )
        )
    return Outcome(
        policy,
        len(matches),
        tuple(views[: c.limit]),
        tuple(restaurant_groups[: c.limit]),
        None,
        c.sort,
        policy.notes,
        kind,
    )


# ---------------------------------------------------------------- why nothing matched

# In the order they are checked: the first one that holds is the reason given. Each is established from
# the city's catalogue; a limit the user set is never reported as food that is not sold.
NO_MATCH_REASONS = (
    "conflicting_limits",  # the request contradicts itself
    "out_of_delivery_area",
    "restaurant_not_found",
    "not_on_menu",  # the named restaurant is here but does not have it
    "not_sold_in_city",  # no dish in the city is what was asked for, whoever asks
    "restaurant_closed",  # it exists, only at restaurants not taking orders now
    "diet_or_allergens",  # it can be ordered here, but not by this user
    "limits_not_met",  # it fits the user, but not the price, time, spice or rating asked for
)
_IDENTITY = frozenset({"QUERY", "CUISINE", "RESTAURANT", "RESTAURANT_NAME"})  # what food, from where
_PLAIN_CUISINE = {"Desserts": "desserts", "Seafood": "seafood", "Biryani": "biryani",
                  "Healthy": "healthy food", "Street Food": "street food"}  # fmt: skip


def cuisine_text(cuisine: str) -> str:
    return _PLAIN_CUISINE.get(cuisine, f"{cuisine} food")


def _join(items: list[str], word: str) -> str:
    return "".join(items) if len(items) < 2 else f"{', '.join(items[:-1])} {word} {items[-1]}"


def _limit_facts(relaxations: list[dict], policy: Policy) -> list[dict]:
    limits = {"MAX_PRICE": "max_price", "MIN_PRICE": "min_price", "MAX_ETA": "max_eta_minutes",
              "MAX_SPICE": "max_spice", "MIN_SPICE": "min_spice", "MIN_RATING": "min_rating",
              "MIN_DISH_RATING": "min_dish_rating"}  # fmt: skip
    return [
        {
            "constraint": r["constraint"],
            "limit": getattr(policy.criteria, limits[r["constraint"]]),
            "nearest": r["nearest_value"],
        }
        for r in relaxations
        if r["constraint"] in limits
    ]


_LIMIT_TEXT = {
    "MAX_PRICE": "the cheapest is ₹{nearest} (limit ₹{limit} per dish)",
    "MIN_PRICE": "the most expensive is ₹{nearest} (minimum ₹{limit})",
    "MAX_ETA": "the fastest takes about {nearest} min (limit {limit} min)",
    "MAX_SPICE": "the mildest has spice level {nearest} (maximum {limit})",
    "MIN_SPICE": "the spiciest has spice level {nearest} (minimum {limit})",
    "MIN_RATING": "the best restaurant is rated {nearest} (minimum {limit})",
    "MIN_DISH_RATING": "the best dish is rated {nearest} (minimum {limit})",
}


def _explain(
    evaluated: list[Evaluated], policy: Policy, kind: str | None, relaxations: list[dict]
) -> tuple[str, str, dict]:
    """(reason, summary, facts) for a request with no match, from the city's whole catalogue."""
    c, city = policy.criteria, policy.shopper.city
    names = lambda es: sorted({restaurant_view(policy, e.restaurant).name for e in es})  # noqa: E731
    asked_restaurant = bool(c.restaurant_id or c.restaurant_name)
    here = [e for e in evaluated if not {f.code for f in e.failures} & {"RESTAURANT", "RESTAURANT_NAME"}]
    facts: dict = {"city": city, "query": c.query, "cuisines": list(c.cuisines) or ([kind] if kind else [])}
    if asked_restaurant:
        if not here:
            text = "The requested restaurant is not available in your delivery area."
            return "restaurant_not_found", text, facts
        facts["restaurant"] = _join(names(here), "or")

    named = [e for e in here if not {f.code for f in e.failures} & _IDENTITY]
    foods = _join([cuisine_text(x) for x in facts["cuisines"]], "or") if facts["cuisines"] else None
    quoted = f"'{c.query}'" if c.query and not kind else None
    if not named:
        if asked_restaurant:
            return "not_on_menu", f"{facts['restaurant']} doesn't have {quoted or foods} on its menu.", facts
        sold = {e.restaurant.cuisine for e in evaluated}
        if foods and not sold & set(facts["cuisines"]):
            return "not_sold_in_city", f"No restaurant in {city} serves {foods}.", facts
        if foods and quoted:
            return "not_sold_in_city", f"No restaurant serving {foods} in {city} has {quoted}.", facts
        return "not_sold_in_city", f"Nothing in {city} matches {quoted or 'this request'}.", facts

    where = f"at {facts['restaurant']}" if asked_restaurant else f"in {city}"
    match = f"match for {quoted}" if quoted else f"{foods} option" if foods else "dish"
    open_ = [e for e in named if not e.fails("availability")]
    facts |= {"matching": len(named), "at_closed_restaurants": len(named) - len(open_)}
    if not open_:
        shut = names(named)
        facts["closed"] = shut[:3]
        if len(shut) == 1:
            text = f"{shut[0]} is closed and can't take orders right now."
        else:
            text = f"Every restaurant with a {match} {where} is closed right now."
        return "restaurant_closed", text, facts
    suitable = [e for e in open_ if not e.fails("safety")]
    if not suitable:
        allergens = sorted(
            {
                a
                for e in open_
                for f in e.failures
                if f.code == "ALLERGEN_CONFLICT"
                for a in f.detail.split(",")
            }
        )
        off_diet = any(f.code == "DIET_CONFLICT" for e in open_ for f in e.failures)
        facts |= {"allergens": allergens, "diet": policy.diet if off_diet else None}
        contains = f"contains {_join([a.replace('_', ' ') for a in allergens], 'or')}, which you avoid"
        diet = f"is outside your {policy.diet} diet"
        why = f"either {contains}, or {diet}" if allergens and off_diet else contains if allergens else diet
        text = f"Every {match} {where} {why}."
        if facts["at_closed_restaurants"]:
            text = f"Every {match} that can be ordered {where} now {why}."
        return "diet_or_allergens", text, facts
    facts |= {"suitable": len(suitable), "limits": _limit_facts(relaxations, policy)}
    text = f"No {match} {where} that suits you fits every limit you set"
    if facts["limits"]:
        text += ": " + "; ".join(_LIMIT_TEXT[x["constraint"]].format(**x) for x in facts["limits"])
    else:
        text += "; each one misses more than one of them"
    return "limits_not_met", text + ".", facts


def diagnose(evaluated: list[Evaluated], policy: Policy, kind: str | None = None) -> Diagnosis:
    """Why nothing matched, and the closest options that remain suitable and available."""
    c = policy.criteria
    passes_prefs = [e for e in evaluated if not e.fails("preference")]
    safety: Counter[str] = Counter()
    availability: Counter[str] = Counter()
    for e in passes_prefs:  # what the user asked for exists, but cannot be offered
        for f in e.failures:
            key = f"{f.code}:{f.detail}" if f.code == "ALLERGEN_CONFLICT" else f.code
            (safety if f.category == "safety" else availability)[key] += 1

    offerable = [e for e in evaluated if not e.fails("safety") and not e.fails("availability")]
    # If the user named a restaurant and none in the city matches, dishes from other restaurants are
    # not "close" to what they asked for: report the missing restaurant instead (the service adds
    # similar names), and offer no dish alternatives.
    restaurant_codes = {"RESTAURANT", "RESTAURANT_NAME"}
    restaurant_missing = bool(c.restaurant_id or c.restaurant_name) and all(
        any(f.code in restaurant_codes for f in e.failures) for e in evaluated
    )
    if restaurant_missing:
        offerable = []
    pref_blockers: Counter[str] = Counter(f.code for e in offerable for f in e.failures)

    relaxations = []
    for code in sorted(pref_blockers):
        only_this = [e for e in offerable if {f.code for f in e.failures} == {code}]
        if not only_this:
            continue
        nearest: object = None
        if code == "MAX_PRICE":
            nearest = min(e.dish.price for e in only_this)
        elif code == "MIN_PRICE":
            nearest = max(e.dish.price for e in only_this)
        elif code == "MAX_ETA":
            nearest = min(e.eta for e in only_this)
        elif code == "MAX_SPICE":
            nearest = min(e.dish.spice_level for e in only_this)
        elif code == "MIN_SPICE":
            nearest = max(e.dish.spice_level for e in only_this)
        elif code in ("MIN_RATING", "MIN_DISH_RATING"):
            nearest = max((e.restaurant.rating if code == "MIN_RATING" else e.dish.rating) for e in only_this)
        relaxations.append(
            {
                "constraint": code,
                "label": _PREF_LABELS.get(code, code),
                "would_match": len(only_this),
                "nearest_value": nearest,
            }
        )

    # Closest options: safe and available, fewest unmet preferences; prefer the cuisines the query
    # pointed at (so "egg fried rice" with an egg allergy suggests other Chinese dishes first).
    related_cuisines = {e.restaurant.cuisine for e in evaluated if policy.query_words and e.query_quality > 0}
    ordered, tiers = rank([_scored(e) for e in offerable], "recommended")
    position = {s.id: i for i, s in enumerate(ordered)}
    nearest_first = sorted(
        offerable,
        key=lambda e: (
            len(e.failures),
            -e.query_overlap,
            e.restaurant.cuisine not in related_cuisines,
            position[e.dish.id],
        ),
    )
    # A substitute once, not in three sizes. The dish they named may come from several restaurants.
    closest: list[Evaluated] = []
    for e in nearest_first:
        asked_for = policy.query_words and not any(f.code == "QUERY" for f in e.failures)
        if asked_for or all(e.dish.base_name != x.dish.base_name for x in closest):
            closest.append(e)
        if len(closest) == 3:
            break
    closest_views = tuple(
        replace(
            dish_view(
                policy,
                e,
                why=_why(e, tiers.get(e.dish.id), "recommended"),
                misses=tuple(_miss_text(f, policy) for f in e.failures),
            ),
            restaurant_name=restaurant_view(policy, e.restaurant).name,
        )
        for e in closest
    )

    reason, summary, facts = _explain(evaluated, policy, kind, relaxations)
    return Diagnosis(
        summary=summary,
        conflicts=(),
        blocked_by_safety=dict(sorted(safety.items())),
        blocked_by_availability=dict(sorted(availability.items())),
        preference_blockers=dict(sorted(pref_blockers.items())),
        single_relaxations=tuple(relaxations),
        closest_options=closest_views,
        reason=reason,
        facts=facts,
    )
