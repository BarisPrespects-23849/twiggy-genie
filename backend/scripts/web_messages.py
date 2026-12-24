"""What the scripted model of the local web stack understands (scripts/web_stack.py).

Each entry is a message a person can type in the browser and the reading a correct language model would give
for it, written by hand. Only the reading is scripted: Genie's code, the MCP server, the services and the
database are real and decide everything else. A plain dish name with a number ("two dabeli please") is read
for every dish in the catalogue. Any other message that is not here gets no reading at all, and Genie
says that it cannot understand it. Nothing is ever guessed.

This says nothing about how well a real model reads people.
"""

# ruff: noqa: E501 - the table reads best with one message to a line
import re
from collections.abc import Callable
from typing import Any

Reading = dict[str, Any]


def order(*items: tuple[str, int | None], **more: Any) -> Reading:
    return {"intent": "order_food", "items": [{"dish": d, "quantity": q} for d, q in items], **more}


def browse(**more: Any) -> Reading:
    return {"intent": "browse", **more}


def _amount(m: re.Match[str]) -> int:
    return int(m["rs"].replace(",", ""))


# (as people see it in the guide, pattern, reading or a function of the match)
MESSAGES: list[tuple[str, str, Reading | Callable[[re.Match[str]], Reading]]] = [
    # The buttons of the start page
    ("Something spicy for dinner, within 40 minutes", r"something spicy for (?:breakfast|lunch|a snack|dinner), within (?P<n>\d+) minutes",
     lambda m: browse(spice="spicy", max_eta_minutes=int(m["n"]))),
    ("The best rated dish under ₹250", r"the best rated dish under ₹(?P<rs>[\d,]+)",
     lambda m: browse(max_total=_amount(m), max_total_exclusive=True)),
    ("Paneer, but not too spicy", r"paneer, but not too spicy", browse(items=[{"dish": "paneer", "quantity": None}], spice="mild")),
    ("A masala dosa, please", r"(?:a|one) masala dosa,? please", order(("masala dosa", 1))),
    ("Dessert that arrives fast", r"dessert that arrives fast", browse(cuisine="Desserts")),
    ("Something that arrives within 30 minutes", r"something that arrives within (?P<n>\d+) minutes",
     lambda m: browse(max_eta_minutes=int(m["n"]))),
    ("Show me desserts", r"show me (?P<c>desserts|biryani|street food|seafood)", lambda m: browse(cuisine=m["c"].title())),
    ("show me vegetarian food", r"show me vegetarian food", browse(diet_requested="veg")),
    ("Show me South Indian food", r"show me (?P<c>[a-z ]+) food", lambda m: browse(cuisine=m["c"].title())),
    # Ordering and changing
    ("Something spicy for dinner", r"something spicy(?: for dinner)?", browse(spice="spicy")),
    ("two idli sambar please", r"two idli sambar please", order(("idli sambar", 2))),
    ("one chicken biryani please", r"one chicken biryani please", order(("chicken biryani", 1))),
    ("one paneer butter masala please", r"one paneer butter masala please", order(("paneer butter masala", 1))),
    ("one gulab jamun please", r"one gulab jamun please", order(("gulab jamun", 1))),
    ("12 masala dosa please", r"12 masala dosa please", order(("masala dosa", 12))),
    ("20 masala dosa please", r"20 masala dosa please", order(("masala dosa", 20))),
    ("swap it for something less spicy", r"swap it for something less spicy",
     {"intent": "modify_cart", "spice": "less_spicy", "cart_edit": {"action": "swap", "replacement_hint": "something less spicy"}}),
    # Egg, diet, allergies and limits
    ("I want something with egg", r"(?:i want )?something with egg", browse(items=[{"dish": "egg", "quantity": None}])),
    ("one egg fried rice please", r"one egg fried rice please", order(("egg fried rice", 1))),
    ("Chinese food, I am allergic to soy", r"chinese food, i am allergic to soy", browse(cuisine="Chinese", allergens_mentioned=["soy"])),
    ("Something for dinner, I am allergic to sesame", r"something for dinner, i am allergic to sesame", browse(allergens_mentioned=["sesame"])),
    ("I am Jain, show me something for lunch", r"i am jain, show me something for lunch", browse(diet_requested="jain")),
    ("Something under ₹150", r"something under ₹?(?P<rs>[\d,]+)", lambda m: browse(max_total=_amount(m), max_total_exclusive=True)),
    ("a pizza please", r"a pizza please", order(("pizza", 1))),
    # Hinglish, open questions, nothing to go on
    ("ek masala dosa mangwao", r"ek masala dosa mangwao", order(("masala dosa", 1), language="hinglish")),
    ("is it spicy?", r"is it spicy", {"intent": "question"}),
    ("I am hungry", r"i am hungry", {"intent": "unclear", "needs_clarification": True, "clarifying_question": "What are you in the mood for?"}),
    # For docs/genie-conversation-backlog.md: read correctly here, and still answered badly by Genie today
    ("something else", r"something else", browse()),
    ("show me more options", r"show me more options", browse()),
    ("not that one, show me others", r"not that one, show me others", browse()),
    ("thanks", r"thanks", {"intent": "unclear"}),
    ("under ₹200 please", r"under ₹?(?P<rs>[\d,]+) please", lambda m: browse(max_total=_amount(m), max_total_exclusive=True)),
    ("anything else with egg?", r"anything else with egg", browse(items=[{"dish": "egg", "quantity": None}])),
    ("now some chicken", r"now some chicken", browse(items=[{"dish": "chicken", "quantity": None}])),
    ("something without paneer", r"something without paneer", browse(allergens_mentioned=["paneer"])),
    ("something with mushrooms", r"something with mushrooms", browse(items=[{"dish": "mushrooms", "quantity": None}])),
    ("something for dinner", r"something for dinner", browse()),
    ("what is good here?", r"what is good here", browse()),
    ("kuch teekha dikhao", r"kuch teekha dikhao", browse(spice="spicy", language="hinglish")),
    ("aur kuch dikhao", r"aur kuch dikhao", browse(language="hinglish")),
]  # fmt: skip

_COMPILED = [(re.compile(pattern), reading) for _, pattern, reading in MESSAGES]


# "two butter chicken please", "ek dabeli laga do": any dish of the catalogue by its plain name, whatever the
# city. The names come from the local database; whether a dish is sold where the user is, Genie finds out.
_COUNTS = {"a": 1, "an": 1, "one": 1, "ek": 1, "two": 2, "do": 2, "three": 3, "teen": 3, "four": 4, "five": 5}
_DISH = re.compile(
    rf"(?:(?P<n>\d{{1,3}}|{'|'.join(_COUNTS)}) )?(?P<dish>.+?)(?:,? (?P<end>please|laga do|mangwao|chahiye))?"
)


def _dish(text: str, dishes: frozenset[str]) -> Reading | None:
    m = _DISH.fullmatch(text)
    if m is None or m["dish"] not in dishes:
        return None
    n = m["n"] and (_COUNTS.get(m["n"]) or int(m["n"]))
    hinglish = m["n"] in ("ek", "do", "teen") or m["end"] in ("laga do", "mangwao", "chahiye")
    return order((m["dish"], n or None), language="hinglish" if hinglish else "en")


def reading_for(message: str, dishes: frozenset[str] = frozenset()) -> Reading | None:
    text = " ".join(message.lower().split()).rstrip(" .!?")
    for pattern, reading in _COMPILED:
        if m := pattern.fullmatch(text):
            return {"language": "en", **(reading(m) if callable(reading) else reading)}
    return _dish(text, dishes)
