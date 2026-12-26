"""Which of the options on screen a message means, and what the person wants with it.

The one place that reads "the second one", "that one", "the cheapest one", "do plate" about a list. It looks at
the person's words and the names on screen, never at how a model labelled the message: a model may see the right
option and count and still call the message something else.

Three things are kept apart:
- `take`: they choose it ("the second, two plates", "woh dedo"). Either the words ask for it
  (app/genie/stance.py), or they do nothing but point at it ("the second one");
- `like`: they talk about it: praise, a maybe, or a remark nobody foresaw ("the third looks good", "I might go
  with that", "the first reminds me of home"). That chooses nothing, so Genie asks;
- `instead`: they want it in place of what is in the cart.
None of them orders anything. That takes a yes to a summary (app/genie/consent.py).

Pure: the caller resolves "that one", compares the options and changes the cart."""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from app.genie import counting, stance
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
    second: bool = False  # "the second cheapest": next after the one that wins
    count: int | None = None
    named: bool = False  # by its dish name
    explicit: bool = False  # "option 2", "number 2": can only be a place in a list
    bare: bool = False  # only a count ("make it two"): with something in the cart it is about that
    whole: bool = True  # every word was understood, so no model needs to read the message
    swap: bool = False  # `like`, and in place of what is in the cart ("maybe the third instead")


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
_THE_ONE = re.compile(r"\b(one|option|dish) which\b")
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
_WINNER = {key: rf"(?:{fu.TOP[key]}|{rx})" if key in fu.TOP else rx for key, rx in _WINNER.items()}
_ONE = r"(?:one|option|dish|wal[aei]|ho\w*)"
# "The one with the shortest wait", "whichever has ...", "jiski rating sabse zyada hai".
_WITH = r"(?:(?:the )?(?:(?:one|option|dish) )?(?:with|having|that(?:'s| is| has| was)?|has|is|jis(?:me(?:in)?|k[aei]|se)?) )?"
_IT = re.compile(
    r"\b(?:(?:that|this) (?:one|dish)|that|this|it|those|these|them|(?:wah|woh|wh|yah|yeh)i(?: wal[aei])?|"
    r"(?:woh|wo|yeh|ye) wal[aei]|us(?:ko|e|i)|is(?:ko|e|i)|the same(?: one)?)\b"
)
_PUT_ONE = re.compile(
    r"\b(?:add|get|put|throw|pop|have|take|give) (?:me |us )?(?P<n>one)(?: in)?(?: please| then)?$"
)
_TAKING = re.compile(
    r"\b(?:add|take|have|want|get|gimme|give|send|bring|order|pick|choose|try|go(?:ing)? (?:for|with)|i'll|i'd like|book|"
    rf"{_GIVE} (?:do|de|dena|dijiye|dijiyega|lo|na)|(?:kar|de|bhej|daal|la|le)(?:do|dena|dijiye|lo|na)|karo|chahiye|"
    r"chaiye|chalega|chalegi|lunga|lungi|lenge|dedo|kardo|mangwa(?:o|do)|manga(?:o|do)|final|done|lock)\b"
)
_VERY = r"(?:(?:really|quite|so|very|rather|pretty|too|absolutely|just|do|also|a|bit|bahut|bohot|kaafi) )*"
_GOOD = (
    r"(?:good|nice|great|lovely|tempting|interesting|cool|fine|perfect|amazing|awesome|delicious|yummy|tasty|gorgeous|"
    r"brilliant|wonderful|fantastic|acch?[aei]|achh?[aei]|mast|badhiya|sahi|theek|mazedaar|zabardast|kamaal)"
)
_LIKING = re.compile(
    rf"\b(?:(?:look|sound|seem)(?:s|ed|ing)? (?!(?:at|for|into|up)\b){_VERY}{_GOOD}|(?:look|sound|seem)(?:s|ed|ing)?(?! (?:at|for|into|up)\b)|"
    rf"(?:is|are|that's|it's) {_VERY}{_GOOD}|(?:i|we)(?:'d)? {_VERY}(?:like|love|fancy|enjoy|adore|prefer)|"
    rf"{_GOOD} (?:lag\w*|dikh\w*|rahega|rahegi|hoga|hai)(?: (?:raha|rahi|rahe))?(?: hai)?|pasand (?:hai|aay\w*)|not bad|tempting|interesting|"
    r"maybe|perhaps|shayad|thinking (?:of|about)|(?:i )?(?:might|could)(?: be| go (?:for|with)| have| try| get| take)?|tempted by|"
    r"would be|leaning towards?)\b"
)
# Who it is for and how soon change nothing about what is asked.
_ASIDE = re.compile(
    r"\b(?:for (?:me|us|him|her|them|(?:my|our) \w+|today|tonight|lunch|dinner|breakfast|now)|(?:mere|meri|hamare) \w+ ke liye|"
    r"asap|quickly|fast|jaldi|right away)\b"
)
_AGAINST = re.compile(  # "looks too oily", "the first is boring": nobody wants to be asked whether to add that
    r"\btoo (?!$)\w+|\b(?:hate|dislike|can't stand|boring|bland|awful|gross|bad|meh|dull|disgusting|bekaa?r|bakwas|worse|worst|nah)\b"
)
_INSTEAD = re.compile(
    r"\b(?:instead(?: of (?:that|it|this))?|(?:(?<='d )|(?<=would ))rather(?: have| take| get| go (?:for|with))?|"
    rf"rather (?:have|take|get|(?:the )?(?={_NTH}\b|{_LISTED}\b|\d))|(?:[iu]s)?ki jagah|ke badle|swap\w*|replac\w*|"
    r"exchange|switch|chang(?:e|ing)|bad(?:al|l)\w*)\b"
)
_LOOKING = re.compile(
    r"\b(?:show\w*|see|dikh\w*|bata\w*|tell|compare|difference|more about|about|options|others?|else|alag|similar|like)\b"
)
_REMINDS = re.compile(
    r"\b(?:smell|taste|feel|look|sound|seem)(?:s|ed)? (?:\w+ )?like\b"
)  # says what it is like
_ASKS = re.compile(
    r"\b(?:what|what's|which|why|how|when|where|who|is|are|does|do you|did|kya|kaun\w*|kon\w*|kyun?|kyon|kitn\w*|kais\w*|kab)\b"
)


# "My card is saved", "the second one is my childhood": told, not asked.
_TOLD = re.compile(
    rf"\b(?:my|our) (?:\w+ ){{1,3}}?(?:is|are)\b|\b(?:the {_NTH}|{_NTH} (?:one|option|dish)|middle one|{_LISTED} \d|(?:that|this) one) (?:is|are)\b"
)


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
    if _AGAINST.search(t):
        return None
    plain = _UNASKED.sub(" ", t)
    unasked, t = plain != t, _WHICHEVER.sub("the", _THE_ONE.sub(r"\1 that", plain))
    second, t = fu.second_best(t)
    instead = bool(_INSTEAD.search(t))
    if not instead and fu.excepts(t):  # "anything but the first one", "not the second"
        return None
    polite = stance.polite(t) and stance.asks(
        text
    )  # "could you add the second?" asks for something to be done
    if not polite and (asking or _ASKS.search(_TOLD.sub(" ", _LIKING.sub(" ", t)))):
        return None  # a question about an option is answered, not acted on
    if instead:
        t = re.sub(
            r"\b(?:instead of|rather than|in place of|swap|replace|change|exchange) (?:the |my )?(?:\w+ ){0,3}?(?=(?:for|with|to|by|$))",
            " ",
            t,
        )

    asks, unsettled = stance.asks(text), stance.hedges(text)
    count, rest, bare, one = None, f"{t} ", False, _PUT_ONE.search(t)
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
            m = re.search(rf"\b{_WITH}(?:the |jo )?{found}(?: {_ONE})?\b", rest)
            if m:
                definite = (
                    re.match(r"(?:the|jo|one|option|dish|that|jis\w*)\b", m.group(0))
                    or re.search(rf" {_ONE}$", m.group(0))
                    or pair_m
                )
                if not definite and not _TAKING.search(rest):
                    return None  # "cheapest", "sabse sasta": they may want to see it
                by, rest = key, f"{rest[: m.start()]} {rest[m.end() :]}"
                break
        if by:
            break
    if pair_m:
        pair, rest = True, _PAIR.sub(" ", rest)
    if by is None and fu.MIDDLE.search(rest):
        if n < 3 or n % 2 == 0:
            return None  # nothing is in the middle
        places, rest = [n // 2], fu.MIDDLE.sub(" ", rest)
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
                said_n = counting.read(raw, base_name(names[hits[0]]))
                if said_n.per_head:
                    return None  # "a dosa each": how many people is asked first
                count = said_n.n
                rest = re.sub(rf"^\s*{_N}\b", " ", rest) if count else rest
    bare_digits = False
    if not places and by is None and not pair:
        digits = [int(m["n"]) for m in _DIGIT.finditer(rest)]
        if digits and all(d <= n for d in digits):
            places, rest, bare_digits = [d - 1 for d in digits], _DIGIT.sub(" ", rest), True
        elif _IT.search(rest):
            that, rest = True, _IT.sub(" ", rest)
        elif one:  # "go on, put one in"
            that, count, rest = True, 1, rest.replace(one.group(0), " ")
        elif count is not None:
            that = bare = True
        else:
            return None
    if second and by is None:  # second best at something Genie doesn't compare
        return None
    if any(not 0 <= i < n for i in places):
        return None
    likes = bool(_LIKING.search(rest))
    rest = _LIKING.sub(" ", rest)
    takes = bool(_TAKING.search(rest))
    if _LOOKING.search(_REMINDS.sub(" ", rest)):
        return None
    unsettled = unsettled or likes and not asks
    left = [w for w in _INSTEAD.sub(" ", _AMONG.sub(" ", _TAKING.sub(" ", rest))).split() if w not in _SMALL]
    if that and not takes and count is None and not likes and not unsettled:
        whole = bool(
            re.fullmatch(r"\s*(?:that one|this one|wahi(?: wal[aei])?|(?:woh|wo|yeh|ye) wal[aei])\s*", t)
        )
        if not whole:
            return None  # "that", "it is raining": points at nothing on the list
    if left and bare_digits:  # "3 baje": a number, but not of an option
        return None
    # A request, or nothing but pointing. What is left over may be anything, so it is no request.
    stray = bool(left) and any(
        w not in _SMALL for w in _ASIDE.sub(" ", " ".join(rest.split())).split() if w in left
    )
    settled = asks or unasked or not (unsettled or stray) or (count is not None and not unsettled)
    act: Act = "like" if unsettled and not asks else "instead" if instead else "take" if settled else "like"
    return Choice(
        act,
        tuple(dict.fromkeys(places)),
        by,
        pair,
        that,
        second and by is not None,
        count,
        named,
        listed,
        bare and that,
        whole=not left and not unasked,
        swap=instead and act == "like",
    )
