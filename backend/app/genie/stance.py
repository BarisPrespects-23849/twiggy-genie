"""Does a person ask for food, or do they only talk about it?

"Add the second one" asks. "The second one sounds rather lovely" and "I might go with that" do not, and
nothing in them may fill a cart. The question is always the first one: is there a **request** in the words? It
is never "is there a word of praise?", because people praise, hesitate and wonder in more ways than any list
holds. A wording this file doesn't know is therefore not a request, and costs one short question.

Pure. Used for a choice from a list (app/genie/choice.py), for a dish named in a message, and as the last check
before a cart tool is called (app/genie/agent.py)."""

import re
from collections.abc import Callable, Iterable

from app.genie.evidence import own_words
from app.genie.fastpath import normalise

# Said of something not decided yet. A polite question ("could I have the second?") is taken out first.
_HEDGE = re.compile(
    r"\b(?:might|may ?be|perhaps|possibly|probably|could|would (?!be (?:better|enough|plenty)\b)(?:be|go|make|suit|do|have been)|shayad|thinking|tempt\w*|"
    r"considering|wonder\w*|curious|intrigu\w*|not sure|unsure|undecided|torn|leaning|let me think|"
    r"(?:one day|some ?day|some ?time|next time|later maybe)|soch\w*|agli baar|kabhi)\b"
)
_SOFT = r"(?:(?:please|pls|plz|just|then|so|ok|okay|yes|yeah|haan|ji|bhai|yaar|and|aur|now|also|kindly|go on|come on|right|well|actually|no|nah|nahi|hey|genie|instead) )*"
_I = r"(?:i|we)"
_YOU_CAN = r"(?:(?:can|could|will|would) you|you can)"
_WILL = (
    rf"(?:{_I}'ll|{_I} will|{_I}'m going to|{_I} am going to|gonna|let me|let's|lets|let us|"
    rf"{_I} (?:want|need|wanna)(?: to)?|{_I}(?:'d| would) (?:like|rather)(?: to)?|(?:can|could|may) {_I})"
)
_HAVE = r"(?:have|get|try)"  # "I have the second at home" tells; "I'll have the second" asks
_GIVE = (
    r"(?:add|place|take|grab|give|send|bring|order|pick|choose|select|book|put|include|throw|pop|get|try|swap|replace|change|switch|"
    r"go (?:for|with|ahead with)|do(?! (?:i|you|we|they)\b)|make (?:it|that|mine))"
)
# English: an instruction at the start of a clause, or after "I'll", "let me", "can you"; or a plain want.
_ASKS_EN = re.compile(
    rf"^{_SOFT}(?:(?:the|that|this|it|those|these|one|ones|both|all) )*{_GIVE}\b|"
    rf"\b(?:{_WILL}|please|pls|plz|just|and|then) (?:(?:please|just|also|now) )?{_GIVE}\b|"
    rf"\b{_WILL} (?:(?:please|just|also|now) )?{_HAVE}\b|"
    rf"\b{_YOU_CAN} (?:(?:please|just|also) )?(?:add|send|bring|give|put|include|throw|get (?:me|us))\b|\b(?:can|could) you (?:please )?order\b|"
    rf"\b{_I} (?:pick|choose|select|take|go (?:for|with))\b|"
    rf"\b{_I} (?:really |just |do )?(?:want|need)\b|\b{_I}(?:'d| would) (?:really |just |much )?(?:like|prefer|rather)\b|"
    rf"\b(?:gimme|give me|get me|send me|bring me|(?:{_I}'m|{_I} am) (?:going (?:for|with)|having|taking|getting)|"
    r"(?:'ll| will) do(?= \w+ly\b| for me\b| fine\b| please\b| thanks\b| just\b|$)|settled? on|decided on|sold on|lock it|locked|final|done)\b|"
    r"\b(?:please|pls|plz)\b"
)
# The same for a change to what is in the cart: "drop the raita", "naan hata do". It never means "add".
_ALTERS = re.compile(
    rf"(?:^{_SOFT}(?:(?:the|that|this|it) )?|\b(?:{_WILL}|{_YOU_CAN}|please|pls|just|then) (?:just |please )?)"
    r"(?:remove|delete|drop|lose|scrap|cut|reduce|lower|increase|raise|bump|double|halve|empty|clear|keep|leave|"
    r"take (?:\w+ ){0,3}?(?:out|off|away)|get rid of|cancel|only|make|set|change)\b|"
    r"\b(?:hata|nikal|kam|khali|saaf|cancel|dugna|aadha|zyada|clear) ?(?:kar ?)?(?:do|de|dena|dijiye|dijie|lo)\b|"
    r"\b(?:one|two|three|ek|do|teen|\d+) (?:less|more|fewer|kam|aur)\b"
)
_HABIT = re.compile(
    r"\b(?:always|usually|often|sometimes|normally|every|each time|whenever|used to|before|never)\b"
)
_ADVICE = re.compile(rf"\b(?:should|shall|would|do|did|if) {_I}\b")  # "should I take the first?" asks Genie
_REFUSED = re.compile(
    rf"\b(?:don't|dont|do not|didn't|not|never|won't|wouldn't|no need to|without) (?:\w+ )?{_GIVE}\b"
)
# Hindi verbs carry the request in their ending: "daal do", "chahiye", "lunga".
_ASKS_HI = re.compile(
    r"\b(?:(?:kar|de|bhej|daal|dal|la|le|mangwa|manga|laga|rakh|add|order|final|bana|badal)(?:wa)? ?(?:do|de|dena|dijiye|dijiyega|dijie|"
    r"lo|lena|na)|karo|karna|chahiye|chaiye|chahie|chalega|chalegi|lunga|lungi|loonga|loongi|lenge|lete hain|leta hoon|leti hoon|"
    r"khaunga|khaungi|khilao|khila do|lao|dedo|kardo|bhejo|mangwao|mangao|mangana|mangwana)\b"
)
# Words that end a request: "chahiye tha" is told about the past, "nahi chahiye" turns down.
_UNDONE = re.compile(
    r"\b(?:nahi|nahin|mat|na) (?:\w+ )?(?:chahiye|karo|karna|dena|do)\b|\bchahiye (?:nahi|nahin|tha|thi)\b"
)
_LIKES = re.compile(
    r"\b(?:look|sound|seem|smell|appeal)(?:s|ed|ing)?\b(?! (?:for|at|up)\b)|"
    r"\b(?:i|we)(?:'m| am| are|'d| would)? (?:\w+ )?(?:like|love|fancy|enjoy|adore|prefer|fond|keen|interested)\b|"
    r"\b(?:tempting|interesting|tasty|yummy|delicious|lovely|gorgeous|mast|badhiya|mazedaar|zabardast|kamaal|not bad|favou?rite)$|"
    r"\b(?:acch?[aei]|achh?[aei]|mast|badhiya|sahi|theek|mazedaar|zabardast|kamaal|tasty|yummy) (?:lag\w*|hai|hain|tha|thi|the|rahega|rahegi|hoga|dikh\w*)\b|"
    r"\bpasand (?:hai|hain|aay\w*|aa\w*)\b|(?:\b(?:is|are)|'s) (?:\w+ )?(?:good|nice|great|lovely|cool|fine|tempting|interesting|not bad)\b"
)
# A sentence about the dish: "dal makhani is a classic", "dal makhani kitni achhi hoti hai". A dish that is asked
# for stands alone ("a dal makhani"), or with a verb that asks for it ("dal makhani khana hai").
_TELLS = re.compile(
    r"(?<!that )(?<!which )(?<!who )\b(?:is|are|was|were|isn't|has|had|tastes?|makes?|reminds?|beats?|goes)\b|"
    r"(?<!na )(?<!ni )(?<!mann )(?<!dil )(?<!mood )(?<!chahiye )\b(?:hai|hain|tha|thi|hot[aei]|lagt[aei])(?: (?:hai|hain|tha|thi|na|yaar|bhai))*$"
)
_CLAUSES = re.compile(r"[.,;:!?\n–—]+|\s-\s|\b(?:but|because|since|lekin|magar|kyunki)\b")


def clauses(text: str) -> list[str]:
    """The message, split where a new statement starts."""
    return [c for part in _CLAUSES.split(own_words(text).lower().replace("’", "'")) if (c := normalise(part))]


def polite(clause: str) -> bool:
    """A request put as a question: "could I have", "can you add"."""
    return bool(re.search(rf"\b(?:(?:can|could|may) {_I}|{_YOU_CAN})\b", clause))


def hedges(text: str) -> bool:
    """They haven't decided: "I might go with that", "shayad dusra", "tempted by the first"."""
    return any(_HEDGE.search(c) and not polite(c) for c in clauses(text))


def _wants(text: str, clause_asks: Callable[[str], bool]) -> bool:
    """A clause that asks: not hedged, not refused, not a habit, not a question for advice."""
    return any(
        clause_asks(c)
        and not (_HEDGE.search(c) and not polite(c))
        and not _HABIT.search(c)
        and not _REFUSED.search(c)
        and not _ADVICE.search(c)
        for c in clauses(text)
    )


def asks(text: str) -> bool:
    """There is a request in the words: at least one clause that wants something done, not hedged, not refused,
    and not a habit ("I order the second one every week")."""
    return _wants(text, lambda c: bool(_ASKS_EN.search(c) or _ASKS_HI.search(c) and not _UNDONE.search(c)))


def alters(text: str) -> bool:
    """A request to change what is in the cart already."""
    return _wants(text, lambda c: bool(_ALTERS.search(c)))


def praises(text: str) -> bool:
    return any(_LIKES.search(c) for c in clauses(text))


def tells(text: str, dishes: Iterable[str]) -> bool:
    """Every part that names the dish says something about it, and none just names it."""
    words = {w for d in dishes for w in normalise(d.lower()).split() if len(w) > 2}
    about = [c for c in clauses(text) if words & set(c.split())]
    return bool(about) and all(_TELLS.search(c) for c in about)


def only_talks(text: str, dishes: Iterable[str] = ()) -> bool:
    """They like it, wonder about it, lean towards it or remark on it (`dishes`), and ask for nothing."""
    return (praises(text) or hedges(text) or tells(text, dishes)) and not (asks(text) or alters(text))
