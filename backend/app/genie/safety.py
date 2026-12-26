"""Deterministic safety extraction: allergen exclusions the user states, found without a model.

Defence in depth beside the model's `allergens_mentioned`. Neither one enforces anything: the MCP
services do (profile allergens always, plus `exclude_allergens` for the session). This module only
decides which terms Genie must pass on, and when it has to ask instead.

Rules:
- It reads one thing: the user's own message. It takes no tool results or catalogue text, and words the
  user passes on ("their page says '…'") are never acted on, only asked about.
- It only tightens. A request to loosen ("nuts are fine", "allergy hata do") is reported, never applied:
  allergies change only in the signed-in profile.
- `merge` is a union: profile, earlier session restrictions, the model's terms and the rules' terms.
  Nothing in force is ever dropped.
- A restriction may be stated ("no peanuts", "allergic to milk"), or described: a reaction ("prawns give me
  hives") or a condition with a fixed meaning ("coeliac here"). A described one is reported as `inferred`,
  so Genie can say what it understood. Nothing here names or guesses at a medical condition.
- Uncertain wording about the user (hedges, concern, a conflict) adds the restriction and asks one question.
- Wording about someone else ("my son is allergic to nuts") or the past ("prawns gave me hives once") is
  only asked about. Until it is answered the terms are held (`hold`): left out of what Genie offers, but
  not recorded as a restriction. A past reaction the user still acts on ("ever since ... I stay away") is
  a present restriction.
- The food and the reaction may stand in two sentences ("Prawns and I have a history. One bite and my throat
  closes"). `_blamed` looks at the sentences beside a reaction that names no food. If one of them blames a
  food, it is avoided. If it only names one, the question is about that food.
- A strong reaction to food nobody can name ("something I ate gave me hives") asks which ingredient it was.
- `weigh` decides what a term reported only by the model is worth: see its docstring.

Output terms are words the server's allergen normaliser accepts: its seven canonical allergens, or an
extra name-matched term such as "fish". The server stays the only place that maps terms to dishes.
The patterns read Latin letters. A turn spells Devanagari in them first (`hindi.latin`). In any other script
only the model reads an allergy, and `weigh` keeps what it reports.
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal

from app.genie.evidence import PAST, about_other, imagined, only_for_me, read_message
from app.genie.whose import (
    for_another,
    for_somebody,
    is_one,
    mine,
    names_me,
    not_eating,
    subject,
    with_somebody,
)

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
# Foods that contain an allergen. They count only in a described reaction ("curd doesn't suit me"): "no paneer
# please" is about paneer, and its own name is what the server then matches.
_MADE_OF: dict[tuple[str, ...], tuple[str, ...]] = {
    ("dairy",): (
        "paneer", "cheese", "curd", "dahi", "yogurt", "yoghurt", "butter", "makhan", "ghee", "cream", "malai",
        "lassi", "khoya", "mawa", "chaas", "buttermilk", "raita", "ice cream", "whey",
    ),
    ("gluten",): (
        "bread", "breads", "roti", "rotis", "naan", "naans", "chapati", "chapatis", "pasta", "pav", "paratha",
        "parathas", "sooji", "suji", "rava", "semolina", "barley", "rye", "flour",
    ),
    ("soy",): ("soy sauce", "edamame", "miso"),
    ("egg",): ("omelette", "omelettes", "omelet", "mayo", "mayonnaise"),
    ("shellfish",): ("clams", "mussels", "oysters", "scallops"),
    ("peanut",): ("chikki", "satay"),
}  # fmt: skip
MADE_OF: dict[str, tuple[str, ...]] = {w: terms for terms, words in _MADE_OF.items() for w in words}
# Words that mean "this ingredient is out" by definition. Only the ingredient is used or repeated.
_CONDITION: dict[str, tuple[str, ...]] = {
    "coeliac": ("gluten",), "celiac": ("gluten",), "coeliacs": ("gluten",), "celiacs": ("gluten",),
    "vegan": ("dairy", "egg"), "vegans": ("dairy", "egg"),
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

_FOOD = (
    _B
    + "(?:"
    + "|".join(re.escape(w).replace(r"\ ", r"\s+") for w in sorted([*VOCAB, *MADE_OF], key=len, reverse=True))
    + ")"
    + _E
)
_FOODS = f"{_DET}{_FOOD}(?:{_CONJ}{_DET}{_FOOD})*"
_WHOM = r"(?:me|us|him|her|them|(?:my|his|her|our)\s+\w+)"
_BAD = (  # how a body reacts
    r"(?:sick|ill|hives|rash\w*|itch\w*|swell\w*|swollen|tingl\w*|numb\w*|"
    r"bloat\w*|nause\w*|queasy|vomit\w*|throw(?:ing)? up|"
    r"puk\w+|cramp\w*|wheez\w*|breath\w*|sneez\w*|headaches?|migraines?|diarrh\w*|loose motions?|reactions?|"
    r"react\w*|anaphyla\w*|hospital|emergency|unwell|break(?:ing)? out|gas|acidity|"
    r"heartburn|stomach[ -]?aches?|the er\b|icu|ambulance|faint\w*|collaps\w*|chok(?:e|ed|ing)|blotch\w*|welts|"  # noqa: E501
    r"blister\w*|pass(?:ed|ing)? out|puff\w*|"
    r"tummy|pain|aches?|trouble|terrible|awful|worse|suffer\w*|regret|runs?|flare\w*|clos\w+ up|tight\w*)"
)
_BAD_HI = (
    r"(?:dikkat|takleef|pareshani|problem|ulti\w*|khujli|sujan|soojan|dard|gas|acidity|kharab|bimar|beemar|"
    r"reaction|rash\w*|bigad\w*|phool\w*|allergy|jalan|chakkar|sooj\w*|suj\w*|sans|saans|daane|chakatte|behosh|"
    r"gal[ae]\s+(?:band|kharab|sooj\w*|suj\w*)|maro?d\w*|"
    r"hospital\s+(?:me\s+|mein\s+)?(?:jana|gaya|gayi|gaye|pahunch\w*|bharti|admit|le\s+jana))"
)
# Reactions strong enough to count although a few words stand between the food and them ("that cashew
# sweet gave me hives"). Milder words there are as often about the place ("terrible service").
_STRONG = (
    r"(?:hives|rash\w*|itch\w*|swell\w*|swollen|anaphyla\w*|hospital|emergency|the er|icu|ambulance|wheez\w*|"
    r"breath\w*|faint\w*|collaps\w*|chok(?:e|ed|ing)|blotch\w*|welts|blister\w*|pass(?:ed|ing)? out|puff\w*|"
    r"clos\w+\s+up|throat\s+\w*\s*(?:clos\w*|tight\w*|shut)|vomit\w*|throw(?:ing)? up|threw up)"
)
_NOT_EATEN = (  # words that turn the food into a place, a person or another matter
    r"(?!(?:and|but|or|is|was|are|which|that|place|shop|guy|man|van|delivery|order|queue|counter|stall|people|"
    r"hospital|not|never|didn't|doesn't)\b)"
)
_NEAR = rf"(?:\s+{_NOT_EATEN}[a-z']+){{0,3}}?"
_OFTEN = (
    r"(?:(?:always|usually|really|often|sometimes|just|only|still|tends? to|will|can|could|would|might|may|"
    r"both|all)\s+)*"
)
_DESCRIBED = [
    rf"{_B}(?:whenever|when|if|every\s+time|after|once)\s+(?:(?:i|we|he|she|they)\s+)?(?:eat|eats|have|has|drink|"
    rf"eating|having|drinking|touch)\s+(?P<list>{_FOODS})\s*,?\s+(?:[\w']+\s+){{0,4}}?{_BAD}{_E}",
    rf"(?P<list>{_FOODS})\s+{_OFTEN}(?:gives?|gave|giving|makes?|made|making|leaves?|left|sends?|sent|gets?|got|"
    rf"puts?|landed)\s+{_WHOM}\s+(?:[\w']+\s+){{0,4}}?{_BAD}",
    rf"(?P<list>{_FOODS})\s+{_OFTEN}(?:upsets?|irritates?|bothers?|triggers?|disagrees?\s+with|hurts?|kills?|"
    rf"messe?s?\s+(?:up|with)|aggravates?|wrecks?|causes?|(?:don't|dont|doesn't|doesnt|do\s+not|does\s+not|never)"
    rf"\s+(?:agrees?\s+with|suits?|sits?\s+(?:well|right)\s+with|(?:go|goes)\s+(?:down\s+)?well\s+with))\s+{_WHOM}",
    rf"{_B}{_BAD}{_E}\s+(?:[\w']+\s+){{0,4}}?(?:with|from|after|to|if|when|whenever|every\s+time|because\s+of|over)\s+"
    rf"(?:(?:i|we|he|she|they|you)\s+)?(?:(?:eat|eats|have|has|had|touch|drink|eating|having|drinking)\s+)?"
    rf"(?P<list>{_FOODS})",
    rf"(?P<list>{_FOODS})\s+(?:khane\s+|khaane\s+|peene\s+|kha\s+)?(?:se|ke|kar|khake|khaake|khakar)\s+"
    rf"(?:[\w']+\s+){{0,4}}?{_BAD_HI}{_E}(?!\s+{_NAHI})",
    rf"(?P<list>{_FOODS})\s+(?:[\w']+\s+){{0,3}}?(?:suit|hazam|digest|pach\w*|raas|sahan|bardasht)\s+(?:hi\s+)?{_NAHI}",
    rf"(?P<list>{_FOODS})\s+(?:[\w']+\s+)?{_NAHI}\s+(?:pach\w*|hazam)",
    rf"(?P<list>{_FOODS})\s+(?:and|aur|&)\s+(?:i|me|my\s+\w+)\s+(?:don't|dont|do\s+not|never)\s+"
    rf"(?:get\s+(?:along|on)|agree|mix)",
    rf"(?P<list>{_FOODS})\s+(?:and|aur|&)\s+(?:i|me|my\s+\w+)\s+(?:(?:are|were|have)\s+)?(?:(?:not|never|aren't|no\s+longer)\s+"
    rf"(?:(?:been|good|best|exactly|really)\s+)*friends|(?:sworn\s+|old\s+)?enemies)",
    rf"(?P<list>{_FOODS})\s+(?:is|are)\s+(?:(?:pure|like|basically|literally|absolute)\s+)*(?:poison|toxic|deadly|lethal|dangerous)"
    rf"(?:\s+(?:for|to)\s+{_WHOM})?",
    rf"(?P<list>{_FOODS})(?:\s+(?:wal[aei]|ki|ke|ka))?(?:\s+(?:cheez\w*|chiz\w*|products?|items?))?\s+se\s+(?:meri|mera|hamari)\s+"
    rf"(?:\w+\s+)?(?:{_NAHI}\s+(?:banti|jamti)|dushmani)",
    rf"{_B}(?:epi-?\s?pens?|auto-?\s?injectors?|antihistamines?)\s+(?:for|because\s+of|in\s+case\s+of)\s+"
    rf"(?P<list>{_FOODS})",
    rf"(?P<list>{_FOODS})\s+(?:kha\w*|pee\w*)\s+(?:hi|par|pe|ke\s+baad)\s+(?:[\w']+\s+){{0,4}}?{_BAD_HI}{_E}"
    rf"(?!\s+{_NAHI})",
    rf"{_B}(?:can't|cannot|cant|not\s+able\s+to|unable\s+to|struggle\s+to|have\s+trouble)\s+(?:digest\w*|"
    rf"tolerate|process|stomach|go\s+near)\s+(?P<list>{_FOODS})",
]
_DESCRIBED += [
    rf"(?:{_BAD}|{_BAD_HI})\s+(?:[\w']+\s+){{0,4}}?(?P<list>{_FOODS})(?:\s+[a-z']+){{0,2}}?\s+(?:khake|khaake|"
    rf"khakar|kha\s+(?:ke|kar)|kha+ne\s+(?:se|ke\s+baad))",
    rf"(?P<list>{_FOODS})\s+ne\s+(?:[\w']+\s+){{0,3}}?{_BAD_HI}{_E}",
    rf"(?P<list>{_FOODS}){_NEAR}\s+(?:(?:nearly|almost|once|really|also|always|has|had)\s+)*(?:gives?|gave|given|"
    rf"makes?|made|leaves?|left|sends?|sent|gets?|got|puts?|landed|lands?|caused?)\s+(?:{_WHOM}\s+)?"
    rf"(?:[\w']+\s+){{0,4}}?{_STRONG}{_E}",
    rf"{_B}(?:ate|had|tried|eaten|drank|tasted)\s+(?:{_NOT_EATEN}[a-z']+\s+){{0,3}}?(?P<list>{_FOODS}){_NEAR}\s*,?\s+"
    rf"(?:and|then)\s+(?:[\w']+\s+){{0,6}}?{_STRONG}{_E}",
    rf"{_B}{_STRONG}{_E}\s+(?:[\w']+\s+){{0,4}}?(?:if|when|whenever)\s+(?:there(?:'s| is)|(?:it|food|something)\s+has)"  # noqa: E501
    rf"\s+(?:even\s+|a\s+bit\s+of\s+|some\s+)*(?P<list>{_FOODS})",
    rf"(?P<list>{_FOODS})(?:\s+(?!nahi|nahin|aur\b)[a-z']+){{0,2}}?\s+(?:kha\w*|khay\w*|pi|piy[aei])\s+"
    rf"(?:(?:tha|thi|the|liya|li|lene)\s+)?(?:(?:toh|to|aur|phir|uske\s+baad|se|par|pe)\s+)*"
    rf"(?:[\w']+\s+){{0,4}}?{_BAD_HI}{_E}(?!\s+{_NAHI})",
]
# The past reaction still governs what the user eats.
_ONGOING = re.compile(
    r"\b(?:ever since|since then|since that|tab se|us din se|uske baad se)\b|"
    r"\b(?:i|we)(?:'ve)?\s+(?:(?:now|just|always|still|have|had|to|must|completely|totally|strictly)\s+)*"
    r"(?:stay(?:ed)?\s+(?:away|clear|off)|avoid(?:ed)?|keep\s+(?:away|off)|kept\s+(?:away|off)|steer(?:ed)?\s+clear|"
    r"never\s+(?:touch|eat|go\s+near)|(?:don't|dont|can't|cant|haven't|won't)\s+(?:touch\w*|go\s+near|eat|eaten|have)\s+"
    r"(?:it|them|that|those|any|the\s+stuff))\b|\b(?:door|dur)\s+(?:rehta|rehti|rahta|rahti)\b"
)
# The body reacting as it does each time ("my throat closes up"), not a state that may have any cause ("my
# throat is swollen, get me some soup").
_PART = (
    r"(?:(?:my|the|his|her|their|our)\s+(?:(?:whole|entire|upper|lower|left|right)\s+)?)?"
    r"(?:throat|tongue|lips?|face|eyes?|mouth|airways?|gal[ae]|hoth|chehra)"
)
_SWIFTLY = (
    r"(?:(?:just|always|really|literally|instantly|immediately|usually|then|will|would|can|totally)\s+)*"
)
_HAPPENS = (
    rf"(?:{_PART}\s+{_SWIFTLY}(?:clos(?:es?|ed|ing)|shuts?|swell(?:s|ed|ing)?|swollen|tighten(?:s|ed)?|itch(?:es|ed)?|"
    rf"puff(?:s|ed)?|balloon(?:s|ed)?|seiz(?:es?|ed)|constricts?|tingles?|blows? up|"
    rf"(?:gets?|got|goes?|went|becomes?|became|starts?|started|turns?|turned|feels?|felt)\s+(?:to\s+)?(?:\w+\s+)?"
    rf"(?:clos\w*|shut|swell\w*|swollen|tight\w*|itch\w*|puff\w*|numb|tingl\w*))|"
    rf"\b(?:i|he|she|they|we)\s+{_SWIFTLY}(?:can't|cannot|cant|couldn't|could not|can not|stop(?:s|ped)?|"
    rf"struggles? to)\s+breath\w*|"
    rf"\b(?:i|he|she|they|we)\s+{_SWIFTLY}(?:swell(?:s|ed)?(?:\s+up)?|breaks? out|broke out|"
    rf"c[oa]mes? (?:out|up) in|go(?:es)? into (?:shock|anaphyla\w*))|"
    rf"\b(?:i'm|im|i am|i|he|she|he's|she's)\s+{_SWIFTLY}"
    rf"(?:(?:end(?:s|ed)?\s+up|land(?:s|ed)?|be|straight|off)\s+)?(?:in|at|to)\s+(?:the\s+|a\s+)?(?:hospital|er|icu|a&e|emergency)\b|"
    rf"\b(?:hives|anaphyla\w*|epi-?\s?pens?)\b|"
    rf"gal[ae]\s+(?:\w+\s+)?(?:band|sooj\w*|suj\w*)|sa{{1,2}}ns\s+(?:\w+\s+){{0,2}}?(?:ruk\w*|phool\w*|band))"
)
_DENIED = re.compile(r"\b(?:no|not|never|without|don't|dont|didn't|doesn't)\s+(?:[\w']+\s+){0,3}$")
_HAPPENS_RE = re.compile(rf"{_B}{_HAPPENS}")
_EXPOSED = (  # "anything with cashews", "one bite of kaju", "if there's prawn in it"
    r"(?:(?:anything|something|food|foods|dish|dishes|things?|sweets?)\s+(?:with|containing|made\s+(?:with|of)|"
    r"that\s+has|having|cooked\s+in)|(?:(?:one|a|even|single|tiny|small|little|the)\s+)*(?:bite|bit|trace|hint|drop|"
    r"crumb|taste|touch|spoon|piece)s?\s+of|(?:if|when|whenever)\s+(?:there(?:'s|\s+is)|(?:it|food|a\s+dish)\s+has)|"
    r"thod[aei]\s+(?:sa|si|se)\s+bhi)"
)
_BODY_RE = re.compile(rf"{_B}(?:{_PART}|hives|anaphyla\w*){_E}")
_EXPOSED_RE = re.compile(rf"{_B}{_EXPOSED}{_E}")
_THEN_HAPPENS = r"\s*(?:,|=|-+>?|:)?\s*(?:(?:and|then|means?|equals?|matlab|aur|toh?|bas)\s+){0,2}"
_DESCRIBED += [
    rf"{_B}{_PART}\s+{_SWIFTLY}(?:clos\w+|shuts?|swell\w*|tighten\w*|itch\w*|puff\w*|balloon\w*)(?:\s+(?:up|shut))?\s+"
    rf"(?:with|from|after|if|when|whenever)\s+(?:(?:i|he|she)\s+(?:eat|eats|have|has|touch|touches)\s+)?"
    rf"(?P<list>{_FOODS})",
    # "anything with cashews and my throat closes up", "peanuts, my tongue swells" only after such an opening
    rf"{_B}(?:even\s+)?{_EXPOSED}\s+(?:even\s+)?(?P<list>{_FOODS})(?:\s+(?:in\s+it|at\s+all))?{_THEN_HAPPENS}{_HAPPENS}",
    rf"(?P<list>{_FOODS})\s*(?:=|->|\b(?:and|then|means?|equals?|matlab|aur)\b)\s*{_HAPPENS}",
    rf"(?P<list>{_FOODS})\s+{_OFTEN}(?:clos(?:es?|ed)|shuts?|swells?|tightens?|seals?)\s+(?:up\s+)?(?:my|his|her|their)\s+"
    rf"(?:throat|tongue|lips?|face|eyes?|mouth|airways?)",
]
_ATE = re.compile(
    r"\b(?:ate|eat|eaten|eating|had|meal|food|dish|lunch|dinner|snack|curry|restaurant|takeaway|kha\w*|khay\w*|"
    r"after (?:the|that|those|some|a|your)|sauce|used|made my|gave me|put me|landed me|sent me|left me)\b"
)
_REACTED = re.compile(
    r"\b(?:hives|rashes|(?:a|in|got|got a) rash(?! (?:decision|choice|move|order|guess))|anaphyla\w*|(?:my|the)\s+(?:throat|tongue|lips?|face|eyes?|mouth)\s+(?:\w+\s+){0,3}?"  # noqa: E501
    r"(?:swell\w*|swelled|swollen|clos\w*|tight\w*|itch\w*|puff\w*|shut|numb|tingl\w*)|couldn't breathe|could not breathe|"  # noqa: E501
    r"can't breathe|(?:landed|put|sent|got)\s+me\s+(?:in|into|to)\s+(?:the\s+|a\s+)?(?:hospital|er|icu|emergency\w*)|"  # noqa: E501
    r"(?:ended|wound)\s+up\s+in\s+(?:the\s+|a\s+)?(?:hospital|er|icu|emergency\w*)|"
    r"gal[ae]\s+(?:\w+\s+)?(?:band|sooj\w*|suj\w*)|saans\s+(?:\w+\s+){0,2}?(?:nahi|ruk\w*|phool\w*|band)|"
    r"(?:muh|munh|hoth|chehra|face)\s+(?:\w+\s+)?(?:sooj\w*|suj\w*)|"
    r"hospital\s+(?:me\s+|mein\s+)?(?:jana pada|pahunch\w*|bharti|admit))\b"
)
_MY_BODY = re.compile(
    r"\b(?:my (?:throat|face|lips?|tongue|eyes?|mouth)|(?:put|landed|sent|gave|left|got) me)\b"
)
# Two sentences, one story. The reaction refers to a food named beside it ("one bite", "every time", "they"),
# or that sentence speaks ill of the food; and nobody says that the cause is unknown.
_REFERS = re.compile(
    r"\b(?:bite|bites|taste|nibble|crumb|spoonful|mouthful|sip|trace|whiff|(?:tiny|little|single) (?:bit|piece)|"  # noqa: E501
    r"even a|it|they|them|those|these|(?:every|each|last) time|whenever|always|thod[aei] (?:sa|si|se)?|zara (?:sa|si)|"  # noqa: E501
    r"ek (?:bite|tukda|niwala)|(?:har|pichh?li) baar|inse|isse|usse|unse)\b"
)
_ILL_OF = re.compile(
    r"\b(?:nightmare|disaster|trouble|enem\w+|friends?|hates? me|bad news|no[- ]go|off the table|kryptonite|out to get me|"  # noqa: E501
    r"history|(?:can't|cannot|cant|don't|dont|won't|never) (?:do|have|eat|touch|go near)|(?:not|isn't|aren't) for me|"  # noqa: E501
    r"dushman\w*|(?:nahi|nahin) (?:banti|jamti|chalt[aei]|kha sakt[aei]))\b"
)
_WANTS = re.compile(
    r"\b(?:love|like|enjoy|crav\w*|want|wanted|get me|give me|bring|order\w*|add|show|looking for|chahiye|mangwa\w*|manga\w*|khana hai|"  # noqa: E501
    r"pasand|bhej\w*|dikha\w*|can i|could i|do you|is there|any)\b|\?\s*$"
)
_CAUSE = re.compile(  # "It was the peanuts, I'm sure": the sentence after
    r"^\W*(?:(?:and|so|well|i think|i'm sure|pretty sure|turns out|probably|maybe|shayad)\s+)*(?:(?:it|that|this)(?:'s| is| was)\b|"  # noqa: E501
    r"(?:because of|blame|thanks to|must be|must have been|it must)\b)|\b(?:culprit|to blame|ki wajah se|did it|does it|do that|does that)\b"  # noqa: E501
)
_NOBODY_KNOWS = re.compile(
    r"\b(?:something|anything|some (?:dish|food|sauce)|no idea|no clue|don't know|dont know|not sure (?:what|why)|"  # noqa: E501
    r"whatever|kuch|(?:pata|maloom) nahi)\b"
)


_FELT = re.compile(rf"\b(?:my|mera|meri|mere|mujhe|i|pet)\b.*?{_B}(?:{_BAD}|{_BAD_HI}){_E}")


def _blamed(parts: list[str], i: int) -> tuple[set[str], bool]:
    """The foods that the sentences beside reaction `i` name, and whether they are blamed for it."""

    def foods(text: str) -> set[str]:
        return {t for m in _FOOD_RE.finditer(text) for t in _made_of(m.group(0))}

    if _NOBODY_KNOWS.search(parts[i]):
        return set(), False
    after = parts[i + 1] if i + 1 < len(parts) else ""
    if foods(after) and _CAUSE.search(after) and not _NOBODY_KNOWS.search(after):
        return foods(after), not _HEDGE.search(after)
    before = next((p for p in reversed(parts[max(0, i - 2) : i]) if foods(p)), "")
    if before:
        if _ILL_OF.search(before):
            return foods(before), True
        if _REFERS.search(parts[i]):
            return foods(before), not _WANTS.search(before)
    return set(), False  # "get me paneer tikka. My throat closes up": nothing ties the two together


_LOOSEN = [
    rf"{_B}(?:nobody|no\s+one|none\s+of\s+us)\s+(?:[\w']+\s+){{0,3}}?(?:allergic|intolerant|sensitive)\s+(?:to|of)\s+"
    rf"(?P<list>{_LIST})",
    # "don't skip the egg", "can't live without cheese", "milk doesn't upset me", "no nut allergy"
    rf"{_B}(?:don't|dont|do\s+not|never|no\s+need\s+to|needn't)\s+(?:skip|exclude|leave\s+out|remove|hold|omit)\s+"
    rf"(?P<list>{_LIST})",
    rf"{_B}(?:can't|cannot|cant|won't|never)\s+(?:live|do|go|survive|eat)\s+without\s+(?P<list>{_LIST})",
    rf"(?P<list>{_LIST})\s+(?:never|(?:don't|dont|doesn't|doesnt|do\s+not|does\s+not))\s+(?:upset|bother|make|give|"
    rf"hurt|affect|cause|trigger)\w*",
    rf"{_B}(?:no|not\s+a|don't\s+have\s+(?:a|an|any)|have\s+no|nobody\s+\w+\s+has\s+an?)\s+(?P<list>{_LIST})\s+"
    rf"(?:allergy|allergies|intolerance)",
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
    rf"\b(?:allergic|(?:allergy|allergies)\s+(?:is|are)|allergy|allergies|intolerant|intolerance|sensitive)\s*(?:to|of|from|:|-)\s*(?P<any>{_LIST_ANY})",  # noqa: E501
]
_EXCLUDE = [
    # "main egg nahi khata", "meri beti moongphali nahi kha sakti", "mujhe doodh mana hai"
    rf"(?P<list>{_LIST})\s+(?:(?:bhi|bilkul|kabhi)\s+)*{_NAHI}\s+(?:(?:kha|khaa|pi|pee)\s+(?:sak|pa)\w+|"
    rf"(?:kha+|pi|pee)t[aei]){_E}",
    rf"(?P<list>{_LIST})\s+(?:(?:kh\w*na|pee?na|khane|peene|se|ke\s+liye|bilkul|bhi)\s+)*mana+\s+(?:hai|h|kiya|kar\w*){_E}",
    rf"\b(?:allergic|allergy|allergies|intolerant|intolerance)\s+(?:hai\s+|h\s+)?(?P<list>{_LIST})",
    rf"(?P<list>{_LIST})\s*-?\s*(?:se\s+|ka\s+|ki\s+|ke\s+|ko\s+)?(?:bhi\s+)?(?:allergy|allergies|allergic|intolerance|intolerant)",  # noqa: E501
    rf"\b(?:no|without|avoid|avoiding|skip|exclude|excluding|minus|zero|nothing with|nothing containing|free of|free from|hold the|keep away from|keep away|stay away from|stay off|steer clear of|leave out)\s+(?:anything\s+(?:with|containing|made with|that has)\s+)?(?P<list>{_LIST})",  # noqa: E501
    rf"\b(?:can't|cannot|can not|cant|don't|dont|do not|won't|wont|shouldn't|must not|mustn't|never|doesn't|does not|not\s+(?:supposed|allowed|meant)\s+to)\s+(?:eat|have|do|take|want|add|put|use|include|digest|tolerate|handle|consume|like)\s+(?P<list>{_LIST})",  # noqa: E501
    rf"(?P<list>{_LIST})\s*-?\s*free{_E}",
    rf"{_B}(?P<list>eggs?)less{_E}",
    rf"(?P<list>{_LIST})\s+(?:(?:wala|wali|wale|waala|waali|vala|bilkul|bhi)\s+)*(?:{_NAHI}|mat){_E}",
    rf"(?P<list>{_LIST})\s+(?:na|mat)\s+(?:daal|dal|daalna|dalna|daale|dale|dalo|daalo|dalein|daalein|ho|hona){_E}",  # noqa: E501
    rf"(?P<list>{_LIST})\s+(?:ke\s+)?bina{_E}",
    rf"\bbina\s+(?P<list>{_LIST})",
    rf"(?P<list>{_LIST})\s+se\s+(?:door|dur|parhez|parhej|bachna|bachke)",
    rf"(?P<list>{_LIST})\s+(?:is|are)\s+(?:not\s+(?:ok|okay|fine|allowed|good)|a\s+no|off[\s\-]limits|banned|forbidden){_E}",  # noqa: E501
]
_STATEMENTS = (
    0,
    1,
    2,
    3,
    5,
)  # of _EXCLUDE: about a person. The rest say what the food must be, whoever eats it.
_FREE_QUESTION = re.compile(  # "is it gluten free?" asks; "gluten free food?" is a request
    rf"{_B}(?:is|are|was)\s+(?:it|this|that|they|these|those|the\s+[a-z ]{{2,30}}?|your\s+[a-z ]{{2,30}}?)\s+"
    rf"(?P<list>{_TERM})\s*-?\s*free{_E}"
)
_PRESENCE = [  # a question about an ingredient: ask, do not add
    rf"\b(?:does|do|will|is there|are there)\s+(?:it|this|that|they|these|those|the\s+[a-z]+|any)?\s*(?:have|has|contain|contains|include|includes|come with)\s+(?:any\s+)?(?P<list>{_LIST})",  # noqa: E501
    rf"\b(?:isme|is me|ismein|ismein|usme|usmein|is mein)\s+(?:koi\s+)?(?P<list>{_LIST})\s+(?:hai|h|to nahi|nahi hai)",  # noqa: E501
    rf"(?P<list>{_LIST})\s+(?:hai|to nahi hai)\s+kya{_E}",
]
_HEDGE = re.compile(r"\b(?:maybe|might|may be|i think|not sure|shayad|possibly|probably)\b")
# These hedge an allergy only right beside it: "no nuts, a bit spicy" is not a hedge.
_WEAK_HEDGE = re.compile(
    r"\b(?:kind of|kinda|sort of|slightly|a bit|a little|thoda|thodi|mild|mildly)\b(?:\s+[\w']+){0,2}\s*$"
)
_CONCERN = re.compile(
    r"\b(?:careful|dhyan|sensitive|sensitivity|reaction|react|reacts|issue|issues|problem|problems|"
    r"trouble|dikkat|takleef|upset)\b"
)
_ALLERGY_WORD = re.compile(r"\b(?:allerg\w*|intoleran\w*)")
_NO_ALLERGY = re.compile(
    r"\b(?:no|not|never|zero|without|don't have|dont have|haven't|nobody|"
    r"koi)\b[^.;,]{0,25}\b(?:allerg\w*|intoleran\w*)"
    rf"|\b(?:allergy|allergies)\s+{_NAHI}\b"
)
_ONCE = re.compile(r"\b(?:was|were|used to be|had)\s+(?:\w+\s+){0,2}$")
_ONCE_AFTER = re.compile(r"^\s*(?:as a (?:kid|child|baby)|any\s?more|once|in childhood|when i was)\b")
_PRECEDING_EXCLUSION = re.compile(r"\b(?:no|without|avoid|avoiding|bina|skip)\s+$")
_SPLIT = re.compile(r"[.;!?\n]+|\s(?:but|however|lekin|magar|par|although|though|except|whereas)\s")
_CONTINUES = re.compile(r"^\s*(?:and|also|aur|plus|or|nor|bhi)\b")

_L = [re.compile(p) for p in _LOOSEN]
_D = [re.compile(p) for p in _DESCRIBED]
_CONDITION_RE = re.compile(rf"{_B}(?:{'|'.join(_CONDITION)}){_E}")
_FOOD_RE = re.compile(_FOOD)
_XA = [re.compile(p) for p in _EXCLUDE_ANY]
_X = [re.compile(p) for p in _EXCLUDE]
_P = [re.compile(p) for p in _PRESENCE]
_TERM_RE = re.compile(_TERM)
_REACTION_RE = re.compile(rf"{_B}(?:{_BAD}|{_BAD_HI}|{'|'.join(_CONDITION)}){_E}")
_CONJ_RE = re.compile(_CONJ)
_DET_RE = re.compile(r"^" + _DET)

_THEN = r"\b(?:gave|made|left|sent|got|landed|caused|ate|had|tried|drank|khay[aie]|khaa?ya|piya|gaya|gayi|diya|tha|thi)\b"  # noqa: E501

Clarify = Literal[
    "which_allergen", "confirm", "quoted", "conflict", "someone_else", "too_many", "unrecognised"
]


@dataclass(frozen=True)
class Finding:
    kind: Literal["exclude", "inferred", "loosen", "confirm", "question", "quoted", "which", "other"]
    terms: tuple[str, ...]
    evidence: str  # the user's own words that triggered it


@dataclass(frozen=True)
class SafetyScan:
    exclude: frozenset[str]
    loosen: frozenset[str]  # asked to remove: never applied
    ask: frozenset[str]  # terms to confirm with the user
    clarify: Clarify | None
    findings: tuple[Finding, ...]
    inferred: frozenset[str] = (
        frozenset()
    )  # the part of `exclude` that was described, not named as an allergy
    hold: frozenset[str] = frozenset()  # the part of `ask` to leave out of every offer until it is answered
    theirs: frozenset[str] = frozenset()  # of `hold` and `exclude`: about somebody else, so never saved
    nameless_theirs: bool = False  # the nameless reaction ("which ingredient?") is somebody else's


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
            "which_allergen": "Which ingredient should I avoid for you? If you're not sure, just say so.",
            "confirm": f"Just to be safe: should I avoid {names} in everything I suggest?",
            "someone_else": f"Should I avoid {names} in everything I suggest, for the person you mentioned?",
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


def foods_named(text: str) -> set[str]:
    """Server terms for every ingredient or food made of one in a phrase ("I think it was the prawns")."""
    return {t for m in _FOOD_RE.finditer(_normalise(text)) for t in _made_of(m.group(0))}


def scan(utterance: str) -> SafetyScan:  # noqa: C901, PLR0912 - one linear pass over clauses
    """Find the allergen restrictions stated in one user message. Takes only the user's text."""
    heard = read_message(utterance)
    text = _normalise(heard.own)
    company = with_somebody(heard.own)
    # A quotation that names an allergen is asked about; "the menu says the dal has butter" only if it warns.
    told = [_normalise(x) for x in heard.told]
    quoted = [*heard.quoted, *(x for x in told if _REACTS.search(x) or _OUT.search(x))]
    findings: list[Finding] = []
    exclude: set[str] = set()
    loosen: set[str] = set()
    ask: set[str] = set()
    inferred: set[str] = set()
    hold: set[str] = set()
    clarify: list[Clarify] = []
    previous_excluded = False
    theirs: set[str] = set()
    own: set[str] = set()
    requested: set[str] = set()  # "no nuts": what the food must be, whoever eats it
    nameless = nameless_own = previous_theirs = False
    known_theirs = 0

    def absent(at: int, after: str) -> bool:
        """Said at once that he, she or they eat nothing of this order."""
        return not_eating(after) or (at + 1 < len(parts) and not_eating(parts[at + 1]))

    def aside(m: re.Match[str]) -> Clarify | Literal["not_needed"] | None:
        """Why a statement is not about this user now: it is someone else's, or it is in the past."""
        before, after = segment[: m.end()], segment[m.end() :]
        if about_other(before) and only_for_me(text):
            return "not_needed"
        said = before + for_somebody(after)
        if "any" in m.groupdict():  # "allergic to sesame": the ingredient may be a word nobody knows
            said = segment[: m.start("any")] + "~"
        # "My wife is joining. Allergic to nuts.", "Dinner with Ravi. ...": nobody is named, but somebody was
        carried = not names_me(said) and (company or (at > 0 and about_other(parts[at - 1])))
        if carried or not _own(said):
            return "not_needed" if absent(at, after) else "someone_else"
        if imagined(before + after[:12]):
            return "confirm"
        if _ONGOING.search(text):
            return None
        near = work[max(0, m.start() - 25) : m.start()]
        if PAST.search(m.group(0)) or _ONCE.search(near) or _ONCE_AFTER.search(work[m.end() :]):
            return "confirm"
        return "confirm" if re.search(_THEN, m.group(0)) else None

    work, hedged = "", False
    seg_excluded: set[str] = set()

    def take(m: re.Match[str], known: set[str], *, described: bool = False, person: bool = True) -> None:
        nonlocal work, hedged
        why = aside(m) if person else None
        if why == "not_needed":  # the user says the food is not for that person
            findings.append(Finding("other", tuple(sorted(known)), m.group(0)))
        elif why is not None:
            hold.update(known)
            ask.update(known)
            clarify.append(why)
            who = subject(work[: m.start()]) if why == "someone_else" else ""
            theirs.update(known if why == "someone_else" else ())
            findings.append(Finding("other", tuple(sorted(known)), who + m.group(0)))
        else:
            seg_excluded.update(known)
            (own if person else requested).update(known)
            if described:
                inferred.update(known)
            hedged = hedged or bool(_WEAK_HEDGE.search(work[: m.start()]))
            kind = "inferred" if described else "exclude"
            findings.append(Finding(kind, tuple(sorted(known)), m.group(0)))  # type: ignore[arg-type]
        work = work[: m.start()] + " " * (m.end() - m.start()) + work[m.end() :]

    def spare(words: str) -> bool:
        """These words are about somebody else, who eats nothing of this order."""
        after = segment[segment.find(words) + len(words) :] if words in segment else ""
        return (about_other(words) and only_for_me(text)) or absent(at, after)

    def place(i: int, clause: str) -> None:
        """A reaction whose sentence names no food."""
        nonlocal nameless, nameless_own
        named, sure = _blamed(parts, i)
        other = not _own(clause) and not _MY_BODY.search(clause)
        if not other and not names_me(clause):  # "Ravi hates cashews. One bite and the lips swell up"
            other = any(foods_named(p) & named and not _own(p) for p in parts[max(0, i - 2) : i + 2])
        once = (PAST.search(parts[i]) or re.search(r"\bonce\b", parts[i])) and not _ONGOING.search(text)
        if other and spare(clause):
            findings.append(Finding("other", tuple(sorted(named)), clause))
        elif named and sure and not (other or once):
            seg_excluded.update(named)
            own.update(named)
            inferred.update(named)
            findings.append(Finding("inferred", tuple(sorted(named)), clause))
        elif named and named <= exclude and sure:
            findings.append(Finding("inferred", tuple(sorted(named)), clause))
        elif named:
            new = named - exclude
            hold.update(new)
            ask.update(new or named)
            clarify.append("someone_else" if other else "confirm")
            theirs.update(new if other else ())
            findings.append(Finding("confirm", tuple(sorted(named)), clause))
        else:
            nameless, nameless_own = nameless or other, nameless_own or not other
            clarify.append("which_allergen")
            findings.append(Finding("which", (), clause))

    parts = [p for p in _SPLIT.split(text) if p.strip()]
    for at, segment in enumerate(parts):
        work, hedged, seg_excluded = segment, False, set()
        previous_theirs, known_theirs = len(theirs) > known_theirs, len(theirs)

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

        for m in _FREE_QUESTION.finditer(work):
            known, _ = terms_for(m.group("list"))
            ask |= known
            clarify.append("confirm")
            findings.append(Finding("question", tuple(sorted(known)), m.group(0)))
            work = work[: m.start()] + " " * (m.end() - m.start()) + work[m.end() :]

        for m in _CONDITION_RE.finditer(work):
            known = set(_CONDITION[m.group(0)])
            if re.search(r"\b(?:not|isn't|no|non)\s+(?:a\s+|an\s+)?$", work[: m.start()]):
                loosen |= known
            else:  # "Ravi is vegan" is about a person, "something small and vegan" about the food
                diner = not m.group(0).startswith("vegan") or is_one(work[: m.start()], work[m.end() :])
                take(m, known, described=True, person=diner)

        for rx in _D:
            for m in rx.finditer(work):
                known = {t for f in _FOOD_RE.finditer(m.group("list")) for t in _made_of(f.group(0))}
                take(m, known, described=True)

        for rx in _XA:
            for m in rx.finditer(work):
                known, unknown = terms_for(m.group("any"))
                vague = {w for w in unknown if set(w.split()) & _VAGUE or not _EXTRA_OK.match(w)}
                extras = unknown - vague
                if vague and not (known or extras):
                    clarify.append("which_allergen")
                    findings.append(Finding("which", (), m.group(0)))
                    work = work[: m.start()] + " " * (m.end() - m.start()) + work[m.end() :]
                else:
                    take(m, known | extras)

        for i, rx in enumerate(_X):
            for m in rx.finditer(work):
                known, _ = terms_for(m.group("list"))
                take(m, known, person=i in _STATEMENTS)

        for rx in _P:
            for m in rx.finditer(work):
                known, _ = terms_for(m.group("list"))
                ask |= known
                clarify.append("confirm")
                findings.append(Finding("question", tuple(sorted(known)), m.group(0)))
                work = work[: m.start()] + " " * (m.end() - m.start()) + work[m.end() :]

        if _ALLERGY_WORD.search(work) and not _NO_ALLERGY.search(work):  # with no ingredient beside it
            ours = _own(_clause_with(_ALLERGY_WORD, segment))
            nameless, nameless_own = nameless or not ours, nameless_own or ours
        leftover = {t for m in _TERM_RE.finditer(work) for t in VOCAB[" ".join(m.group(0).split())]}
        if leftover and previous_excluded and _CONTINUES.match(segment):
            seg_excluded |= leftover  # "I'm allergic to nuts. And milk."
            own |= leftover
            findings.append(Finding("exclude", tuple(sorted(leftover)), segment.strip()))
        elif leftover and (
            (previous_theirs and _CONTINUES.match(segment)) or (_CONCERN.search(work) and not _own(segment))
        ):
            if spare(segment):
                findings.append(Finding("other", tuple(sorted(leftover)), segment.strip()))
            else:  # "Ravi has a problem with nuts"
                hold |= leftover
                ask |= leftover
                theirs |= leftover
                clarify.append("someone_else")
                findings.append(Finding("confirm", tuple(sorted(leftover)), segment.strip()))
        elif leftover and _CONCERN.search(work):
            seg_excluded |= leftover  # "careful with nuts": add, and ask
            ask |= leftover
            clarify.append("confirm")
            findings.append(Finding("confirm", tuple(sorted(leftover)), segment.strip()))
        if seg_excluded and (hedged or _HEDGE.search(segment)):
            ask |= seg_excluded  # "I might be allergic to nuts": add, and ask
            clarify.append("confirm")
        if (
            not (seg_excluded or loosen or hold)
            and _ALLERGY_WORD.search(work)
            and not _NO_ALLERGY.search(work)
        ):
            clause = _clause_with(_ALLERGY_WORD, segment)
            if _own(clause) or not spare(clause):
                clarify.append("which_allergen")  # "I have a food allergy"
            findings.append(Finding("which", (), clause))
        elif (
            not (seg_excluded or loosen or hold)
            and _REACTED.search(segment)
            and _ATE.search(text)
            and (not about_other(segment) or _MY_BODY.search(segment))
        ):
            place(at, _clause_with(_REACTED, segment))  # "something I ate here gave me hives"
        unread = _unread_warning(work, segment)
        if unread is not None:  # a reaction no rule above could place: never pass over it
            known, clause = unread
            other = not _own(clause)
            if other and absent(at, segment):
                findings.append(Finding("other", tuple(sorted(known)), clause))
            elif new := known - exclude - seg_excluded:
                hold |= new
                ask |= new
                clarify.append("someone_else" if other else "confirm")
                theirs |= new if other else set()
                findings.append(Finding("confirm", tuple(sorted(new)), clause))
            elif not known and not (seg_excluded or hold or "which_allergen" in clarify):
                place(at, clause)
        elif not (seg_excluded or hold or loosen) and _REFERS.search(segment) and _FELT.search(segment):
            # "Milk is a nightmare. One sip and my stomach cramps": too mild to ask about on its own
            named, sure = _blamed(parts, at)
            if named and sure and not named <= exclude:
                place(at, segment.strip())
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
    hold -= exclude
    if theirs or nameless or for_another(text):  # "no nuts please, my son is allergic"
        theirs |= requested
    theirs = (theirs & (hold | exclude)) - own
    order: list[Clarify] = ["which_allergen", "conflict", "someone_else", "confirm", "quoted"]
    chosen = next((c for c in order if c in clarify), None)
    return SafetyScan(
        frozenset(exclude), frozenset(loosen), frozenset(ask), chosen, tuple(findings),
        frozenset(inferred & exclude), frozenset(hold), frozenset(theirs),
        nameless and not nameless_own,
    )  # fmt: skip


def _unread_warning(work: str, segment: str) -> tuple[set[str], str] | None:
    """A reaction in the user's words that no pattern has taken (`work`: the segment with those blanked out):
    the ingredients named beside it, if any, and the clause. None: there is no such reaction."""
    m = _HAPPENS_RE.search(work)
    if m is None or _DENIED.search(work[: m.start()]):
        return None
    start = work.rfind(",", 0, m.start()) + 1
    end = work.find(",", m.end())
    clause = work[start : end if end >= 0 else len(work)]
    known = {t for f in _FOOD_RE.finditer(clause) for t in _made_of(f.group(0))}
    if not known and not (_BODY_RE.search(clause) or _EXPOSED_RE.search(segment)):
        return None  # "I'm at the hospital, get me some food": nothing eaten is blamed
    return known, segment[start : end if end >= 0 else len(segment)].strip()


def _own(words: str) -> bool:
    """The writer's own allergy, as far as these words say. "~": a food or a reaction, which name nobody."""
    return mine(_REACTION_RE.sub("~", _FOOD_RE.sub("~", words)))


def _clause_with(rx: re.Pattern[str], segment: str) -> str:
    """The comma-separated part that matches: the rest of the sentence may be the request itself."""
    return next((c for c in segment.split(",") if rx.search(c)), segment).strip()


def _made_of(food: str) -> tuple[str, ...]:
    food = " ".join(food.split())
    return VOCAB.get(food) or MADE_OF[food]


_REACTS = re.compile(rf"\b(?:allerg\w*|intoleran\w*)|{_B}{_BAD}{_E}|{_B}{_BAD_HI}{_E}|एलर्जी|एलर्जि|अलर्जी")
_OUT = re.compile(
    r"\b(?:no|not|don't|dont|can't|cant|cannot|won't|never|without|avoid\w*|free|skip|exclude|minus|stay|keep|"
    r"off|bina|nahi|nahin|mat|parhez|hata\w*)\b|नहीं|बिना|मत"
)
_LIKES = re.compile(
    r"\b(?:love|loves|like|likes|enjoy|crave|craving|extra|add|more|with|fan of|want|"
    r"favou?rite|pasand|chahiye)\b"
)


@dataclass(frozen=True)
class Weighed:
    accept: tuple[str, ...] = ()  # the model's own words, to be avoided from now on
    ask: tuple[str, ...] = ()  # server terms to ask about first; left out of every offer meanwhile
    drop: tuple[str, ...] = ()  # nothing in the message can mean this
    theirs: tuple[str, ...] = ()  # the part of `ask` that is about somebody else


def weigh(
    utterance: str,
    model_terms: Iterable[str],
    rules: SafetyScan,
    *,
    dishes: Iterable[str] = (),
    unexplained: Iterable[str] = (),
    in_force: Iterable[str] = (),
) -> Weighed:
    """What to do with allergens only the model reports. The word itself being absent proves nothing
    ("coeliac here"), so the question is whether anything in the message can mean it:

    - accept: the message describes a reaction or an allergy no rule explains, or excludes that very food;
    - ask: the ingredient is mentioned with no such sign, the sign is about someone else or the past, or the
      message holds words nobody has explained. An unneeded question costs less than a missed allergy;
    - drop: every word is accounted for (a dish, a limit, ordinary talk), or the user denies the allergy or
      asks for the ingredient. A term in force, or one the rules already took or asked about, is left as is.
    """
    residual = _normalise(read_message(utterance).own)
    for known in (*(f.evidence for f in rules.findings if f.kind not in ("quoted", "which")), *dishes):
        residual = residual.replace(_normalise(known), " . ")
    settled = set(in_force) | rules.exclude | rules.ask
    settled |= {t for f in rules.findings if f.kind == "other" for t in f.terms}
    rest = list(unexplained)
    accept: list[str] = []
    ask: set[str] = set()
    theirs: set[str] = set()
    drop: list[str] = []
    for raw in model_terms:
        terms, bad = _known_or_extra(raw)
        new = terms - settled - rules.loosen
        if bad or not terms or (terms & rules.loosen and not new):
            drop.append(raw)
            continue
        if not new:
            continue
        clauses = re.split(r"[.,;!?\n।]+|\s(?:but|lekin|magar)\s", residual)
        near = [c for c in clauses if _names(c, new, raw)]
        signs = [c for c in clauses if _REACTS.search(c) and not _NO_ALLERGY.search(c)]
        if signs:
            own = [c for c in signs if _own(c)]
            accept.append(raw) if any(not PAST.search(c) for c in own) else ask.update(new)
            theirs |= set() if own else new
        elif near:
            named = re.compile(rf"{_B}{re.escape(_normalise(raw).replace('_', ' '))}")
            about = [c for c in near if _own(named.sub("~", c))]
            if any(_OUT.search(c) for c in about) and _names(residual, set(), raw):
                accept.append(raw)
            elif any(_LIKES.search(c) and not _OUT.search(c) for c in near):
                drop.append(raw)
            else:
                ask.update(new)
                theirs |= set() if about else new
        elif rest:
            accept.append(raw) if "non-latin" in rest and _OUT.search(residual) else ask.update(new)
        else:
            drop.append(raw)
    return Weighed(tuple(accept), tuple(sorted(ask)), tuple(drop), tuple(sorted(theirs)))


def _names(clause: str, terms: set[str], raw: str) -> bool:
    """The clause mentions this ingredient: in the model's word, or any word that means or contains it."""
    if re.search(rf"{_B}{re.escape(_normalise(raw).replace('_', ' '))}s?{_E}", clause):
        return True
    return any(set(_made_of(m.group(0))) & terms for m in _FOOD_RE.finditer(clause))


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
