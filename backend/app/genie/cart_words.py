"""What people say about a cart without naming a dish: one less, just one, a smaller one, what it costs.

Each reader takes a message only as a whole. One word it does not know, and the message goes to the model."""

import re

from app.genie import reading as rd
from app.genie.evidence import own_words


def _words(text: str) -> frozenset[str]:
    return frozenset(text.split())


_ONE_OR_SO = r"(?P<n>one|ek|a|two|three|four|five|do|teen|chaar?|char|[1-9])"
_KEEP = r"(?: (?:rakho|rakhna|rakh do|karo|kar do|kar dena|chahiye|bhejo|bhej do|enough|kaafi hai))?"
_STEPS = [
    (re.compile(rf"^(?:remove|drop|take off|take out|minus|hata do|hatao|nikal do) {_ONE_OR_SO}(?: of (?:them|those|it))?$"), -1),
    (re.compile(rf"^{_ONE_OR_SO} (?:less|fewer|kam|hata|hata do|hatao|nikal do)(?: (?:kar do|karo|kar dena|dena|please))?$"), -1),
    (re.compile(rf"^(?:add |just )?{_ONE_OR_SO} (?:more|extra|aur)(?: of (?:them|those|that|it))?(?: (?:add|daal|jod))?"
                r"(?: (?:kar do|karo|kar dena|de do|dena|do))?$"), 1),
    (re.compile(rf"^(?:aur|add) {_ONE_OR_SO}(?: (?:more|aur|plate))?(?: (?:add|daal|jod))?(?: (?:kar do|karo|kar dena|de do|dena|do))?$"), 1),
]  # fmt: skip
_JUST = re.compile(rf"^(?:just|only|bas|sirf) {_ONE_OR_SO}(?: (?:plate|portion|piece))?s?{_KEEP}$|"
                   rf"^{_ONE_OR_SO.replace('?P<n>', '?P<m>')} hi(?: (?:plate|portion|piece))?{_KEEP}$")  # fmt: skip
_LEAD_IN = re.compile(
    r"^(?:(?:no|nahi|wait|ruko|actually|ok|okay|theek hai|accha|hmm+|and|aur(?= ek aur)|sorry|please|also)[ ,.]+)+"
)


def count_step(text: str) -> int | None:
    """ "Remove one", "ek kam kar do", "ek aur add kar dena": the whole message moves the count of a line up or
    down. "One" here counts; in "remove the spicy one" it stands for a dish, and that is not read here."""
    t = _LEAD_IN.sub("", rd.plain(text)).replace(",", " ")
    for rx, sign in _STEPS:
        m = rx.search(" ".join(t.split()))
        n = (2 if m["n"] == "do" else rd.number(m["n"])) if m else None
        if n:
            return sign * n
    return None


def just_count(text: str) -> int | None:
    """ "Bas ek", "just one": the new count of what is in the cart."""
    m = _JUST.search(" ".join(_LEAD_IN.sub("", rd.plain(text)).replace(",", " ").split()))
    w = (m["n"] or m["m"]) if m else ""
    return 2 if w == "do" else rd.number(w) if w else None


_SMALLER = re.compile(r"\b(?:small(?:er|est)?|chhot[aei]|chot[aei]|half|regular)\b")
_BIGGER = re.compile(r"\b(?:big(?:ger|gest)?|larger?|bad[aei]|full)\b")
_SIZE_TALK = _words("""
    a an the one ones same thing dish size sized portion plate can could i we you get have make it that this in but with to do
    is there of for me my want need please instead of version wala wali wale mein me ka ki milega milegi mil jayega iska uska isko
    usko hai kya de dedo do kar karo chahiye wahi yahi bas thoda ho jaye sakta sakte swap change replace switch actually just
""")  # fmt: skip


def size_change(text: str) -> str | None:
    """ "The same thing but smaller": the label menus use for that size, if the message asks nothing else."""
    t = rd.norm(own_words(text))
    small, big = _SMALLER.search(t), _BIGGER.search(t)
    if bool(small) == bool(big):
        return None
    left = [
        w for w in re.findall(r"[a-z']+", (_SMALLER if small else _BIGGER).sub(" ", t)) if w not in _SIZE_TALK
    ]
    return None if left else "Regular" if small else "Large"


_COST = re.compile(
    r"\b(?:total|bill|how much (?:will|would|does|is|do i)|what do i owe|what (?:will|does) (?:it|that|this|all this) cost|"
    r"kitn[aei] (?:hua|hue|hoga|banega|bana|lagega|lagenge|paise|ka hai|ho gaya)|kitne ka)\b"
)
_COST_TALK = _words("""
    what what's whats is the my a much how will would does do i that this it all so far cost come comes to me pay owe be now for
    everything altogether order cart in and kitna kitne kitni hua hue hoga banega bana lagega lagenge paise ka hai ho gaya mera
    sab total bill have ok okay toh to accha batao tell show please yaar bhai abhi tak rupees amount
""")  # fmt: skip


def asks_total(text: str) -> bool:
    """ "What does all this come to?", "kitna hoga?": about the cart, and nothing else."""
    t = rd.norm(own_words(text))
    return bool(_COST.search(t)) and all(w in _COST_TALK for w in re.findall(r"[a-z']+", t))


def costs(text: str) -> bool:
    """Something in it asks what it comes to."""
    return bool(_COST.search(rd.norm(own_words(text))))
