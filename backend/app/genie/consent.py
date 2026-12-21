"""How a reply to a pending confirmation is read. Code decides; the model is never asked.

- "yes": the whole message is a plain affirmative ("yes", "haan", "theek hai, kar do");
- "no": the whole message declines;
- "unclear": it sounds like consent but is not the user's own plain yes: hedged ("I guess so"),
  conditional ("yes if under 500"), someone else's ("my friend said yes") or quoted ('"yes"').
  Genie asks again and keeps the preview;
- "amend": a yes followed by a change ("yes but make it two"). The preview is dropped and the rest
  is handled as a new request;
- "other": anything else.
"""

import re
from typing import Literal

from app.genie.fastpath import YES, normalise, route

Reading = Literal["yes", "no", "unclear", "amend", "other"]
Why = Literal["", "hedged", "conditional", "third_party", "quoted", "question"]

_AFFIRM = r"(?:yes|yeah|yep|yup|ok|okay|sure|haan|haa|han|ha|ji|hanji|haanji|theek hai|thik hai|fine|alright)"
_QUOTED = re.compile(
    r"[\"“”'‘’«»]\s*(?:yes|haan|ok|okay|confirm|approved?|place it)\b[^\"“”'‘’«»]{0,20}[\"“”'‘’«»]", re.I
)
_APPROVAL_WORD = r"(?:yes|yeah|ok|okay|haan|han|fine|go ahead|place it|confirm|theek hai|thik hai|kar do)"
_THIRD = re.compile(
    r"\b(?:friend|wife|husband|mom|mum|mother|dad|father|boss|brother|sister|bhai|didi|mummy|papa|partner|"
    r"roommate|colleague|he|she|they|someone|somebody|everyone)\b.{0,40}"
    rf"(?:\b(?:said|says|told me|bola|boli|bole|kaha)\b.{{0,10}}\b{_APPROVAL_WORD}\b"
    rf"|\b{_APPROVAL_WORD}\b.{{0,10}}\b(?:bola|boli|bole|kaha|keh diya)\b"  # Hinglish: "mummy ne haan bola"
    r"|\b(?:approved|agreed|okayed|confirmed)\b)"
)
_CONDITIONAL = re.compile(
    rf"^{_AFFIRM}\b.{{0,20}}\b(?:if|only if|as long as|provided|agar|bas agar)\b"
    rf"|^(?:if|agar)\b.*\b{_APPROVAL_WORD}\b"
)
_HEDGE = re.compile(
    r"\b(?:maybe|perhaps|probably|i guess|guess so|i think|i suppose|not sure|unsure|shayad|dunno|idk|"
    r"kind of|sort of|hmm+)\b"
)
_AMEND = re.compile(rf"^(?:{_AFFIRM}\s*)+(?:but|lekin|par|magar|and|also|plus|bas|just)?\s*(?P<rest>.+)$")
_EXTRA_YES = {
    "yes please go ahead", "go for it", "sounds good", "perfect", "lets do it", "let's do it", "do it",
    "haan bhai", "haan place karo", "haan order karo", "haan order kar do", "ji haan kar do", "hanji",
    "haanji", "theek hai kar do", "thik hai kar do", "confirm karo", "confirm kar do", "ok place it",
    "okay place it", "yes order it", "yes please", "yes do it", "haan ji kar do",
    "fine", "alright", "all right", "ok fine", "okay fine",
}  # fmt: skip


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
    affirmative = text in YES or text in _EXTRA_YES or bool(re.match(rf"^{_AFFIRM}\b", text))
    if _HEDGE.search(text) and (affirmative or len(text.split()) <= 4):  # "I guess so", "shayad"
        return "unclear", "hedged", ""
    if (text in YES or text in _EXTRA_YES) and raw.rstrip().endswith("?"):
        return "unclear", "question", ""  # "ok?" asks; it does not agree
    if text in YES or text in _EXTRA_YES:
        return "yes", "", ""
    fp = route(raw, awaiting_confirmation=True, cart=[])
    if fp is not None and fp.action == "decline":
        return "no", "", ""
    m = _AMEND.match(text)
    if m and affirmative:
        return "amend", "", m.group("rest").strip()
    return "other", "", ""
