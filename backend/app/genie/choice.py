"""Which of the options on screen a message means, and what the person wants with it.

The one place that reads "the second one", "that one", "the cheapest one", "do plate" about a list. It looks at
the person's words and the names on screen, never at how a model labelled the message: a model may see the right
option and count and still call the message something else.

Three things are kept apart:
- `take`: they choose it ("the second, two plates", "woh dedo");
- `like`: they praise it ("the third looks good"). That chooses nothing, so Genie asks;
- `instead`: they want it in place of what is in the cart.
None of them orders anything. That takes a yes to a summary (app/genie/consent.py).

Pure: the caller resolves "that one", compares the options and changes the cart."""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from app.genie import followups as fu
from app.genie import reading as rd
from app.genie.evidence import own_words
from app.genie.fastpath import normalise
from app.genie.references import base_name, dish_key

Act = Literal["take", "like", "instead"]


@dataclass(frozen=True)
class Choice:
    act: Act
    places: tuple[int, ...] = ()  # the options named, from 0
    by: fu.Aspect | None = None  # "the cheapest one": the option that wins on this
    pair: bool = False  # "of the two": between the options compared last
    that: bool = False  # "that one": whichever was talked about last
    count: int | None = None
    named: bool = False  # by its dish name
    explicit: bool = False  # "option 2", "number 2": can only be a place in a list
    bare: bool = False  # only a count ("make it two"): with something in the cart it is about that
    whole: bool = True  # every word was understood, so no model needs to read the message


_N = r"(?:\d{1,2}|a couple|couple|one|two|three|four|five|six|seven|eight|nine|ten|ek|do|teen|ch?aa?r|pan?a?nch|chhe|saat|aath|nau|das)"
_UNIT = r"(?:plates?|portions?|servings?|pieces?|bowls?|orders?)"
_GIVE = r"(?:kar|de|bhej|daal|dal|la|le|mangwa|manga|laga|rakh|add)"
_THAT = r"(?:those|these|them|that|this|it)"
_LISTED = r"(?:number|option|no|choice|item|#)"
_NTH = r"(?:first|1st|second|2nd|third|3rd|last|pehl[aei]|pahl[aei]|d[ou]+sr[aei]|t[ei]+sr[aei]|a+khri)"
_PLACE = {
    "first": 0, "1st": 0, "one": 0, "1": 0, "ek": 0, "second": 1, "2nd": 1, "two": 1, "2": 1, "do": 1,
    "third": 2, "3rd": 2, "three": 2, "3": 2, "teen": 2, "last": -1,
}  # fmt: skip

# "Whichever is the cheapest" is no question, and "no need to confirm" turns no option down (nor does it
# confirm anything: app/genie/consent.py).
_WHICHEVER = re.compile(r"\b(?:whichever|whatever)(?: (?:one|dish|option))?(?: (?:is|are|has))?(?: the)?\b")
_UNASKED = re.compile(
    r"\b(?:(?:there's |there is )?no need (?:to|for)|don't|dont|do not|without|skip(?: the)?|bina) "
    r"(?:ask\w*|confirm\w*|check\w*|pooch\w*|puch\w*)(?: (?:me|again|it|first|anything|ke|kiye))*\b|"
    r"\b(?:pooch\w*|puch\w*|confirm) (?:mat|karne ki (?:zaroorat|zarurat|jarurat) nahi)\b"
)

_OPENING = re.compile(
    r"^(?:(?:no|nah|nahi|nahin|na|ok|okay|yes|yeah|haan|han|ji|theek hai|thik hai|achh?a|alright|cool|great|perfect|hmm+|oh|ooh|"
    r"actually|wait|ruko|sorry|so|then|toh?|and|aur|well|right|fine|bhai|yaar|please|pls|on second thoughts?)\s+)+"
)
# "do" is "two" before a unit, before "of", and in front of a verb ("do kar do"); elsewhere it is "give".
_COUNTS = [
    re.compile(rf"\b(?:make|do) (?:{_THAT}|one) (?:to )?(?P<n>{_N})\b(?! wal)"),
    re.compile(rf"\b(?P<n>{_N}) {_UNIT}\b(?: of\b)?"),
    re.compile(rf"\b(?P<n>{_N}) of (?=(?:the )?(?:{_THAT}|{_LISTED}|{_NTH})\b)"),
    re.compile(rf"\bx ?(?P<n>{_N})\b|\b(?P<m>{_N}) ?x\b"),
    re.compile(rf"(?<=wala |wali |wale )(?P<n>{_N})(?= {_GIVE}\b|$)"),
    re.compile(rf"(?:(?<=one )|(?<=dish ))(?P<n>{_N})(?= (?:please|times)\b|$)"),
    re.compile(rf"^(?P<n>{_N})(?= (?:kar|kardo|bhej|mangwa|laga)\b)"),
]
_POINTS = [
    (
        re.compile(rf"\b(?:the )?(?P<which>first|last|pehle|akhri|aakhri) (?:two|2|do(?! {_GIVE})|dono)\b"),
        "span",
    ),
    (re.compile(rf"(?:\b{_LISTED}|#) ?(?P<n>one|two|three|ek|do|teen|[1-9])\b"), "listed"),
    (re.compile(rf"\b(?P<n>{_NTH})\b(?: (?:one|option|dish|wal[aei]))?"), "nth"),
]
_DIGIT = re.compile(r"\b(?P<n>[1-9])\b")
_PAIR = re.compile(
    r"\b(?:of (?:the|these|those) (?:two|2)|dono|both)(?: (?:mein|me|main|of (?:them|these|those)))?(?: se)?\b"
)
_AMONG = re.compile(
    r"\b(?:(?:out )?of (?:these|those|them|all)|[iu]n(?:me(?:in)?|mein|n?) ?se|[iu]nme|sab ?me(?:in)? se)\b"
)
# The winner of the list, said as the thing they want: "the cheapest one", "jo sabse jaldi aaye".
_WINNER: dict[fu.Aspect, str] = {
    "rating": r"(?:(?:best|highest|top)[- ]?rated|rated (?:the )?(?:best|highest)|(?:sabse )?(?:acch?i|zyada|best) rating)",
    "mild": r"(?:mildest|least (?:spicy|hot)|sabse kam (?:teekh|tikh)\w*)",
    "spicy": r"(?:spiciest|hottest|most spicy|sabse (?:zyada )?(?:teekh|tikh)\w*)",
    "price": r"(?:cheapest|least expensive|lowest[- ]priced|sabse (?:sast[aei]|kam (?:daam|price|paise)))",
    "eta_minutes": r"(?:fastest|quickest|soonest|sabse (?:jaldi|pehle)(?: (?:aa\w*|mil\w*|pahunch\w*|deliver\w*))?|"
                   r"arrives? (?:first|soonest)|(?:gets?|comes?) here (?:first|soonest))",
}  # fmt: skip
_BETTER: dict[fu.Aspect, str] = {
    "price": r"(?:cheaper|less expensive|sast[aei]|kam (?:daam|price))",
    "eta_minutes": r"(?:faster|quicker|sooner|jaldi(?: (?:aa\w*|mil\w*))?)",
    "mild": r"(?:milder|less spicy|kam (?:teekh|tikh)\w*)",
    "spicy": r"(?:spicier|hotter|zyada (?:teekh|tikh)\w*)",
    "rating": r"(?:better|higher)[- ]rated",
}
_ONE = r"(?:one|option|dish|wal[aei]|ho\w*)"
_IT = re.compile(
    r"\b(?:(?:that|this) (?:one|dish)|that|this|it|those|these|them|(?:wah|woh|wh|yah|yeh)i(?: wal[aei])?|"
    r"(?:woh|wo|yeh|ye) wal[aei]|us(?:ko|e|i)|is(?:ko|e|i)|the same(?: one)?)\b"
)
_TAKING = re.compile(
    r"\b(?:add|take|have|want|get|gimme|give|send|bring|order|pick|choose|try|go(?:ing)? (?:for|with)|i'll|i'd like|book|"
    rf"{_GIVE} (?:do|de|dena|dijiye|dijiyega|lo|na)|(?:kar|de|bhej|daal|la|le)(?:do|dena|dijiye|lo|na)|karo|chahiye|"
    r"chaiye|chalega|chalegi|lunga|lungi|lenge|dedo|kardo|mangwa(?:o|do)|manga(?:o|do)|final|done|lock)\b"
)
_LIKING = re.compile(
    r"\b(?:(?:look|sound|seem)(?:s|ed|ing)? (?!(?:at|for|into|up)\b)\w+|(?:is|are|seems) (?:nice|good|great|tempting|interesting|cool)|tempting|"
    r"interesting|i (?:really )?(?:like|love|fancy)|(?:acch?[aei]|achh?[aei]|mast|badhiya|sahi|theek|tasty|yummy) lag\w*(?: (?:raha|rahi|rahe))?|"
    r"maybe|perhaps|shayad|thinking (?:of|about)|not bad)\b"
)
_INSTEAD = re.compile(
    r"\b(?:instead(?: of (?:that|it|this))?|rather(?: have| take| get)?|(?:[iu]s)?ki jagah|ke badle|swap\w*|replac\w*|"
    r"exchange|switch|chang(?:e|ing)|bad(?:al|l)\w*)\b"
)
_LOOKING = re.compile(
    r"\b(?:show\w*|see|dikh\w*|bata\w*|tell|compare|difference|more about|about|options|others?|else|alag|similar|like)\b"
)
_POLITE = re.compile(
    r"^(?:(?:can|could|may|shall|should) (?:i|we|you) (?:please )?(?:have|get|take|order|add|try|do|send|give)\b)"
)
_ASKS = re.compile(
    r"\b(?:what|what's|which|why|how|when|where|who|is|are|does|do you|did|kya|kaun\w*|kon\w*|kyun?|kyon|kitn\w*|kais\w*|kab)\b"
)


_TOLD = re.compile(r"\b(?:my|our) (?:\w+ ){1,3}?(?:is|are)\b")  # "my card is saved": told, not asked


def _words(text: str) -> frozenset[str]:
    return frozenset(text.split())


_SMALL = _words("""
    a an the one ones i i'm i'll i'd me my we us you your will would could can may let's lets please pls plz for to of with and
    aur bhi just only now then also too so yes yeah ok okay oh hey no nahi actually really quite very bit portion portions plate
    plates wala wali wale vala hai hain ho hi to toh na ji haan yaar bhai mujhe mere mera liye ke ki ka ko se mein me abhi zara
    jo woh wo wahi yeh ye that this it those these them is are be cart mein order dish dishes option number item whichever
    kar karo do de dena dedo le lo bhej tonight today aaj
    good great nice perfect cool
""")  # fmt: skip


def _number(word: str) -> int | None:
    return 2 if word in ("do", "couple", "a couple") else rd.number(word)


def read(text: str, names: Sequence[str]) -> Choice | None:
    """What the message chooses among the options called `names`, or None: it chooses nothing."""
    raw = own_words(text)
    t, n = normalise(raw), len(names)
    if not t or not n:
        return None
    asking = raw.rstrip().endswith("?")
    t = _OPENING.sub("", t + " ").strip()
    plain = _UNASKED.sub(" ", t)
    unasked, t = plain != t, _WHICHEVER.sub("the", plain)
    instead = bool(_INSTEAD.search(t))
    if not instead and fu.excepts(t):  # "anything but the first one", "not the second"
        return None
    if not _POLITE.search(t) and (asking or _ASKS.search(_TOLD.sub(" ", _LIKING.sub(" ", t)))):
        return None  # a question about an option is answered, not acted on
    if instead:
        t = re.sub(
            r"\b(?:instead of|rather than|in place of|swap|replace|change|exchange) (?:the |my )?(?:\w+ ){0,3}?(?=(?:for|with|to|by|$))",
            " ",
            t,
        )

    count, rest, bare = None, f"{t} ", False
    for rx in _COUNTS:
        m = rx.search(rest.strip())
        if m:
            count = _number(next(g for g in m.groups() if g))
            made = m.group(0)
            rest = f"{rx.sub(' ', rest.strip(), count=1)} "
            if re.match(rf"(?:make|do) (?:{_THAT}|one)", made):
                rest, bare = f"it {rest}", True
            break
    if count is not None and not 1 <= count <= 99:
        return None
    places: list[int] = []
    listed = that = pair = False
    by: fu.Aspect | None = None
    pair_m = _PAIR.search(rest)
    for key, rx in {**_WINNER, **(_BETTER if pair_m or _AMONG.search(rest) else {})}.items():
        for found in (rx, _WINNER[key]):
            m = re.search(rf"\b(?:the |jo )?{found}(?: {_ONE})?\b", rest)
            if m:
                definite = (
                    m.group(0).startswith(("the ", "jo ")) or re.search(rf" {_ONE}$", m.group(0)) or pair_m
                )
                if not definite and not _TAKING.search(rest):
                    return None  # "cheapest", "sabse sasta": they may want to see it
                by, rest = key, f"{rest[: m.start()]} {rest[m.end() :]}"
                break
        if by:
            break
    if pair_m:
        pair, rest = True, _PAIR.sub(" ", rest)
    for rx, how in _POINTS:
        for m in list(rx.finditer(rest)):
            if how == "span":
                places += [0, 1] if m["which"] in ("first", "pehle") else [n - 2, n - 1]
            else:
                i = int(m["n"]) - 1 if m["n"].isdigit() else _PLACE.get(m["n"])
                if i is None:
                    i = (
                        0
                        if m["n"][0] == "p"
                        else -1
                        if m["n"].startswith("a")
                        else 1
                        if m["n"][0] == "d"
                        else 2
                    )
                places.append(n - 1 if i == -1 else i)
            listed = listed or how == "listed" or m.group(0).endswith("option")
        rest = rx.sub(" ", rest)
    named = False
    if not places and by is None:
        said = dish_key(rest)
        keys = [set(dish_key(base_name(name))) for name in names]
        hits = [i for i, k in enumerate(keys) if k and k <= set(said)]
        if len({frozenset(keys[i]) for i in hits}) > 1:
            return None  # several dishes by name, each with its own count: an order like any other
        for m in (
            [] if hits else re.finditer(r"\b(?P<w>[a-z]+) (?:one|wal[aei])\b|\bthe (?P<v>[a-z]+)\b", rest)
        ):
            hits = [i for i, k in enumerate(keys) if set(dish_key(m["w"] or m["v"])) & k]
            if len(hits) == 1:  # "the biryani one", "the noodles": only one of these can be meant
                break
            hits = []
        if hits:
            named, places = True, hits
            words = {w for i in hits for w in dish_key(base_name(names[i]))}
            rest = " ".join(w for w in rest.split() if not set(dish_key(w)) & words)
            if count is None:
                count = next((q for i in hits[:1] if (q := rd.quantity_for(raw, base_name(names[i])))), None)
                rest = re.sub(rf"^\s*{_N}\b", " ", rest) if count else rest
    bare_digits = False
    if not places and by is None and not pair:
        digits = [int(m["n"]) for m in _DIGIT.finditer(rest)]
        if digits and all(d <= n for d in digits):
            places, rest, bare_digits = [d - 1 for d in digits], _DIGIT.sub(" ", rest), True
        elif _IT.search(rest):
            that, rest = True, _IT.sub(" ", rest)
        elif count is not None:
            that = bare = True
        else:
            return None
    if any(not 0 <= i < n for i in places):
        return None
    likes = bool(_LIKING.search(rest))
    rest = _LIKING.sub(" ", rest)
    takes = bool(_TAKING.search(rest))
    if _LOOKING.search(rest):
        return None
    left = [w for w in _INSTEAD.sub(" ", _AMONG.sub(" ", _TAKING.sub(" ", rest))).split() if w not in _SMALL]
    if that and not takes and count is None and not likes:
        whole = bool(
            re.fullmatch(r"\s*(?:that one|this one|wahi(?: wal[aei])?|(?:woh|wo|yeh|ye) wal[aei])\s*", t)
        )
        if not whole:
            return None  # "that", "it is raining": points at nothing on the list
    if left and bare_digits:  # "3 baje": a number, but not of an option
        return None
    act: Act = "instead" if instead else "like" if likes and not takes else "take"
    return Choice(
        act,
        tuple(dict.fromkeys(places)),
        by,
        pair,
        that,
        count,
        named,
        listed,
        bare and that,
        whole=not left and not unasked,
    )
