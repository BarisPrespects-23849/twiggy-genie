"""How a reply to a pending confirmation is read. Code decides; the model is never asked.

- "yes": the whole message agrees, in however many words ("yes", "theek hai, kar do", "sure, go ahead and
  place the order");
- "no": the whole message declines;
- "unclear": it sounds like consent but is not the user's own plain yes: hedged ("I guess so"),
  conditional ("yes if under 500"), someone else's ("my friend said yes"), quoted ('"yes"'), praise ("sounds
  good"), a yes and a no at once, or a yes to something that was not asked ("yes, cancel it").
  Genie asks again and keeps the preview;
- "amend": a yes followed by a change ("yes but make it two"). The preview is dropped and the rest
  is handled as a new request;
- "other": anything else.

A yes is recognised by its parts, not by a list of whole sentences: words of agreement, what to go ahead with,
and politeness. **Every** word has to be one of these. One word that is not, and the message is no yes: so a
wording nobody thought of costs a question, never an order.
"""

import re
from typing import Literal

from app.genie.fastpath import normalise, route

Reading = Literal["yes", "no", "unclear", "amend", "other"]
Why = Literal[
    "", "hedged", "conditional", "third_party", "quoted", "question", "praise", "mixed", "elsewhere"
]
Deed = Literal["", "place", "add", "cancel"]  # what a yes names; "": nothing in particular

_AFFIRM = (
    r"(?:yes|yeah|yep|yup|y|ok|okay|sure|of course|definitely|absolutely|haan|haa|han|ha|ji|hanji|haanji|bilkul|"
    r"theek hai|thik hai|theek h|thik h|fine|alright|all right|agreed)"
)
_FIRM = re.compile(r"\b(?:yes|yeah|yep|yup|haan|haa|han|hanji|haanji|sure|bilkul|definitely|absolutely)\b")
_DO = r"(?:kar ?do|kar ?de(?:na|o)?|kar ?di(?:jiye|jiyega|jie|jiega)|kar ?lo|karo|kare?in|kariye|kariyega)"
_GIVE = r"(?:do|de|dena|dijiye|dijiyega|dijie|lo)"
_IT = r"(?:it|this|that|the order|my order|this order|that order|order)"
_ISE = r"(?:(?:ise|isko|usko|ye|yeh|order|ab|abhi) )*"
# What a yes can name. Each deed is one question Genie may have asked; the words without one fit any question.
_DEEDS: dict[Deed, str] = {
    "": rf"(?:go ahead(?: with {_IT})?|go for it|(?:let's |lets )?do {_IT}|proceed|approved?(?: it)?|i approve(?: it)?|"
        rf"confirm(?:ed)?(?: {_IT})?|{_ISE}(?:confirm|final|pakka) ?{_DO}?|{_ISE}{_DO}|done|chalega|chalegi)",
    "place": rf"(?:(?:place|order|send|book) {_IT}|place order|{_ISE}(?:place|order|book) {_DO}|"
             rf"{_ISE}(?:bhej|mangwa|manga|laga) ?{_GIVE})",
    "add": rf"(?:add {_IT}|put {_IT} in|{_ISE}add {_DO}|{_ISE}(?:daal|dal) ?{_GIVE})",
    "cancel": rf"(?:cancel(?: {_IT})?|{_ISE}cancel {_DO})",
}  # fmt: skip
_POLITE = r"(?:please|pls|plz|kindly|ji|bhai|yaar|genie|and|aur|toh?|then|so|just|bas|to (?:all|both|everything|that|this))"
_THANKS = r"(?:thanks|thank you|thankyou|thx|shukriya|dhanyavaad)"
_WHEN = r"(?:now|right now|right away|abhi|ab|jaldi|quickly)"
_ANY_DEED = "|".join(_DEEDS[k] for k in ("place", "add", "cancel", ""))
# the whole reply, word by word: agreement, a deed, politeness
_AGREES = re.compile(rf"(?:(?:{_AFFIRM}|{_ANY_DEED}|{_POLITE}|{_THANKS}|{_WHEN})(?: |$))+")
_SAYS_DEED = {deed: re.compile(rf"(?:^| )(?:{rx})(?= |$)") for deed, rx in _DEEDS.items()}
_SAYS_YES = re.compile(rf"(?:^| ){_AFFIRM}(?= |$)")
_LEADS = re.compile(rf"^(?:(?:{_AFFIRM}|please|pls|plz|bhai|yaar|go ahead)(?: |$))+")

_APPROVAL_WORD = r"(?:yes|yeah|ok|okay|haan|han|fine|go ahead|place it|place the order|order it|confirm|theek hai|thik hai|kar do)"
_QUOTED = re.compile(rf"[\"“”'‘’«»]\s*(?:{_APPROVAL_WORD}|approved?)\b[^\"“”'‘’«»]{{0,60}}[\"“”'‘’«»]", re.I)
_THIRD = re.compile(
    r"\b(?:friend|wife|husband|mom|mum|mother|dad|father|boss|brother|sister|bhai|didi|mummy|papa|partner|"
    r"roommate|colleague|he|she|they|someone|somebody|everyone)\b.{0,40}"
    rf"(?:\b(?:said|says|told me|bola|boli|bole|kaha)\b.{{0,10}}\b{_APPROVAL_WORD}\b"
    rf"|\b{_APPROVAL_WORD}\b.{{0,10}}\b(?:bola|boli|bole|kaha|keh diya)\b"  # Hinglish: "mummy ne haan bola"
    r"|\b(?:approved|agreed|okayed|confirmed)\b)"
)
_ONLY_THEN = (
    r"(?:if|only if|as long as|provided|unless|once|until|when(?! (?:will|is|does|do|can|would))|agar|bas agar|"
    r"jab|tabhi|jab tak|tab tak)"
)
_CONDITIONAL = re.compile(
    rf"^{_AFFIRM}\b.*\b{_ONLY_THEN}\b|^(?:{_ANY_DEED})\b.*\b{_ONLY_THEN}\b|^(?:if|agar|jab)\b.*\b{_APPROVAL_WORD}\b"
)
_HEDGE = re.compile(
    r"\b(?:maybe|perhaps|probably|might|i guess|guess so|i think|i suppose|not sure|unsure|shayad|dunno|idk|"
    r"kind of|sort of|hmm+|let me think|soch)\b"
)
_PRAISE = re.compile(
    r"(?:(?:that|this|it|yeh|ye|woh|sab|all|so|really|very|bahut|bohot|just|ooh|wow|oh|yes|ok|okay|haan|yaar) )*"
    r"(?:(?:sounds?|looks?|seems?|is|that's|thats|it's|its) (?:\w+ )?)?"
    r"(?:good|great|nice|perfect|lovely|amazing|awesome|excellent|cool|delicious|yummy|badhiya|mast|sahi|acch?a|achh?a)"
    r"(?: (?:hai|h|lag raha(?: hai)?|yaar))?"
)
_DECLINES = re.compile(
    rf"(?:(?:please|abhi|but|and|just|to|toh|ise|isko|order|ab|ji|yaar|bhai) )*(?:(?:don't|dont|do not|never) "
    rf"(?:{_ANY_DEED}|cancel|place|order|add|confirm|do)(?: {_IT})?(?: (?:yet|now|please|just yet))?|"
    r"not (?:yet|now|just yet|right now)|(?:nahi|nahin|na|mat) (?:(?:place|order|confirm|add|cancel) )?(?:karo|karna|kare?in|"
    r"chahiye|bhejo)|(?:place|order|confirm|add|cancel) (?:mat|nahi|nahin) (?:karo|karna|kare?in))(?: (?:abhi|please|yaar))?"
)
_JOIN = re.compile(r"^(?:but|lekin|par|magar|and|aur|also|plus|bas|just|to|toh)\s+")


def deeds(message: str) -> set[Deed]:
    """What a yes says it is for: {"place"} for "yes, order it", {} for "yes, go ahead"."""
    text = normalise(message)
    found: set[Deed] = set()
    for deed in ("place", "add", "cancel"):
        if _SAYS_DEED[deed].search(text):
            found.add(deed)
    return found


def _says_no(text: str) -> bool:
    fp = route(text, awaiting_confirmation=True, cart=[])
    return (fp is not None and fp.action == "decline") or bool(_DECLINES.fullmatch(text))


def read(message: str) -> tuple[Reading, Why, str]:
    """(reading, why it is unclear, the rest of an amended reply)."""
    raw = message.strip()
    text = normalise(raw)
    if not text:
        return "other", "", ""
    if _QUOTED.search(raw):
        return "unclear", "quoted", ""
    if _THIRD.search(text):
        return "unclear", "third_party", ""
    if _CONDITIONAL.search(text):
        return "unclear", "conditional", ""
    said = _SAYS_YES.search(text) or any(_SAYS_DEED[d].search(text) for d in ("", "place"))
    # "ok thanks" ends a conversation; "yes, thanks" and "place it, thanks" agree
    ends = re.search(rf"\b{_THANKS}\b", text) and not _FIRM.search(text) and not deeds(text)
    agrees = bool(said and _AGREES.fullmatch(text) and not ends)
    affirmative = agrees or bool(re.match(rf"^{_AFFIRM}\b", text))
    if _HEDGE.search(text) and (affirmative or len(text.split()) <= 4):  # "I guess so", "shayad"
        return "unclear", "hedged", ""
    if _says_no(text):
        return "no", "", ""
    if agrees:  # "ok?" asks; it does not agree
        return ("unclear", "question", "") if raw.endswith("?") else ("yes", "", "")
    if _PRAISE.fullmatch(text):
        return "unclear", "praise", ""
    if affirmative and not ends:
        rest = _LEADS.sub("", text)
        rest = _JOIN.sub("", rest).strip()
        if _says_no(rest):  # "ok, don't place it" declines; "yes, but not now" says both
            return ("unclear", "mixed", "") if _FIRM.search(text) else ("no", "", "")
        return ("amend", "", rest) if rest else ("other", "", "")
    return "other", "", ""


def answer(message: str, asked: Deed) -> tuple[Reading, Why, str]:
    """`read`, for a question about one deed. A yes counts for what was asked and for nothing else: "yes,
    cancel it" places no order, "yes, place it" cancels none, and "yes, add it" is no order either. Naming
    the order does agree to filling the cart, because the order gets its own question afterwards."""
    text, reading, named = normalise(message), read(message), deeds(message)
    whole = bool(_AGREES.fullmatch(text))  # nothing in it but agreement, deeds and politeness
    if whole and asked in ("add", "cancel") and named == {asked}:
        return "yes", "", ""  # "cancel it" is a no to an order, and a yes to "shall I cancel it?"
    if whole and asked == "place" and named == {"cancel"} and not _FIRM.search(text):
        return "no", "", ""  # "cancel kar do", with an order waiting to be placed
    fits: set[Deed] = {"add", "place"} if asked == "add" else {asked}
    if reading[0] == "yes" and named - fits:
        return "unclear", "elsewhere", ""
    return reading
