"""Messages about the person's own earlier orders: "order my usual", "same as last time", "wahi jo main
hamesha khata hoon", "anything similar to my last order?", "something I haven't tried yet".

Pure, and only the reading: which earlier order is meant, whether they want it now or only ask about it, and
from which restaurant. As in app/genie/followups.py a message is taken only if every word in it is
explained. What is left over goes to the model with the rest of the message; if the model then finds nothing
but the earlier order in it (`mentions`), Genie shows that order and asks, and adds nothing by itself.

"Order my usual" asks for food. "My usual", "my last order" and "the usual place" only name something, and
may as well be a question. So `wanted` needs a request in the words (`_requests`): what this file doesn't
recognise as one costs a question, never a change to the cart.

"... but without the vada", "... only make it three idlis": `changes` reads what is to be different, by the
names of the dishes in that order. Those parts are taken out before the rest is read as above."""

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Literal

from app.genie import followups as fu
from app.genie import reading as rd
from app.genie import stance
from app.genie.evidence import own_words
from app.genie.fastpath import normalise
from app.genie.references import base_name, dish_key

What = Literal["usual", "last", "similar", "new"]


@dataclass(frozen=True)
class Recall:
    what: What
    wanted: bool = False  # they ask for it in so many words; else it is shown, and nothing may be added
    place: str | None = None  # "my usual from ..."
    like: Literal["usual", "last"] = "last"  # for `similar`: similar to which one
    at: bool = False  # they name the restaurant of that order, not what they had


_MY = r"(?:(?:my|our|the|mera|meri|mere|apna|apni|hamara) )"
_NOW_AND_THEN = (
    r"(?:usually|normally|always|generally|typically|regularly|often|mostly|hamesha|humesha|"
    r"aksar|roz|roj|usual)"
)
_I = r"(?:i|we|main|mai|mein|me|hum)"
_EAT = (
    r"(?:have|order|eat|get|take|(?:order|mangwa|manga) ?(?:kart|t)?[aei]*|kha(?:ta|ti|te)|mangw?a(?:ta|"
    r"ti|te)|le(?:ta|ti|te)|"
    r"order kar(?:ta|ti|te))(?: (?:hoon|hun|hu|hoo|hain|hai|ho))?"
)
_USUAL = re.compile(
    rf"\b(?:{_MY}?usuals?(?: (?:order|one|meal|food|stuff|khana|wala|wali))*|{_MY}regular(?: (?:order|"
    rf"one|khana|wala))?|"
    rf"regular order|(?:(?:what(?:ever)?|the one|that|wahi|wohi|vahi|jo|"
    rf"same) )+{_I} {_NOW_AND_THEN} {_EAT}|{_I} {_NOW_AND_THEN} kya {_EAT}|"
    rf"(?:what|kya) (?:do|did) {_I} {_NOW_AND_THEN} {_EAT}|(?:wahi|wohi|vahi) {_NOW_AND_THEN} (?:wala|"
    rf"wali)(?: order)?|"
    rf"{_NOW_AND_THEN} (?:wala|wali)(?: order| khana)?)\b"
)
_LATEST = (
    r"(?:last|previous|most recent|latest|pichh?l[aei]|pichh?l[ei] (?:baar|bar) (?:wal[ai] |ka )?|"
    r"aakhri|akhri)"
)
_LAST = re.compile(
    rf"\b(?:(?:the )?same(?: (?:thing|order|stuff|food|one))? as (?:last time|before|"
    rf"{_MY}?{_LATEST} (?:order|time|meal))|"
    rf"{_MY}?{_LATEST} (?:wal[ai] )?(?:order|meal|khana)|"
    r"(?:the )?same(?: (?:thing|order|stuff|food))? (?:again|phir se|dobara)|"
    rf"(?:what(?:ever)? |the (?:one|thing) (?:that )?)?{_I} (?:had|ordered|got|ate) (?:the )?last(?: time)?|"
    rf"what did {_I} (?:order|have|eat|get) (?:the )?last(?: time)?|last time (?:wal[ai]|jaisa)(?: order)?|"
    r"(?:(?:wahi|wohi|vahi|jo) )*pichh?l[ei] (?:baar|bar|dafa)(?: (?:wal[ai]|ka|jaisa|jo|mangwaya|"
    r"mangaya|khaya|order kiya|order|khana|tha|thi|wahi|wohi))*|"
    r"(?:re-?order|order (?:it |that |this )?again|repeat (?:it|that|the order|my order|order)|"
    r"(?:phir se|dobara) wahi|"
    r"wahi (?:phir se|dobara))(?: order)?)\b"
)
_SIMILAR = re.compile(
    r"\b(?:similar(?: to)?|close to|along the lines of|in the style of|(?:some|any)thing like|(?:kuch|"
    r"koi)(?= .*\bjaisa\b)|jais[aei]|"
    r"milt[aei][- ]?julta?)\b"
)
_AWAY = (
    r"(?:not|anything but|other than|except|besides|apart from|instead of|different from|(?:bored|"
    r"tired|sick) of|fed up (?:of|with))"
)
_NEW = re.compile(
    rf"\b(?:(?:that |which )?{_I}(?: have|'ve)?(?: not|n't| never)(?: yet| ever)? (?:tried|had|ordered|"
    rf"eaten)(?: (?:yet|before|so far|ever|here))*|"
    rf"(?:that |which )?{_I} haven't(?: yet| ever)? (?:tried|had|ordered|eaten)(?: (?:yet|before|so far|"
    rf"ever|here))*|"
    r"new (?:for|to) me|(?:jo )?(?:(?:maine|main ne|humne) )?(?:(?:pehle|abhi tak|kabhi|"
    r"aaj tak) )*(?:nahi|nahin) (?:khaya|try kiya|mangwaya|mangaya|"
    r"order kiya)(?: (?:ho|hai|tha|kabhi|pehle))*)\b"
)
_NOT_THAT = re.compile(
    rf"\b{_AWAY} (?=(?:{_USUAL.pattern}|{_LAST.pattern}))|\b(?:se|ke) (?:kuch |thoda )?(?:alag|hatke|alawa)\b"
)

_REFUSED = re.compile(r"\b(?:don't|dont|do not|never|no|mat|nahi|nahin)\b")
# Words about an order that is on its way, or that went wrong. Never a wish to order something again.
_ABOUT_AN_ORDER = re.compile(
    r"\b(?:cancel\w*|track\w*|where(?:'s)?|kaha+n?|refund\w*|late|cold|wrong|missing|complain\w*|status|"
    r"arriv\w*|reach\w*|deliver\w*|"
    r"aaya|pahunch\w*|address|review|rate|rating|receipt|invoice|bill|again and again)\b"
)
_ASKS_ABOUT = re.compile(
    r"\b(?:what(?:'s|s)?|which|show|see|tell|remember|remind|know|when|how much|how many|kya|kaunsa|"
    r"dikha\w*|batao|bata|bataiye|yaad|kab|"
    r"kitne|pata|dekhna|dekho)\b"
)
# A place, not what they had there: "the usual place", "that restaurant again", "usi restaurant se".
_SPOT = r"(?:restaurant|resto|place|spot|joint|kitchen|dukaan|dhaba|jagah)\b"
_ANOTHER_TIME = r"(?:as (?:last time|before|usual)|again|once more|phir se|dobara)"
_WHERE = re.compile(
    rf"\b(?:(?:from|at|to) )?(?:(?:the|my|our|mera|meri|apna|apni) )*(?:(?P<usual>usual|regular) {_SPOT}|"
    rf"(?:same|last|previous|wahi|wohi|vahi|usi|pichh?l[aei]) {_SPOT}|"
    rf"(?:(?:that|us) {_SPOT}|(?<=from )there|(?<=from )that)(?: se)?(?= {_ANOTHER_TIME}))"
    rf"(?: ?(?:{_ANOTHER_TIME}|se|wal[aei]))*"
)
# Words that ask for the same thing again. They are read as "order" (`_requests`).
_REPEAT = re.compile(r"\b(?:repeat|re-?order)\b(?: order\b)?|(?<=\byou )place\b|(?<=\bplease )place\b")
_VERB = re.compile(r"(?:repeat|re-?order|order (?:(?:it|that|this) )?again)\b")
# "Get me my last order" and "pichla order do" may ask to see it. With a last order, the request has to say
# that it is to be ordered, or that it is to be the same.
_ANEW = re.compile(
    r"\b(?:order|place|add|want|same|again|phir|dobara|chahiye|kar ?(?:do|de|dena|dijiye|lo)|karo|karna|"
    r"kardo|karwa\w*|mangwa\w*|manga\w*|laga\w*|daal\w*|dal|bhej\w*)\b"
)
_WORDS = """
    what's what whats which when how much many know remember remind tell about kya kaunsa yaad pata kab
    kitne repeat reorder re-order order orders send bring add place same want needs again phir se dobara
    wahi wohi vahi usual mangwa mangwao mangwado manga mangao mangado bhejo bhej lao la laga lagao daal dal
    kardo karwa karwado dijiye dena dedo de chahiye lunch dinner breakfast snack nashta tonight today
    usually today's from at jaisa similar like dekhna dekho hi hello bhi wala wali baar order's one time try
    karna hai tha thi cart different alag hatke new naya nayi kuch koi love might maybe perhaps shayad aisa
    aisi lekin magar bas sirf only with plus
"""
_EXTRA = frozenset(_WORDS.split())
_LIMIT = re.compile(
    r"(?:₹|\brs\.?|\binr\b)? ?\b\d[\d,]*\b ?(?:rs|rupees|rupaye|rupay|bucks|minutes?|mins?|min)?\b|"
    r"\b(?:under|below|less than|within|up ?to|max(?:imum)?|not more than|no more than|over|se kam|"
    r"ke andar|ke under|tak|mein|in)\b|₹"
)
_FROM = re.compile(
    r"\b(?:from|at) (?P<name>(?!(?:there|here|the same|that|it)\b).+?)(?= (?:please|pls|again|today|"
    r"tonight|now|under|below|within|for|and|but|without|minus|except|with|only|just)\b|$)"
)
_SE = re.compile(
    r"^(?:(?:mujhe|mere liye|please|bhai|yaar) )*(?P<name>.+?) (?:se|ka|wala|wali) (?=(?:wahi |mera |"
    r"meri |apna )*(?:usual|pichh?l|last|hamesha))"
)


def _requests(text: str, t: str, what: What, rx: re.Pattern[str]) -> bool:
    """They ask for it to be ordered: "order my usual", "can I get the usual", "wahi phir se mangwa do".

    The name of the earlier order is taken out first. app/genie/stance.py leaves out sentences about the past,
    and with "last order" in it, "I might repeat my last order" would be one."""
    core = rx.search(t)
    if core is None or re.search(r"\b(?:the|my|our|that|this) $", t[: core.start()]):  # "the order again"
        return False
    said = _REPEAT.sub("order", rx.sub(lambda m: "order it" if _VERB.match(m[0]) else " ", t))
    if stance.hedges(said) or stance.only_talks(said) or _REFUSED.search(said):
        return False
    if text.rstrip().endswith("?") and not stance.polite(normalise(said)):  # "repeat my last order?"
        return False
    named = "same" in core[0].split() or bool(_VERB.match(core[0]))
    return stance.asks(said) and (what == "usual" or named or bool(_ANEW.search(said)))


def _core(t: str) -> tuple[What, re.Pattern[str]] | None:
    usual, last = _USUAL.search(t), _LAST.search(t)
    if (
        usual and last
    ):  # "the same as my last order", "my usual, same as last time": the longer one is the point
        return ("usual", _USUAL) if len(usual[0]) > len(last[0]) else ("last", _LAST)
    return ("usual", _USUAL) if usual else ("last", _LAST) if last else None


def _place(t: str) -> tuple[str | None, str]:
    """The restaurant they name, and the message without it."""
    for rx in (_FROM, _SE):
        m = rx.search(t)
        if m and not rd.no_place_name(m["name"]) and not _core(m["name"]):
            return m["name"].strip(), f"{t[: m.start()]} {t[m.end() :]}".strip()
    return None, t


def _read(text: str) -> tuple[Recall, str] | None:
    t = normalise(own_words(text, past=True))
    if _ABOUT_AN_ORDER.search(t):
        return None
    place, t = _place(t)
    where = _WHERE.search(t)
    if where and not _NEW.search(t) and not _NOT_THAT.search(t):
        # Which dishes they want from there is open, however they ask.
        rest = _LAST.sub(" ", f"{t[: where.start()]} {t[where.end() :]}")
        return Recall("usual" if where["usual"] else "last", at=True), rest
    core = _core(t)
    if _NEW.search(t) or (core and _NOT_THAT.search(t)):
        rest = _NOT_THAT.sub(" ", _NEW.sub(" ", t))
        return Recall("new"), core[1].sub(" ", rest) if core else rest
    if core is None:
        return None
    what, rx = core
    rest = rx.sub(" ", t)
    if _SIMILAR.search(rest) or re.search(r"\b(?:kuch|koi)\b.*\bjaisa\b", t):
        return Recall("similar", like="usual" if what == "usual" else "last"), _SIMILAR.sub(" ", rest)
    asks = bool(
        _ASKS_ABOUT.search(rest) or re.search(rf"\b(?:what|kya) (?:do|did)\b|\b{_NOW_AND_THEN} kya\b", t)
    )
    return Recall(what, wanted=not asks and _requests(text, t, what, rx), place=place), rest


def read(text: str) -> Recall | None:
    """What the message says about an earlier order, if it says nothing else."""
    found = _read(text)
    if found is None:
        return None
    recall, rest = found
    if rd.money_limits(text) or rd.eta_limit(text):
        rest = _LIMIT.sub(" ", rest)
    return None if fu.leftover(rest, [], _EXTRA) else recall


def mentions(text: str) -> Recall | None:
    """The earlier order a message mentions beside other things. Never a wish to have it added."""
    found = _read(text)
    if found is None or found[0].what == "new" or _REFUSED.search(normalise(text)):
        return None
    if found[0].at and found[0].what == "last":  # "same place, but no onions": the place they talk about
        return None
    return Recall(found[0].what, False, found[0].place, found[0].like, found[0].at)


def which(text: str) -> Recall | None:
    """Which earlier order a message is about, whatever else it says. Nothing about what they want."""
    found = _read(text)
    return None if found is None else Recall(found[0].what, False, found[0].place, found[0].like, found[0].at)


def named(dish: str) -> bool:
    """A model reported "my usual" or "last order" as if it were the name of a dish."""
    t = normalise(dish)
    core = _core(t)
    return core is not None and not fu.leftover(core[1].sub(" ", t), [], _EXTRA)


# ---------------------------------------------------------------- the same order, with something different


@dataclass(frozen=True)
class Changes:
    """What is to be different from an earlier order. The keys are names of its dishes."""

    counts: dict[str, int] = field(default_factory=dict)  # new quantities
    more: dict[str, int] = field(default_factory=dict)  # added to what they had
    times: dict[str, int] = field(default_factory=dict)  # "double the idli"
    dropped: tuple[str, ...] = ()
    unknown: tuple[str, ...] = ()  # foods they leave out that were not in that order
    rest: str = ""  # the message without these parts

    def __bool__(self) -> bool:
        return bool(self.counts or self.more or self.times or self.dropped or self.unknown)

    def touches(self, name: str) -> bool:
        return any(name in x for x in (self.counts, self.more, self.times, self.dropped))

    def quantity(self, name: str, was: int) -> int:
        """0: left out."""
        if name in self.dropped:
            return 0
        return self.counts.get(name, was * self.times.get(name, 1) + self.more.get(name, 0))


_CHANGING = re.compile(
    r"\b(?:without|minus|no|not|skip|except|leave|leaving|drop|remove|hold|don't|dont|omit|ditch|lose|bina|nahi|nahin|mat|hata\w*|"
    r"nikal\w*|chhod\w*|chod|rehne|double|twice|dugna|dugni|extra|more|another|only|just|bas|sirf|x\d|\d+|one|two|three|four|five|"
    r"six|seven|eight|nine|ten|ek|do|teen|chaa?r|pan?a?nch)\b"
)
_DROP = r"(?:without|minus|except(?: for)?|skip|drop|remove|omit|ditch|lose|hold|bina|leave out|leaving out|take out|leave|not|no|(?:don't|dont|do not) (?:add|want|need|include|send|bring|put))"  # noqa: E501
_ARTICLE = r"(?:(?:the|any|that|those|of|my) )*"
# "Mangwa do", "kar do": there "do" is no number.
_GIVING = (
    "mangwa",
    "manga",
    "mangao",
    "kar",
    "karwa",
    "de",
    "bhej",
    "laga",
    "hata",
    "daal",
    "dal",
    "rakh",
    "la",
)
_DO = "".join(f"(?<!{w} )" for w in _GIVING)
_NUMBER = rf"(?:\d{{1,2}}|one|two|three|four|five|six|seven|eight|nine|ten|ek|{_DO}do|teen|chaa?r|pan?a?nch|chhe|an?)"  # noqa: E501
_COUNT = rf"(?P<n>{_NUMBER})"
_PLATES = r"(?:plates?|portions?|pieces?|bowls?|servings?)"
_LEAD = r"(?:(?:make|change|do|get|have|add|give|send|bring|with|and|but|only|just|bas|sirf|please|it|that|me|to) )*"  # noqa: E501
_TAIL = r"(?: (?:kar ?(?:do|dena|dijiye|de|lo)|karo|karna|kardo|rakho|rakhna|chahiye|bhej ?(?:do|na|o|dena)?|kar ke|instead|please|this time|is baar|only|hi|bas|now))*"  # noqa: E501
_BEFORE_DISH = [
    (
        "more",
        re.compile(
            rf"(?<![a-z']){_LEAD}(?:(?:{_COUNT} )?(?:more|extra|another)|(?P<k>{_NUMBER}) aur) (?:{_PLATES} (?:of )?)?{_ARTICLE}$"  # noqa: E501
        ),
    ),
    ("double", re.compile(rf"(?<![a-z']){_LEAD}(?:double|twice|dugn[ai]) {_ARTICLE}$")),
    ("drop", re.compile(rf"(?<![a-z'])(?:(?:but|and|only|just|bas|with|please|ek) )*{_DROP} {_ARTICLE}$")),
    ("count", re.compile(rf"(?<![a-z']){_LEAD}{_COUNT} (?:{_PLATES} )?{_ARTICLE}$")),
    ("only", re.compile(rf"(?<![a-z'])(?:(?:but|and) )*(?:only|just|bas|sirf) {_ARTICLE}$")),
]
_KO = r"(?: (?:ko|ki|ka|ke|wal[aei]|toh?|part))*"
_AFTER_DISH = [
    ("more", re.compile(rf"^{_KO} {_COUNT} (?:aur|extra|more|zyada){_TAIL}")),
    ("double", re.compile(rf"^{_KO} (?:double|twice|dugn[ai]){_TAIL}")),
    ("drop", re.compile(
        rf"^{_KO} (?:(?:ke )?bina|(?:nahi|nahin|mat)(?: (?:chahiye|daalna|dalna|bhejna|karna|dena|rakhna))?|(?:hata|nikal)(?:o|na| do| dena| ke| kar)?|"  # noqa: E501
        rf"rehne (?:do|dena)|chho?d(?:o|na| do| dena| ke| kar)?|skip(?: kar(?:o|na| do| dena)?)?|(?:taken |left )?out){_TAIL}")),  # noqa: E501
    ("count", re.compile(rf"^{_KO}(?: to| x| sirf| bas| only)? ?{_COUNT}(?: {_PLATES})?(?= (?:kar|instead|please|chahiye|rakh|bhej|this|is|hi|bas|aur|and|only)|$| ?,){_TAIL}")),  # noqa: E501
]  # fmt: skip
_ALL_DOUBLE = re.compile(
    r"\b(?:(?:but |and |bas )*(?:make (?:it|that|everything) )?(?:double|twice)(?: (?:it|that|everything|all|the (?:order|quantity|quantities)|of everything|kar do|karo|kar dena))*|"  # noqa: E501
    r"two of everything|sab (?:kuch )?(?:double|do do)(?: (?:kar do|karo|kar dena))?|everything (?:double|twice))\b"  # noqa: E501
)
_NOT_THERE = re.compile(
    rf"\b(?:(?:but|and|just) )*{_DROP} {_ARTICLE}(?P<food>[a-z]+)\b(?: (?P<second>[a-z]+)\b)?|\b(?P<food2>[a-z]+) ke bina\b"  # noqa: E501
)


def altered(text: str) -> bool:
    """An earlier order is named, and something beside it may ask for a difference."""
    t = normalise(own_words(text, past=True))
    core = _core(t)
    if core is None or _NOT_THAT.search(t) or _ABOUT_AN_ORDER.search(t):
        return False
    return bool(_CHANGING.search(core[1].sub(" ", t)))


def changes(text: str, names: list[str], is_food: Callable[[str], bool]) -> Changes:
    """What a message about an earlier order wants to be different. `names`: the dishes of that order. A word
    that fits two of them ("dosa") says nothing here, and stays in `rest`."""
    ends = "?" if text.rstrip().endswith("?") else ""
    t = " ".join(re.sub(r"([.,;:!?])", r" \1 ", own_words(text, past=True).lower().replace("’", "'")).split())
    keys = {n: set(dish_key(base_name(n))) for n in names if names.count(n) == 1}
    counts: dict[str, int] = {}
    more: dict[str, int] = {}
    times: dict[str, int] = {}
    dropped: list[str] = []
    only: list[str] = []
    cut: list[tuple[int, int]] = []
    held = _LAST.search(t) or _USUAL.search(t)
    last: tuple[str, int] | None = None  # how the dish before was changed, and where it ended
    at = 0
    for m in _runs(t, set().union(*keys.values()) if keys else set()):
        start, end, words = m
        if start < at or (held and held.start() <= start < held.end()):
            continue
        fits = [n for n, k in keys.items() if words <= k]
        if len(fits) != 1:
            last = None
            continue
        name, before, after = fits[0], _clause_before(t[at:start]), _clause_after(t[end:])
        found = next(((how, x) for how, rx in _BEFORE_DISH if (x := rx.search(before))), None)
        behind = next(((how, x) for how, rx in _AFTER_DISH if (x := rx.match(after))), None)
        if behind is not None and (found is None or found[0] == "only"):
            begin, stop = (start - len(found[1][0]) if found else start), end + behind[1].end()
            how, x = behind
        elif found is not None:
            begin, stop = start - len(found[1][0]), end + len(re.match(_TAIL, after)[0])  # type: ignore[index]
            how, x = found
        elif (
            last
            and last[0] == "drop"
            and re.fullmatch(rf"\s*(?:,|and|or|aur|nor|&|ya)\s*(?:or |and )?{_ARTICLE}", t[last[1] : start])
        ):
            how, x, begin, stop = "drop", None, last[1], end
        else:
            last = None
            continue
        n = _count(x)
        if how == "drop":
            dropped.append(name)
        elif how == "only":
            only.append(name)
        elif how == "double":
            times[name] = 2
        elif how == "more":
            more[name] = n or 1
        elif n:
            counts[name] = n
        cut.append((begin, stop))
        last, at = (how, stop), stop
    if only and not dropped:  # "just the dosas": nothing else of it
        dropped += [n for n in names if n not in {*only, *counts, *more, *times}]
    rest = "".join(c for i, c in enumerate(t) if not any(a <= i < b for a, b in cut))
    every = _ALL_DOUBLE.search(rest)
    if every:
        times = {n: 2 for n in names if n not in counts and n not in dropped}
        rest = _ALL_DOUBLE.sub(" ", rest)
    unknown: list[str] = []

    def absent(m: re.Match[str]) -> str:
        food, second = m["food"] or m["food2"], m["second"] or ""
        if not is_food(food) or any(set(dish_key(food)) <= set(dish_key(n)) for n in names):
            return m[0]
        whole = is_food(second)  # "gulab jamun", but not "vada please"
        unknown.append(f"{food} {second}" if whole else food)
        return " " if whole else f" {second}"

    rest = _NOT_THERE.sub(absent, rest)
    rest = re.sub(r"\s+([.,;:!?])", r"\1", " ".join(rest.split()))
    rest = rest if not ends or rest.endswith("?") else f"{rest}?"
    return Changes(counts, more, times, tuple(dict.fromkeys(dropped)), tuple(unknown), rest)


def only_changes(rest: str) -> bool:
    """Nothing is left in an answer to "shall I add ...?" beside what is to be different."""
    return not fu.leftover(normalise(rest), [], _EXTRA)


def _count(m: re.Match[str] | None) -> int | None:
    w = next((v for v in m.groupdict().values() if v), "") if m else ""
    return 2 if w == "do" else rd.number(w) if w else None


def _runs(t: str, known: set[str]) -> list[tuple[int, int, set[str]]]:
    """Neighbouring words that belong to the names of these dishes."""
    out: list[tuple[int, int, set[str]]] = []
    for m in re.finditer(r"[a-z]+", t):
        k = (dish_key(m[0]) or [""])[0]
        if k not in known:
            continue
        if out and t[out[-1][1] : m.start()] == " ":
            out[-1] = (out[-1][0], m.end(), out[-1][2] | {k})
        else:
            out.append((m.start(), m.end(), {k}))
    return out


def _clause_before(t: str) -> str:
    return re.split(r"[.,;:!?]\s*", t)[-1]


def _clause_after(t: str) -> str:
    return re.split(r"\s*[.,;:!?]", t)[0]
