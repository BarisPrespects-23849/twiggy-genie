"""Whose allergy a sentence is about: the writer's own, or somebody else's.

Only an allergy of the writer is saved. So the writer has to be recognisable: "I", "my throat", "mujhe", or a
statement without anybody in it ("peanut allergy here", "cashews make me sick"). Any other subject ("Ravi",
"our labrador", "the guy next door") is somebody else or unclear. It is kept out of the order and asked about,
never saved. There is on purpose no list of names or animals: the next one would be missing from it.

Pure. `safety` hands over the words with every food and every reaction replaced by "~".
"""

import re

from app.genie.evidence import SELF, about_other

_BODY = (
    r"(?:throat|tongue|lips?|face|eyes?|mouth|airways?|stomach|tummy|gut|skin|body|system|chest|nose|belly|digestion|"
    r"gal[ae]|hoth|chehra|muh|munh|pet|saans|sans|tabiyat|dushmani|nahi|nahin|kabhi|bilkul|"
    r"allerg\w*|intoleran\w*|reactions?|problem|condition|doctor|epi-?\s?pens?|~)"
)
# The writer, or a part of them.
_ME = re.compile(
    rf"{SELF.pattern}|\biam\b|\b(?:mine|myself|mera|meri|mere|mujhse)\b(?!\s+(?!{_BODY}(?![a-z]))[a-z~])|"
    rf"\bmy\s+(?:(?:own|whole|entire|upper|lower|left|right|bad|severe|known)\s+)*{_BODY}(?![a-z])"
)
# Words that name nobody. A sentence made of nothing else is the writer's: who else would leave the "I" out?
_NOBODY = frozenset(re.findall(
    r"\S+",
    "a an the any some all every each this that these those there here it its even just only also too still again "
    "and or but so then plus nor both if when whenever once after before while because since as than "
    "of to from with without in on at by for over up down out off into per "
    "am are be been being was were do does did have had having get got getting go going gone goes gets has is isn't "
    "not no never none cannot cant can't can will won't would could should must may might don't dont doesn't didn't "
    "give gives gave giving make makes made making cause causes caused causing leave leaves left send sends sent put "
    "puts land lands landed trigger triggers upset upsets mean means equal equals start starts started turn turns "
    "feel feels felt become becomes became end ends ended happen happens happened stop stops come comes "
    "eat eats ate eaten eating taste tasted tasting touch touching tried trying drink drinking drank tolerate digest "
    "handle process sit sits suit suits agree agrees go near stomach known "
    "allergy allergies allergic allergen intolerant intolerance sensitive sensitivity condition issue issues problem "
    "problems medical history person free friends friend enemy enemies best good bad worst worse poison toxic deadly "
    "lethal dangerous fatal nightmare disaster trouble history kryptonite "
    "severe severely serious seriously strong strongly mild mildly slight slightly bit little lot very really quite "
    "super highly deathly badly terribly violently extremely totally completely always usually often sometimes "
    "immediately instantly literally basically actually unfortunately sadly honestly probably maybe perhaps possibly "
    "pure like kind sort one two single tiny small bite bites trace hint crumb sip spoon piece whiff amount amounts "
    "anything something everything things food foods dish dishes stuff products product nuts "
    "hi hey hello please pls plz note btw fyi ok okay well oh yes yeah remember careful sorry thanks thank you kindly "
    "time times minute minutes minutes hour hours second seconds today now later last night week "
    "throat tongue lip lips face eye eyes mouth airway airways stomach skin body chest er icu hospital reaction "
    "physically personally simply normally generally clearly obviously genuinely hardly barely "
    "add adding use using include want take taking consume like whole entire "
    "veg nonveg vegetarian jain eggetarian also here have "
    # Hinglish
    "se ko ka ke ki hai hain h ho hota hoti hote hua hui hue tha thi the jaata jaati jaate jata jati jate jaye jaaye "
    "gaya gayi gaye bhi hi toh to aur ya nahi nahin nai nhi mat na bahut bohot thoda thodi thode zyada kaafi sakta "
    "sakti sakte khane khaane kha khata khati khaya khayi khakar khake khaake kar karta karti karte peene pee pita "
    "piti baad par pe mein me ek do baar har jab kabhi lagta lagti lagte aati aata aate aa deta deti dete lekin wala "
    "wali wale cheez cheezein cheezen koi kuch ye yeh wo woh gala gale pet hoth chehra saans sans band dikkat takleef "
    "sa si ruk ruki rukta rukti uth uthta uthte pura puri poora poori muh munh jaan bilkul thode "
    "problem pareshani suit hazam digest pachta pachti sahan bardasht raas hone deni dena please bhai yaar matlab bas"
)
)  # fmt: skip
_THIRD = r"(?:is|isn't|has|gets|suffers|can't|cannot|cant|doesn't|doesnt|reacts|breaks|swells|vomits|faints|collapses|ko|ke|ki|ka)"
# Behind an "I", somebody new: "I told you Ravi gets ...", "I know they give Bruno ...", "... poison for my cat".
_NEW = [
    re.compile(rf"\b(?P<who>[a-z']+)\s*,?\s+(?:(?:just|always|really|also|never|\w+ly)\s+)*{_THIRD}\b"),
    re.compile(
        r"\b(?:gives?|gave|makes?|made|sends?|sent|puts?|landed|leaves?|left|kills?|upsets?|hurts?|bothers?)\s+"
        r"(?P<who>[a-z']+)\b"
    ),
    re.compile(
        r"\b(?P<who>his|her|their|our|the(?!\s+(?:one|only)\b)|hamar[aei]|uske|uski|unke)\s+(?!~)[a-z]+"
    ),
    re.compile(r"\b(?:my|mer[aei])\s+(?P<who>[a-z]+)"),
]
_SUBJECT = re.compile(  # "Ravi is", "mere dost ko": right before "allergic to ..."
    r"(?:\b(?:my|our|the|his|her|their|mer[aei]|hamar[aei])\s+(?:[a-z]+\s+)?)?\b[a-z']+\s+"
    r"(?:is|are|has|have|gets?|got|can't|cannot|ko|ke|ki)\s+(?:\w+ly\s+)?$"
)
_WITH_ME = re.compile(  # "me and Ravi are allergic"
    r"^\s+(?:and|aur|&)\s+(?:my\s+)?[a-z]+\s+(?:(?:both|dono)\s+)?(?:are|have|get|can't|cannot|both|don't|ko)\b"
)
_LEFT_OUT_SUBJECT = re.compile(
    r"^\s*(?:(?:and|but|just|always|really|also|never|\w+ly)\s+)*(?:is|isn't|has|gets|suffers|reacts|breaks|swells)\b"
)
_ONE_OF_US = re.compile(r"\b(?:one|some|two|most|half) of us\b|\bus\s+(?:is|has|gets)\b")
_HINDI, _MUJHE = re.compile(r"[\u0900-\u097f]"), re.compile(r"मुझ|मैं|हम")
_KO = re.compile(r"(?:^|\s)(?:को|के|का|की|उस\w*)(?=\s|$)")
_FOR = re.compile(r"^\s+(?:for|to)\s+(?:(?:my|our|his|her|their|the)\s+)?[a-z']+")
_ORDERED_FOR = re.compile(
    r"\bfor\s+(?:(?:my|our|the|his|her)\s+(?:\w+\s+(?=[a-z]+\s*(?:$|[.,;!?])))?)?(?P<who>[a-z']+)"
)
_OCCASION = frozenset(
    re.findall(
        r"\S+",
        "me myself us mine dinner lunch breakfast brunch supper snack snacks starters dessert today tonight now tomorrow "
        "one two three four five six a an the this that it order meal delivery everyone everybody all both sure real "
        "health reasons any some something anything under less more now good free",
    )
)
_BODY_WORD = re.compile(rf"^{_BODY}$")

# "He isn't eating", "not getting a crumb of this": said right behind the allergy, about he, she or they.
_NOT_EATING = re.compile(
    r"\b(?:(?:he|she|they)(?:'s|'re| is| are| will)?|wo|woh|vo|voh)\s+(?:\w+ly\s+|just\s+)?(?:"
    r"(?:not|isn't|aren't|won't(?:\s+be)?|doesn't|don't|will\s+not(?:\s+be)?)\s+(?:be\s+)?(?:\w+ly\s+|even\s+)?"
    r"(?:eat(?:ing)?|hav(?:e|ing)|gett?(?:ing)?|touch(?:ing)?|shar(?:e|ing)|join(?:ing)?|here)"
    r"|(?:nahi|nahin)\s+kha\s*(?:rah[aei]|yeg[aei]|eg[aei]|)(?:\s+(?:hai|hain))?)"
    r"(?:\s+(?:(?:a|any|one)\s+(?:crumb|bite|bit|piece|taste)|any(?:thing)?|it|this|that|us|me|of|from|with|"
    r"tonight|today|here|now|at\s+all|dinner|lunch|food|order|the))*\s*(?=$|[.,;!?]|\b(?:and|so|aur)\b)|"
    r"\b(?:he|she|they)\b(?:(?!\bi\b|\bwe\b).)*\bnot\s+(?:\w+ly\s+|even\s+)?(?:getting|having|touching)\s+(?:a|any|one)\s+"
    r"(?:single\s+)?(?:crumb|bite|bit|piece|taste)\b"
)


def mine(words: str) -> bool:
    """The writer's own allergy: they name themselves last, or nobody is named at all."""
    if about_other(words) or _ONE_OF_US.search(words):
        return False
    if _HINDI.search(words):  # "मुझे मूंगफली से एलर्जी है"; without "को" nobody is named
        return bool(_MUJHE.search(words)) or not _KO.search(words)
    last = max(_ME.finditer(words), key=lambda m: m.start(), default=None)
    if last is None:
        clause = re.split(r"[,:()]", words.rstrip(" ,:()"))[-1]
        if _LEFT_OUT_SUBJECT.search(clause):
            return False  # "Bruno is here, gets sick from ~"
        return all(w.strip("'") in _NOBODY for w in re.findall(r"[a-z']+", clause))
    rest = words[last.end() :]
    if re.fullmatch(r"i|me|myself|main|mai", last.group(0)) and _WITH_ME.search(rest):
        return True
    return not any(_somebody(m["who"]) for rx in _NEW for m in rx.finditer(rest))


def names_me(words: str) -> bool:
    return bool(_ME.search(words))


def subject(before: str) -> str:
    """The words that name whose allergy it is, right in front of the statement."""
    m = _SUBJECT.search(before)
    return m.group(0) if m else ""


def is_one(before: str, after: str) -> bool:
    """ "Ravi is vegan", "meri behen vegan hai": the word describes a person."""
    link = r"(?:\b(?:am|is|are|be|turned|went|gone)|'(?:s|m|re))\s+(?:\w+\s+)?$"
    return about_other(before) or bool(
        re.search(link, before) or re.match(r"\s+(?:hai|hain|hoon|hu|hun)\b", after)
    )


def for_another(text: str) -> bool:
    """The food is ordered for somebody: "two dosas with no egg for my son", "no nuts for Ravi"."""
    return any(m["who"] not in _OCCASION for m in _ORDERED_FOR.finditer(text))


def with_somebody(message: str) -> bool:
    """ "Dinner with Ravi": a name, which only its capital tells from other words."""
    return bool(re.search(r"\b[Ww]ith [A-Z][a-z]+", message))


def _somebody(word: str) -> bool:
    return not (word in _NOBODY and word not in ("the",)) and not _BODY_WORD.search(word)


def for_somebody(after: str) -> str:
    """ "... for my cat": who the words right behind a statement say it is for, or nothing."""
    m = _FOR.search(after)
    return m.group(0) if m else ""


def not_eating(text: str) -> bool:
    """He, she or they get nothing of this order. Doubtful words ("not much") don't count."""
    return bool(_NOT_EATING.search(text))
