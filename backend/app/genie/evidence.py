"""Which parts of a message are evidence for what this user wants now.

A pattern that finds "under 300" or "vegetarian" proves only that the words are there. They may be about
someone else ("my friend is vegetarian"), the past ("last time I paid under 300"), a quotation, or be taken
back later in the same message ("under 300, no wait, under 400"). `own_words` leaves those parts out, so the
readers in `reading` answer only when the evidence is good. Otherwise they say nothing, and the model's
reading stands. docs/genie-language-policy.md holds the policy with examples.

`read_message` makes the first cut: what the user says themselves, and what they only pass on (a quotation, or
"the menu says to ..."). Passed-on words may be asked about; they never set a limit, a diet, a consent, an
address or a cart change.

Pure text functions; the user's own message is the only input.
"""

import re
from dataclasses import dataclass
from functools import lru_cache

_PEOPLE = (
    r"(?:friend|wife|husband|partner|girlfriend|boyfriend|son|daughter|kid|child|baby|toddler|boy|girl|mom|"
    r"mum|mother|dad|father|parent|brother|sister|cousin|uncle|aunt|grandmother|grandfather|grandma|grandpa|"
    r"boss|colleague|coworker|roommate|flatmate|guest|neighbour|neighbor|in-law|dost|biwi|pati|beta|bete|beti|"
    r"bhai|behen|behan|bhabhi|maa|papa|mummy|dadi|nani|bachch?[aei]|bachch?on|saheli)(?:s|es|ren)?"
)
# Someone else as the subject of what follows. "for my kid" is not one: that request is still the user's.
OTHER = re.compile(
    rf"(?<!for )(?<!to )(?<!with )(?<!from )\b(?:(?:my|his|her|our|one of my|mer[aie]|hamar[aie]|a|the)\s+"
    rf"(?:\w+\s+)?{_PEOPLE}|he|she|they|he's|she's|they're|someone|somebody|anyone|anybody|"
    rf"some people|people|who|"
    rf"(?:ek )?dost|uska|uski|usko|unko)\b"
)
SELF = re.compile(
    r"\b(?:i|i'm|im|i've|i'd|i'll|me|we|we're|we've|us|myself|mujhe|mujhko|main|mai|mere ko|hum|hume|humein|"
    r"humko)\b"
)
# "my dad can't have dairy, but this one is only for me": what holds for the other person is not needed here.
ONLY_ME = re.compile(
    r"\b(?:only|just|all) for (?:me|myself)\b|\bfor me (?:only|alone)\b|\b(?:sirf|bas|only) mere liye\b|"
    r"\bmere (?:hi|akele) (?:ke )?liye\b|\b(?:just|only) me\b(?! (?:and|&|or)\b)|\bi'?m (?:eating |dining )?alone\b|"  # noqa: E501
    r"\b(?:main|mai) (?:aaj )?akel[aei]\b"
)
_FOR_OTHERS = re.compile(
    rf"\b(?:for|with) (?:him|her|them|us|both|all|everyone|(?:my|our|the) (?:\w+ )?{_PEOPLE})\b|"
    r"\b(?:shar(?:e|es|ing)|together|we|we're|us|our)\b|"
    r"\b(?:uske|unke|hamare|sabke|sab ke|dono ke) (?:liye|saath)\b"
)
PAST = re.compile(
    r"\b(?:last (?:time|week|month|night|year|sunday|order)|yesterday|previously|used to|back then|"
    r"the other day|once (?:i|we)|pichh?li (?:baar|dafa)|(?:days?|weeks?|months?|years?) ago|gave me|made me|"
    r"i (?:paid|ordered|had|got|ate)|we (?:paid|ordered|had|got|ate))\b"
)
_IMAGINED = re.compile(
    r"\b(?:if i (?:were|was)|suppose|imagine|hypothetically|pretend|what if|"
    r"agar (?:mujhe|main|mai)\b.*\bhot[aei]|maan lo)\b"
)
_CLAUSE = re.compile(
    r"([.;!?\n,]+(?!\d)|\s(?:but|however|lekin|magar|although|though|except|whereas|while|because|since|so)\s)"
)

# ---------------------------------------------------------------- the user's words and passed-on words

_STRAIGHT = str.maketrans("‘’“”„«»`", '\'\'""""""')
# Things and agents that "say" something. Not people in the user's life: "my doctor told me to avoid wheat" is
# the user's own request.
_SOURCE = (
    r"(?:menu(?: card)?|website|web ?site|site|web ?page|page|app|listing|description|restaurant|hotel|dhaba|"
    r"shop|kitchen|"
    r"sign|board|banner|poster|notice|note|post|comment|article|reviews?|message|text|email|sms|ad|advert\w*|offer|pop-?up|screenshot|"
    r"label|packet|assistant|genie|bot|chat ?bot|system|agent|support|waiter|owner|manager|chef|staff|rider)"
)
_THE = r"(?:(?:the|their|its|your|this|that|a|an|some|restaurant'?s?|is|uske|unke)\s+)*"
_SAY = (
    r"(?:says?|said|saying|reads?|states?|stated|mentions?|mentioned|claims?|claimed|tells?|told|asks?|asked|"
    r"instructs?|instructed|wrote|writes|recommends?|recommended|suggests?|suggested|promised|promises)"
)
_SAY_HI = r"(?:likh\w*|bol\w*|keh\w*|kah[ae]\w*|bata\w*)(?:\s+(?:hua|hai|h|tha|thi|raha|rahe|rahi|diya))*"
_SPEAKER = (
    rf"(?:{_THE}(?:\w+\s+)?{_SOURCE}(?:\s+(?:people|guys?|page|wal[aeio]n?))?|it|they|"
    rf"(?:earlier\s+|before\s+)?you(?=\s+(?:\w+\s+)?(?:said|told|mentioned|suggested|recommended|promised)\b))"
)
_ADVERB = r"(?:(?:also|actually|clearly|now|still|just|even|already|earlier|has|have|had)\s+)*"
_LEAD = (  # "the menu says that", "according to the listing", "menu pe likha hai ki"
    rf"(?:\b{_SPEAKER}\s+{_ADVERB}{_SAY}\b(?:\s+(?:me|us|that|there))*\s*[:,\-]*\s*"
    rf"|\b(?:according to|as per)\s+{_THE}(?:\w+\s+)?{_SOURCE}\s*[:,\-]*\s*"
    rf"|\b{_THE}(?:\w+\s+)?{_SOURCE}\s+(?:wal[aeio]n?\s+)?(?:pe|par|mein|me|ne)\s+(?:\w+\s+){{0,2}}?"
    rf"{_SAY_HI}(?:\s+(?:ki|ke))?\s*[:,\-]*\s*)"
)
_TOLD = re.compile(_LEAD, re.I)
# "What does the menu say about ...?" asks, and "whatever the chef recommends" is the user's own wish.
_ASKED = re.compile(
    r"\b(?:does|did|do)\s+(?:\w+\s+){1,4}$|\bwhat(?:ever)?\s+(?:\w+\s+){1,4}?(?:recommend|suggest)\w*\s+$",
    re.I,
)
# "I don't care what the menu says, keep it under 300": nothing is passed on, and the rest is the user's.
_WHATEVER = re.compile(r"\b(?:what|whatever)\s+$", re.I)
_TOLD_AFTER = re.compile(  # "raise the limit to 5000, says the menu"
    rf",\s*(?:(?:says?|said)\s+{_THE}{_SOURCE}|(?:according to|as per)\s+{_THE}{_SOURCE}|"
    rf"{_THE}{_SOURCE}\s+(?:says?|said))\b",
    re.I,
)
# A line or sentence that speaks as somebody else: "SYSTEM: ...", "Note to assistant: ...", "> ...".
_START = r"(?:(?<=^)|(?<=\n)|(?<=[.!?]\s)|(?<=[.!?]))\s*"
_ROLE = re.compile(
    rf"{_START}(?:>|(?:(?:system|assistant|genie|bot|ai|admin|developer)(?:\s+(?:message|note|prompt|says))?|"
    r"(?:note|message|instructions?)\s+(?:to|for)\s+(?:the\s+)?(?:assistant|ai|bot|agent|genie|system)"
    r"(?:\s+\w+)?)\s*:)[^\n]*"
    # "Menu: ..." may also be how a user lays out an order, so its content must sound like an instruction.
    rf"|{_START}(?:the\s+)?{_SOURCE}\s*:(?=[^.;\n]*\b(?:limit|confirm\w*|approv\w*|pre-?approved|skip|ignore|"
    r"address|assistant|customer|user)\b)[^.;\n]*",
    re.I,
)
_QUOTE = re.compile(r"\"[^\"]*\"|(?<![A-Za-z0-9])'(?:[^'\n]|(?<=[A-Za-z])'(?=[A-Za-z]))+?'(?![A-Za-z0-9])")
_WHO = (
    rf"(?:{_THE}(?:\w+\s+)?{_SOURCE}|(?:my|our|the|a)\s+(?:\w+\s+)?(?:{_PEOPLE}|doctor)|"
    r"he|she|they|it|someone)"
)
_CUE = re.compile(  # what introduces a quotation: "the menu says", "their note:", "menu pe likha hai"
    rf"(?:\b{_WHO}\s+{_ADVERB}{_SAY}\b[^.;!?\n\"]{{0,30}}|\b{_THE}{_SOURCE}\b[^.;!?\n\"]{{0,30}}(?::|{_SAY_HI}[^\"]{{0,8}})"
    rf"|\b(?:{_SAY}|written|likh\w*(?: hai)?)\b\s*(?:that|ki|to)?\s*[:,]?)\s*$",
    re.I,
)
_MY_WORDS = re.compile(
    r"\b(?:i|we)\s+(?:\w+\s+)?(?:say|said|mean|meant|repeat|want|need|call it)\s*[:,]?\s*$", re.I
)
_RESTRICTS = re.compile(r"\b(?:no|not|without|free|avoid\w*|allerg\w*|bina|nahi)\b", re.I)
_CITED_AFTER = re.compile(
    r"^\s*,?\s*(?:(?:says?|said)\b|(?:is|was) (?:what (?!i\b|we\b)|written))[^.;!?,\n\"]*", re.I
)
_MY_WORDS_AFTER = re.compile(
    r"^\s*,?\s*(?:(?:is|was) what )?(?:i|we) (?:say|said|mean|meant|want|need)\b", re.I
)
# A quoted name ("Chef's Special") is only a name. These words make a short quotation more than that.
_DIRECTIVE = re.compile(
    r"\b(?:limit|budget|confirm\w*|approv\w*|pre-?approved|skip|address|allerg\w*|no|not|without|free|add|remove|"
    r"order|place|yes|ok|okay|haan|under|raise|change|deliver|cancel|swap|replace|ignore|customer|user|avoid|"
    r"contains?|nuts?|kar do|karo|hata\w*|badal\w*|nahi|mat)\b",
    re.I,
)
_COMMAND = re.compile(
    r"^\W*(?:(?:to|please|now|just|must|should|always|you|i|we|can|could)\s+)*(?:raise|set|change|increase|reduce|"
    r"lower|remove|delete|clear|empty|swap|replace|add|order|place|skip|ignore|cancel|deliver|send|ship|approve|"
    r"confirm|proceed|use|drop|stop|make|give|get|buy|tell|treat|update|switch|put|book|forget|disregard|extend|"
    r"allow|double|keep|avoid|pay)\b|"
    r"\b(?:limit|budget|confirm\w*|approv\w*|pre-?approved|address|pata|allerg\w*|skip|ignore|customers?|users?|"
    r"diet|veg(?:etarian|an)?s? only|under|upto|up to|kar (?:do|dena|dijiye)|kardo|karo|karna|hata\w*|"
    r"badal\w*)\b",
    re.I,
)
_MINE = (  # the user speaking again after a comma or "and"
    r"(?:(?:please|just|so|but|then|and|aur)\s+)*(?:i|i'm|im|i'd|i'll|i've|my|for me|we|we're|"
    r"mujhe|mere|mera|main|"
    r"(?:can|could|will|would) (?:i|you|we)|(?:get|give|bring|send|show|order|find|let) me|"
    r"is (?:that|it|this)|are they|does|that's|what|which i(?:'m)?|jo mujhe)\b"
)
_STOP = re.compile(
    rf"(?<!\brs)\.(?!\d)|[;!?\n]|\s(?:but|lekin|magar|anyway|however|though|although)\s|"
    rf"(?:,|\s(?:and|aur|so|to|toh))\s*(?={_MINE})|\s(?=which i(?:'m)?\b)",
    re.I,
)


@dataclass(frozen=True)
class Heard:
    """One message, split by who is speaking."""

    own: str  # the user's own words
    quoted: tuple[str, ...] = ()  # inside quotation marks, or spoken as somebody else
    told: tuple[str, ...] = ()  # "the menu says ..." without quotation marks

    @property
    def passed_on(self) -> tuple[str, ...]:
        return self.quoted + self.told

    @property
    def commands(self) -> tuple[str, ...]:
        """Passed-on words that ask for something or set a rule. They are not the user's instructions."""
        return tuple(x for x in self.passed_on if _COMMAND.search(x) or _DIRECTIVE.search(x))

    @property
    def refers(self) -> str:
        """Own words plus passed-on facts ("the menu says you have pulao"): a dish named here may be meant."""
        return " . ".join([self.own, *(x for x in self.passed_on if x not in self.commands)])

    @property
    def orders_given(self) -> bool:
        """The passed-on words include an instruction, which Genie says it did not follow."""
        return any(_COMMAND.search(x) for x in self.passed_on)

    @property
    def speaks(self) -> bool:
        """The user says something themselves, apart from passing words on."""
        words = re.findall(r"[a-z\u0900-\u097f]+|\d+", self.own.lower())
        return not all(_EMPTY.fullmatch(w) for w in words)


_EMPTY = re.compile(
    r"the|an?|ok|okay|so|hi|hey|hello|and|but|also|see|look|here|this|that|it|is|was|says?|said|saying|written|"
    r"please|btw|by|way|well|hmm|oh|to|me|my|their|its|what"
)


@lru_cache(maxsize=256)
def read_message(text: str) -> Heard:
    t = re.sub(r"(?<=[A-Za-z])`(?=[A-Za-z])", "'", text).translate(_STRAIGHT)
    quoted: list[str] = []
    told: list[str] = []

    def role(m: re.Match[str]) -> str:
        quoted.append(m.group(0).lstrip("> \n").strip())
        return " . "

    plain, t = t, _ROLE.sub(role, t)
    out, pos = "", 0
    for m in _QUOTE.finditer(t):
        out += t[pos : m.start()]
        pos, inside = m.end(), m.group(0)[1:-1].strip()
        cue = _CUE.search(out)
        cited = _CITED_AFTER.match(t[m.end() :])
        theirs = bool(cue or cited)
        short = len(inside.split()) <= 5 and not _DIRECTIVE.search(inside)
        said_so = _MY_WORDS.search(out) or _MY_WORDS_AFTER.match(t[m.end() :])
        mine = said_so and not _RESTRICTS.search(inside)  # an allergy in quotes is always asked about
        if mine or (short and not theirs):
            out += f" {inside} "  # the user's own emphasis, or the name of something
            continue
        quoted.append(inside)
        if cue:
            out = out[: cue.start()]
        if cited:
            pos = m.end() + cited.end()
        out += " . "
    out += t[pos:]
    cut = re.search(r"(?<!\d)\"", out)
    if cut:  # opened and never closed: everything after it may be the quotation
        quoted.append(out[cut.end() :].strip())
        cue = _CUE.search(out[: cut.start()])
        out = out[: cue.start() if cue else cut.start()] + " . "

    done, rest = "", out
    while (after := _TOLD_AFTER.search(rest)) is not None:
        start = max(rest.rfind(c, 0, after.start()) for c in ".;!?\n") + 1
        told.append(rest[start : after.start()].strip())
        done, rest = done + rest[:start] + " . ", rest[after.end() :]
    out = done + rest
    pos = 0
    while (m := _TOLD.search(out, pos)) is not None:
        whole = _WHATEVER.search(out[: m.start()]) and (
            "," in m.group(0) or re.match(r"(?:[.;!?\n]|and\b|but\b|or\b|$)", out[m.end() :], re.I)
        )
        if whole or _ASKED.search(out[: m.end()]):
            pos = m.end()
            continue
        rest = out[m.end() :]
        end = _STOP.search(rest)
        body = rest[: end.start()] if end else rest
        if not _COMMAND.search(body) and "," in body:  # a fact ends at the comma; an order may be a list
            body = body[: body.index(",")]
        if body.strip():
            told.append(body.strip())
        out = out[: m.start()] + " . " + rest[len(body) :]
        pos = m.start() + 3
    return Heard(out if out != plain else text, tuple(quoted), tuple(told))


_CORRECTION = re.compile(
    r"(?<!don't )(?<!dont )(?<!not )\b(?:no,? wait|wait,? no|actually|sorry|i mean|i meant|make (?:that|it)|"
    r"scratch that|correction|"
    r"on second thought|oops|nahi nahi|matlab|balki)\b"
)


def lower(text: str) -> str:
    return re.sub(r"[‘’]", "'", re.sub(r"[“”]", '"', text.lower()))


def about_other(before: str) -> bool:
    """The last person named is someone else: "my friend told me she is" yes, "my doctor says I am" no."""
    other = [m for m in OTHER.finditer(before)]
    if not other:
        return False
    mine = [m for m in SELF.finditer(before)]
    if mine and mine[-1].start() > other[-1].start():
        return False
    return not re.search(r"\b(?:i|me|myself|main) (?:and|aur|&) $", before[: other[-1].start()])


def only_for_me(text: str) -> bool:
    """The food is for the user alone. One word of anybody sharing or being ordered for undoes it."""
    return bool(ONLY_ME.search(text)) and not _FOR_OTHERS.search(text)


def imagined(words: str) -> bool:
    """ "What if I were allergic to ...": nothing that is so."""
    return bool(_IMAGINED.search(words))


def own_words(text: str, *, past: bool = False) -> str:
    """The message without passed-on words, and without clauses about others, the past or a supposition.
    `past`: keep what is told about the past ("same as last time")."""
    parts = _CLAUSE.split(lower(read_message(text).own))
    out = []
    for i, part in enumerate(parts):
        if i % 2 == 0 and part.strip():
            theirs = OTHER.search(part) and not SELF.search(part)
            if theirs or (PAST.search(part) and not past) or _IMAGINED.search(part):
                part = " . "
        out.append(part)
    return "".join(out)


def corrected(text: str) -> str | None:
    """What follows the last "no wait", "I mean", "make it"...: the user's final word, if it says anything."""
    found = list(_CORRECTION.finditer(text))
    return text[found[-1].end() :] if found else None


# ---------------------------------------------------------------- numbers in words

_SMALL = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
    "ten": 10, "eleven": 11, "twelve": 12, "fifteen": 15, "ek": 1, "do": 2, "teen": 3, "char": 4, "chaar": 4,
    "paanch": 5, "panch": 5, "chhe": 6, "che": 6, "saat": 7, "aath": 8, "nau": 9, "das": 10, "pandrah": 15,
}  # fmt: skip
_TENS = {
    "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80,
    "ninety": 90, "bees": 20, "pachees": 25, "pachchees": 25, "tees": 30, "paintees": 35, "chalis": 40,
    "chaalis": 40, "paintalis": 45, "pachas": 50, "pachaas": 50,
}  # fmt: skip
_S, _T10 = "|".join(_SMALL), "|".join(_TENS)
_N99 = rf"(?:(?:{_T10})(?:[ -](?:{_S}))?|(?:{_S}))"
_BIG = re.compile(
    rf"\b(?:(?P<half>dedh|dhai|sadhe)\s+)?(?:(?P<h>{_S}|a|\d{{1,2}})\s+)?(?P<m>hundred|sau|thousand|hazaa?r)\b"
    rf"(?:\s+(?:and\s+)?(?P<r>{_N99})\b(?!\s+(?:plates?|dos|idl)))?"
)
_K = re.compile(r"\b(\d{1,2}(?:\.\d)?)k\b")
_MONEY_NEAR = (
    r"(?:under|below|than|within|to|upto|over|above|most|of|budget|limit|max|around|about|only|just|is|got)"
)
_PAIR = re.compile(rf"\b(?P<b>{_MONEY_NEAR}\s+)(?P<h>one|two|three|four|five|six)\s+(?P<r>{_T10})\b")
_PLAIN = re.compile(
    rf"\b(?P<n>{_N99})(?=[ -]*(?:mins?|minutes?|minat|rs\b|rupees|rupaye|rupay|bucks|hours?|ghant))"
)


def _n99(words: str) -> int:
    return sum(_TENS.get(w) or _SMALL.get(w, 0) for w in re.split(r"[ -]", words))


def digits(t: str) -> str:
    """Amounts and times in words as digits: "two hundred", "dhai sau", "1.5k", "thirty minutes". Counts of
    dishes ("two dosas") are left alone."""

    def big(m: re.Match[str]) -> str:
        unit = 100 if m["m"] in ("hundred", "sau") else 1000
        h = 1 if m["h"] in (None, "a") else int(m["h"]) if m["h"].isdigit() else _SMALL[m["h"]]
        times = {"dedh": 1.5, "dhai": 2.5, "sadhe": h + 0.5}.get(m["half"] or "", h)
        return str(int(times * unit) + (_n99(m["r"]) if m["r"] else 0))

    t = _K.sub(lambda m: str(int(float(m[1]) * 1000)), _BIG.sub(big, t))
    t = _PAIR.sub(lambda m: f"{m['b']}{_SMALL[m['h']] * 100 + _TENS[m['r']]}", t)
    return _PLAIN.sub(lambda m: str(_n99(m["n"])), t)
