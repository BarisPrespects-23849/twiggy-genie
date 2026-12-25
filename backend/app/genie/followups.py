"""Messages about what is already on screen, read without a model: "anything else?", "which arrives first?",
"why the second one?", "something lighter".

This is deliberately the small, closed part of the language. A message is taken here only if one of the
patterns matches **and** every other word in it is a function word (an article, a pronoun, "show",
"please"). One word nobody expected, and it goes to the model, which reports the same things in
`Intent.follow_up`, `wishes` and `about_options`. So a gap in these lists costs a request; it never costs a
wrong answer."""

import re
from dataclasses import dataclass
from typing import Literal

from app.genie.evidence import own_words
from app.genie.fastpath import normalise

Kind = Literal["more", "different", "explain", "compare", "better"]
Aspect = Literal["price", "eta_minutes", "rating", "mild", "spicy", "value"]

# ---------------------------------------------------------------- wishes

# What a person can want of food apart from its name. Closed on purpose: each one is something Genie knows
# how to look for (app/genie/suggest.py). Moods and figures of speech are the model's to translate into
# these.
_WISHES = {
    "light": r"light(?:er)?|halk[aei]|(?:not|nothing|\w*n't|dont|without|no)\b[^.,;]{0,24}\bheavy|(?:zyada )?heavy nahi",
    "filling": r"filling|hearty|substantial|heav(?:y|ier)|pet bhar\w*(?: ja\w+)?|bhar ?pet",
    "comfort": r"comfort(?:ing)?(?: food)?|home[- ]?(?:style|ly|cooked)|ghar jais[aei]",
    "healthy": r"health(?:y|ier)",
    "sweet": r"sweet(?: tooth)?|sweets|meeth[aei]|mith[aei]|mithai",
    "cheap": r"cheap(?:er|est)?|inexpensive|affordable|sast[aei]|(?:tight|small|low) budget|"
             r"budget (?:is )?(?:thod[ai] |a bit |bit )?(?:kam|tight|low)",
    "quick": r"quick(?:er|est|ly)?|fast(?:er|est)?|soonest|jaldi",
    "top_rated": r"(?:best|highest|top)[- ]?rated|(?:sabse )(?:acch?a|acch?i|badhiya|best)|"
                 r"(?:your |the )?best (?:one|dish|thing|food|recommendations?|suggestions?)",
    "hidden_gem": r"(?:most )?under ?rated|hidden gems?|overlooked|lesser[- ]known",
    "different": r"(?:something|anything) (?:\w+ )?(?:different|new)|(?:kuch|koi) (?:alag|naya|hatke)",
    "surprise": r"surprise me|(?:your|genie's) (?:choice|pick)|up to you|"
                r"what(?:ever)? (?:do |would )?you (?:recommend|suggest)|"
                r"(?:suggest|recommend) (?:me )?(?:something|anything)|(?:kuch|koi) (?:\w+ )?(?:suggest|recommend)|"
                r"jo (?:tumhe|aapko|tujhe) (?:\w+ )?lage",
}  # fmt: skip
WISHES = {name: re.compile(rf"\b(?:{rx})\b") for name, rx in _WISHES.items()}
# A wish turned down: "nothing sweet", "forget sweets", "don't want anything cheap", "meetha nahi".
_NOT_BEFORE = re.compile(
    r"(?<!why )\b(?:no|not|nothing|without|forget|skip|bina|dont|\w+n't)(?: (?:want|need|like|fancy|feel|give|show|me|more|any|"
    r"anything|something|the|a|an|too|very|so|really|that)){0,4} $"
)
_NOT_AFTER = re.compile(r"^ (?:(?:\w+ )?(?:nahi|nahin|mat)\b)")
_SAVOURY = re.compile(r"\b(?:savou?ry|namkeen|salty)\b")


def _set(words: str) -> frozenset[str]:
    return frozenset(words.split())


# Function words only: no food, no feeling, nothing that could be the point of a message.
_SMALL = _set("""
    a an the some any anything something one ones it this that these those them they i i'm i'd i'll me my we us you your
    is are was be been am do does did can could would will shall should may to of for from in on at with and or but
    so than then also too very bit little quite really just actually maybe please pls plz ok okay oh hey hmm well right
    now here there have has had got get gets give show see tell find want need like go going make us let's lets
    food dish dishes meal thing things option options list menu number no. restaurant order eat eating have having
    kuch koi ek aur bhi to toh na ji haan yaar bhai do de dena dedo dikhao dikha dikhaiye batao bata bataiye chahiye
    hai hain ho hoga ka ki ke ko se mein me wala wali wale yeh ye woh wo yahan mujhe hume thoda thodi zara please
    kar karo karna khana khaana khane kha abhi aaj
""")  # fmt: skip


def _leftover(text: str, cores: list[re.Pattern[str]], extra: frozenset[str] = frozenset()) -> list[str]:
    for rx in cores:
        text = rx.sub(" ", text)
    return [w for w in re.findall(r"[^\s.,]+", text) if w not in _SMALL and w not in extra]


def wishes(text: str) -> list[str]:
    """The wishes said in so many words, wherever they stand in the message."""
    t = normalise(own_words(text))
    against = unwanted(text)
    found = [name for name, rx in WISHES.items() if rx.search(t) and name not in against]
    if "light" in found and "filling" in found and not re.search(r"filling|hearty|bhar", t):
        found.remove("filling")  # "not too heavy"
    return found


def unwanted(text: str) -> set[str]:
    """The wishes the words turn down and don't ask for elsewhere: "forget sweets, something quick"."""
    wanted: set[str] = set()
    against: set[str] = set()
    for part in re.split(r"[.,;:!?\n–—]+| but | lekin | magar ", own_words(text).lower()):
        t = normalise(part)
        for name, rx in WISHES.items():
            for m in rx.finditer(t):
                no = _NOT_BEFORE.search(t[: m.start()]) or _NOT_AFTER.search(t[m.end() :])
                (against if no else wanted).add(name)
        if _SAVOURY.search(t):
            against.add("sweet")
    return against - wanted


def only_wishes(text: str) -> list[str]:
    """The wishes, if the message is nothing else: "something light please"."""
    t = normalise(text)
    found = wishes(text)
    extra = _set(
        "good nice tasty accha acha achha mast badhiya khila khilao khilado try lunch dinner breakfast tonight"
    )
    return found if found and not _leftover(t, [WISHES[w] for w in found], extra) else []


# ---------------------------------------------------------------- follow-ups

_THESE = r"(?:these|those|them|this|that|it|any(?: of (?:these|those|them))?|(?:one|either) of (?:these|those|them))"
_MORE = re.compile(
    r"\b(?:(?:any ?thing|something|some ?thing|what|who) else|(?:any |some |the |got any |see )?others?(?: ones?| options?| "
    r"choices| suggestions?| ideas?| dishes)?|(?:show |give |see |got )?(?:me )?(?:some |any |a few )?more(?: options?| choices|"
    r" suggestions?| ideas| dishes)?|another (?:one|option|suggestion|idea)|(?:kuch|koi) aur|aur (?:kuch|koi|dikhao|batao|"
    r"options?|kya)|aur bhi)\b"
)
_DIFFERENT = re.compile(
    rf"\b(?:(?:something|anything|some ?thing) (?:\w+ )?different|(?:kuch|koi) (?:alag|hatke)|"
    rf"(?:don't|dont|do not|didn't|not) (?:really |quite )?(?:like|want|fancy|love|feeling) {_THESE}|not {_THESE}|"
    rf"none of (?:these|those|them|the above)|(?:suggest|recommend)? ?instead|"
    r"(?:ye|yeh|woh|inme(?:in)? se koi|koi bhi)(?: sab)? (?:pasand )?(?:nahi|nahin)(?: pasand)?(?: aay[ae]| aa rah[ae])?|"
    r"(?:pasand) (?:nahi|nahin)(?: aay[ae])?)\b"
)  # fmt: skip
_WHY = re.compile(r"\b(?:why|how come|what made you|kyun|kyu|kyon|kis liye|reason)\b")
_WHICH = re.compile(
    r"\b(?:which(?: one)?|what's the|whats the|what is the|kaun ?s[aei]|kon ?s[aei]|compare|difference|diff|versus|vs|"
    r"better than|isme(?:in)? se|inme(?:in)? se)\b"
)
_ASPECTS: dict[Aspect, re.Pattern[str]] = {
    "value": re.compile(r"\b(?:worth(?: it| the (?:money|price))?|(?:best |better )?(?:value|deal)(?: for money)?|"
                        r"paisa vasool|bang for (?:the|my) buck)\b"),
    "rating": re.compile(r"\b(?:(?:best|highest|top|better)[- ]?rat(?:ed|ing)|rating|(?:sabse )?(?:acch?i|zyada) rating)\b"),
    "price": re.compile(r"\b(?:cheap(?:er|est)?|least expensive|lowest price|costs? (?:the )?(?:less|least)|"
                        r"(?:sabse )?sast[aei]|(?:sabse )?kam (?:daam|price|paise))\b"),
    "eta_minutes": re.compile(r"\b(?:fast(?:er|est)?|quick(?:er|est)?|soon(?:er|est)?|earl(?:y|ier|iest)|"
                              r"(?:arriv\w*|reach\w*|com(?:e|es|ing)|deliver\w*|gets?) (?:here |to me |me )?(?:the )?(?:first|soonest|fastest)|"
                              r"(?:sabse )?(?:jaldi|pehle)(?: (?:aa\w+|mil\w+|pahunch\w+|deliver\w*))?)\b"),
    "mild": re.compile(r"\b(?:mild(?:er|est)?|(?:less|least) (?:spicy|hot)|(?:sabse )?kam (?:teekh|tikh)\w*)\b"),
    "spicy": re.compile(r"\b(?:spic(?:y|ier|iest)|hott?(?:er|est)?|most spicy|(?:sabse )?(?:zyada )?(?:teekh|tikh)\w*)\b"),
}  # fmt: skip
_BEST = re.compile(r"\b(?:best|better|(?:sabse )?(?:acch?a|acch?i|badhiya))\b")
_CHOOSING = _set("""
    pick picked choose chose chosen recommend recommended recommending suggest suggested select selected order take
    first arrive arrives arriving reach reaches come comes coming deliver delivered between among out than what
    offered give gave put bataya bataye bataya diya diye chuna choose suggest recommend kiya kiye milega aayega
    aayegi lu loon lun lena bolo sabse zyada isme inme all three two both
""")
_ORDINALS = {
    "first": 1, "1st": 1, "1": 1, "pehla": 1, "pehli": 1, "pahla": 1, "second": 2, "2nd": 2, "2": 2, "dusra": 2, "dusri": 2,
    "doosra": 2, "doosri": 2, "third": 3, "3rd": 3, "3": 3, "three": 3, "teesra": 3, "teesri": 3, "tisra": 3, "tisri": 3,
    "last": -1, "aakhri": -1, "akhri": -1,
}  # fmt: skip

_ROUNDING = _set("completely totally entirely suggest recommend what")


@dataclass(frozen=True)
class FollowUp:
    kind: Kind
    about: tuple[int, ...] = ()  # places in the list on screen, from 0
    on: Aspect | None = None  # what is compared; None: overall


_SPAN = re.compile(r"\b(first|last|pehle|akhri|aakhri) (?:two|2|dono|do)\b")


def options_named(text: str, count: int) -> tuple[int, ...]:
    """The options a message points at: "the second one", "1 and 3", "dusra wala"."""
    t = normalise(text)
    span = _SPAN.search(t)
    if span and count > 1:  # "the first two", "aakhri dono"
        return (0, 1) if span[1] in ("first", "pehle") else (count - 2, count - 1)
    if count == 2 and re.search(r"\b(?:both|dono|the two)\b", t):
        return (0, 1)
    if re.search(
        r"\b(?:arriv\w*|reach\w*|com(?:e|es|ing)|deliver\w*|gets?)\s+(?:here\s+|to me\s+|me\s+)?(?:the\s+)?first\b",
        t,
    ):
        t = re.sub(r"\bfirst\b", " ", t)  # "which arrives first" names no option
    found: list[int] = []
    for w in re.findall(r"[a-z0-9]+", t):
        n = _ORDINALS.get(w)
        i = count - 1 if n == -1 else (n or 0) - 1
        if n is not None and 0 <= i < count and i not in found:
            found.append(i)
    return tuple(found)


def aspect(text: str) -> Aspect | None:
    """What a question compares the options on, if it says so."""
    t = normalise(text)
    return next((name for name, rx in _ASPECTS.items() if rx.search(t)), None)


def read(text: str, count: int) -> FollowUp | None:
    """What a whole message asks about the `count` options on screen, or None: then the model reads it."""
    t = normalise(own_words(text))
    if not t or count <= 0 or re.search(r"\d{2,}|₹", t):
        return None
    about = options_named(t, count)
    places = frozenset(w for w in re.findall(r"[a-z0-9]+", t) if w in _ORDINALS)
    if _WHY.search(t):
        if not _leftover(t, [_WHY], _CHOOSING | places):
            return FollowUp("explain", about)
        return None
    if _DIFFERENT.search(t) and not _leftover(t, [_DIFFERENT, _MORE], _ROUNDING):
        return None if about else FollowUp("different")
    if not about and _BETTER.search(t) and not _leftover(t, [_BETTER], _CHOOSING):
        return FollowUp("better", on="rating")
    on = aspect(t)
    asks = bool(_WHICH.search(t)) or (on is not None and re.match(r"(?:and |aur )?(?:the )?", t) and text.strip().endswith("?")
                                      and (_BEST.search(t) or "sabse" in t))  # fmt: skip
    if asks:
        cores = [_WHICH, *_ASPECTS.values(), _BEST]
        return None if _leftover(t, cores, _CHOOSING | places) else FollowUp("compare", about, on)
    if about:
        return None  # "the second one but milder": the model says what is meant
    if _MORE.search(t) and not _leftover(t, [_MORE], _ROUNDING):
        return FollowUp("more")
    return None


# "Anything better?" The one thing a menu can say about better is the rating.
_BETTER = re.compile(
    r"\b(?:(?:any ?thing|something|kuch|koi|any(?: options?)?) (?:else )?(?:better|(?:zyada|aur) (?:acch?a|badhiya))|"
    r"[iu](?:n|s)?se (?:better|behtar|(?:zyada |aur )?(?:acch?a|badhiya))|(?:better|higher)[- ]rat(?:ed|ings?))\b"
)


def better(text: str) -> bool:
    return bool(_BETTER.search(normalise(own_words(text))))


_LISTS = r"(?:lists?|options?|ones|suggestions?|picks|choices|set|dishes|wal[ei])"
_FIRST_LIST = re.compile(
    rf"\b(?:(?:very )?first|original|initial|shuru|pehl[ei]) (?:wal[ei] )?(?:few )?{_LISTS}\b"
)
_LAST_LIST = re.compile(
    rf"\b(?:earlier|previous|old|last|before|pi(?:ch|chh|cch)l[ei]) (?:wal[ei] )?{_LISTS}\b"
)
_RETURNING = re.compile(
    r"\b(?:go(?:ing)? back|back to|bring back|wapas|wapis|again|phir se|dobara|return to|show (?:me )?(?:the|those))\b"
)


# "The earlier ones looked nicer": the past tense is about a list that is no longer on screen.
_WERE_BETTER = re.compile(
    r"\b(?:ones|options|those|dishes) (?:were|looked|sounded|seemed) (?:\w+ )?(?:better|nicer|good|nice|fine)\b|"
    r"\bwal[ei] (?:hi )?(?:zyada )?(?:better|behtar|acch?e|theek|sahi) the\b"
)


def goes_back(text: str) -> int | None:
    """ "back to the first list" (0), "show me the earlier list again" (-1), or None. "Pehle wala" is one
    dish, not a list, so a list must be named or the message must say that it returns to something."""
    t = normalise(own_words(text))
    if not _RETURNING.search(t) and not _WERE_BETTER.search(t) and not re.search(r"\bdikha\w*\b", t):
        return None
    if _WERE_BETTER.search(t):
        return -1
    if _FIRST_LIST.search(t):
        return 0
    if _LAST_LIST.search(t) or re.search(
        r"\b(?:go back|show (?:me )?(?:those|them|that|these) again|wapas dikha\w*)\b", t
    ):
        return -1
    return None


_ASKING = re.compile(
    r"\b(?:what|what's|whats|which|why|how|when|where|who|is|are|does|did|kya|kaun\w*|konsa|kyun?|kyon|kitn\w*|kais\w*|kab)\b"
)


def asks(text: str) -> bool:
    """The message is a question, not a request to see something."""
    own = own_words(text)
    return own.rstrip().endswith("?") or bool(_ASKING.search(normalise(own)))


def one_meant(text: str) -> bool:
    """ "This one", "it", "yeh wala": one option, not the whole list."""
    return bool(
        re.search(
            r"\b(?:th(?:is|at)(?: one| dish)?|it|(?:yeh|ye|woh|wo|yahi|wahi) wal[ai])\b",
            normalise(own_words(text)),
        )
    )


def definite(text: str) -> bool:
    """ "Whichever ...", "the one that ...", "jo ... woh": one particular option, described."""
    return bool(re.search(r"\b(?:whichever|the one|jo|jis\w*)\b", normalise(own_words(text))))


_GLAD = re.compile(
    r"\b(?:(?:looks?|sounds?|seems?|that's|thats|is|it's) (?:so |really |very |just |absolutely )?"
    r"(?:good|great|nice|perfect|lovely|amazing|awesome|delicious|yummy|tasty)|"
    r"(?:acch?a|mast|badhiya|sahi) (?:lag raha|hai)|love(?:ly| it)|wow|yum(?:my)?|nice|great|awesome|perfect|mast|badhiya)\b"
)


def likes(text: str) -> bool:
    """Praise and nothing else. It is no request, and never a yes."""
    t = normalise(own_words(text))
    if re.search(r"\b(?:but|too|par|lekin|magar)\b", t):  # "looks good but too much"
        return False
    return bool(_GLAD.search(t)) and not _leftover(
        t, [_GLAD], _set("ooh oh woah hmm so much all bahut bohot yaar tonight")
    )


_THANKS = re.compile(r"\b(?:thanks|thank you|thankyou|thx|ty|shukriya|dhanyavaad|dhanyavad)\b")


def thanks(text: str) -> bool:
    t = normalise(text)
    return bool(_THANKS.search(t)) and not _leftover(
        t, [_THANKS], _set("great cool nice awesome perfect so much a lot genie bahut")
    )


_SAME_PLACE = re.compile(
    r"\b(?:(?:the )?same (?:restaurant|place|kitchen|shop|outlet)|(?:from|at) (?:there|that (?:place|restaurant))|"
    r"(?:usi|isi|wahi|wahin|yahin)(?: se)?(?: (?:restaurant|jagah|dukaan))?(?: se)?)\b"
)


def same_place(text: str) -> bool:
    return bool(_SAME_PLACE.search(normalise(own_words(text))))


_ASKS_FOR_IDEAS = re.compile(
    r"\b(?:suggest\w*|recommend\w*|surprise|ideas?|choose|pick|decide|what (?:should|can|do) i|dikha\w*|bata\w*|khila\w*)\b"
)


_PLAIN_WISH = _set(
    "nice good great tasty yummy delicious hungry hello hi namaste accha acha achha mast badhiya"
)


def says_nothing(text: str) -> bool:
    """Only function words, a greeting or "nice": nothing to look for."""
    return not _leftover(normalise(own_words(text)), [], _PLAIN_WISH)


def rejects(text: str) -> bool:
    """ "Not these", "none of them", "ye pasand nahi aaya"."""
    return bool(re.search(r"n't|\bnot\b|\bnone\b|\bnah(?:i|in)?\b|\bno\b", normalise(own_words(text))))


_EXCEPT = re.compile(
    r"\b(?:but|except|besides|other than|apart from|instead of|rather than|(?:ke )?(?:alawa|siva))\b"
)


def excepts(text: str) -> bool:
    """An option is named, but maybe to leave it out: "anything but the first one", "not the second"."""
    return rejects(text) or bool(_EXCEPT.search(normalise(own_words(text))))


_UNRECORDED = re.compile(
    r"\b(?:health\w*|light(?:er|est)?|heav\w*|filling|tast(?:y|ier|iest)|bigg(?:er|est)|larg(?:er|est)|protein|"
    r"calori\w*|nutriti\w*|oil\w*|greas\w*|tel wal\w*|crisp\w*|crunch\w*|fresh\w*|popular\w*|famous|authentic|halk[ae]|bhaari|swaad\w*)\b"
)


def unrecorded(text: str) -> str:
    """What a question compares dishes on although no menu records it ("healthier", "protein"), or ""."""
    m = _UNRECORDED.search(normalise(own_words(text)))
    return m.group(0) if m else ""


def asks_for_ideas(text: str) -> bool:
    """The person leaves the choice to Genie, or asks for suggestions."""
    return bool(_ASKS_FOR_IDEAS.search(normalise(own_words(text))))
