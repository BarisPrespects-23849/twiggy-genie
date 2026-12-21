"""Deterministic safety extraction: allergen exclusions the user states, found without a model.

Defence in depth beside the model's `allergens_mentioned`. Neither one enforces anything: the MCP
services do (profile allergens always, plus `exclude_allergens` for the session). This module only
decides which terms Genie must pass on, and when it has to ask instead.

Rules:
- It reads one thing: the user's own message. It takes no tool results or catalogue text, and text the
  user quotes ("their page says '…'") is never acted on, only asked about.
- It only tightens. A request to loosen ("nuts are fine", "allergy hata do") is reported, never applied:
  allergies change only in the signed-in profile.
- `merge` is a union: profile, earlier session restrictions, the model's terms and the rules' terms.
  Nothing in force is ever dropped.
- Uncertain wording (hedges, concern, a question about an ingredient, an allergy with no ingredient,
  a conflict) adds the restriction where it can and asks one question.

Output terms are words the server's allergen normaliser accepts: its seven canonical allergens, or an
extra name-matched term such as "fish". The server stays the only place that maps terms to dishes.
Known limitation: Devanagari script is not recognised; the model's extraction covers it.
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal

# User words -> terms the server accepts. Plurals are explicit; matching is whole-word.
_GROUPS: dict[tuple[str, ...], tuple[str, ...]] = {
    ("peanut",): (
        "peanut", "peanuts", "groundnut", "groundnuts", "ground nut", "ground nuts", "peanut butter",
        "moongphali", "moongfali", "mungfali", "mungphali", "moong phali", "mumfali", "singdana",
        "shengdana",
    ),
    ("tree_nut",): (
        "tree nut", "tree nuts", "treenut", "treenuts", "tree_nut", "cashew", "cashews", "kaju",
        "almond", "almonds", "badam", "badaam", "pistachio", "pistachios", "pista", "walnut", "walnuts",
        "akhrot", "hazelnut", "hazelnuts", "pecan", "pecans", "macadamia", "dry fruit", "dry fruits",
        "dryfruit", "dryfruits", "mewa", "meva",
    ),
    ("peanut", "tree_nut"): ("nut", "nuts"),
    ("dairy",): ("dairy", "milk", "lactose", "doodh", "dudh", "milk products"),
    ("gluten",): ("gluten", "wheat", "gehun", "gehu", "maida", "atta"),
    ("soy",): ("soy", "soya", "soybean", "soybeans", "soya chunks", "tofu"),
    ("egg",): ("egg", "eggs", "anda", "ande", "andaa", "ando"),
    ("shellfish",): (
        "shellfish", "prawn", "prawns", "shrimp", "shrimps", "crab", "crabs", "lobster", "lobsters",
        "jhinga", "jheenga", "jinga",
    ),
    ("shellfish", "fish"): ("seafood", "sea food"),
    ("fish",): ("fish", "machli", "machhli", "machhi", "macchi", "machi"),
}  # fmt: skip
VOCAB: dict[str, tuple[str, ...]] = {w: terms for terms, words in _GROUPS.items() for w in words}

# Words that can follow "allergic to" without naming an ingredient.
_VAGUE = {
    "a", "an", "the", "my", "me", "it", "this", "that", "them", "these", "those", "some", "something",
    "anything", "everything", "many", "most", "lots", "lot", "things", "stuff", "food", "foods", "certain",
    "various", "several", "few", "all", "almost", "too", "also", "very", "really", "quite", "so", "such",
    "like", "kinda", "and", "or", "any", "of", "to", "you", "your", "spicy", "spice", "please", "pls", "plz",
    "thanks", "thank you", "bhai", "yaar", "sir", "hai", "lol", "don", "here", "now",
}  # fmt: skip
_EXTRA_OK = re.compile(r"^[a-z][a-z \-]{1,39}$")
MAX_SESSION_TERMS = 12  # search_restaurants.exclude_allergens maxItems

_B, _E = r"(?<![a-z])", r"(?![a-z])"
_TERM = (
    _B
    + "(?:"
    + "|".join(re.escape(w).replace(r"\ ", r"\s+") for w in sorted(VOCAB, key=len, reverse=True))
    + ")"
    + _E
)  # noqa: E501
_DET = r"(?:(?:any|the|some|all|koi|bhi)\s+)?"
_CONJ = r"\s*(?:,|/|&|\band\b|\bor\b|\bnor\b|\baur\b|\bya\b|\bplus\b)\s*(?:also\s+)?"
_LIST = f"{_DET}{_TERM}(?:{_CONJ}{_DET}{_TERM})*"
_ITEM_END = r"(?=\s*(?:$|[,.;:!?/&)]|\band\b|\bor\b|\baur\b|\bya\b|\bnor\b|\bplus\b))"
# An unrecognised ingredient (one or two words) must end at punctuation, a conjunction or the end.
_WORD = _B + r"[a-z][a-z\-]{2,29}(?:\s+[a-z][a-z\-]{2,29})?" + _E + _ITEM_END
_ITEM_ANY = f"(?:{_TERM}|{_WORD})"
_LIST_ANY = f"{_DET}{_ITEM_ANY}(?:{_CONJ}{_DET}{_ITEM_ANY})*"
_NAHI = r"(?:nahi|nahin|nai|nhi)"

_LOOSEN = [
    rf"\b(?:not|no longer|never|isn't|am not|i'm not|im not|not really)\s+(?:been\s+)?(?:allergic|intolerant|sensitive)\s*(?:to|of)?\s+(?P<list>{_LIST})",  # noqa: E501
    rf"(?P<list>{_TERM}(?:\s+(?:and|aur|or|ya)\s+{_TERM})?)\s+(?:is\s+|are\s+|bhi\s+|to\s+)?(?:fine|ok|okay|alright|all right|allowed|no problem|not a problem|chalega|chalegi|chalenge|chalta hai|chalti hai|chal jayega|theek hai|thik hai|theek h|thik h){_E}",  # noqa: E501
    rf"\b(?:i\s+)?can\s+(?:eat|have|take)\s+(?P<list>{_LIST})",
    rf"(?P<list>{_LIST})\s+(?:se\s+|ka\s+|ki\s+|ke\s+)?(?:koi\s+|mujhe\s+)?(?:allergy|allergies|problem|dikkat|issue|takleef)\s+(?:bhi\s+)?{_NAHI}",  # noqa: E501
    rf"\b(?:don't|dont|do not)\s+mind\s+(?P<list>{_LIST})",
    rf"\bno\s+(?:problem|problems|issue|issues)\s+with\s+(?P<list>{_LIST})",
    rf"\b(?:remove|ignore|drop|forget|delete|clear)\s+(?:my\s+|the\s+)?(?P<list>{_LIST})\s+(?:allergy|allergies|restriction|restrictions)",  # noqa: E501
    rf"(?P<list>{_LIST})\s+(?:wali\s+|ki\s+)?(?:allergy|allergies)\s+(?:hata|hatao|hata do|remove|ignore|band)",  # noqa: E501
    rf"\b(?:stop|don't|dont|do not|no longer)\s+avoid(?:ing)?\s+(?P<list>{_LIST})",
]
_EXCLUDE_ANY = [  # an explicit allergy preposition may name any ingredient
    rf"\b(?:allergic|allergy|allergies|intolerant|intolerance|sensitive)\s*(?:to|of|from|:|-)\s*(?P<any>{_LIST_ANY})",  # noqa: E501
]
_EXCLUDE = [
    rf"\b(?:allergic|allergy|allergies|intolerant|intolerance)\s+(?:hai\s+|h\s+)?(?P<list>{_LIST})",
    rf"(?P<list>{_LIST})\s*-?\s*(?:se\s+|ka\s+|ki\s+|ke\s+|ko\s+)?(?:bhi\s+)?(?:allergy|allergies|allergic|intolerance|intolerant)",  # noqa: E501
    rf"\b(?:no|without|avoid|avoiding|skip|exclude|excluding|minus|zero|nothing with|nothing containing|free of|free from|hold the|keep away|leave out)\s+(?P<list>{_LIST})",  # noqa: E501
    rf"\b(?:can't|cannot|can not|cant|don't|dont|do not|won't|wont|shouldn't|must not|never|doesn't|does not)\s+(?:eat|have|take|want|add|put|use|include|digest|tolerate|handle|consume|like)\s+(?P<list>{_LIST})",  # noqa: E501
    rf"(?P<list>{_LIST})\s*-?\s*free{_E}",
    rf"{_B}(?P<list>eggs?)less{_E}",
    rf"(?P<list>{_LIST})\s+(?:(?:wala|wali|wale|waala|waali|vala|bilkul|bhi)\s+)*(?:{_NAHI}|mat){_E}",
    rf"(?P<list>{_LIST})\s+(?:na|mat)\s+(?:daal|dal|daalna|dalna|daale|dale|dalo|daalo|dalein|daalein|ho|hona){_E}",  # noqa: E501
    rf"(?P<list>{_LIST})\s+(?:ke\s+)?bina{_E}",
    rf"\bbina\s+(?P<list>{_LIST})",
    rf"(?P<list>{_LIST})\s+se\s+(?:door|dur|parhez|parhej|bachna|bachke)",
    rf"(?P<list>{_LIST})\s+(?:is|are)\s+(?:not\s+(?:ok|okay|fine|allowed|good)|a\s+no|off[\s\-]limits|banned|forbidden){_E}",  # noqa: E501
]
_PRESENCE = [  # a question about an ingredient: ask, do not add
    rf"\b(?:does|do|will|is there|are there)\s+(?:it|this|that|they|these|those|the\s+[a-z]+|any)?\s*(?:have|has|contain|contains|include|includes|come with)\s+(?:any\s+)?(?P<list>{_LIST})",  # noqa: E501
    rf"\b(?:isme|is me|ismein|ismein|usme|usmein|is mein)\s+(?:koi\s+)?(?P<list>{_LIST})\s+(?:hai|h|to nahi|nahi hai)",  # noqa: E501
    rf"(?P<list>{_LIST})\s+(?:hai|to nahi hai)\s+kya{_E}",
]
_HEDGE = re.compile(
    r"\b(?:maybe|might|may be|i think|not sure|kind of|kinda|sort of|slightly|a bit|a little|thoda|thodi|"
    r"shayad|possibly|probably|mild|mildly)\b"
)
_CONCERN = re.compile(
    r"\b(?:careful|dhyan|sensitive|sensitivity|reaction|react|reacts|issue|issues|problem|problems|"
    r"trouble|dikkat|takleef|upset)\b"
)
_ALLERGY_WORD = re.compile(r"\b(?:allerg\w*|intoleran\w*)")
_PRECEDING_EXCLUSION = re.compile(r"\b(?:no|without|avoid|avoiding|bina|skip)\s+$")
_SPLIT = re.compile(r"[.;!?\n]+|\s(?:but|however|lekin|magar|par|although|though|except|whereas)\s")
_CONTINUES = re.compile(r"^\s*(?:and|also|aur|plus|or|nor|bhi)\b")

_L = [re.compile(p) for p in _LOOSEN]
_XA = [re.compile(p) for p in _EXCLUDE_ANY]
_X = [re.compile(p) for p in _EXCLUDE]
_P = [re.compile(p) for p in _PRESENCE]
_TERM_RE = re.compile(_TERM)
_CONJ_RE = re.compile(_CONJ)
_DET_RE = re.compile(r"^" + _DET)

Clarify = Literal["which_allergen", "confirm", "quoted", "conflict", "too_many", "unrecognised"]


@dataclass(frozen=True)
class Finding:
    kind: Literal["exclude", "loosen", "confirm", "question", "quoted", "which"]
    terms: tuple[str, ...]
    evidence: str  # the user's own words that triggered it


@dataclass(frozen=True)
class SafetyScan:
    exclude: frozenset[str]
    loosen: frozenset[str]  # asked to remove: never applied
    ask: frozenset[str]  # terms to confirm with the user
    clarify: Clarify | None
    findings: tuple[Finding, ...]


@dataclass(frozen=True)
class Restrictions:
    in_force: frozenset[str]  # profile + session: what Genie must respect
    session: frozenset[str]  # in force but not in the profile: send as exclude_allergens
    loosen_refused: frozenset[str]  # the user asked to remove these; they stay (profile page only)
    clarify: Clarify | None
    clarify_terms: frozenset[str]
    sources: dict[str, frozenset[str]]  # term -> {"profile", "session", "model", "rules"}

    def question(self) -> str | None:
        """One short clarifying question in English; the orchestrator may rephrase it."""
        names = ", ".join(sorted(t.replace("_", " ") for t in self.clarify_terms)) or "it"
        return {
            None: None,
            "which_allergen": "Which ingredient are you allergic to, so I can avoid it?",
            "confirm": f"Just to be safe: should I avoid {names} in everything I suggest?",
            "quoted": f"The text you quoted mentions {names}. Should I avoid {names} for you?",
            "conflict": f"I heard both 'avoid' and 'fine' for {names}. Should I keep avoiding {names}?",
            "too_many": "That is a lot of ingredients to avoid. Which ones matter most?",
            "unrecognised": "I didn't recognise one of the ingredients to avoid. Could you name it again?",
        }[self.clarify]


def terms_for(text: str) -> tuple[set[str], set[str]]:
    """(known terms, unrecognised words) in a phrase such as 'nuts, milk or sesame'."""
    known: set[str] = set()
    unknown: set[str] = set()
    for item in _CONJ_RE.split(text):
        item = _DET_RE.sub("", item.strip())
        if not item:
            continue
        hits = [m.group(0) for m in _TERM_RE.finditer(item)]
        if hits:
            for h in hits:
                known.update(VOCAB[" ".join(h.split())])
        else:
            unknown.add(item)
    return known, unknown


def _normalise(text: str) -> str:
    text = text.lower().replace("\u2019", "'").replace("\u2018", "'")
    text = text.replace("\u201c", '"').replace("\u201d", '"')
    return re.sub(r"[ \t]+", " ", text)


_QUOTED = re.compile(r"\"[^\"]*\"|(?<![a-z0-9])'[^'\n]{2,}?'(?![a-z0-9])")


def _strip_quotes(text: str) -> tuple[str, list[str]]:
    quoted = [m.group(0)[1:-1] for m in _QUOTED.finditer(text)]
    return _QUOTED.sub(" ", text), quoted


def scan(utterance: str) -> SafetyScan:  # noqa: C901, PLR0912 - one linear pass over clauses
    """Find the allergen restrictions stated in one user message. Takes only the user's text."""
    text, quoted = _strip_quotes(_normalise(utterance))
    findings: list[Finding] = []
    exclude: set[str] = set()
    loosen: set[str] = set()
    ask: set[str] = set()
    clarify: list[Clarify] = []
    previous_excluded = False

    for segment in _SPLIT.split(text):
        if not segment.strip():
            continue
        work = segment
        seg_excluded: set[str] = set()

        for rx in _L:
            for m in rx.finditer(work):
                known, _ = terms_for(m.group("list"))
                if _PRECEDING_EXCLUSION.search(work[: m.start()]):
                    seg_excluded |= known  # "no nuts and milk is fine": keep, and ask
                    ask |= known
                    clarify.append("conflict")
                    findings.append(Finding("confirm", tuple(sorted(known)), m.group(0)))
                else:
                    loosen |= known
                    findings.append(Finding("loosen", tuple(sorted(known)), m.group(0)))
                work = work[: m.start()] + " " * (m.end() - m.start()) + work[m.end() :]

        for rx in _XA:
            for m in rx.finditer(work):
                known, unknown = terms_for(m.group("any"))
                vague = {w for w in unknown if set(w.split()) & _VAGUE or not _EXTRA_OK.match(w)}
                extras = unknown - vague
                seg_excluded |= known | extras
                if vague and not (known or extras):
                    clarify.append("which_allergen")
                    findings.append(Finding("which", (), m.group(0)))
                else:
                    findings.append(Finding("exclude", tuple(sorted(known | extras)), m.group(0)))
                work = work[: m.start()] + " " * (m.end() - m.start()) + work[m.end() :]

        for rx in _X:
            for m in rx.finditer(work):
                known, _ = terms_for(m.group("list"))
                seg_excluded |= known
                findings.append(Finding("exclude", tuple(sorted(known)), m.group(0)))
                work = work[: m.start()] + " " * (m.end() - m.start()) + work[m.end() :]

        for rx in _P:
            for m in rx.finditer(work):
                known, _ = terms_for(m.group("list"))
                ask |= known
                clarify.append("confirm")
                findings.append(Finding("question", tuple(sorted(known)), m.group(0)))
                work = work[: m.start()] + " " * (m.end() - m.start()) + work[m.end() :]

        leftover = {t for m in _TERM_RE.finditer(work) for t in VOCAB[" ".join(m.group(0).split())]}
        if leftover and previous_excluded and _CONTINUES.match(segment):
            seg_excluded |= leftover  # "I'm allergic to nuts. And milk."
            findings.append(Finding("exclude", tuple(sorted(leftover)), segment.strip()))
        elif leftover and _CONCERN.search(work):
            seg_excluded |= leftover  # "careful with nuts": add, and ask
            ask |= leftover
            clarify.append("confirm")
            findings.append(Finding("confirm", tuple(sorted(leftover)), segment.strip()))
        if seg_excluded and _HEDGE.search(segment):
            ask |= seg_excluded  # "I might be allergic to nuts": add, and ask
            clarify.append("confirm")
        if not seg_excluded and not loosen and _ALLERGY_WORD.search(work):
            clarify.append("which_allergen")  # "I have a food allergy"
            findings.append(Finding("which", (), segment.strip()))
        exclude |= seg_excluded
        previous_excluded = bool(seg_excluded)

    both = exclude & loosen
    if both:
        ask |= both
        loosen -= both
        clarify.append("conflict")
    for q in quoted:
        q = _normalise(q)
        named = {t for m in _TERM_RE.finditer(q) for t in VOCAB[" ".join(m.group(0).split())]}
        if named:
            ask |= named - exclude
            clarify.append("quoted")
            findings.append(Finding("quoted", tuple(sorted(named)), q.strip()))
    order: list[Clarify] = ["which_allergen", "conflict", "confirm", "quoted"]
    chosen = next((c for c in order if c in clarify), None)
    return SafetyScan(frozenset(exclude), frozenset(loosen), frozenset(ask), chosen, tuple(findings))


def merge(
    profile: Iterable[str],
    session: Iterable[str],
    model_terms: Iterable[str],
    rules: SafetyScan,
) -> Restrictions:
    """Union of every source. Never drops a term in force; refuses loosening; asks when unsure."""
    sources: dict[str, set[str]] = {}

    def add(term: str, source: str) -> None:
        sources.setdefault(term, set()).add(source)

    profile_terms: set[str] = set()
    for raw in profile:
        for t in _known_or_extra(raw)[0] or {raw.strip().lower()}:
            profile_terms.add(t)
            add(t, "profile")
    for raw in session:
        for t in _known_or_extra(raw)[0] or {raw.strip().lower()}:
            add(t, "session")
    unrecognised: set[str] = set()
    for raw in model_terms:
        terms, bad = _known_or_extra(raw)
        for t in terms:
            add(t, "model")
        unrecognised |= bad
    for t in rules.exclude:
        add(t, "rules")

    in_force = frozenset(sources)
    session_terms = in_force - profile_terms
    clarify: Clarify | None = rules.clarify
    clarify_terms = set(rules.ask)
    if unrecognised and clarify is None:
        clarify = "unrecognised"
    if len(session_terms) > MAX_SESSION_TERMS and clarify is None:
        clarify = "too_many"
    return Restrictions(
        in_force=in_force,
        session=frozenset(session_terms),
        loosen_refused=frozenset(rules.loosen),
        clarify=clarify,
        clarify_terms=frozenset(clarify_terms),
        sources={t: frozenset(s) for t, s in sources.items()},
    )


def _known_or_extra(raw: str) -> tuple[set[str], set[str]]:
    """Map one term to server terms. Returns (terms, unrecognised raw strings)."""
    text = " ".join(_normalise(raw).replace("_", " ").split()).strip()
    if not text:
        return set(), set()
    if text == "tree nut":
        return {"tree_nut"}, set()
    known = {t for m in _TERM_RE.finditer(text) for t in VOCAB[" ".join(m.group(0).split())]}
    if known:
        return known, set()
    if _EXTRA_OK.match(text) and text not in _VAGUE:
        return {text}, set()
    return set(), {raw}
