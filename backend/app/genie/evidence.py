"""Which parts of a message are evidence for what this user wants now.

A pattern that finds "under 300" or "vegetarian" proves only that the words are there. They may be about
someone else ("my friend is vegetarian"), the past ("last time I paid under 300"), a quotation, or be taken
back later in the same message ("under 300, no wait, under 400"). `own_words` leaves those parts out, so the
readers in `reading` answer only when the evidence is good. Otherwise they say nothing, and the model's
reading stands. docs/genie-language-policy.md holds the policy with examples.

Pure text functions; the user's own message is the only input.
"""

import re

_PEOPLE = (
    r"(?:friend|wife|husband|partner|girlfriend|boyfriend|son|daughter|kid|child|baby|toddler|boy|girl|mom|"
    r"mum|mother|dad|father|parent|brother|sister|cousin|uncle|aunt|grandmother|grandfather|grandma|grandpa|"
    r"boss|colleague|coworker|roommate|flatmate|guest|neighbour|neighbor|in-law|dost|biwi|pati|beta|bete|beti|"
    r"bhai|behen|behan|bhabhi|maa|papa|mummy|dadi|nani|bachch?[aei]|bachch?on|saheli)(?:s|es|ren)?"
)
# Someone else as the subject of what follows. "for my kid" is not one: that request is still the user's.
OTHER = re.compile(
    rf"(?<!for )(?<!to )(?<!with )(?<!from )\b(?:(?:my|his|her|our|one of my|mer[aie]|hamar[aie]|a|the)\s+"
    rf"(?:\w+\s+)?{_PEOPLE}|he|she|they|he's|she's|they're|someone|somebody|anyone|anybody|"
    rf"some people|people|who|"
    rf"(?:ek )?dost|uska|uski|usko|unko)\b"
)
SELF = re.compile(
    r"\b(?:i|i'm|im|i've|i'd|i'll|me|we|we're|we've|us|myself|mujhe|mujhko|main|mai|mere ko|hum|hume|humein|"
    r"humko)\b"
)
# "my dad can't have dairy, but this one is only for me": what holds for the other person is not needed here.
ONLY_ME = re.compile(
    r"\b(?:only|just|all) for (?:me|myself)\b|\bfor me (?:only|alone)\b|\b(?:sirf|bas|only) mere liye\b|"
    r"\bmere (?:hi|akele) (?:ke )?liye\b"
)
_FOR_OTHERS = re.compile(
    rf"\b(?:for|with) (?:him|her|them|us|both|all|everyone|(?:my|our|the) (?:\w+ )?{_PEOPLE})\b|"
    r"\b(?:shar(?:e|es|ing)|together|we|we're|us|our)\b|"
    r"\b(?:uske|unke|hamare|sabke|sab ke|dono ke) (?:liye|saath)\b"
)
PAST = re.compile(
    r"\b(?:last (?:time|week|month|night|year|sunday|order)|yesterday|previously|used to|back then|"
    r"the other day|once (?:i|we)|pichh?li (?:baar|dafa)|(?:days?|weeks?|months?|years?) ago|gave me|made me|"
    r"i (?:paid|ordered|had|got|ate)|we (?:paid|ordered|had|got|ate))\b"
)
_IMAGINED = re.compile(r"\b(?:if i (?:were|was)|suppose|imagine|hypothetically|pretend)\b")
_CLAUSE = re.compile(
    r"([.;!?\n,]+(?!\d)|\s(?:but|however|lekin|magar|although|though|except|whereas|while|because|since|so)\s)"
)
_QUOTED = re.compile(r"\"[^\"]*\"|(?<![a-z0-9])'[^'\n]{2,}?'(?![a-z0-9])")
_CORRECTION = re.compile(
    r"(?<!don't )(?<!dont )(?<!not )\b(?:no,? wait|wait,? no|actually|sorry|i mean|i meant|make (?:that|it)|"
    r"scratch that|correction|"
    r"on second thought|oops|nahi nahi|matlab|balki)\b"
)


def lower(text: str) -> str:
    return re.sub(r"[‘’]", "'", re.sub(r"[“”]", '"', text.lower()))


def about_other(before: str) -> bool:
    """The last person named is someone else: "my friend told me she is" yes, "my doctor says I am" no."""
    other = [m for m in OTHER.finditer(before)]
    if not other:
        return False
    mine = [m for m in SELF.finditer(before)]
    if mine and mine[-1].start() > other[-1].start():
        return False
    return not re.search(r"\b(?:i|me|myself|main) (?:and|aur|&) $", before[: other[-1].start()])


def only_for_me(text: str) -> bool:
    """The food is for the user alone. One word of anybody sharing or being ordered for undoes it."""
    return bool(ONLY_ME.search(text)) and not _FOR_OTHERS.search(text)


def own_words(text: str) -> str:
    """The message without quotations and without clauses about other people, the past or a supposition."""
    parts = _CLAUSE.split(_QUOTED.sub(" . ", lower(text)))
    out = []
    for i, part in enumerate(parts):
        if i % 2 == 0 and part.strip():
            theirs = OTHER.search(part) and not SELF.search(part)
            if theirs or PAST.search(part) or _IMAGINED.search(part):
                part = " . "
        out.append(part)
    return "".join(out)


def corrected(text: str) -> str | None:
    """What follows the last "no wait", "I mean", "make it"...: the user's final word, if it says anything."""
    found = list(_CORRECTION.finditer(text))
    return text[found[-1].end() :] if found else None


# ---------------------------------------------------------------- numbers in words

_SMALL = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
    "ten": 10, "eleven": 11, "twelve": 12, "fifteen": 15, "ek": 1, "do": 2, "teen": 3, "char": 4, "chaar": 4,
    "paanch": 5, "panch": 5, "chhe": 6, "che": 6, "saat": 7, "aath": 8, "nau": 9, "das": 10, "pandrah": 15,
}  # fmt: skip
_TENS = {
    "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80,
    "ninety": 90, "bees": 20, "pachees": 25, "pachchees": 25, "tees": 30, "paintees": 35, "chalis": 40,
    "chaalis": 40, "paintalis": 45, "pachas": 50, "pachaas": 50,
}  # fmt: skip
_S, _T10 = "|".join(_SMALL), "|".join(_TENS)
_N99 = rf"(?:(?:{_T10})(?:[ -](?:{_S}))?|(?:{_S}))"
_BIG = re.compile(
    rf"\b(?:(?P<half>dedh|dhai|sadhe)\s+)?(?:(?P<h>{_S}|a|\d{{1,2}})\s+)?(?P<m>hundred|sau|thousand|hazaa?r)\b"
    rf"(?:\s+(?:and\s+)?(?P<r>{_N99})\b(?!\s+(?:plates?|dos|idl)))?"
)
_K = re.compile(r"\b(\d{1,2}(?:\.\d)?)k\b")
_MONEY_NEAR = (
    r"(?:under|below|than|within|to|upto|over|above|most|of|budget|limit|max|around|about|only|just|is|got)"
)
_PAIR = re.compile(rf"\b(?P<b>{_MONEY_NEAR}\s+)(?P<h>one|two|three|four|five|six)\s+(?P<r>{_T10})\b")
_PLAIN = re.compile(
    rf"\b(?P<n>{_N99})(?=[ -]*(?:mins?|minutes?|minat|rs\b|rupees|rupaye|rupay|bucks|hours?|ghant))"
)


def _n99(words: str) -> int:
    return sum(_TENS.get(w) or _SMALL.get(w, 0) for w in re.split(r"[ -]", words))


def digits(t: str) -> str:
    """Amounts and times in words as digits: "two hundred", "dhai sau", "1.5k", "thirty minutes". Counts of
    dishes ("two dosas") are left alone."""

    def big(m: re.Match[str]) -> str:
        unit = 100 if m["m"] in ("hundred", "sau") else 1000
        h = 1 if m["h"] in (None, "a") else int(m["h"]) if m["h"].isdigit() else _SMALL[m["h"]]
        times = {"dedh": 1.5, "dhai": 2.5, "sadhe": h + 0.5}.get(m["half"] or "", h)
        return str(int(times * unit) + (_n99(m["r"]) if m["r"] else 0))

    t = _K.sub(lambda m: str(int(float(m[1]) * 1000)), _BIG.sub(big, t))
    t = _PAIR.sub(lambda m: f"{m['b']}{_SMALL[m['h']] * 100 + _TENS[m['r']]}", t)
    return _PLAIN.sub(lambda m: str(_n99(m["n"])), t)
