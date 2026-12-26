"""Foods a person does not want: "without paneer", "anything except chicken", "chawal ka mann nahi hai".

A dislike is neither an allergy nor a diet. Allergies and diets are recorded, sent to the server and enforced there
(app/genie/safety.py, app/genie/reading.py). A dislike shapes what Genie offers, and nothing else:
- for this order ("no paneer today", "without rice"), or for the whole conversation ("I don't like paneer"). It is
  not kept beyond that;
- by the **name** of a dish. Menus here list no ingredients, so "without mushrooms" can't be promised, and Genie
  says so.

Pure. `Conversation.left_out` holds the foods, and `Genie._call` takes matching dishes out of every result, so
no list, refinement or alternative can bring one back unnoticed."""

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

from app.genie import reading as rd
from app.genie.evidence import own_words
from app.genie.references import base_name, dish_key

# Which words in a dish name show that food. Everything not listed shows as itself.
_SHOWS = {
    "rice": "rice biryani pulao khichdi",
    "chicken": "chicken murgh murgi",
    "mutton": "mutton gosht lamb rogan",
    "potato": "potato aloo",
    "noodle": "noodle chowmein hakka",
    "bread": "bread naan roti paratha bhature kulcha pav",
    "cheese": "cheese paneer",
    "sweet": "sweet",
}
_CALLED = {
    "chawal": "rice", "bhaat": "rice", "murgh": "chicken", "murgi": "chicken", "gosht": "mutton", "lamb": "mutton",
    "aloo": "potato", "machli": "fish", "machhi": "fish", "noodles": "noodle", "potatoes": "potato", "breads": "bread",
}  # fmt: skip
# Foods people leave out that menus don't show in a dish's name: Genie can't tell which dishes have them.
_HIDDEN = frozenset([
    "mushroom", "onion", "pyaaz", "pyaz", "kanda", "garlic", "lehsun", "lasan", "capsicum", "tomato",
    "tamatar", "coconut", "nariyal", "ginger", "adrak", "coriander", "dhania", "brinjal", "baingan",
    "eggplant", "okra", "bhindi", "cauliflower", "gobi", "spinach", "palak", "pea", "matar", "corn",
    "cabbage", "carrot", "beetroot", "tofu", "bean", "olive", "mustard", "mint", "pudina", "curd", "dahi",
    "mayo", "mayonnaise", "ketchup", "sauce", "oil", "ghee", "butter", "sugar", "salt",
])  # fmt: skip
_OTHERS = frozenset([
    "bread", "potato", "potatoes", "aloo", "chawal", "bhaat", "murgh", "murgi", "gosht", "lamb", "machli",
    "machhi", "cheese",
])  # fmt: skip

_NO = re.compile(
    r"\b(?:without(?: any)?|no more|no|except(?: for)?|excluding|minus|other than|apart from|(?:anything|everything|"
    r"all|something|any dish) but|but not|and not|just not|only not|not|avoid(?:ing)?|skip(?:ping)?|leave out|leaving out|hold the|nothing with|"
    r"(?:don't|dont|do not|didn't|not) (?:really )?(?:want|need|give me|show me|suggest|recommend|include|add|bring|send|feel like|"
    r"fancy|be in the mood for)|not (?:in the mood for|feeling|craving)|(?:sick|tired|bored) of|had enough|bina)\b"
)
_NEVER = re.compile(
    r"\b(?:(?:don't|dont|do not|never|can't|cannot) (?:really |usually |ever )?(?:like|eat|enjoy|care for|stand|touch)|hate|"
    r"dislike|not (?:a (?:big |huge )?fan of|fond of|into)|not much of a fan of|allergic to the taste of)\b"
)
_NO_AFTER = re.compile(
    r"^(?: (?:wala|wali|wale|ka|ki|ke|ko|bhi|to|toh|aaj|abhi|bilkul|mujhe|hume))*(?: (?:mat|nahi|nahin|na)\b(?! (?:pata|hai|hain|mil\w*|tha|thi|aay\w*|diya|dikh\w*))|"
    r" (?:chhod|chod) (?:ke|kar|do)|(?: ke)? (?:bina|bagair|alawa|siva\w*)| (?:mann|mood) (?:nahi|nahin))"
)
_NEVER_AFTER = re.compile(
    r"^(?: \w+){0,2} (?:pasand (?:nahi|nahin)|(?:nahi|nahin) (?:pasand|khat[aei]|kha sakt[aei]))"
)
_NOW = re.compile(r"\b(?:today|tonight|right now|this time|now|aaj|abhi|is baar|for once|just now)\b")
_LINK = re.compile(r"^\s*(?:,\s*(?:or |nor |ya |and |aur )?|(?:or|nor|ya|and|aur|&) |/ ?)")
# "No paneer, rice or dosa" is a list. In "no paneer, a dosa" the comma starts what they do want.
_LISTED = re.compile(r"^[^.;!?]*?(?:\b(?:or|nor|ya)\b|,\s*(?:no|not|without)\b)")
_FILL = frozenset([
    "any", "the", "a", "an", "some", "of", "more", "too", "much", "eating", "having", "to", "eat", "have",
    "kind", "dishes", "dish", "please", "all", "that", "this",
])  # fmt: skip
# "If there's no biryani" and "you have no dosa" are about what is sold.
_TOLD = re.compile(
    r"\b(?:if|in case|agar|when|there(?:'s|'re| is| are)|you have|you've got|they have)(?: \w+){0,3} $"
)
_ALSO = re.compile(r"\b(?:add|also|too|as well|bhi)\b")  # "apart from the dosa, add a naan": both
# "No biryani in Pune?" asks. "No, a dosa" answers something else: the comma ends the "no".
_ASKS_WHY = re.compile(
    r"\b(?:why|how come|kyun?|kyon)\b|^(?:so )?(?:there's |there is |is there |you have |do you have )?no\b.*\?\s*$"
)
_TALK = frozenset([
    "i", "i'd", "i'm", "me", "my", "we", "us", "you", "can", "could", "would", "will", "do", "does",
    "please", "pls", "plz", "ok", "okay", "oh", "hey", "hmm", "so", "and", "or", "but", "the", "a", "an",
    "any", "some", "something", "anything", "everything", "it", "that", "this", "one", "ones", "thing",
    "things", "dish", "dishes", "food", "show", "give", "get", "find", "suggest", "recommend", "want",
    "need", "like", "have", "eat", "eating", "feel", "feeling", "dikhana", "main", "night", "week", "day",
    "had", "really", "just", "today", "tonight", "now", "right", "for", "of", "with", "in", "to", "from",
    "else", "then", "also", "actually", "wait", "sorry", "yes", "haan", "ji", "yaar", "bhai", "kuch", "koi",
    "aur", "bhi", "toh", "hai", "hain", "ho", "ka", "ki", "ke", "ko", "se", "mein", "mujhe", "hume", "aaj",
    "abhi", "dikhao", "dikha", "batao", "bata", "de", "dena", "dedo", "chahiye", "khana", "khaana",
    "khilao", "karo", "kar", "mann", "mood", "wala", "wale", "wali", "baaki", "sab", "all", "time", "once",
    "more", "kind", "leave", "out", "no", "not",
])  # fmt: skip


@dataclass(frozen=True)
class Said:
    """The foods one message turns down: {food: whether that holds for the whole conversation}."""

    foods: dict[str, bool] = field(default_factory=dict)
    rest: str = ""  # the message without those parts
    only: bool = False  # it says nothing else


def _one(word: str) -> str:
    """The food a word names, or ""."""
    keys = dish_key(word)
    if not keys:
        return ""
    k = keys[0]
    if word in _OTHERS or k in _HIDDEN or k in _OTHERS:
        return _CALLED.get(word, k)
    known = rd._food(word)
    return _CALLED.get(known, known) if known else ""


def food(word: str) -> str:
    """The food this word names, or ""."""
    return _one(word)


def _foods_from(text: str) -> tuple[list[str], int]:
    """The foods at the start of `text` ("paneer tikka, rice or noodles please"), and where they end."""
    out: list[str] = []
    at, now = 0, []
    while m := re.match(r"\s*([a-z']+)", text[at:]):
        food = _one(m[1])
        if food:
            now.append(food)
            at += m.end()
        elif not now and m[1] in _FILL and m[1] != "please":
            at += m.end()
            continue
        else:
            break
        link = _LINK.match(text[at:])
        if link and link[0].lstrip().startswith(",") and not _LISTED.match(text[at:]):
            link = None
        after = (
            re.match(r"(?:(?:any|the|a|no|not|without) )*([a-z']+)", text[at + link.end() :])
            if link
            else None
        )
        if link and after and _one(after[1]):
            out.append(" ".join(now))
            now, at = [], at + link.end() + after.start(1)
    if now:
        out.append(" ".join(now))
    return out, at


def read(text: str, ours: Callable[[str], bool] = lambda food: True) -> Said:
    """What the message leaves out. `ours`: False for a food another rule has taken (an allergy)."""
    t = " ".join(own_words(text).lower().replace("’", "'").split())
    if _ASKS_WHY.search(t):
        return Said(rest=t)
    foods: dict[str, bool] = {}
    cut: list[tuple[int, int]] = []
    now = bool(_NOW.search(t))
    for rx, lasting in ((_NEVER, True), (_NO, False)):
        for m in rx.finditer(t):
            found, end = _foods_from(t[m.end() :])
            found = [f for f in found if ours(f)]
            if _TOLD.search(t[: m.start()]) or m[0] in ("apart from", "other than") and _ALSO.search(t):
                continue
            if found and not any(a <= m.start() < b for a, b in cut):
                cut.append((m.start(), m.end() + end))
                foods |= {f: lasting and not now for f in found if f not in foods}
    for m in re.finditer(r"[a-z']+", t):  # "paneer nahi chahiye", "chawal aur roti ke bina"
        if any(a <= m.start() < b for a, b in cut):
            continue
        found, end = _foods_from(t[m.start() :])
        after = t[m.start() + end :]
        never, no = _NEVER_AFTER.match(after), _NO_AFTER.match(after)
        found = [f for f in found if ours(f)]
        if found and (never or no) and not _TOLD.search(t[: m.start()]):
            cut.append((m.start(), m.start() + end + (never or no).end()))  # type: ignore[union-attr]
            foods |= {f: bool(never) and not now for f in found if f not in foods}
    rest = "".join(c for i, c in enumerate(t) if not any(a <= i < b for a, b in cut)) if cut else t
    left = [w for w in re.findall(r"[a-z0-9₹']+", _NOW.sub(" ", rest)) if w not in _TALK]
    return Said(foods, " ".join(rest.split()), bool(foods) and not left)


def shows(name: str, foods: Iterable[str]) -> str:
    """The first of these foods that the name of the dish shows, or ""."""
    said = set(dish_key(base_name(name)))
    for food in foods:
        words = [set(_SHOWS.get(w, w).split()) for w in food.split()]
        if words and all({k for x in w for k in dish_key(x)} & said for w in words):
            return food
    return ""


def hidden(food: str) -> bool:
    """No dish name would show it, so leaving it out can't be checked at all."""
    return all(w in _HIDDEN for w in food.split())


def asked_again(rest: str, foods: Iterable[str]) -> list[str]:
    """Those of `foods` that `Said.rest` names, itself or as a dish: "ok, paneer after all", and "a veg
    biryani" when rice was to be left out."""
    named = " ".join(_one(w) or w for w in re.findall(r"[a-z']+", rest))
    return [f for f in foods if shows(named, [f])]


def emptied(before: dict[str, Any], after: dict[str, Any]) -> bool:
    """`without` took everything there was."""
    return bool(before.get("restaurants")) and not after.get("restaurants")


def without(data: dict[str, Any], foods: Iterable[str], places: int = 20) -> dict[str, Any]:
    """A tool result, or its error, without the dishes that show one of these foods; at most `places`
    restaurants."""
    foods = tuple(foods)

    def keep(dishes: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
        return [d for d in dishes or [] if not shows(str(d.get("name") or ""), foods)]

    out = dict(data)
    if "restaurants" in out:
        left = [
            {**r, "dishes": keep(r.get("dishes"))} if "dishes" in r else r for r in out["restaurants"] or []
        ]
        out["restaurants"] = [r for r in left if r.get("dishes", True)][:places]
    for key in ("dishes", "safe_alternatives"):
        if isinstance(out.get(key), list):
            out[key] = keep(out[key])
    if (out.get("no_match") or {}).get("closest_options"):
        nm = out["no_match"]
        out["no_match"] = {**nm, "closest_options": keep(nm["closest_options"])}
    if isinstance(out.get("error"), dict):
        out["error"] = without(out["error"], foods)
    return out
