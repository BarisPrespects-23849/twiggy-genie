"""Which list of suggestions a message goes back to: "the earlier options", "what you showed me first", "jo pehle
dikhaye the".

Two things are read, and both have to be there: the words name a **list** (not one dish: "pehle wala" is a dish),
and the message **returns** to it, or says nothing else. "Previous" and "first" are different lists once there have been
three; "pehle wale" can mean either, and then the caller asks.

Pure. The lists themselves are kept in `Conversation.past`, and checked again before they are shown
(app/genie/picking.py)."""

import re

from app.genie.evidence import own_words
from app.genie.fastpath import normalise

FIRST, PREVIOUS = 0, -1

_LIST = (
    r"(?:lists?|options|ones|suggestions|recommendations|picks|choices|set|batch|dishes|results|ideas|"
    r"wal[ei]|walon)"
)
_SHOWN = (
    r"(?:show(?:ed|n)?|suggest(?:ed)?|recommend(?:ed)?|offer(?:ed)?|g[ai]ven?|list(?:ed)?|said|had|told|mention(?:ed)?|"
    r"(?:dikha|bata|suggest|de|di|kah)\w*)"
)
_FIRST = r"(?:(?:very |sabse )?first|original(?:ly)?|initial(?:ly)?|starting|at the start|in the beginning|shuru\w*|sabse pehl[aei])"
_BEFORE = r"(?:earlier|previous(?:ly)?|prior|old(?:er)?|before|last|pi(?:ch|chh|cch)l[aei]|puran[aei])"
_PEHLE = r"pehl[ei]"
_GAP = r"(?: \w+){0,3}?"
# Each form names a list. {w} is the word for when it was shown.
_FORMS = (
    r"\b{w}(?: wal[ei]| ke)?(?: (?!two|three|do|teen|\d|than)\w+)? " + _LIST + r"\b",
    r"\b" + _LIST + r"(?: from| (?:that |jo )?(?:you|we|i|tumne|aapne)" + _GAP + r")? {w}\b",
    r"\b(?:what|the ones|those|stuff|things)(?: (?:did|had|have|were|was))? (?:you|we|i)" + _GAP + r" {w}\b",
    r"\bjo" + _GAP + r" {w}" + _GAP + r" ?\b" + _SHOWN + r"\b",
    r"\b{w} " + _SHOWN + r" (?:hue |gaye )?(?:the|thi|tha|" + _LIST + r")\b",
)
_NAMES = {
    word: re.compile("|".join(f.replace("{w}", rx) for f in _FORMS))
    for word, rx in (("first", _FIRST), ("previous", _BEFORE), ("either", _PEHLE))
}
_BEFORE_THESE = re.compile(
    rf"\b(?:{_LIST} )?(?:from )?before (?:these|this|those|that|the current)\b|\b(?:inse|is se|just) (?:just )?pehl[ei]\b"
)
_RETURNS = re.compile(
    r"\b(?:go(?:ing)? back|back to|take me back|bring back|return to|scroll back|wapas|wapis|phir se|dobara|again)\b"
)
_SHOW = re.compile(r"\b(?:show|see|look at|dikha\w*|dekh\w*)\b")
# They are named, but to get away from them, or to compare something with them.
_AWAY = re.compile(
    r"\b(?:than|except|besides|not|unlike|like|similar to|other than|apart from|instead of|different from|alawa|jaise|"
    r"but|lekin|par|nothing|none|don't|didn't|weren't|wasn't)\b"
)
_WERE_BETTER = re.compile(
    r"\b(?:ones|options|those|dishes) (?:were|looked|sounded|seemed) (?:\w+ )?(?:better|nicer|good|nice|fine)\b|"
    r"\bwal[ei] (?:hi )?(?:zyada )?(?:better|behtar|acch?e|theek|sahi) (?:the|hain|lag\w*)\b"
)
_THOSE_AGAIN = re.compile(r"\b(?:go back|show (?:me )?(?:those|them|that|these) again|wapas dikha\w*)$")
_REST = frozenset([
    "a", "an", "the", "that", "those", "these", "them", "this", "to", "of", "on", "in", "from", "for",
    "with", "at", "and", "or", "so", "then", "i", "i'd", "we", "me", "us", "you", "my", "your", "let's",
    "let", "can", "could", "would", "will", "please", "pls", "plz", "ok", "okay", "oh", "hey", "hmm", "no",
    "nah", "nahi", "nahin", "yes", "haan", "ji", "yaar", "bhai", "arre", "are", "oye", "bas", "actually", "just", "once", "more", "now",
    "again", "back", "go", "going", "show", "see", "look", "have", "want", "need", "take", "get", "bring",
    "give", "return", "like", "rather", "prefer", "preferred", "liked", "was", "were", "is", "are", "what",
    "which", "had", "did", "do", "been", "options", "option", "list", "lists", "ones", "suggestions",
    "recommendations", "picks", "choices", "dishes", "set", "food", "stuff", "things", "all", "some", "few",
    "veg", "jo", "wo", "woh", "wahi", "vahi", "hi", "thi", "tha", "hai", "hain", "ko", "ka", "ke", "ki",
    "se", "mein", "mujhe", "hume", "aap", "aapne", "tum", "tumne", "maine", "wale", "wali", "walon",
    "dikhao", "dikha", "dikhaye", "dikhaya", "dikhayi", "dikhaiye", "de", "dena", "dijiye", "dedo", "batao",
    "bataye", "bataya", "diye", "chahiye", "kar", "karo", "karte", "wapas", "wapis", "phir", "dobara", "na",
    "dekhne", "dekhna", "dekho", "dekhte", "chalo", "chalte", "achhe", "acche", "accha", "theek", "thik",
    "sahi", "better", "nicer", "nice", "good", "fine", "behtar", "zyada", "pehle", "suggest", "suggested",
    "showed", "shown", "recommended", "offered", "gave", "given", "said", "told", "mentioned", "listed",
    "kya",
])  # fmt: skip


def _plain(text: str) -> str:
    """Quoted words are left out. "The ones you suggested" is no quotation: it reports what Genie did."""
    return normalise(own_words(text) if re.search(r"[\"“”«»]", text) else text)


def goes_back(text: str) -> int | None:
    """FIRST, PREVIOUS, or None: the message goes back to no list. `either` says whether FIRST was a guess."""
    t = _plain(text)
    if _BEFORE_THESE.search(t):
        return PREVIOUS if _settled(t, _BEFORE_THESE) else None
    for word in ("first", "previous", "either"):
        m = _NAMES[word].search(t)
        if m and _settled(t, _NAMES[word]):
            return PREVIOUS if word == "previous" else FIRST
    if _WERE_BETTER.search(t) and not _AWAY.search(t):
        return PREVIOUS
    return PREVIOUS if _THOSE_AGAIN.search(t) else None


def either(text: str) -> bool:
    """ "Pehle wale": the first ones or just the earlier ones. A person who hears it asks."""
    t = _plain(text)
    return goes_back(text) == FIRST and not _NAMES["first"].search(t)


def _settled(t: str, name: re.Pattern[str]) -> bool:
    """The message returns to the list, or is about nothing else."""
    rest = name.sub(" ", t)
    if _AWAY.search(re.sub(r"\b(?:i|we)(?:'d)? (?:\w+ )?like\b", " ", rest)):
        return False
    return bool(_RETURNS.search(t)) or not [w for w in rest.split() if w not in _REST]


def which(text: str) -> int | None:
    """The answer to "the first list, or the one before this?"."""
    t = normalise(own_words(text))
    if len(t.split()) > 7:
        return None
    if _BEFORE_THESE.search(t):  # "inse pehle wale" has a "pehle" in it too
        return PREVIOUS
    if re.search(rf"\b(?:{_FIRST}|1st|1|one|pehl[aei])\b", t):
        return FIRST
    if re.search(rf"\b(?:{_BEFORE}|second|2nd|2|two|other|latest|recent|dusr[aei]|doosr[aei])\b", t):
        return PREVIOUS
    return None
