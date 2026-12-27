"""Suggestions for this hour and this weather, for the start page. Facts only: the page finds the words."""

from typing import Literal

from pydantic import BaseModel, Field

from app.schemas.catalogue import DishOut
from app.schemas.checkout import UtcDatetime


class RightNowDish(DishOut):
    kitchen: str
    suits: Literal["weather", "hour"] | None = Field(
        description="Why it stands where it does. weather: its kind of kitchen or its spice level, and the "
        "hour too. No menu says what is warm, light or refreshing."
    )


class WeatherNow(BaseModel):
    kind: Literal["rain", "hot", "cool"] | None = Field(description="null: nothing worth mentioning.")
    feels: int = Field(description="Apparent temperature in °C, not the measured one.")
    source: Literal["open-meteo"] = "open-meteo"


class RightNowOut(BaseModel):
    city: str
    part: Literal["breakfast", "lunch", "snack", "dinner", "night"]
    weather: WeatherNow | None = Field(description="null: not known, or it changed nothing.")
    within: int = Field(description="No dish costs more: the usual budget or the stricter limit of the cart.")
    joins: str | None = Field(description="The restaurant of the cart, if the dishes are to join it.")
    dishes: list[RightNowDish]
    until: UtcDatetime = Field(description="When it is worth asking again.")
