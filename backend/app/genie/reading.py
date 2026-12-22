"""What the user's own words say, read without a model.

The model's report is a second opinion on these: a limit, diet, spice wish or comparison stated in plain
words can't be lost by a careless answer, and one the user never stated can't be invented. The patterns
are general English and Hinglish, with no dish, restaurant or sample request in them. Allergens are read in
`app.genie.safety`; anything not recognised here is left to the model.
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass

from app.genie.references import dish_key

Comparisons = tuple[str, ...]  # of "less_spicy", "cheaper", "faster": the server's strategies


def _set(words: str) -> frozenset[str]:
    return frozenset(words.split())


def _norm(text: str) -> str:
    text = text.lower().replace("’", "'")
    text = re.sub(r"(?<=\d),(?=\d)", "", text)  # 1,500 -> 1500
    return " ".join(re.sub(r"[!?;:()\"]+", " ", text).split())


# ---------------------------------------------------------------- comparisons

_COMPARE = {
    "less_spicy": re.compile(
        r"\b(?:less (?:spicy|hot|spice|chilli|chili|masala|teekha|tikha)|milder|not (?:as|so) (?:spicy|hot)|"
        r"(?:kam|thoda kam) (?:teekh\w*|tikh\w*|spicy|mirch\w*|masaled\w*|masala)|"
        r"(?:teekh\w*|tikh\w*|mirch\w*) (?:thoda )?kam)\b"
    ),
    "cheaper": re.compile(
        r"\b(?:cheaper|less expensive|less costly|more affordable|lower[ -]priced?|costs? less|"
        r"sast[aie]|kam (?:daam|price|paise|paison|mehng\w*)|(?:price|daam) (?:thoda )?kam)\b"
    ),
    "faster": re.compile(
        r"\b(?:faster|quicker|sooner|earlier|less time|(?:aur |zyada )?jaldi (?:wal[aie]|aane|aaye|aa jaye|"
        r"aayega|pahunch\w*|mil\w*|deliver\w*)|aur jaldi|kam (?:time|samay|der))\b"
    ),
}
# In "swap it for something mild", the plain adjective is a comparison with what is being replaced.
_SOFT = {
    "less_spicy": re.compile(r"\b(?:mild|not (?:too )?spicy|(?:teekh\w*|tikh\w*) (?:nahi|nahin|na))\b"),
    "cheaper": re.compile(r"\b(?:cheap|budget|affordable|inexpensive)\b"),
    "faster": re.compile(r"\b(?:fast|quick|jaldi)\b"),
}
_UNSUPPORTED = re.compile(
    r"\b(?:spicier|more spicy|hotter|(?:zyada|aur|jyada) (?:teekh\w*|tikh\w*|spicy|mehng\w*)|"
    r"more expensive|pricier|costlier|mehng[aie]|slower|bigger|larger|smaller|healthier|lighter|tastier|"
    r"better|nicer|(?:zyada|jyada) (?:accha|acha|healthy))\b"
)
_LIMIT_NOT_COMPARISON = re.compile(r"\b(?:cheaper|faster|quicker|sooner|less) than (?:₹|rs\.?|inr)?\s*\d+")


def comparisons(text: str, *, swapping: bool = False) -> Comparisons:
    """What the user wants to be strictly better than the current dish or options."""
    t = _LIMIT_NOT_COMPARISON.sub(" ", _norm(text))
    return tuple(k for k, rx in _COMPARE.items() if rx.search(t) or (swapping and _SOFT[k].search(t)))


def unsupported_comparison(text: str) -> str | None:
    """A comparison no tool can check ("healthier", "spicier"): said honestly, never approximated."""
    m = _UNSUPPORTED.search(_norm(text))
    return m.group(0) if m else None


_QUALITY = re.compile(
    r"\b(?:light|lighter|heavy|filling|low[- ]calorie|low[- ]cal|high[- ]protein|low[- ]carb|keto|crispy|"
    r"crunchy|homely|halka|halki)\b"
)


def unfilterable(text: str) -> str | None:
    """A quality no menu here records ("light", "crispy"): the user is told it was not used."""
    m = _QUALITY.search(_norm(text))
    return m.group(0) if m else None


_COMPARISON_FILLER = _set("""
    show me give find get a an any anything something some kuch koi ek one ones option options wala
    wali wale please pls hai dikhao batao do chahiye and aur also but bhi ho i want i'd like have
    you is there that thats that's thoda little bit even much now arrives comes delivered can de
    bhai yaar instead the dish
""")


def only_comparison(text: str) -> Comparisons:
    """The comparisons, if the message is nothing else ("something cheaper and less spicy")."""
    t = _norm(text)
    found = comparisons(t)
    if not found or _LIMIT_NOT_COMPARISON.search(t):
        return ()
    for k in found:
        t = _COMPARE[k].sub(" ", t)
    rest = re.findall(r"[^\s.,]+", t)
    return found if all(w in _COMPARISON_FILLER for w in rest) else ()


# ---------------------------------------------------------------- limits

_CUR = r"(?:₹|rs\.?|inr|rupees)?\s*"
_AMT = r"(?P<n>\d{2,6})(?!\d)(?!\s*(?:-|to)?\s*(?:\d+\s*)?(?:mins?|minutes?|minat|hours?|hrs?|km)\b)"
_EXCLUSIVE = r"under|below|less than|lesser than|cheaper than|lower than"
_INCLUSIVE = (
    r"up to|upto|within|at most|no more than|not more than|not over|max(?:imum)?(?: of)?|"
    r"(?:budget|limit)(?: (?:of|is|to|hai|ko|at|now))*"
)
_MONEY = [
    (re.compile(rf"\b(?:{_EXCLUSIVE})\s+{_CUR}{_AMT}"), True),
    (re.compile(rf"\b(?:{_INCLUSIVE})\s+{_CUR}{_AMT}"), False),
    (re.compile(rf"{_AMT}\s*(?:₹|rs\.?|rupees|rupaye|rupay|rupaiye|bucks)?\s*"
                r"(?:se kam|se neeche|se niche)\b"), True),
    (re.compile(rf"{_AMT}\s*(?:₹|rs\.?|rupees|rupaye|rupay|rupaiye|bucks)?\s*"
                r"(?:ke and[ae]r|and[ae]r|tak|max(?:imum)?|or less|budget)\b"), False),
]  # fmt: skip
_HAS_CURRENCY = re.compile(r"₹|\brs\b|\brs\.|rupe|rupay|rupai|\binr\b|bucks")
_MINUTES = re.compile(
    r"(?P<strict>\b(?:under|below|less than|faster than|quicker than)\s+)?"
    r"(?<!\d)(?P<n>\d{1,3})\s*-?\s*(?:mins?|minutes?|minat)\b(?P<strict2>\s+se (?:kam|pehle))?"
    r"(?!\s+(?:ago|late|pehle|back))"
)
_HALF_HOUR = re.compile(r"\b(?:half an hour|half hour|aadh[ae] ghant[ae])\b")
_HOUR = re.compile(r"\b(?:an|one|1|ek) (?:hour|hr|ghant[ae])\b")


@dataclass(frozen=True)
class Money:
    amount: int
    exclusive: bool  # "under 300" excludes 300


def money_limits(text: str) -> list[Money]:
    """Every spending limit stated, in any of the usual wordings."""
    t, out = _norm(text), []
    for rx, exclusive in _MONEY:
        for m in rx.finditer(t):
            n = int(m.group("n"))
            if n >= 50 or _HAS_CURRENCY.search(t):  # "within 40" is a time more often than a price
                found = Money(n, exclusive)
                if found not in out and not any(x.amount == n for x in out):
                    out.append(found)
    return out


def could_be_money(text: str, amount: int) -> bool:
    """The number is in the text and is not only a delivery time or a small count."""
    t = _norm(text)
    if amount < 50 and not _HAS_CURRENCY.search(t):
        return False
    return bool(re.search(rf"(?<!\d){amount}(?!\d)(?!\s*-?\s*(?:mins?|minutes?|minat)\b)", t))


def eta_limit(text: str) -> int | None:
    """The delivery time asked for, in whole minutes ("under 30 minutes" is at most 29)."""
    t = _norm(text)
    found = [int(m["n"]) - bool(m["strict"] or m["strict2"]) for m in _MINUTES.finditer(t)]
    if _HALF_HOUR.search(t):
        found.append(30)
    elif _HOUR.search(t):
        found.append(60)
    return min((n for n in found if n > 0), default=None)


# ---------------------------------------------------------------- diet and spice

_NONVEG = re.compile(r"\bnon[ -]?veg(?:etarian)?\b")
_NOT = re.compile(
    r"\b(?:not|isn't|ain't|no longer) (?:a |an )?(?:pure )?(?:veg(?:etarian)?|jain|eggetarian)\b"
)
_DIETS = {
    "jain": re.compile(r"\bjain\b"),
    "veg": re.compile(
        r"\b(?:vegetarian|shakahari|(?:pure|only|sirf|strictly|just) veg|veg only|"
        r"(?:i am|i'm|im|we are|we're|main|mai|hum) (?:a |pure |bhi )?veg|"
        r"veg (?:food|khana|khaana|meals?|lunch|dinner|breakfast|snacks?|options?|dish(?:es)?|items?|"
        r"hoon|hu|hun))\b"
    ),
    "eggetarian": re.compile(r"\begg(?:etarian|itarian)\b"),
}  # fmt: skip


def diet(text: str) -> str | None:
    """A diet stated in so many words, the strictest if several. "veg thali" names a dish, not a diet."""
    t = _norm(text)
    bare = _NOT.sub(" ", _NONVEG.sub(" ", t))
    for name, rx in _DIETS.items():
        if rx.search(bare):
            return name
    return "nonveg" if _NONVEG.search(t) else None


def diet_words(text: str) -> list[str]:
    t = _norm(text)
    return [m.group(0) for rx in (*_DIETS.values(), _NONVEG) for m in rx.finditer(t)]


_SPICE_WORD = re.compile(
    r"\b(?:spic\w*|mild\w*|hot|fiery|bland|chilli\w*|chili\w*|teekh\w*|tikh\w*|mirch\w*|chatpat\w*|masaled\w*)\b"
)
_NOT_AT_ALL_SPICY = re.compile(
    r"\b(?:not spicy|no (?:spice|spices|chilli|chili|mirch)|non[ -]?spicy|without (?:spice|chilli|chili)|"
    r"bina mirch\w*|(?:teekh\w*|tikh\w*|spicy) (?:bilkul )?(?:nahi|nahin|na|mat)|mild|bland)\b"
)
_NOT_VERY_SPICY = re.compile(
    r"\b(?:not (?:too|very|so|that) (?:spicy|hot)|(?:zyada|jyada|bahut) (?:teekh\w*|tikh\w*|spicy) "
    r"(?:nahi|nahin|na|mat))\b"
)
_VERY_SPICY = re.compile(
    r"\b(?:(?:very|extra|super|really) (?:spicy|hot)|"
    r"(?:bahut|zyada|jyada|ekdum) (?:teekh\w*|tikh\w*|spicy))\b"
)
_SPICY = re.compile(r"\b(?:spicy|fiery|teekh\w*|tikh\w*|chatpat\w*)\b")


def spice(text: str) -> str | None:
    """The spice wish in the extraction schema's words. A negation always wins over the word "spicy"."""
    t = _norm(text)
    if _NOT_VERY_SPICY.search(t) or _COMPARE["less_spicy"].search(t):
        return "less_spicy"
    if _NOT_AT_ALL_SPICY.search(t):
        return "mild"
    if re.search(r"\bmedium(?: |-)?(?:spic\w*|hot)\b", t):
        return "medium"
    if _VERY_SPICY.search(t):
        return "more_spicy"
    return "spicy" if _SPICY.search(t) else None


def mentions_spice(text: str) -> bool:
    return bool(_SPICE_WORD.search(_norm(text)))


# ---------------------------------------------------------------- browsing, buying, swapping

_SHOW = re.compile(
    r"\b(?:show|see|list|suggest\w*|options?|compare|browse|menu|dikha\w*|dekh\w*|suggestions?)\b"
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
    t = _norm(text)
    if _SHOW.search(t):
        return True
    return (bool(_ASK.search(t)) or text.strip().endswith("?")) and not _BUY.search(t)


def buying(text: str) -> bool:
    return bool(_BUY.search(_norm(text))) and not browsing(text) and not text.strip().endswith("?")


_OLD = r"(?P<old>.*?)"
_SWAPS = [
    re.compile(rf"\b(?:swap|replace|change|exchange|switch|badal\w*)\s+{_OLD}\s+(?:for|with|to|by|into)\s+(?P<new>.+)$"),
    re.compile(rf"^{_OLD}\s+(?:ki jagah|ke badle|ke bajay|hata ke|hata kar|hatake|hatakar)\s+(?P<new>.+)$"),
    re.compile(r"^(?P<old>isko|usko|ise|.*?(?=\s+ko\s))(?:\s+ko)?\s+(?P<new>.+?)\s+"
        r"(?:se |mein |me )?(?:badal\w*|replace|change|swap)\b.*$"),
    re.compile(r"\b(?P<old>[iu]ski|[iu]nki) jagah\s+(?P<new>.+)$"),
    re.compile(r"^(?P<new>.+?)\s+instead of\s+(?P<old>.+)$"),
    re.compile(rf"\b(?:swap|replace|exchange|badal do)\s+{_OLD}(?P<new>)$"),
]  # fmt: skip


@dataclass(frozen=True)
class Swap:
    old: str  # the words for the dish to replace ("it", "the paneer")
    new: str  # the words for what should come instead ("something less spicy", "masala dosa")


def swap(text: str) -> Swap | None:
    """A request to replace something. "Change it to three" changes a quantity, so it is not one."""
    t = re.sub(r"[.,]+$", "", _norm(text))
    for rx in _SWAPS:
        m = rx.search(t)
        if m:
            new = re.sub(r"\s+(?:please|pls|kar do|karo|de do|dedo|chahiye|bhej do|lao|la do)$", "", m["new"])
            if new and all(number(w) is not None or w in _UNIT for w in new.split()):
                return None
            return Swap(m["old"].strip(), new.strip())
    return None


_NOT_A_DISH = _set("""
    something anything else other another different kuch koi aur dish item thing wala wali wale than
    that is which more less option alternative similar it this se ho jo dusra doosra alag same but
    also bit little thoda on in from there here cart my order food ones delivered arrives comes
    please to eat hai ka ki ke ko main mein kisi swap change isko usko ise use iski uski inki unki inko unko
    iske uske inka yeh ye wo woh last one's
""")
_NOT_A_DISH |= {k for w in _NOT_A_DISH for k in dish_key(w)}  # also as dish_key leaves them ("arrive")


def dish_words(phrase: str) -> str:
    """The dish a phrase names once comparisons and filler are gone: "a less spicy dosa" -> "dosa"."""
    t = _norm(phrase)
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


def quantity_for(text: str, dish: str, nth: int = 0) -> int | None:
    """The count written next to this dish ("10 paneer biryanis", "masala dosa x2", "... for two").
    `nth`: which mention of it, for "two idlis ... and one more idli". None: no count is written.
    Limits and delivery times are taken out first."""
    t = _norm(text).replace(",", " , ")
    for rx in (*(rx for rx, _ in _MONEY), _MINUTES):
        t = rx.sub(" . ", t)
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
    if i >= 0:
        n = number(toks[i])
        if n is not None and not (toks[i] == "do" and i > 0 and toks[i - 1] in _VERB_DO):
            if n == 12 and i > 0 and toks[i - 1] == "half":
                return 6
            if not (n == 1 and toks[i] in ("a", "an", "one") and i > 0 and toks[i - 1] == "for"):
                return n
    after = toks[end + 1 : end + 3]
    if after and after[0] in ("x", "for", "times"):
        after = after[1:]
    elif after and number(after[0]) is not None and not (after[0].isdigit() or after[0][0] == "x"):
        after = []  # "masala dosa do" (give): only digits count directly after a dish
    n = number(after[0]) if after else None
    return n if n is not None and after[0] not in ("a", "an", "the") else None


def says_number(text: str, n: int) -> bool:
    """The number is written somewhere. A bare "do" is usually "give", so it counts only before a verb."""
    t = _norm(text)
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
    mangwao mangwana hai hain ho hoon ka ki ke ko se mein aaj abhi bhi aur make two mood really just
    up light quick simple special usual what what's which how kya options option restaurant place
    near nearby under below within less more than tak andar ander kam minutes min rs rupees
""")


def topic(text: str) -> str | None:
    """The words that could name food once everything understood elsewhere is removed, or None. Used only
    when the model found nothing to act on: the catalogue then says whether they mean something."""
    t = _norm(text)
    for rx in (*(rx for rx, _ in _MONEY), _MINUTES, *_DIETS.values(), _NONVEG, *_COMPARE.values(), _SPICY):
        t = rx.sub(" ", t)
    rest = [w for w in re.findall(r"[a-z']+", t) if w not in _FILLER and len(w) > 2]
    return " ".join(rest) if 0 < len(rest) <= 4 else None


def outside(text: str, phrases: Iterable[str], word_or_phrase: str) -> bool:
    """The words appear in the text apart from the given dish names ("veg" in "veg thali" does not)."""
    t = " ".join(re.findall(r"[a-z]+", _norm(text)))
    for p in phrases:
        t = t.replace(" ".join(re.findall(r"[a-z]+", _norm(p))), " ")
    return bool(re.search(rf"\b{re.escape(_norm(word_or_phrase))}s?\b", t))
