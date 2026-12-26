"""How many of a dish a message asks for, and how sure its words are.

"Two dosas" settles the count. "A dosa" only suggests one: "a dosa each", "we both want a dosa" and "a dosa, and
one for my brother" mean more. So a reading has three parts: the count, whether the words settle it, and what
else they can mean. The caller (`Genie._check_intent`) then decides:
- settled words win over the model, which can't change "two" into three;
- where the words leave room, the model's count stands if it is one of those they can mean;
- "each", when nobody has said how many people there are, is asked about, never guessed.

Pure, and only the user's own words. The number written next to a dish is read by `reading.quantity_for`."""  # noqa: E501

import re
from dataclasses import dataclass

from app.genie import reading as rd
from app.genie.evidence import digits, lower
from app.genie.references import dish_key


@dataclass(frozen=True)
class Count:
    n: int | None = None  # None: nothing about it is written
    sure: bool = False
    could: tuple[int, ...] = ()  # other counts these words can mean
    per_head: bool = False  # `n` for each person, and nobody has said how many people


_N = r"(?:\d{1,2}|two|three|four|five|six|seven|eight|nine|ten|do|teen|chaa?r|pan?a?nch|chhe|saat|aath|nau|das|couple)"  # noqa: E501
_FOLK = r"(?:people|persons?|adults?|pax|heads|log|logo|logon|jan[ea]|bande|bando|insaan|aadmi)"  # everybody who eats  # noqa: E501
_YOUNG = r"(?:kids?|children|boys|girls|bachch?e|bachch?on|bete|betiyan)"
_KIN = (
    r"(?:wife|husband|partner|girlfriend|boyfriend|friend|brother|sister|mom|mum|mother|dad|father|son|daughter|"
    r"roommate|flatmate|colleague|cousin|kid|biwi|pati|dost|bhai|behen|behan|maa|papa|mummy|beta|beti)"
)
_PEOPLE = [
    re.compile(rf"\b(?P<n>{_N}) of us\b"),
    re.compile(
        rf"\b(?:we|we're|we are|we're all|hum|hum log)(?: (?:are|only|just|all|kul|total|sirf|bas|toh?))* (?P<n>{_N})"  # noqa: E501
        rf"(?=(?: (?:{_FOLK}|hi|hain|hai|friends|dost|of us|at|here|in|tonight|today|aaj|altogether|total|so|toh?)\b|\s*(?:$|[.,;:!?\n])))"  # noqa: E501
    ),
    re.compile(rf"\b(?P<n>{_N}) {_FOLK}\b"),
    re.compile(rf"\b(?:party|group|family|table|team) (?:of|for) (?P<n>{_N})\b"),
    re.compile(rf"\b(?:dinner|lunch|breakfast|food|meal|khana|cooking|eating) for (?P<n>{_N})\b"),
]
_OLD_AND_YOUNG = re.compile(
    rf"\b(?P<n>{_N}|one) (?:adults?|grown ?ups?|of us) (?:and|aur|plus|&) (?P<m>{_N}|one) {_YOUNG}\b"
)  # noqa: E501
_TWO = re.compile(
    rf"\b(?:both of us|the both of us|(?:we|us) both|we(?:'d|'ll|'re)? both|hum dono|dono ke liye|dono ko|"
    rf"me (?:and|&) my {_KIN}|my {_KIN} (?:and|&) (?:i|me)|(?:main|mai|mere|mera) aur (?:mer[aie] )?{_KIN}|mer[aie] {_KIN} aur (?:main|mai|mere))\b"  # noqa: E501
)
_COUPLE = re.compile(rf"\b(?:me (?:and|&) my {_KIN}|my {_KIN} (?:and|&) (?:i|me))(?: both| each)?\b")
_KIDS = re.compile(
    rf"\b(?P<n>{_N}) {_YOUNG}\b|\b(?:i|we)(?:'ve| have|'ve got| have got) (?P<m>{_N})(?=\s*(?:$|[.,;!?\n]|of them))"  # noqa: E501
)

_EACH_OF = r"(?:every ?one|every ?body|each (?:of us|person|one|guest)|all of us|both of us|we all|we both|(?:we|us) (?:each|both))"  # noqa: E501
# "a dosa each", "two rotis per person": whatever stands in the same part of the sentence, times the people.
_AFTER = re.compile(
    r"\b(?:each(?! of (?!us\b))|apiece|a ?piece|per (?:person|head|kid|child|guest|banda|plate)|for each(?: \w+)?(?: of us)?|for every ?(?:one|body) of us|"  # noqa: E501
    r"har (?:ek|kisi|bande|insaan|aadmi|bachch?e) (?:ko|ke liye))\b"
)
# "everyone gets a dosa and a vada": what follows, until something is said to be extra or shared.
_BEFORE = re.compile(
    rf"\b(?:{_EACH_OF} (?:\w+ ){{0,2}}?(?:want\w*|need\w*|gets?|have|has|having|like|takes?|taking|eats?|eating)|"  # noqa: E501
    r"(?:sab|sabhi|dono|har ek|har kisi) ?ko|hum (?:dono|sab)|"
    rf"(?:me (?:and|&) my {_KIN}|my {_KIN} (?:and|&) (?:i|me)) (?:both |each )?(?:want|need|would like|will have|'ll have))\b"  # noqa: E501
)
_FOR_ALL = re.compile(  # "a dal for everyone": one each, or one for the table
    rf"\bfor {_EACH_OF}\b|\b(?:sab|sabhi|dono) ?ke liye\b"
)
_ONE_BY_ONE = re.compile(r"\bek ek\b|\b(?:do do|teen teen)\b")  # "one apiece"
_SHARED = re.compile(
    r"\b(?:shar\w+|split\w*|between (?:us|the|all)|among\w*|in the middle|common|enough|for the table|"
    r"beech (?:mein|me)|mil ?(?:ke|kar|baant)\w*|baant\w*|kaafi|saanjha)\b"
)
_EXTRA = re.compile(r"^\s*(?:plus|along with|and also|also|upar se|saath (?:mein|me)|alag se)\b|\bsingle\b")
_OF_EACH = re.compile(
    r"^\W*(?:just |bas )?(?:one|ek|\d) each\W*$"
)  # "a dosa and a vada, one each": of each dish
_PART = re.compile(r"\s*(?:,|&|\+|\b(?:and|aur|plus|along with|with)\b)\s*")
_SENTENCE = re.compile(r"[.;:!?\n]+(?!\d)")
# "... and my dad wants one too", "one for me and one for my brother": one more of the same.
_ANOTHER = re.compile(
    rf"\b(?:one|another|another one|the same|same|ek)(?: (?:more|aur))? (?:for (?:me|him|her|them|my|our|the)\b|(?:too|as well|also|bhi)\b|"  # noqa: E501
    rf"(?:mer[aie]|uske|unke) (?:{_KIN} )?ke liye\b)|\bwants? the same\b"
)


def _number(word: str) -> int | None:
    return 2 if word in ("do", "couple") else rd.number(word)


def people(text: str) -> int | None:
    """How many are eating, if the message says it, and says one thing."""
    t = digits(lower(text))
    both = _OLD_AND_YOUNG.search(t)
    if both:  # "2 adults and 2 kids"
        return (_number(both["n"]) or 0) + (_number(both["m"]) or 0)
    found = {_number(m["n"]) for rx in _PEOPLE for m in rx.finditer(t)}
    if not found and _TWO.search(t):
        found = {2}
    return next(iter(found)) if len(found) == 1 else None


def _heads(text: str, sentence: str) -> int | None:
    """The people an "each" in this sentence is about: "for each kid" counts the kids."""
    here = re.search(
        rf"\beach for (?:the |my |our )?(?P<n>{_N}) (?:{_YOUNG}|{_FOLK}|friends|guests)\b", digits(sentence)
    )  # noqa: E501
    if here:  # "a dosa each for 3 kids"
        return _number(here["n"])
    if re.search(rf"\b(?:each|every|per|har) {_YOUNG}\b", sentence):
        m = _KIDS.search(digits(lower(text)))
        return _number(m["n"] or m["m"]) if m else None
    return people(text)


def answer(text: str) -> int | None:
    """ "Four of us", "hum teen hain", "just 3": the answer to "how many people?"."""
    t = " ".join(re.findall(r"[a-z0-9']+", lower(text)))
    n = people(text)
    if n is None:
        m = re.fullmatch(
            rf"(?:(?:just|only|about|around|like|umm?|total|we|we're|we are|there are|there's|bas|sirf|hum|log|for|please|it's|its) )*"  # noqa: E501
            rf"(?P<n>{_N}|one|ek|me)(?: (?:please|only|total|hi|hain|hai|log|people|person|of them|of us|in all|altogether|bas|kids|bachche))*",  # noqa: E501
            t,
        )
        n = (1 if m["n"] == "me" else _number(m["n"])) if m else None
    return n if n is not None and 1 <= n <= 20 else None


def _determiner(part: str) -> str:
    m = re.match(r"\W*(?:\w+ ){0,4}?(a(?! single\b)|an|one|ek|single|\d+|two|three|four)\b", part)
    return "" if m is None else "a" if m[1] in ("a", "an") else m[1]


def read(text: str, dish: str, nth: int = 0) -> Count:
    """The count for the `nth` mention of this dish."""
    written = rd.quantity_for(text, dish, nth)
    key = (dish_key(dish) or [""])[0]
    t = _sentences(text)
    at = -1
    for sentence in t.split("."):
        parts = _PART.split(sentence)
        for i, part in enumerate(parts):
            hits = sum((dish_key(w) or [""])[0] == key for w in re.findall(r"[a-z]+", part))
            at += hits
            if key and hits and at >= nth:
                return _in_place(text, t, sentence, parts, i, written, key)
    return Count(written, written is not None)


def _sentences(text: str) -> str:
    """The message with only full stops between its sentences, and without limits and times."""
    whole = _COUPLE.sub("we both", digits(lower(text)))  # else the "and" in it would split the sentence
    return " . ".join(rd.without_limits(s) for s in _SENTENCE.split(whole))


def _in_place(
    text: str, whole: str, sentence: str, parts: list[str], i: int, written: int | None, key: str
) -> Count:
    part = parts[i]
    if written is None:  # "two big biryanis": a word stands between the number and the dish
        near = re.search(
            rf"\b({_N}|one|ek|single) (?!of\b|for\b|{_FOLK}\b|{_YOUNG}\b)[a-z]+ {re.escape(key)}", part
        )  # noqa: E501
        written = _number(near[1]) if near else None
    base = written or 1
    weak = written is None or (written == 1 and _determiner(part) in ("a", ""))
    shared = bool(_SHARED.search(part)) or (i + 1 < len(parts) and bool(_SHARED.match(parts[i + 1])))
    heads = _heads(text, sentence)
    if not shared:
        by_one = _ONE_BY_ONE.search(part)
        here = _AFTER.search(part) or _BEFORE.search(part) or (by_one and heads)
        opened = next((j for j in range(i) if _BEFORE.search(parts[j])), None)
        closed = next((j for j in range(i + 1, len(parts)) if _AFTER.search(parts[j])), None)
        extra = _EXTRA.search(part) or re.search(rf"\b(?:plus|along with)\b[^,.]*\b{key}", sentence)
        if here:
            return Count(base * heads, True) if heads else Count(base, per_head=True)
        if opened is not None and not extra:
            if not heads:
                return Count(base, per_head=True)
            same = _determiner(part) in (_determiner(parts[opened]), "")
            return Count(base * heads if same else base, False, (base, base * heads))
        if heads and _FOR_ALL.search(part):
            return Count(base * heads, False, (base, base * heads))
        if closed is not None and not heads and _OF_EACH.match(parts[closed]):
            return Count(base, True)
        if closed is not None and not extra and not any(_SHARED.search(p) for p in parts[i:closed]):
            # "a dosa and a vada each" gives everybody both; "one thali and a vada each" may not
            same = _determiner(part) == _determiner(parts[closed])
            if not heads:
                return Count(base, per_head=same) if same else Count(written, written is not None)
            return Count(base * heads if same else base, False, (base, base * heads))
    if shared and _determiner(part) in ("a", "one", "ek", "single"):
        return Count(1, True)  # "one biryani to share", for however many
    if not (weak or written == 1):
        return Count(written, True)
    after = whole[whole.find(part) + len(part) :] if part in whole else ""
    rest = re.split(r"\b(?:a|an|one|ek|two|do|\d+) (?!for\b|too\b|more\b|aur\b|bhi\b|as\b)[a-z]", after)[0]
    more = len(_ANOTHER.findall(rest))
    if more:
        return Count(base + more, False, (base, base + more))
    if written is not None and not weak:
        return Count(written, True)
    return Count(written, False, (heads,) if heads and not shared else ())
