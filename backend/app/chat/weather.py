"""The weather in the six cities of the catalogue, from Open-Meteo (https://open-meteo.com, CC BY 4.0).

It is a hint for open suggestions and never more: no answer within `PATIENCE_S`, or one that looks wrong,
means that there is no weather, and Genie goes on without it. Only the coordinates of the city's centre are
sent, the same for everybody: no address, no person, no name of this project. The free service needs no key,
is meant for non-commercial use, allows 10,000 calls a day and guarantees nothing, so one answer serves a
whole city for half an hour, and after a failure nobody asks again for five minutes.
In memory; one process."""

import asyncio
import logging
import math
import time
from collections.abc import Awaitable, Callable
from typing import Any

import httpx2

from app.domain.constants import CITY_CENTRES
from app.genie.weather import Sky, kind_of

log = logging.getLogger(__name__)

URL = "https://api.open-meteo.com/v1/forecast"
PATIENCE_S = 1.5
FRESH_S = 30 * 60
AGAIN_S = 5 * 60
OLDEST_S = 2 * 3600  # a reading from longer ago is not "now"

Ask = Callable[[float, float], Awaitable[dict[str, Any]]]


async def ask_open_meteo(lat: float, lng: float) -> dict[str, Any]:
    params: dict[str, Any] = {
        "latitude": lat,
        "longitude": lng,
        "current": "apparent_temperature,precipitation,weather_code",
        "timeformat": "unixtime",
    }
    async with httpx2.AsyncClient(timeout=PATIENCE_S) as client:
        answer = await client.get(URL, params=params)
        answer.raise_for_status()
        data = answer.json()
        return data if isinstance(data, dict) else {}


def read(city: str, answer: dict[str, Any], now: float) -> Sky | None:
    """Every value has to be there and possible. Nothing is filled in."""
    current = answer.get("current")
    if not isinstance(current, dict):
        return None
    values = [current.get(k) for k in ("time", "apparent_temperature", "precipitation", "weather_code")]
    if any(isinstance(v, bool) or not isinstance(v, int | float) or not math.isfinite(v) for v in values):
        return None
    at, feels, falling, code = values
    if abs(now - at) > OLDEST_S or not -40 <= feels <= 65 or falling < 0:
        return None
    wet = 51 <= code <= 67 or 80 <= code <= 82 or 95 <= code <= 99  # drizzle, rain, showers, thunderstorm
    return Sky(kind_of(wet and falling > 0, feels), city, round(feels))


class Weather:
    def __init__(
        self,
        ask: Ask = ask_open_meteo,
        *,
        clock: Callable[[], float] = time.monotonic,
        now: Callable[[], float] = time.time,
        patience_s: float = PATIENCE_S,
    ) -> None:
        self._ask, self._clock, self._now, self._patience = ask, clock, now, patience_s
        self._known: dict[str, tuple[float, Sky | None]] = {}  # until when, and what
        self._asking: dict[str, asyncio.Lock] = {}

    async def at(self, city: str) -> Sky | None:
        """Never raises, and never takes longer than its patience."""
        if city not in CITY_CENTRES:
            return None
        try:
            async with asyncio.timeout(self._patience), self._asking.setdefault(city, asyncio.Lock()):
                kept = self._known.get(city)
                if kept and self._clock() < kept[0]:
                    return kept[1]
                # Until there is an answer this counts as a failure, also if the time runs out below.
                self._known[city] = (self._clock() + AGAIN_S, None)
                sky = read(city, await self._ask(*CITY_CENTRES[city]), self._now())
                if sky is not None:
                    self._known[city] = (self._clock() + FRESH_S, sky)
                return sky
        except Exception as exc:  # noqa: BLE001 - whatever it is, ordering goes on
            log.info("no weather for %s: %s", city, type(exc).__name__)
            return None
