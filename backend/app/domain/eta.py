"""Delivery ETA, deterministic and in one place.

    travel_minutes = haversine_km(restaurant, delivery address) * ROAD_FACTOR / AVERAGE_SPEED_KMH * 60
    eta_minutes    = ceil(max(prep_minutes of the items) + travel_minutes)

Assumptions, stated so they can be challenged:
- ROAD_FACTOR 1.3: roads are longer than the straight line. Urban detour indices are typically
  1.2-1.4; we take the middle.
- AVERAGE_SPEED_KMH 25: a two-wheeler's average speed in Indian city traffic, stops included.
- No pickup or hand-off buffer, and no time-of-day traffic: the brief defines ETA as prep time plus
  distance-based travel, and we keep exactly that.
- Rounded **up** to whole minutes, so "arrives within 30 minutes" is never optimistic.

The delivery point is the user's default address. Eval users have no street address, so theirs is the
city centre (see constants.CITY_CENTRES); responses say which basis was used.
"""

import math
from collections.abc import Iterable

from app.domain.geo import haversine_km

ROAD_FACTOR = 1.3
AVERAGE_SPEED_KMH = 25.0


def travel_minutes(distance_km: float) -> float:
    return distance_km * ROAD_FACTOR / AVERAGE_SPEED_KMH * 60


def eta_minutes(prep_minutes: Iterable[int], distance_km: float) -> int:
    """ETA for a set of items cooked in parallel at one restaurant."""
    preps = list(prep_minutes)
    if not preps:
        raise ValueError("an ETA needs at least one item")
    # Round before ceil so float noise (e.g. 30.000000001) never adds a phantom minute.
    return math.ceil(round(max(preps) + travel_minutes(distance_km), 6))


def distance_km(from_lat: float, from_lng: float, to_lat: float, to_lng: float) -> float:
    return haversine_km(from_lat, from_lng, to_lat, to_lng)
