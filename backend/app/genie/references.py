"""Deterministic reading of references and the dish-name match behind the substitution guard.

- "the second one", "option 2", "dusra wala" -> an index into the options Genie last showed;
- "remove the last one" -> the most recently added cart line;
- `matches_request` decides whether a dish is what the user asked for, by name. Genie adds a dish only
  when it matches the user's own words or the user picked it, so an unavailable or allergen-blocked
  request is never silently replaced by something else.

Anything these patterns do not fully recognise returns None and goes to the model or a question.
"""

import re
from difflib import get_close_matches

from app.genie.fastpath import normalise

_ORDINALS = {
    "first": 1, "1st": 1, "one": 1, "1": 1, "pehla": 1, "pehli": 1, "pehle": 1, "pahla": 1, "ek": 1,
    "second": 2, "2nd": 2, "two": 2, "2": 2, "dusra": 2, "doosra": 2, "dusri": 2, "doosri": 2, "dusre": 2,
    "third": 3, "3rd": 3, "three": 3, "3": 3, "teesra": 3, "tisra": 3, "teesri": 3, "tisri": 3,
    "fourth": 4, "4th": 4, "four": 4, "4": 4, "chautha": 4, "fifth": 5, "5th": 5, "five": 5, "5": 5,
    "last": -1, "aakhri": -1, "akhri": -1,
}  # fmt: skip
_FILLER = (
    r"(?:(?:i'?ll|i will|let'?s|lets|please|pls|ok|okay|i want|i'd like|give me|go with|take|pick|choose|"
    r"select|add|order|get|the|number|no|option|item|wala|wali|wale|vala|one|de do|dedo|chahiye|lunga|"
    r"lungi|lena hai|kar do|karo|that|this|haan|yes|#)\s*)*"
)
_SELECT = re.compile(rf"^{_FILLER}(?P<n>[a-z0-9]+)(?:\s+(?:one|wala|wali|wale|vala|option|please|pls|"
                     rf"de do|dedo|chahiye|kar do|karo|lunga|lungi))*$")  # fmt: skip
_REMOVE_LAST = re.compile(
    r"^(?:please\s+)?(?:remove|delete|drop|hata do|hatao|nikal do)\s+(?:the\s+)?(?:last|aakhri|akhri)"
    r"(?:\s+(?:one|item|dish|wala|wali))?(?:\s+(?:please|hata do|hatao))?$"
    r"|^(?:the\s+)?(?:last|aakhri|akhri)(?:\s+(?:one|item|dish|wala|wali))?\s+"
    r"(?:hata do|hatao|nikal do|remove (?:kar do|karo))$"  # Hinglish order: "aakhri wala hata do"
)


def resolve_selection(message: str, count: int) -> int | None:
    """0-based index of the option the message picks, or None if it is not purely a pick."""
    if count <= 0:
        return None
    m = _SELECT.match(normalise(message))
    if not m:
        return None
    n = _ORDINALS.get(m.group("n"))
    if n is None:
        return None
    index = count - 1 if n == -1 else n - 1
    return index if 0 <= index < count else None


def order_named(question: str, names: list[str]) -> list[int]:
    """The positions in `names`, in the order the question mentions them ("the biryani or the raita?"). A
    name counts by a word it does not share with the others."""
    said = _words(question)
    found: list[tuple[int, int]] = []
    for i, name in enumerate(names):
        others = {w for j, x in enumerate(names) if j != i for w in _words(x)}
        at = [said.index(w) for w in _words(name) if w not in others and w in said]
        if at:
            found.append((min(at), i))
    return [i for _, i in sorted(found)]


def is_remove_last(message: str) -> bool:
    return bool(_REMOVE_LAST.match(normalise(message)))


_STOP = {
    "a", "an", "the", "some", "any", "please", "pls", "plate", "plates", "portion", "portions", "of", "and",
    "with", "for", "me", "one", "ek", "do", "bhai", "yaar", "order", "get", "bhej", "dedo", "de",
}  # fmt: skip


def _words(text: str) -> list[str]:
    out = []
    for w in re.findall(r"[a-z]+", text.lower()):
        if w in _STOP:
            continue
        out.append(w[:-1] if len(w) > 4 and w.endswith("s") else w)  # biryanis -> biryani
    return out


def dish_key(text: str) -> list[str]:
    """The content words that identify a dish in the user's words ("2 masala dosas" -> masala, dosa)."""
    return _words(text)


def matches_request(dish_name: str, requested: str) -> bool:
    """True when every content word the user used for this dish appears in the dish's name."""
    want = _words(requested)
    have = set(_words(dish_name))
    return bool(want) and all(w in have for w in want)


def mentioned_in(text: str, phrase: str) -> bool:
    """At least one content word of `phrase` occurs in the user's text (hallucination check)."""
    said = set(_words(text))
    return any(w in said for w in _words(phrase))


def all_mentioned(text: str, phrase: str) -> bool:
    """Every content word of `phrase` is in the user's text, allowing for spelling ("biriyani"). A dish that
    is only partly theirs may be shown to them but is never added for them."""
    said = _words(text)
    return all(w in said or get_close_matches(w, said, n=1, cutoff=0.8) for w in _words(phrase))


_VARIANT = re.compile(r"\s*\([^)]*\)\s*$")


def variant(dish_name: str) -> str:
    """What stands in brackets at the end: "Masala Dosa (Large)" -> "Large"."""
    m = _VARIANT.search(dish_name)
    return m.group(0).strip(" ()") if m else ""


def base_name(dish_name: str) -> str:
    """The dish without a trailing variant in brackets: "Masala Dosa (Large)" -> "Masala Dosa"."""
    return _VARIANT.sub("", dish_name).strip()


def same_dish(dish_name: str, requested: str) -> bool:
    """The user's words name exactly this dish (ignoring the variant), not just part of it."""
    want = _words(requested)
    return bool(want) and sorted(_words(base_name(dish_name))) == sorted(want)


# Words that mark a message as Hinglish (romanised Hindi). Short words shared with English ("do", "to",
# "hi") are deliberately absent.
_HINGLISH = {
    "haan", "han", "nahi", "nahin", "mujhe", "mera", "meri", "mere", "chahiye", "karo", "kar", "karna",
    "wala", "wali", "wale", "batao", "bata", "sasta", "sasti", "teekha", "tikha", "chalega", "hata", "hatao",
    "andar", "bhai", "yaar", "dena", "dedo", "mangwa", "mangwao", "kitna", "kitne", "kya", "hai", "hain",
    "theek", "thik", "abhi", "jaldi", "khana", "aur", "bhi", "lekin", "agar", "matlab", "accha", "acha",
    "ek", "dono", "teen", "char", "kuch", "koi", "zyada", "kam", "bina", "se", "ke", "ki", "ka",
    "thoda", "thodi", "zara", "dikhao", "dikha", "bohot", "bahut", "bhook", "mann",
    "tumhe", "aapko", "kaunsa",
    "kaunsi", "konsa", "kyun", "kyu", "sabse", "samajh", "pasand", "inme", "isse", "lagi", "alag",
    "halka", "meetha",
    "raha", "rahi", "rahe", "ko", "ye", "yeh", "woh", "ruko", "rakho", "rakhna", "daal", "daalo", "bhejo",
    "bhej", "pehla", "pehle", "pehli", "dusra", "dusri", "doosra", "teesra", "hoga", "hua", "milega", "wahi",
    "wapas", "bas",
}  # fmt: skip
_STRONG_HINGLISH = _HINGLISH - {
    "se",
    "ke",
    "ki",
    "ka",
    "ek",
    "hai",
    "aur",
    "bhi",
    "kam",
    "koi",
    "kuch",
    "ko",
    "ye",
    "inme",
}


def looks_hinglish(message: str) -> bool | None:
    """True for Hinglish (or Hindi script), False for plain English, None when too short to tell."""
    if re.search(r"[\u0900-\u097f]", message):
        return True
    words = re.findall(r"[a-z]+", message.lower())
    hits = [w for w in words if w in _HINGLISH]
    if any(w in _STRONG_HINGLISH for w in hits) or len(hits) >= 2:
        return True
    return False if len(words) >= 3 else None


_ENGLISH = {
    "the", "a", "an", "are", "was", "i", "you", "my", "it", "this", "that", "these", "what", "which",
    "how", "can", "could", "would", "will", "show", "want", "need", "like", "with", "for", "of", "from",
    "give", "get", "some", "any", "something", "anything", "and", "please", "under", "less", "more", "than",
    "not", "don't", "without",
}  # fmt: skip


def plainly_english(message: str) -> bool:
    """English grammar and no Hindi word: then a model that calls it Hinglish is not believed. "Mast sa khila
    do" has neither, and there the model knows better than a list of words."""
    words = re.findall(r"[a-z']+", message.lower())
    return any(w in _ENGLISH for w in words) and not any(w in _HINGLISH for w in words)


_ADDRESS = re.compile(
    r"\b(?:change|update|use|different|another|new|other|badal|badlo|badal do)\b.{0,30}\b(?:address|pata)\b"
    r"|\b(?:address|pata)\b.{0,20}\b(?:change|update|badal|badlo|badal do)\b"
    r"|\b(?:deliver|send|ship)\s+(?:it\s+|this\s+|the order\s+)?to\b(?!\s+(?:me|my profile)\b)"
)


def wants_address_change(message: str) -> bool:
    return bool(_ADDRESS.search(normalise(message)))


_STATEMENT_FILLER = {
    "i", "im", "i'm", "am", "is", "are", "my", "me", "also", "and", "too", "as", "well", "please", "pls",
    "allergic", "allergy", "allergies", "intolerant", "to", "a", "an", "the", "have", "got", "severe",
    "mujhe", "se", "hai", "bhi", "aur", "no", "avoid", "without", "nothing", "with", "dont", "don't",
    "can't", "cant", "eat", "any", "it", "that", "remember", "note", "oh", "btw", "by", "way", "just",
    "main", "mai", "hum", "hu", "hun", "hoon", "only", "strictly", "we", "person", "diet",
    "so", "okay", "ok", "wait", "actually", "sorry", "forgot", "say", "said", "tell", "you", "now",
    # hedges, other people and the past: the statement is asked about, but it is still only a statement
    "might", "be", "may", "maybe", "think", "possibly", "probably", "shayad", "not", "sure", "was", "used",
    "once", "child", "kid", "kids", "son", "daughter", "wife", "husband", "friend", "mom", "mum", "dad",
    "mother", "father", "brother", "sister", "partner", "baby", "he", "she", "they", "who", "has", "had",
    "meri", "mera", "mere", "ko", "ki", "ka", "beta", "bete", "beti", "biwi", "dost", "here", "there",
}  # fmt: skip


# "I'm allergic to dairy, something spicy": the evidence for an allergy runs to the end of a list, so it may
# include the request that follows. The allergy is applied either way; the request must not be forgotten.
_THEN_A_REQUEST = re.compile(r"[,;.]\s*(?:and\s+|aur\s+)?(?:something|kuch)\s+\w")


def only_restriction(message: str, evidence: list[str]) -> bool:
    """The message only states a restriction ("oh, I'm also allergic to soy"): nothing else to act on."""
    if _THEN_A_REQUEST.search(message.lower()):
        return False
    words = re.findall(r"[a-z']+", message.lower())
    used = {w for e in evidence for w in re.findall(r"[a-z']+", e.lower())}
    rest = [w for w in words if w not in used and w not in _STATEMENT_FILLER]
    return bool(evidence) and not rest
