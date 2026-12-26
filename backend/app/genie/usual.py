"""Messages about the person's own earlier orders: "order my usual", "same as last time", "wahi jo main
hamesha khata hoon", "anything similar to my last order?", "something I haven't tried yet".

Pure, and only the reading: which earlier order is meant, whether they want it now or only ask about it, and
from which restaurant. As in app/genie/followups.py a message is taken only if every word in it is
explained. What is left over goes to the model with the rest of the message; if the model then finds nothing
but the earlier order in it (`mentions`), Genie shows that order and asks, and adds nothing by itself.

"Order my usual" asks for food. "My usual", "my last order" and "the usual place" only name something, and
may as well be a question. So `wanted` needs a request in the words (`_requests`): what this file doesn't
recognise as one costs a question, never a change to the cart."""

import re
from dataclasses import dataclass
from typing import Literal

from app.genie import followups as fu
from app.genie import reading as rd
from app.genie import stance
from app.genie.evidence import own_words
from app.genie.fastpath import normalise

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
    aisi
"""
_EXTRA = frozenset(_WORDS.split())
_LIMIT = re.compile(
    r"(?:₹|\brs\.?|\binr\b)? ?\b\d[\d,]*\b ?(?:rs|rupees|rupaye|rupay|bucks|minutes?|mins?|min)?\b|"
    r"\b(?:under|below|less than|within|up ?to|max(?:imum)?|not more than|no more than|over|se kam|"
    r"ke andar|ke under|tak|mein|in)\b|₹"
)
_FROM = re.compile(
    r"\b(?:from|at) (?P<name>(?!(?:there|here|the same|that|it)\b).+?)(?= (?:please|pls|again|today|"
    r"tonight|now|under|below|within|for|and)\b|$)"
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


def named(dish: str) -> bool:
    """A model reported "my usual" or "last order" as if it were the name of a dish."""
    t = normalise(dish)
    core = _core(t)
    return core is not None and not fu.leftover(core[1].sub(" ", t), [], _EXTRA)
