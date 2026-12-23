"""Deterministic handling of predictable turns: no model call, no tokens, no quota.

Covers confirmation answers (English and Hinglish), tracking, order cancellation and simple quantity
edits. It is deliberately conservative: anything it is not sure about returns None and goes to the model
(or to a clarifying question). A confirmation is only ever recognised when the whole message is an
answer, so "yes but make it two" is not a yes.

The caller supplies the context: whether Genie is awaiting a yes/no, and the cart's lines.
"""

import re
from dataclasses import dataclass, field
from typing import Literal

Action = Literal[
    "confirm",
    "decline",
    "track",
    "cancel_order",
    "set_quantity",
    "remove_item",
    "clear_cart",
    "checkout",
    "ask",
]


@dataclass(frozen=True)
class FastPath:
    action: Action
    args: dict = field(default_factory=dict)


@dataclass(frozen=True)
class CartLine:
    ref: str  # the server's line reference
    name: str
    quantity: int


_NUMBERS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
    "ten": 10,
    "ek": 1, "teen": 3, "char": 4, "chaar": 4, "paanch": 5, "panch": 5, "chhe": 6, "che": 6, "saat": 7,
    "aath": 8, "nau": 9, "das": 10,
}  # fmt: skip
# "do" (Hindi two) is only a number inside "<n> kar do" / "<n> karo"; elsewhere it is English "do".

YES = {
    "yes", "y", "yes please", "yep", "yeah", "yup", "sure", "ok", "okay", "confirm", "confirmed", "go ahead",
    "place it", "place the order", "place order", "please place it", "yes place it", "yes confirm",
    "haan", "haa", "han", "haan ji", "ha ji", "ji haan", "ji", "theek hai", "thik hai", "kar do",
    "haan kar do",
    "order kar do", "place kar do", "bilkul", "done", "chalega", "haan chalega", "yes go ahead",
}  # fmt: skip
NO = {
    "no", "n", "nope", "nah", "no thanks", "not now", "dont", "don't", "do not", "stop", "wait", "hold on",
    "nahi", "nahin", "na", "mat karo", "rehne do", "ruko", "abhi nahi", "nahi chahiye", "cancel it",
}  # fmt: skip

# A reply made only of refusal words ("nahi abhi nahi", "no not now") is a decline.
_NO_WORDS = {
    "no",
    "nope",
    "nah",
    "not",
    "now",
    "nahi",
    "nahin",
    "na",
    "abhi",
    "mat",
    "karo",
    "ruko",
    "please",
    "thanks",
}
_NEGATIONS = {"no", "nope", "nah", "not", "nahi", "nahin", "na", "mat"}

_TRACK = re.compile(
    r"^(where('s| is) my (order|food)|track( my)? order|order status|status of my order|"
    r"(mera )?(order|khana) kaha(n)? (hai|pahuncha|tak pahuncha)|kitna (time|der) (aur )?lagega)$"
)
_CANCEL_ORDER = re.compile(
    r"^(please )?(cancel (my|the) order|order cancel (kar do|karo)|mera order cancel kar do)$"
)
_CLEAR = re.compile(r"^(clear|empty) (my |the )?cart$|^cart (khali|clear) (kar do|karo)$")
_CHECKOUT = re.compile(r"^(please )?check ?out( (please|karo|kar do|now))?$")
_MAKE_IT = re.compile(r"^(make (it|that|this) |kar do |)(?P<n>\w+)( (please|pls))?$")
_N_KAR_DO = re.compile(r"^(?P<n>\w+) (kar do|karo)$")
_ONE_MORE = re.compile(r"^(add )?(one more|ek aur|aur ek)( please)?$")
_REMOVE = re.compile(r"^(remove|delete|hata do|hatao) (the )?(?P<what>[a-z ]+?)( hata do| hatao)?$")


def normalise(text: str) -> str:
    text = text.lower().replace("’", "'")
    text = re.sub(r"[!?.,;:]+", " ", text)
    return " ".join(text.split())


def _number(word: str) -> int | None:
    if word.isdigit():
        n = int(word)
        return n if 1 <= n <= 20 else None
    return _NUMBERS.get(word)


def route(message: str, *, awaiting_confirmation: bool, cart: list[CartLine]) -> FastPath | None:
    text = normalise(message)
    if not text:
        return None

    if awaiting_confirmation:
        if text in YES:
            return FastPath("confirm")
        words = set(text.split())
        if text in NO or text == "cancel" or (words <= _NO_WORDS and words & _NEGATIONS):
            return FastPath("decline")

    if _TRACK.match(text):
        return FastPath("track")
    if _CANCEL_ORDER.match(text):
        return FastPath("cancel_order")
    if _CLEAR.match(text):
        return FastPath("clear_cart")
    if _CHECKOUT.match(text):
        return FastPath("checkout")  # shows the order summary; placing it still needs a later yes

    last = cart[-1] if cart else None
    m = _N_KAR_DO.match(text) or (_MAKE_IT.match(text) if text.startswith(("make ", "kar do ")) else None)
    if m:
        n = 2 if m.group("n") == "do" and _N_KAR_DO.match(text) else _number(m.group("n"))
        if n is None:
            return None
        if last is None:
            return FastPath("ask", {"question": "Which dish should I change? Your cart is empty."})
        return FastPath("set_quantity", {"ref": last.ref, "quantity": n})
    if _ONE_MORE.match(text):
        if last is None:
            return FastPath("ask", {"question": "One more of what? Your cart is empty."})
        return FastPath("set_quantity", {"ref": last.ref, "quantity": min(last.quantity + 1, 20)})

    m = _REMOVE.match(text)
    if m and cart:
        what = m.group("what").strip()
        hits = [line for line in cart if what and what in line.name.lower()]
        if len(hits) == 1:
            return FastPath("remove_item", {"ref": hits[0].ref})
        return None  # several or no matches: let the model or a question resolve it
    return None
