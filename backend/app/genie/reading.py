"""What the user's own words say, read without a model.

The model's report is a second opinion on these: a limit, diet, spice wish or comparison stated in plain
words can't be lost by a careless answer. Each reader looks only at the user's own, present words
(`evidence.own_words`) and takes the last word of a correction. It returns None when the words don't settle
the matter: that is "no opinion", and the model's reading stands. What the words plainly deny ("not under
300", "I'm not vegetarian") is reported apart, by the `*_denied` functions. The patterns are general English
and Hinglish, with no dish, restaurant or sample request in them. Allergens are read in `app.genie.safety`.
"""

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from difflib import get_close_matches

from app.genie.evidence import corrected, digits, lower, own_words
from app.genie.followups import WISHES
from app.genie.references import dish_key

Comparisons = tuple[str, ...]  # of "less_spicy", "cheaper", "faster": the server's strategies


def _set(words: str) -> frozenset[str]:
    return frozenset(words.split())


def norm(text: str) -> str:
    text = re.sub(r"(?<=\d),(?=\d)", "", lower(text))  # 1,500 -> 1500
    return digits(" ".join(re.sub(r"[!?;:()\"]+", " ", text).split()))


def _final[T](text: str, read: Callable[[str], T]) -> T:
    """`read` on the user's own words; after a correction ("no wait, ..."), on what follows it first."""
    own = own_words(text)
    after = corrected(own)
    return (read(after) if after is not None else None) or read(own)


# ---------------------------------------------------------------- comparisons

_COMPARE = {
    "less_spicy": re.compile(
        r"\b(?:less (?:spicy|hot|spice|chilli|chili|masala|teekha|tikha|fiery|heat)|milder|gentler|tamer|"
        r"not (?:as|so) (?:spicy|hot|fiery)|"
        r"(?:kam|thoda kam) (?:teekh\w*|tikh\w*|spicy|mirch\w*|masaled\w*|masala)|"
        r"(?:teekh\w*|tikh\w*|mirch\w*) (?:thoda )?kam)\b"
    ),
    "cheaper": re.compile(
        r"\b(?:cheaper|less expensive|less costly|more affordable|lower[ -]priced?|costs? less|"
        r"cheapest|sast[aie]|kam (?:daam|price|paise|paison|mehng\w*)|(?:price|daam) (?:thoda )?kam)\b"
    ),
    "faster": re.compile(
        r"\b(?:faster|quicker|sooner|earlier|fastest|quickest|soonest|less time|(?:aur |"
        r"zyada )?jaldi (?:wal[aie]|aane|aaye|aa jaye|"
        r"aayega|pahunch\w*|mil\w*|deliver\w*)|aur jaldi|kam (?:time|samay|der))\b"
    ),
}
# In "swap it for something mild", the plain adjective is a comparison with what is being replaced.
_SOFT = {
    "less_spicy": re.compile(
        r"\b(?:mild|not (?:too )?(?:spicy|fiery)|"
        r"halk[aei] (?:teekh\w*|tikh\w*|mirch\w*|masal\w*)|(?:teekh\w*|tikh\w*) (?:nahi|nahin|na))\b"
    ),
    "cheaper": re.compile(r"\b(?:cheap|budget|affordable|inexpensive)\b"),
    "faster": re.compile(r"\b(?:fast|quick|jaldi)\b"),
}
_UNSUPPORTED = re.compile(
    r"\b(?:spicier|more spicy|hotter|(?:zyada|aur|jyada) (?:teekh\w*|tikh\w*|spicy|mehng\w*)|"
    r"more expensive|pricier|costlier|mehng[aie]|slower|bigger|larger|smaller|healthier|lighter|tastier|"
    r"better|nicer|(?:zyada|jyada) (?:accha|acha|healthy))\b"
)
_LIMIT_NOT_COMPARISON = re.compile(r"\b(?:cheaper|faster|quicker|sooner|less) than (?:₹|rs\.?|inr)?\s*\d+")


# "don't make it less spicy", "I don't mind if it isn't cheaper": the comparison is refused, not asked for.
_REFUSED = r"\b(?:don't|dont|do not|not|no need|needn't|isn't|doesn't|never|mat)\b"
_GAP = (
    r"(?:\s+(?:want|make|need|mind|it|to|be|have|get|a|an|the|any|anything|something|if|it's|is|isn't|that|"
    r"this|them|for|with|swap|change|replace|give|me|even))*\s+"
)


def _unrefused(rx: re.Pattern[str], t: str) -> bool:
    return any(not re.search(rf"{_REFUSED}{_GAP}$", t[: m.start()] + " ") for m in rx.finditer(t))


def comparisons(text: str, *, swapping: bool = False) -> Comparisons:
    """What the user wants to be strictly better than the current dish or options."""
    t = _LIMIT_NOT_COMPARISON.sub(" ", norm(own_words(text)))
    return tuple(
        k for k, rx in _COMPARE.items() if _unrefused(rx, t) or (swapping and _unrefused(_SOFT[k], t))
    )


def unsupported_comparison(text: str) -> str | None:
    """A comparison no tool can check ("healthier", "spicier"): said honestly, never approximated."""
    m = _UNSUPPORTED.search(norm(text))
    return m.group(0) if m else None


_QUALITY = re.compile(
    r"\b(?:light|lighter|heavy|filling|low[- ]calorie|low[- ]cal|high[- ]protein|low[- ]carb|keto|crispy|"
    r"crunchy|homely|halka|halki|starters?|appeti[sz]ers?|main course|mains|side dish(?:es)?)\b"
)


def unfilterable(text: str) -> str | None:
    """A quality no menu here records ("light", "crispy"): the user is told it was not used."""
    m = _QUALITY.search(norm(text))
    return m.group(0) if m else None


_COMPARISON_FILLER = _set("""
    show me give find get a an any anything something some kuch koi ek one ones option options wala
    wali wale please pls hai dikhao batao do chahiye and aur also but bhi ho i want i'd like have
    you is there that thats that's thoda little bit even much now arrives comes delivered can de
    bhai yaar instead the dish make it these them actually maybe kar ok okay toh zara isse than this inse
""")


def only_comparison(text: str) -> Comparisons:
    """The comparisons, if the message is nothing else ("something cheaper and less spicy")."""
    t = norm(text)
    found = comparisons(t)
    if not found or _LIMIT_NOT_COMPARISON.search(t):
        return ()
    for k in found:
        t = _COMPARE[k].sub(" ", t)
    rest = re.findall(r"[^\s.,]+", t)
    return found if all(w in _COMPARISON_FILLER for w in rest) else ()


# ---------------------------------------------------------------- limits

_CUR = r"(?:₹|rs\.?|inr|rupees)?\s*"
_AMT = (
    r"(?P<n>\d{2,6})(?!\d)(?!\s*(?:-|to)?\s*(?:\d+\s*)?(?:mins?|minutes?|minat|hours?|hrs?|km|calories|"
    r"cals?|kcal|grams?|gm|people|guests|persons?)\b)"
)
_EXCLUSIVE = r"under|below|less than|lesser than|cheaper than|lower than"
_INCLUSIVE = (
    r"up to|upto|within|at most|no more than|not more than|not over|max(?:imum)?(?: of)?|"
    r"cap(?:ped)? (?:at|of)|"
    r"(?:budget|limit)(?: (?:of|is|to|hai|ko|at|now))*"
)
_RUP = r"(?:₹|rs\.?|rupees|rupaye|rupay|rupaiye|bucks)"
_NO = r"(?:\w*n't|not|no|nothing|never|without|avoid|cannot|dont|cant)"
_ABOUT_AMOUNT = (
    r"a|an|it|to|be|for|me|has|have|need|needs|needed|keep|stay|want|show|give|looking|necessarily|really|"
    r"anything|something|just|only|strictly|that|this|total|bill|order|price|budget"
)
_NAHI = r"(?:nahi|nahin|na|mat)"
# "not under 300", "300 se kam nahi": the amount is a floor, or no limit at all.
_NOT_A_LIMIT = [
    # Only words about the amount may stand between: in "no dairy under 350" the "no" is about dairy.
    re.compile(
        rf"\b{_NO}(?:\s+(?:{_ABOUT_AMOUNT})){{0,6}}\s+(?:under|below|less than|cheaper than)\s+"
        rf"{_CUR}{_AMT}"
    ),
    re.compile(rf"{_AMT}\s*{_RUP}?\s*(?:se (?:kam|neeche|niche)|ke and[ae]r|tak)\s+(?:\w+\s+)?{_NAHI}\b"),
    re.compile(rf"\b(?:at least|minimum|more than|over|above|kam se kam)\s+{_CUR}{_AMT}"),
]
_MONEY = [
    # a refusal to go over it: "don't want to spend more than 350", "250 se zyada nahi"
    (re.compile(rf"\b{_NO}(?:\s+[\w']+){{0,5}}?\s+(?:over|above|more than|beyond|exceed(?:ing)?|past|"
                rf"cross(?:ing)?|higher than|north of)\s+{_CUR}{_AMT}"), False),
    (re.compile(rf"{_AMT}\s*{_RUP}?\s*se (?:[a-z]+\s+){{0,3}}?(?:zyada|jyada|upar|oopar)\s+"
                rf"(?:\w+\s+)?{_NAHI}\b"),
     False),
    (re.compile(rf"\bbetween\s+{_CUR}\d{{2,6}}\s+(?:and|to)\s+{_CUR}{_AMT}"), False),
    # what the user has to spend: "I've got 400 bucks", "I only have 200", "mere paas 300 hai"
    (re.compile(rf"\b(?:i|i've|we|we've)\s+(?:only\s+|just\s+)?(?:got|have)\s+(?:only\s+|just\s+)?"
                rf"(?:₹|rs\.?)\s*{_AMT}"), False),
    (re.compile(rf"\b(?:i|i've|we|we've)\s+(?:only\s+|just\s+)?(?:got|have)\s+(?:only\s+|just\s+)?"
                rf"{_AMT}\s*{_RUP}"), False),
    (re.compile(rf"\b(?:only|just)\s+(?:got|have)\s+{_AMT}(?=\s*(?:$|[.,]|to spend|left|on me))"), False),
    (re.compile(rf"\bmere paas\s+(?:sirf\s+|bas\s+)?{_CUR}{_AMT}"), False),
    (re.compile(rf"\b(?:{_EXCLUSIVE})\s+{_CUR}{_AMT}"), True),
    (re.compile(rf"\b(?:{_INCLUSIVE})\s+{_CUR}{_AMT}"), False),
    (re.compile(rf"{_AMT}\s*(?:₹|rs\.?|rupees|rupaye|rupay|rupaiye|bucks)?\s*"
                r"(?:se kam|se neeche|se niche)\b"), True),
    (re.compile(rf"{_AMT}\s*(?:₹|rs\.?|rupees|rupaye|rupay|rupaiye|bucks)?\s*"
                r"(?:ke and[ae]r|and[ae]r|tak|max(?:imum)?|tops|or (?:less|under|below)|"
                r"(?:ka |ki )?(?:budget|limit)|"
                r"is (?:the |my |our )?(?:budget|limit|most|max(?:imum)?|ceiling|cap|upper limit))\b"),
     False),
]  # fmt: skip
_HAS_CURRENCY = re.compile(r"₹|\brs\b|\brs\.|rupe|rupay|rupai|\binr\b|bucks")
_MINUTES = re.compile(
    r"(?P<strict>\b(?:under|below|less than|faster than|quicker than)\s+)?"
    r"(?<!\d)(?P<n>\d{1,3})\s*-?\s*(?:mins?|minutes?|minat)\b(?P<strict2>\s+se (?:kam|pehle))?"
    r"(?!\s+(?:ago|late|pehle|back|away|from|drive|walk|door|baad|later))"
)
_NOT_A_DEADLINE = re.compile(
    r"\b(?:at least|after|not before|in the next|for|"
    r"kam se kam)\s+(?:about\s+)?\d{1,3}\s*-?\s*(?:mins?|minutes?|minat)\b"
)
_LONG = [  # before the plain hour, which they contain
    (
        re.compile(
            r"\b(?:an|one|1|ek) (?:hour|hr) and a half\b|\b(?:1\.5|one and a half) (?:hours?|hrs?)\b|"
            r"\bdedh ghant[ae]\b"
        ),
        90,
    ),
    (re.compile(r"\b(?:quarter of an hour|quarter hour)\b"), 15),
    (re.compile(r"\b(?:three quarters of an hour|paun[ae] ghant[ae])\b"), 45),
]
_HALF_HOUR = re.compile(r"\b(?:half an hour|half hour|aadh[ae] ghant[ae])\b")
_HOUR = re.compile(r"\b(?:an|one|1|ek) (?:hour|hr|ghant[ae])\b")


@dataclass(frozen=True)
class Money:
    amount: int
    exclusive: bool  # "under 300" excludes 300


def money_limits(text: str) -> list[Money]:
    """Every spending limit the user states for this request, in any of the usual wordings."""
    return _final(text, _money)


def _money(text: str) -> list[Money]:
    t = norm(text)
    out: list[Money] = []
    denied = _denied(t)
    for rx, exclusive in _MONEY:
        for m in rx.finditer(t):
            if exclusive and int(m["n"]) in denied:
                continue
            n = int(m.group("n"))
            if n >= 50 or _HAS_CURRENCY.search(t):  # "within 40" is a time more often than a price
                found = Money(n, exclusive)
                if found not in out and not any(x.amount == n for x in out):
                    out.append(found)
    return out


def _denied(t: str) -> set[int]:
    return {int(m["n"]) for rx in _NOT_A_LIMIT[:2] for m in rx.finditer(t)}


def money_denied(text: str) -> set[int]:
    """Amounts the user names as a floor or refuses as a limit: a model's limit at one of them is wrong."""
    t = norm(own_words(text))
    limits = {m.amount for m in _money(t)}
    return {int(m["n"]) for rx in _NOT_A_LIMIT for m in rx.finditer(t)} - limits


def could_be_money(text: str, amount: int) -> bool:
    """The number is in the text and is not only a delivery time or a small count."""
    t = norm(text)
    if amount < 50 and not _HAS_CURRENCY.search(t):
        return False
    return bool(re.search(rf"(?<!\d){amount}(?!\d)(?!\s*-?\s*(?:mins?|minutes?|minat)\b)", t))


def eta_limit(text: str) -> int | None:
    """The delivery time asked for, in whole minutes ("under 30 minutes" is at most 29)."""
    return _final(text, _eta)


def _eta(text: str) -> int | None:
    t = _NOT_A_DEADLINE.sub(" ", norm(text))
    found = [int(m["n"]) - bool(m["strict"] or m["strict2"]) for m in _MINUTES.finditer(t)]
    for rx, n in (*_LONG, (_HALF_HOUR, 30), (_HOUR, 60)):
        if rx.search(t) and not re.search(rf"(?:{rx.pattern})\s+(?:away|ago|drive|walk|late|baad)\b", t):
            found.append(n)
            break
    return min((n for n in found if n > 0), default=None)


def could_be_deadline(text: str, minutes: int) -> bool:
    """The message can mean this delivery time: it holds the number, or speaks of time in other words. A
    number that is only a distance or an age ("I live 30 minutes away") does not count."""
    t = norm(text)
    elsewhere = (
        rf"(?<!\d){minutes}\s*-?\s*(?:mins?|minutes?|minat)\s+(?:away|ago|from|drive|walk|door|late)\b"
    )
    if re.search(elsewhere, t):
        return False
    if re.search(rf"(?<!\d){minutes}(?!\d)", t):
        return minutes not in {m.amount for m in _money(t)}
    return bool(re.search(r"\b(?:hours?|hrs?|ghant\w*|quarter|half)\b", t))


# ---------------------------------------------------------------- diet and spice

_NONVEG = re.compile(r"\bnon[ -]?veg(?:etarian)?\b")
_BE = r"(?:i am|i'm|im|we are|we're|main|mai|hum|as)"
_NOT = re.compile(
    r"\b(?:not|isn't|ain't|no longer|neither|don't need|doesn't have to be|don't bother with|"
    r"dont bother with|"
    r"no need (?:for|to keep it)|not only|not just|doesn't need to be|needn't be) (?:a |an |all )?"
    r"(?:pure |strictly )?"
    r"(?:veg(?:gie|etarian|an)?s?|jain|eggetarian)\b"
)
_ANYTHING = re.compile(r"\b(?:i|we) (?:can |do )?(?:eat|have) (?:everything|anything|all of it|it all)\b|"
                       r"\b(?:main|mai|hum) sab (?:kuch )?kha")  # fmt: skip
_MEAT = r"(?:meat|non[ -]?veg|chicken or (?:mutton|meat)|maa?ns)"
_NO_MEAT = re.compile(
    rf"\b(?:no|without|avoid|avoiding|skip|zero|stay off|staying off|given up|gave up|"
    rf"(?:don't|dont|do not|never|can't|won't|not) (?:really )?(?:eat|eating|have|want|like|do|take|touch))"
    rf"(?: any| the| eggs? or)? {_MEAT}\b|\b(?:meat|flesh)[ -]?(?:free|less)\b|"
    rf"\b{_MEAT} (?:bilkul )?(?:nahi|nahin|mat|na)\b|\beggs?,? but (?:not|no) {_MEAT}\b"
)
_EGGS_FINE = re.compile(
    r"\beggs? (?:is|are)? ?(?:ok|okay|fine|allowed|alright|chaleg[aie]|chalta|chalte|theek|kha)\w*|"
    r"\b(?:eat|have|with|plus|and|only) eggs?\b(?! or)|\beggs? (?:khata|khati|khate|kha let)"
)
_WEEKDAY = re.compile(
    r"\bon (?:mon|tues|wednes|thurs|fri|satur|sun)days?\b|\b(?:somvar|mangalvar|mangal) ko\b"
)
_DIETS = {
    "jain": re.compile(r"\bjain(?:s|ism)?\b"),
    "veg": re.compile(
        r"\b(?:vegetarians?|vegan|shakahari|(?:pure|only|sirf|strictly|just) veg|veg only|"
        rf"{_BE} (?:both |all )?(?:a |pure |bhi )?(?:veg|veggie)s?|"
        r"veg (?:food|khana|khaana|meals?|lunch|dinner|breakfast|snacks?|options?|dish(?:es)?|items?|"
        r"hoon|hu|hun))\b"
    ),
    "eggetarian": re.compile(r"\begg(?:etarian|itarian)s?\b"),
}


def diet(text: str) -> str | None:
    """The user's own diet, stated in so many words, the strictest if several. "veg thali" names a dish and
    "vegetarian on Tuesdays" depends on the day: neither is a diet, so there is no opinion."""
    return _final(text, _diet)


def _diet(text: str) -> str | None:
    t = norm(text)
    if _WEEKDAY.search(t):
        return None
    no_meat = _NO_MEAT.search(t)
    bare = _NOT.sub(" ", _NONVEG.sub(" ", t))
    if _DIETS["jain"].search(bare):
        return "jain"
    if _DIETS["eggetarian"].search(bare):
        return "eggetarian"
    if no_meat or _DIETS["veg"].search(bare):
        return "eggetarian" if _EGGS_FINE.search(t) else "veg"
    return "nonveg" if _NONVEG.search(t) else None


def diet_denied(text: str) -> bool:
    """The user says they have no such diet ("I'm not vegetarian", "I eat everything")."""
    t = norm(own_words(text))
    return _diet(t) is None and bool(_NOT.search(t) or _ANYTHING.search(t) or re.search(r"but i'?m not\b", t))


def diet_words(text: str) -> list[str]:
    t = norm(text)
    return [m.group(0) for rx in (*_DIETS.values(), _NONVEG, _NO_MEAT) for m in rx.finditer(t)]


_SPICE_WORD = re.compile(
    r"\b(?:spic\w*|mild\w*|hot|fiery|bland|chilli\w*|chili\w*|teekh\w*|tikh\w*|mirch\w*|chatpat\w*|masaled\w*)\b"
)
_HOT = r"(?:spic(?:y|es?)|heat|hot (?:food|stuff)|fiery|chill?i(?:es)?|mirch\w*|teekh\w*|tikh\w*)"
_NOT_AT_ALL_SPICY = re.compile(
    r"\b(?:not spicy|no (?:spice|spices|chilli|chili|mirch)|non[ -]?spicy|spice[ -]free|"
    r"without (?:any )?(?:spice|chilli|chili)|bina (?:mirch\w*|masal\w*)|"
    r"(?:teekh\w*|tikh\w*|spicy|mirch\w*) (?:bilkul )?(?:nahi|nahin|na|mat)|mild|bland)\b"
)
_NOT_VERY_SPICY = re.compile(
    r"\b(?:not fiery|(?:not|nothing|isn't) (?:too|very|so|that|overly) (?:spicy|hot|fiery)|"
    r"(?:zyada|jyada|bahut) (?:teekh\w*|tikh\w*|spicy) (?:nahi|nahin|na|mat)|"
    rf"(?:can't|cannot|cant|don't|dont|never|unable to|couldn't) (?:really )?(?:handle|take|"
    rf"tolerate|eat|stand|"
    rf"like|want|do|have) (?:too much |much |any |very |anything |the )*{_HOT}|"
    rf"(?:anything but|nothing|no|avoid|skip|hate|without) (?:anything |too much |much |"
    rf"very |the |any )*{_HOT}|"
    r"(?:easy|light|low|gentle) on (?:the )?(?:spice|spices|chilli|chili|heat|mirch)|low[ -]spice|"
    r"(?:mirch\w*|masala|spice) (?:thoda |zara )?kam)\b"
)
_VERY_SPICY = re.compile(
    r"\b(?:(?:very|extra|super|really) (?:spicy|hot)|"
    r"(?:bahut|zyada|jyada|ekdum|khoob) (?:teekh\w*|tikh\w*|spicy))\b"
)
_SPICY = re.compile(r"\b(?:spicy|fiery|teekh\w*|tikh\w*|chatpat\w*)\b")
_EITHER = re.compile(r"\b(?:spicy or (?:mild|not)|mild or spicy|teekha ya (?:nahi|halka|mild))\b")
_NEGATION = re.compile(
    r"\b(?:not|no|never|nothing|\w+n't|dont|cant|cannot|avoid|hate|without|but|less|too|nahi|nahin|na|mat)\b"
)


def spice(text: str) -> str | None:
    """The spice wish in the extraction schema's words. A negation always wins over the word "spicy", and one
    that no pattern here understands leaves the question to the model."""
    return _final(text, _spice)


def _spice(text: str) -> str | None:
    t = norm(text)
    if _EITHER.search(t):
        return None
    refused = any(
        rx.search(t) and not _unrefused(rx, t) for rx in (_COMPARE["less_spicy"], _SOFT["less_spicy"])
    )
    if _NOT_VERY_SPICY.search(t) or _unrefused(_COMPARE["less_spicy"], t):
        return "less_spicy"
    if _NOT_AT_ALL_SPICY.search(t) and not refused:
        return "mild"
    if re.search(r"\bmedium(?: |-)?(?:spic\w*|hot)\b", t):
        return "medium"
    sure = [c for c in re.split(r"[.,]| and | aur ", t) if not _NEGATION.search(c)]
    if any(_VERY_SPICY.search(c) for c in sure):
        return "more_spicy"
    return "spicy" if any(_SPICY.search(c) for c in sure) else None


# The kinds of kitchen whose names can't be the name of a dish ("biryani" can).
_KITCHEN = {
    "North Indian": r"north indian", "South Indian": r"south indian", "Chinese": r"chinese",
    "Street Food": r"street food", "Desserts": r"desserts?",
}  # fmt: skip


def kitchen(text: str) -> str | None:
    """The one kind of food the words name, unless they turn it down ("no Chinese", "Chinese nahi")."""
    t = norm(own_words(text))
    named = [k for k, rx in _KITCHEN.items() if re.search(rf"\b{rx}\b", t)]
    if (
        len(named) != 1
        or _NEGATION.search(t)
        or re.search(r"\b(?:except|but|bored|tired|instead of|other than|forget|skip)\b", t)
    ):
        return None
    return named[0]


def spice_denied(text: str) -> bool:
    """Either is fine, or the user refuses the change ("don't make it less spicy")."""
    t = norm(own_words(text))
    rx = _COMPARE["less_spicy"]
    return _spice(t) is None and bool(_EITHER.search(t) or (rx.search(t) and not _unrefused(rx, t)))


def mentions_spice(text: str) -> bool:
    return bool(_SPICE_WORD.search(norm(text)))


# ---------------------------------------------------------------- browsing, buying, swapping

_SHOW = re.compile(
    r"\b(?:show|(?<!i )(?<!can )see(?! if\b)|(?:want|like|love) to see|can i see|suggest(?:ing|ions?)?|compare|"  # noqa: E501
    r"browse|dikha\w*|dekh\w*)\b"
)
# "Menu" and "options" are things, not requests: they count in "the menu please" and "give me some options",
# but not in "from the menu" or "the menu has pulao, get me one".
_CHOICES = r"(?:menu|list|options?)"
_CHOICES_MEANT = re.compile(
    rf"(?<!on the )(?<!from the )(?<!off the )(?<!in the )(?<!of the )(?<!on your )(?<!from your )\b{_CHOICES}\b"  # noqa: E501
    r"(?! (?:has|have|had|lists?|shows?|item)\b)"
)
_CHOICES_WANTED = re.compile(
    r"\b(?:get|give|bring|send|want|need|like|have)\s+(?:me\s+|us\s+)?(?:(?!and\b|of\b|from\b|on\b|off\b|to\b)"
    rf"[a-z']+\s+){{0,4}}?{_CHOICES}\b"
)
_ASK = re.compile(
    r"\b(?:what|what's|whats|which|recommend\w*|is there|are there|do you have|does|any ideas?|batao|"
    r"bata do|milega|milegi|kya)\b"
)
_BUY = re.compile(
    r"\b(?:order|get|add|bring|deliver|send|i want|i need|i'll have|i'd like|give me|bhej\w*|"
    r"mangwa\w*|manga\w*|chahiye|la do|lao|de do|dedo|kar do)\b"
)


def browsing(text: str) -> bool:
    """The user asks to see choices. Then nothing is added, whatever the model calls the message."""
    t = norm(text)
    if _SHOW.search(t) or _CHOICES_WANTED.search(t):
        return True
    if _CHOICES_MEANT.search(t) and not _BUY.search(t):
        return True
    return (bool(_ASK.search(t)) or text.strip().endswith("?")) and not _BUY.search(t)


_PLACES = r"(?:restaurants?|places?|outlets?|kitchens?|shops?|jagah|dukaan|dukan|hotels?|dhabas?)"
_ELSEWHERE = re.compile(
    rf"\b(?:another|a different|any other|some other|(?:dus|doos)r[aei]|kis[ie] aur|koi aur|alag)\s+"
    rf"(?:\w+\s+)?{_PLACES}\b|"
    rf"\b(?:somewhere else|elsewhere|kahin aur|kahi aur|(?:change|switch) (?:the )?{_PLACES}|"
    rf"not from (?:here|there|this {_PLACES}|the same {_PLACES}))\b"
)
# "not from another restaurant", "if they don't have it, try another place": no request to leave
_STAYING = re.compile(
    r"\b(?:if|unless|agar|warna)\b[^.;!?]*$|"
    r"\b(?:not|don't|dont|never|without|no need|instead of|rather than)\s+(?:[\w']+\s+){0,4}$"
)
_STAYING_AFTER = re.compile(r"^\s*(?:se\s+|ka\s+|ki\s+)?(?:nahi|nahin|mat)\b")


def elsewhere(text: str) -> bool:
    """The user asks for a restaurant other than the cart's, without naming one."""
    t = norm(text)
    return any(
        not _STAYING.search(t[: m.start()]) and not _STAYING_AFTER.match(t[m.end() :])
        for m in _ELSEWHERE.finditer(t)
    )


def no_place_name(name: str) -> bool:
    """What the model gives as a restaurant's name only points at one: "another restaurant", "here"."""
    return bool(
        re.fullmatch(
            rf"(?:(?:the|a|an|from|same|this|that|current|my|another|different|any|some|other|yahi|wahi|usi|isi|"
            rf"(?:dus|doos)r[aei]|kis[ie]|koi|aur|kahin|alag)\s+)*(?:{_PLACES}|here|there|same|one|else|elsewhere|"
            r"somewhere else|kahin aur|yahan|wahan|yahin|wahin|cart)",
            norm(name).strip(),
        )
    )


def buying(text: str) -> bool:
    return bool(_BUY.search(norm(text))) and not browsing(text) and not text.strip().endswith("?")


_OLD = r"(?P<old>.*?)"
_SWAPS = [
    re.compile(
        rf"\b(?:swap|replace|change|exchange|switch|bad(?:al|l)\w*)\s+{_OLD}\s+(?:for|with|to|by|into)\s+(?P<new>.+)$"
    ),
    re.compile(rf"^{_OLD}\s+(?:ki jagah|ke badle|ke bajay|hata ke|hata kar|hatake|hatakar)\s+(?P<new>.+)$"),
    re.compile(
        r"(?:^|, |\. )(?P<old>isko|usko|ise|.*?(?=\s+ko\s))(?:\s+ko)?\s+(?P<new>.+?)\s+"
        r"(?:se |mein |me )?(?:bad(?:al|l)\w*|replace|change|swap)\b.*$"
    ),
    re.compile(r"\b(?P<old>[iu]ski|[iu]nki) jagah\s+(?P<new>.+)$"),
    re.compile(r"^(?P<new>.+?)\s+instead of\s+(?P<old>.+)$"),
    re.compile(rf"\b(?:swap|replace|exchange|badal do)\s+{_OLD}(?P<new>)$"),
    re.compile(r"^(?P<new>.+?)\s+in (?:place|exchange) (?:of|for)\s+(?!it\b|that\b|this\b)(?P<old>.+)$"),
    re.compile(
        rf"\b(?:remove|delete|drop|lose|take off|take out|scrap)\s+{_OLD}\s*(?:,|\band\b|\bthen\b)\s*(?:and\s+)?"  # noqa: E501
        r"(?:then\s+)?(?:add|get|give|bring|send|put)\s+(?:me\s+|in\s+)?(?P<new>.+)$"
    ),
]
# "The roll is too oily, a milder one in its place": the dish to go is in the earlier clause.
# Only a swap if that clause names something in the cart ("no biryani? a dosa instead" is a new order).
_SWAP_BEFORE = re.compile(
    r"^(?P<old>.+?)[,.;]\s*(?P<new>[^,.;]+?)\s+(?:in (?:its|their|that) place|in place of "
    r"(?:it|that|this|them)|instead|(?:uski|iski) jagah)$"
)
_ASKING = re.compile(
    r"^(?:(?:how about|what about|maybe|and|so|then|please|can|could|you|i|we|just|let's|let|"
    r"me|us|get|give|bring|send|add|have|want|need|take|i'll|i'd|like|do|swap|put|in)\s+)+"
)


@dataclass(frozen=True)
class Swap:
    old: str  # the words for the dish to replace ("it", "the paneer")
    new: str  # the words for what should come instead ("something less spicy", "masala dosa")
    named_before: bool = False  # `old` is a whole clause, a swap only if it names a dish in the cart


def swap(text: str) -> Swap | None:
    """A request to replace something. "Change it to three" changes a quantity, so it is not one."""
    t = re.sub(r"[.,]+$", "", norm(text))
    if re.search(r"\b(?:don't|dont|do not|never|no need to) (?:swap|replace|change|exchange|switch)\b", t):
        return None
    for rx in _SWAPS:
        m = rx.search(t)
        if m:
            new = re.sub(r"\s+(?:please|pls|kar do|karo|de do|dedo|chahiye|bhej do|lao|la do)$", "", m["new"])
            if new and all(number(w) is not None or w in _UNIT for w in new.split()):
                return None
            return Swap(m["old"].strip(), new.strip())
    m = _SWAP_BEFORE.search(re.sub(r"\s+(?:please|pls)$", "", t))
    return Swap(m["old"].strip(), _ASKING.sub("", m["new"]).strip(), True) if m else None


# ---------------------------------------------------------------- counts, removals, "one more"

_IT = r"(?:it|that|this|them|those|these)"
_COUNT_CHANGES = [
    re.compile(rf"^(?P<what>.+?)\s*,?\s*\b(?:make|change|set)\s+{_IT}\s+(?:to\s+)?(?P<n>\w+)$"),
    re.compile(
        r"^(?:.*?\b)??(?:make|change|set|increase|reduce|bump)\s+(?P<what>.+?)\s+(?:to\s+)?(?P<n>\w+)$"
    ),
    re.compile(r"^(?P<what>.+?)\s+(?:ko\s+)?(?P<n>\w+)\s+(?:kar do|kar dena|kar dijiye|karo|kardo)$"),
]
_MORE_OF = [
    re.compile(
        r"^(?:.*\s)?(?P<n>\w+)\s+(?:more|extra|aur)\s+(?:of\s+)?(?:the\s+|that\s+)?(?P<what>[a-z][a-z ]+)$"
    ),
    re.compile(r"^(?:.*\s)?(?P<n>another)\s+(?P<what>[a-z][a-z ]+)$"),
    re.compile(r"^(?P<what>[a-z][a-z ]+?)\s+(?P<n>\w+)\s+(?:aur|more)$"),
]
_REMOVE = [
    re.compile(r"^(?:.*\s)?(?:remove|delete|drop|lose|scrap|take off|take out|get rid of|hata do|hatao|nikal do)\s+"  # noqa: E501
               r"(?P<what>[a-z][a-z ]+)$"),
    re.compile(r"^(?:.*\s)?take\s+(?P<what>(?:the|that|my)\s[a-z ]+?)\s+(?:off|out)$"),
    re.compile(r"^(?:.*\s)?(?:don't|dont|do not|no longer)\s+(?:want|need)\s+(?P<what>(?:the|that|my)\s[a-z ]+?)"  # noqa: E501
               r"(?:\s+(?:any ?more|now))?$"),
    re.compile(r"^(?P<what>[a-z][a-z ]+?)\s+(?:ko\s+)?(?:hata do|hatao|hata dena|nikal do|rehne do)$"),
]  # fmt: skip
_SORT_OF = re.compile(
    r"\b(?:dish|dishes|something|anything|thing|things|kind|type|other|different|option|options)\b"
)
_POLITE_END = re.compile(r"(?:\s+(?:please|pls|plz|now|bhai|yaar|too|also|bhi|chahiye|bhej do|de do|dedo))+$")


@dataclass(frozen=True)
class CountChange:
    what: str  # the words for the line ("the second one", "raita", "it")
    n: int
    more: bool = False  # `n` is added to the line, not its new count


def plain(text: str) -> str:
    t = re.sub(r"[.,]+$", "", norm(own_words(text)))
    return re.sub(r"^[\s.,]+", "", _POLITE_END.sub("", re.sub(r"[.,]+$", "", t)))


def count_change(text: str) -> CountChange | None:
    """ "The second one, make that three", "change the raita to two", "one more naan": the whole message
    changes the count of something already ordered. The caller checks that it names a line of the cart."""
    t = plain(text)
    if re.search(r"\b(?:don't|dont|do not|never|instead)\b", t):
        return None
    for rx in _COUNT_CHANGES:
        m = rx.search(t)
        n = number(m["n"]) if m else None
        if m and n is not None and 1 <= n <= 20 and m["n"] not in ("a", "an", "single"):
            return CountChange(m["what"].strip(" ,"), n)
    for rx in _MORE_OF:
        m = rx.search(t)
        if m and not _SORT_OF.search(m["what"]) and not re.search(r"\b(?:and|aur|or|with)\b", m["what"]):
            n = 1 if m["n"] == "another" else number(m["n"])
            if n is not None and 1 <= n <= 20:
                return CountChange(m["what"].strip(), n, more=True)
    return None


def removal(text: str) -> str | None:
    """The words for the one thing to take out of the cart, when that is the whole message."""
    t = plain(text)
    m = next((m for rx in _REMOVE if (m := rx.search(t))), None)
    if m is None or re.fullmatch(r"(?:drop|lose|scrap) (?:it|that|this)", t):  # "drop it": forget it, perhaps
        return None
    if re.search(r"\b(?:and|aur|add|allerg\w*|restrictions?|limit)\b", m["what"]):
        return None
    return m["what"].strip()


_REMOVES = re.compile(
    r"\b(?:remov\w*|delet\w*|drop\w*|tak(?:e|ing)|cancel\w*|without|no|not|don't|dont|skip\w*|leav\w*|rid|lose|"
    r"scrap|scratch|forget|minus|zero|nix|instead|hata\w*|nikal\w*|rehne|nahi|nahin|mat|out|off|less|fewer)\b"
)
_EDITS = re.compile(
    r"\b(?:make|change|set|reduce|increase|bump|cut|double|half|halve|only|just|fewer|less|swap\w*|replac\w*|"
    r"kar do|kardo|karo|dugna|aadha)\b"
)
_ADDS = re.compile(r"\b(?:add|more|another|extra|also|too|aur|bhi|again|phir se)\b")


def removes(text: str) -> bool:
    t = norm(text)
    return bool(_REMOVES.search(t) or _NON_LATIN.search(t))


def edits(text: str) -> bool:
    """The words describe a change to something already there, not only a new order."""
    return bool(_EDITS.search(norm(text))) or removes(text)


def adds(text: str) -> bool:
    """The user says the food comes on top of what they have ("add", "one more", "also")."""
    return bool(_ADDS.search(norm(text)))


_NOT_A_DISH = _set("""
    something anything else other another different kuch koi aur dish item thing wala wali wale than
    that is which more less option alternative similar it this se ho jo dusra doosra alag same but
    also bit little thoda on in from there here cart my order food ones delivered arrives comes
    please to eat hai ka ki ke ko main mein kisi swap change isko usko ise use iski uski inki unki inko unko
    iske uske inka yeh ye wo woh last one's starter starters appetizer appetizers appetiser mains
""")
_NOT_A_DISH |= {k for w in _NOT_A_DISH for k in dish_key(w)}  # also as dish_key leaves them ("arrive")


# Pronouns, auxiliaries and subordinators: grammar, a closed class. They make a sentence, not the name of a
# dish.
_SENTENCE = _set("""
    i i'm im i've i'd i'll you your it's its we they this these those what which who when after
    before because so if
    could would should can can't don't dont doesn't isn't am is are was were feel
    feeling know need want actually maybe really honestly
    main mujhe hum tum aap hai hain hoon raha rahi rahe
""")


def names_food(phrase: str) -> bool:
    """Whether a phrase the model gave as a dish can be one. "Something lighter" and "your best
    recommendation" are made only of wishes, comparisons and ordinary words, so they name nothing that could
    be looked up."""
    t = norm(phrase)
    for rx in (*WISHES.values(), *_COMPARE.values(), *_SOFT.values(), _UNSUPPORTED, _QUALITY):
        t = rx.sub(" ", t)
    known = any(_food(w) for w in dish_key(t))
    describes = re.fullmatch(
        r"(?:some|any)thing \S+", norm(phrase)
    )  # "something gentle": an adjective follows
    if not known and (describes or _SENTENCE & set(norm(phrase).split())):
        return False
    talk = _FILLER | _CONTEXT | _NOT_A_DISH
    return known or any(w not in talk for w in dish_key(t))


def dish_words(phrase: str) -> str:
    """The dish a phrase names once comparisons and filler are gone: "a less spicy dosa" -> "dosa"."""
    t = norm(phrase)
    for rx in (*_COMPARE.values(), *_SOFT.values(), _UNSUPPORTED, _VERY_SPICY, _SPICY):
        t = rx.sub(" ", t)
    return " ".join(w for w in dish_key(t) if w not in _NOT_A_DISH)


# ---------------------------------------------------------------- quantities

_COUNTS = {
    "a": 1, "an": 1, "one": 1, "ek": 1, "single": 1, "two": 2, "couple": 2, "pair": 2, "dono": 2, "do": 2,
    "three": 3, "teen": 3, "four": 4, "char": 4, "chaar": 4, "five": 5, "paanch": 5, "panch": 5, "six": 6,
    "chhe": 6, "che": 6, "seven": 7, "saat": 7, "eight": 8, "aath": 8, "nine": 9, "nau": 9, "ten": 10,
    "das": 10, "dozen": 12, "twelve": 12, "fifteen": 15, "twenty": 20,
}  # fmt: skip
_VERB_DO = _set("kar de bhej la dikha bata mangwa manga hata rakh badal daal please")
_UNIT = _set("plate plates portion portions of x piece pieces bowls bowl more aur")


def number(word: str) -> int | None:
    m = re.fullmatch(r"x?(\d{1,3})x?", word)
    return int(m.group(1)) if m else _COUNTS.get(word)


_DOZENS = [
    (re.compile(r"\b(?:half a|half|aadha|aadhi) (?:dozen|darjan)\b"), "6"),
    (re.compile(r"\b(?:a|one|1|ek) (?:dozen|darjan)\b"), "12"),
]
_AFTER_DISH = re.compile(r"^(?:ki |ke |ka )?(?P<n>\w+) (?:plates?|portions?|pieces?|bowls?)\b")


def without_limits(text: str) -> str:
    """The message without its spending limits and delivery times: their numbers count no dishes, and in
    "under 200 each" the "each" is about the price."""
    t = norm(text).replace(",", " , ")
    for rx in (*(rx for rx, _ in _MONEY), _MINUTES):
        t = rx.sub(" . ", t)
    return re.sub(r"\. +(?:each|apiece|per \w+)\b", ". ", t)


def quantity_for(text: str, dish: str, nth: int = 0) -> int | None:
    """The count written next to this dish ("10 paneer biryanis", "masala dosa x2", "... for two").
    `nth`: which mention of it, for "two idlis ... and one more idli". None: no count is written.
    Limits and delivery times are taken out first."""
    t = without_limits(text)
    for rx, n12 in _DOZENS:
        t = rx.sub(n12, t)
    toks = [w.strip(".") or "." for w in t.split()]
    want = dish_key(dish)
    if not want:
        return None
    keys = [(dish_key(w) or [""])[0] for w in toks]
    try:
        start = [i for i in range(len(toks)) if keys[i] == want[0]][nth]
    except IndexError:
        return None
    end = start
    while end + 1 < len(toks) and keys[end + 1] in want:
        end += 1
    i = start - 1
    while i >= 0 and toks[i] in _UNIT:
        i -= 1
    # "naan 3 aur dal 1", "dosa do plate aur idli teen": there the numbers follow their dishes
    gap = toks[i + 1 : start]
    listed = "aur" in gap and (
        (end + 1 < len(toks) and toks[end + 1].isdigit()) or bool({"plate", "plates"} & set(gap))
    )
    if i >= 0 and not listed:
        n = number(toks[i])
        gives = i > 0 and toks[i] == "do" and toks[i - 1] in _VERB_DO
        for_one = i > 0 and n == 1 and toks[i] in ("a", "an", "one") and toks[i - 1] == "for"
        if n is not None and not gives and not for_one:
            return n
    plates = _AFTER_DISH.match(" ".join(toks[end + 1 : end + 4]))  # "masala dosa do plate", "ki do plate"
    if plates and (n := number(plates["n"])) is not None:
        return n
    after = toks[end + 1 : end + 3]
    if after and after[0] in ("x", "for", "times"):
        after = after[1:]
    elif listed and after and after[0] != "do" and (len(after) == 1 or after[1] in (".", ",", "aur")):
        pass  # "... aur idli teen": counted like the dish before
    elif after and number(after[0]) is not None and not (after[0].isdigit() or after[0][0] == "x"):
        after = []  # "masala dosa do" (give): only digits count directly after a dish
    n = number(after[0]) if after else None
    return n if n is not None and after[0] not in ("a", "an", "the") else None


_SERVED = re.compile(r"\b(\w+) (?:plates?|portions?|servings?|pieces?|bowls?)\b")


def servings(text: str) -> int | None:
    """The count in "do plate", "two portions of that", said without the name of a dish."""
    return next((n for m in _SERVED.finditer(norm(text)) if (n := number(m[1])) is not None), None)


def says_number(text: str, n: int) -> bool:
    """The number is written somewhere. A bare "do" is usually "give", so it counts only before a verb."""
    t = norm(text)
    if n == 2 and re.search(r"\bdo (?:kar|kardo|plate|chahiye)\b", t):
        return True
    return any(w != "do" and number(w) == n for w in re.findall(r"[a-z0-9]+", t))


# ---------------------------------------------------------------- what is left

_FILLER = _set("""
    i im i'm am me my we us want need like i'd i'll have having get give show find order send bring
    deliver suggest recommend please pls food eat eating meal lunch dinner breakfast snack tonight
    today now hungry good nice tasty yummy delicious best great something anything some any stuff
    thing whatever surprise you your can could would will is are be it this that there here the a an
    and or but to in at on for of with from so not no yes okay hi hello hey kuch koi khana khaana
    khane chahiye mujhe accha acha achha badhiya mast bhai yaar do de kar karo batao dikhao bhej
    mangwao mangwana khilao khila minimum maximum strictly exactly hai hain ho hoon ka ki ke ko se mein
    aaj abhi bhi aur make two mood really just
    up light quick simple special usual what what's which how kya options option restaurant place
    near nearby under below within less more than tak andar ander kam minutes min rs rupees
""")


def food_words(text: str) -> str | None:
    """The words that name food, for a message in which the model found nothing to act on: "umm dosa i
    guess". Only words known to be food count. Whatever else is left of a message is talk, not the name of a
    dish."""
    t = norm(text)
    for rx in (*(rx for rx, _ in _MONEY), _MINUTES, *_DIETS.values(), _NONVEG, *_COMPARE.values(), _SPICY):
        t = rx.sub(" ", t)
    kept = [food for w in re.findall(r"[a-z']+", t) if (food := _food(w))]
    return " ".join(kept) if 0 < len(kept) <= 4 else None


# The occasion, the company and ordinary talk: they explain themselves and hint at no restriction.
_CONTEXT = _set("""
    office party team meeting home house friend friends family kid kids child children guest guests everyone
    everybody people person two three four five both together share sharing birthday movie match weekend
    evening morning night afternoon later soon fast hurry waiting starving craving favourite favorite love
    whatever whichever recommend recommended suggest suggestion they them she her him his our your what's
    where when who why does did has had been being same again time first last next other others another only
    bohot bahut bohut
    enough bit little lot more most much many very too also then than let lets want wants wanted would should
    tell see look looking feel feeling think know sure thanks thank kindly quick ready big small large regular
    special combo plate plates portion bowl piece pieces dish dishes item items
    menu cart city delivery deliver
    delivered arrives arrive reach reaches comes come paas wala wali wale hoga hogi raha rahi lagi bhook yahan
    abhi zara thoda bas sirf please about approve advance everything ask order-in takeaway takeout parcel
    around any here's it's i've we're don't doesn't isn't can't won't usually serve serves sell sells
    kind kinds sort type types plz pls order orders get bring send bhej bhejo mangwa mangwao mangwana mangao
    manga lao lana laao kha khao khana khaana peena pina mithai meetha sweet sweets snack snacks meal meals
    cheaper milder something's lagta sakta sakti sakte khila khilao khate milta milega milegi wahan
""")
# Everyday dish words. Naming a dish says what is wanted; it is no sign of an allergy the code missed.
_DISH_WORDS = _set("""
    masala dosa idli sambar vada uttapam biryani pulao rice roti naan paratha paneer tikka kebab curry gravy
    korma kofta dal rajma chole chaat bhaji pav puri samosa roll wrap noodles manchurian momo soup salad thali
    chicken mutton veg vegetable vegetables burger pizza pasta sandwich lassi chai tea coffee juice dessert
    desserts south north indian chinese punjabi bengali street
""")
# Of those, the ones that name a dish or an ingredient, not a course or a cuisine.
_NAMES_FOOD = {k for w in _DISH_WORDS for k in dish_key(w)} - _set("""
    street south north indian punjabi bengali veg vegetable dessert curry
""")
# More of them. Kept apart from `_DISH_WORDS`, which also decides what can't be a sign of an allergy.
_NAMES_FOOD |= {
    k
    for w in _set("""
    egg anda fish prawn crab gulab jamun rasmalai rasgulla jalebi kheer halwa kulfi brownie cake custard cream
    khichdi upma poha dabeli pakora paratha bhature kulcha tandoori sushi taco burrito fries falafel hummus
    pancake waffle omelette omelet chowmein dimsum spaghetti lasagna steak milkshake smoothie
""")
    for k in dish_key(w)
}


def _food(word: str) -> str:
    """The word if it names food, corrected if it is misspelt ("briyani", "panner", "nodles"); else "".
    Ordinary words are never close enough."""
    for k in dish_key(word):
        if k in _NAMES_FOOD:
            return word
        if len(k) >= 5 and k not in _FILLER | _CONTEXT | _NOT_A_DISH | _SENTENCE:
            near = get_close_matches(k, _NAMES_FOOD, n=3, cutoff=0.83)
            if meant := next((x for x in near if x[0] == k[0] and x[-1] == k[-1]), None):
                return meant
    return ""


_NON_LATIN = re.compile(r"[\u0370-\u1fff\u2e80-\uffef]")


def unexplained(text: str, known: Iterable[str]) -> list[str]:
    """The words left once everything understood is taken out: limits, times, diets, spice, comparisons,
    ordinary talk, and `known` (the dishes, places and restrictions already recognised). If something is
    left, the model may have read a meaning there that the code can't see; if nothing is, it has not."""
    t = norm(text)
    if _NON_LATIN.search(t):
        return ["non-latin"]
    for rx in (*(rx for rx, _ in _MONEY), *_NOT_A_LIMIT, _MINUTES, _HALF_HOUR, _HOUR, _NO_MEAT, _NONVEG,
               *_DIETS.values(), *_COMPARE.values(), _NOT_VERY_SPICY, _NOT_AT_ALL_SPICY, _VERY_SPICY,
               _SPICE_WORD):  # fmt: skip
        t = rx.sub(" ", t)
    seen = {
        w for k in known for p in (k, norm(k)) for w in (*re.findall(r"[a-z']+", p.lower()), *dish_key(p))
    }
    words = [w for w in re.findall(r"[a-z']+", t) if len(w) > 2 and w not in _FILLER | _CONTEXT | _DISH_WORDS]
    return [
        w for w in words
        if w not in seen and not set(dish_key(w)) & seen and number(w) is None
        and not (len(w) > 4 and get_close_matches(w, seen, 1, 0.8))  # a misspelt dish ("panner")
    ]  # fmt: skip


_MEALS = {
    "breakfast": re.compile(r"\b(?:breakfast|nashta|naashta|subah ka khana)\b"),
    "lunch": re.compile(r"\b(?:lunch|dopahar ka khana)\b"),
    "dinner": re.compile(r"\b(?:dinner|supper|raat ka khana)\b"),
}


def meal(text: str) -> str | None:
    """The meal the food is for."""
    t = norm(own_words(text))
    return next((name for name, rx in _MEALS.items() if rx.search(t)), None)


def corrects_itself(text: str) -> bool:
    return corrected(lower(text)) is not None


def outside(text: str, phrases: Iterable[str], word_or_phrase: str) -> bool:
    """The words appear in the text apart from the given dish names ("veg" in "veg thali" does not)."""
    t = " ".join(re.findall(r"[a-z]+", norm(text)))
    for p in phrases:
        t = t.replace(" ".join(re.findall(r"[a-z]+", norm(p))), " ")
    return bool(re.search(rf"\b{re.escape(norm(word_or_phrase))}s?\b", t))
