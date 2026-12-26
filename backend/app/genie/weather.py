"""What the weather may change about a suggestion, and how that is said.

Pure: no I/O. It only sorts dishes the server has already allowed, only when somebody asks for nothing in
particular, and what the person usually has and the time of day count for more. No menu says what is warm or
refreshing, so nothing here claims it: the kind of kitchen and the recorded spice level are all there is."""

import re
from dataclasses import dataclass

from app.genie.evidence import own_words
from app.genie.references import normalise
from app.genie.suggest import Dish

HOT, COOL = 35, 18  # degrees Celsius, as it feels: beyond these people in India speak of the weather
MILD = 1  # of 5
_KITCHENS = {"rain": ("Street Food", "North Indian"), "cool": ("North Indian", "Biryani")}


@dataclass(frozen=True)
class Sky:
    """The weather in one city now. `kind`: rain, hot, cool, or "" for nothing worth mentioning."""

    kind: str
    city: str = ""
    feels: int | None = None
    told: bool = False  # by the person themselves, so nothing was looked up

    def suits(self, d: Dish) -> bool:
        return d.spice <= MILD if self.kind == "hot" else d.kitchen in _KITCHENS.get(self.kind, ())


def kind_of(raining: bool, feels: float) -> str:
    return "rain" if raining else "hot" if feels >= HOT else "cool" if feels <= COOL else ""


# "Hot" and "chilli" are about food more often than not, so only words that can mean nothing but the weather.
_SAID = {
    "rain": r"rain(?:s|y|ing)?|baa?rish|monsoon",
    "hot": r"garmi|heat ?wave|hot (?:day|weather|afternoon|outside)",
    "cool": r"sardi|thand|(?:cold|cool|chilly) (?:day|weather|evening|night|outside)|(?:cold|chilly) out",
}
_NOT = r"(?<!\bno )(?<!\bnot )(?<!\bnahi )(?<!n't )"


def said(text: str) -> str:
    """The weather the person speaks of. They look out of their own window, so it beats what was looked up."""
    words = normalise(own_words(text))
    return next((kind for kind, rx in _SAID.items() if re.search(rf"{_NOT}\b(?:{rx})\b", words)), "")


_FOR_FOOD = re.compile(
    r"\b(?:eat|food|dish|have|order|something|anything|suggest\w*|recommend\w*|goes?|suits?|fits?|good for|"
    r"kha\w+|kuch|ke liye)\b"
)


def for_the_weather(text: str) -> bool:
    """Food for the weather is all they ask for: "something for a rainy day", "what goes with this?"."""
    return bool((said(text) or asked(text)) and _FOR_FOOD.search(normalise(own_words(text))))


def asked(text: str) -> bool:
    """They want the weather to count: "what goes with this weather?"."""
    return bool(re.search(r"(?<!under the )\b(?:weather|mausam)\b", normalise(own_words(text))))
