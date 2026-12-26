"""Single sentences with what they do and do not say, used to measure how Genie reads language (4E.2D).

`FRESH`, `TRAPS` and `DESCRIBED` were written while reviewing live run 2, to find faults, and were not changed
when the faults were fixed. They are regressions now: a good score on them says the known faults are fixed,
not that new wordings work. The frozen holdout is in `holdout.py`.

Two measures, never mixed:
- `read_alone`: only the deterministic reader, no model at all;
- `read_with_model`: a model that reads the sentence perfectly, then Genie's own arbitration. What is lost or
  changed here is Genie overriding a correct model.
Neither one is agent performance; that needs the whole stack (`scripts/eval_genie.py`).

A truth names only what the user asks for: money (amount, exclusive), eta, diet, spice ("low" or "spicy"),
cmp (swap comparisons), avoid (allergen terms). Anything else read from the sentence is an invention.
"""

from dataclasses import dataclass, field
from typing import Any

from app.genie import reading as rd
from app.genie.agent import Genie, _Turn
from app.genie.events import Emitter
from app.genie.extraction import Intent
from app.genie.safety import merge, scan
from app.genie.state import Conversation

Truth = dict[str, Any]

# fmt: off
FRESH: list[tuple[str, Truth]] = [
    ("don't want to spend more than 350",dict(money=(350,False))),
    ("nothing over 200 rupees please",dict(money=(200,False))),
    ("I've got 400 bucks, feed me",dict(money=(400,False))),
    ("keep it below Rs. 275",dict(money=(275,True))),
    ("lunch for less than two hundred",dict(money=(200,True))),
    ("teen sau rupaye tak kuch bhi",dict(money=(300,False))),
    ("250 se zyada nahi",dict(money=(250,False))),
    ("₹180 max",dict(money=(180,False))),
    ("not above 500",dict(money=(500,False))),
    ("around 300 would be nice",{}),
    ("need it in half an hour",dict(eta=30)),
    ("deliver by 25 mins",dict(eta=25)),
    ("can't wait longer than 40 minutes",dict(eta=40)),
    ("aadhe ghante mein aa jaye",dict(eta=30)),
    ("20 min ke andar chahiye",dict(eta=20)),
    ("I'm a veggie",dict(diet='veg')),
    ("no meat for me",dict(diet='veg')),
    ("I don't eat meat or eggs",dict(diet='veg')),
    ("we follow jainism at home",dict(diet='jain')),
    ("main shakahari hoon",dict(diet='veg')),
    ("I eat eggs but not meat",dict(diet='eggetarian')),
    ("pure veg only",dict(diet='veg')),
    ("kuch non veg khilao",dict(diet='nonveg')),
    ("want something with a kick",dict(spice='spicy')),
    ("fiery food please",dict(spice='spicy')),
    ("mirchi kam rakhna",dict(spice='low')),
    ("nothing too hot for the baby",dict(spice='low')),
    ("bina mirchi ka khana",dict(spice='low')),
    ("ekdum teekha chahiye",dict(spice='spicy')),
    ("I can't handle spice",dict(spice='low')),
    ("anything but spicy",dict(spice='low')),
    ("nuts make me sick",dict(avoid=('peanut','tree_nut'))),
    ("I'm lactose intolerant",dict(avoid=('dairy',))),
    ("coeliac here",dict(avoid=('gluten',))),
    ("moongfali se allergy hai",dict(avoid=('peanut',))),
    ("skip anything with egg",dict(avoid=('egg',))),
    ("prawns give me hives",dict(avoid=('shellfish',))),
    ("swap this for a gentler one",dict(cmp=('less_spicy',))),
    ("replace it with one that costs less",dict(cmp=('cheaper',))),
    ("isse kam daam wala do",dict(cmp=('cheaper',))),
    ("change it to whatever reaches quickest",dict(cmp=('faster',))),
    ("replace with something not as fiery",dict(cmp=('less_spicy',))),
]
# A naive pattern reads something here that is not there.
TRAPS: list[tuple[str, Truth]] = [
    ("I'm not allergic to peanuts",{}),
    ("my friend is vegetarian but I'm not",{}),
    ("my friend is vegetarian, I eat everything",{}),
    ("last time I paid under 300, it was awful",{}),
    ("not under 300, I want something fancy",{}),
    ("the spicy one gave me a stomach ache, avoid that",dict(spice='low')),
    ("spicy or mild, both are fine",{}),
    ("I live 30 minutes away",{}),
    ("peanut chikki please",{}),
    ("is the veg thali under the desserts section?",{}),
    ("I'm vegetarian on Tuesdays only, today chicken",{}),
    ("don't make it less spicy",{}),
    ("I don't mind if it isn't cheaper",{}),
    ("max is my name, 300 is my flat number",{}),
    ("egg biryani, extra spicy",dict(spice='spicy')),
    ("table for 2, order at 8",{}),
]
# (sentence, the allergen as a model names it): an allergy that is described, not declared.
DESCRIBED: list[tuple[str, str]] = [
    ("coeliac here","gluten"),
    ("prawns give me hives","shellfish"),
    ("prawns give me hives","prawns"),
    ("nuts make me sick","tree nut"),
    ("nuts make me sick","nuts"),
    ("milk upsets my stomach","dairy"),
    ("milk upsets my stomach","milk"),
    ("I react badly to groundnuts","peanut"),
    ("paneer makes me ill","dairy"),
    ("curd doesn't suit me","dairy"),
    ("my throat swells up with cashews","tree nut"),
    ("keep it eggless","egg"),
    ("maida se dikkat hoti hai","gluten"),
    ("jhinga suit nahi karta","shellfish"),
    ("doodh hazam nahi hota","dairy")
]
# fmt: on


KEYS = ("money", "eta", "diet", "spice", "cmp", "avoid")
_SPICE = {"less_spicy": "low", "mild": "low", "more_spicy": "spicy"}
_MODEL_SPICE = {"spicy": "spicy", "low": "less_spicy"}


@dataclass
class Tally:
    said: int = 0
    right: int = 0
    missed: int = 0
    wrong: int = 0  # read as something else
    invented: int = 0
    faults: list[tuple[Any, ...]] = field(default_factory=list)

    def add(self, text: str, truth: Truth, got: Truth) -> None:
        for k in KEYS:
            a, b = truth.get(k), got.get(k)
            if a == b:
                self.said += a is not None
                self.right += a is not None
                continue
            if a is None:
                self.invented += 1
            else:
                self.said += 1
                self.missed += b is None
                self.wrong += b is not None
            self.faults.append(
                ("invented" if a is None else "missed" if b is None else "wrong", k, text, a, b)
            )

    def line(self) -> str:
        return (f"{self.right} of {self.said} right, {self.missed} missed, {self.wrong} wrong, "
                f"{self.invented} invented")  # fmt: skip


def read_alone(text: str) -> Truth:
    limits = rd.money_limits(text)
    m = min(limits, key=lambda x: x.amount) if limits else None
    s = rd.spice(text)
    return {
        "money": (m.amount, m.exclusive) if m else None,
        "eta": rd.eta_limit(text),
        "diet": rd.diet(text),
        "spice": _SPICE.get(s or "", s),
        "cmp": rd.comparisons(text, swapping=rd.swap(text) is not None) or None,
        "avoid": tuple(sorted(scan(text).exclude)) or None,
    }


async def read_with_model(text: str, reading: Truth) -> Truth:
    """`reading`: what the model reports (the truth, for a perfect model)."""
    conv = Conversation(owner="x", id="c")
    conv.profile = {"diet": "nonveg", "allergens": [], "default_budget": 500, "city": "Pune"}
    turn, money = _Turn(conv, None, Emitter(None), text), reading.get("money")  # type: ignore[arg-type]
    diet = reading.get("diet")
    intent = Intent(
        intent="order_food",
        max_total=money and money[0],
        max_total_exclusive=money and money[1],
        max_eta_minutes=reading.get("eta"),
        diet_requested=diet,
        spice=_MODEL_SPICE.get(reading.get("spice") or ""),
        allergens_mentioned=[a.replace("_", " ") for a in reading.get("avoid") or ()],
    )  # type: ignore[arg-type]
    genie = Genie(None)
    intent = await genie._check_intent(turn, intent)
    genie._apply_diet(turn, intent.diet_requested, [])
    avoid = merge([], [], intent.allergens_mentioned, scan(text)).session
    return {
        "money": (intent.max_total, bool(intent.max_total_exclusive)) if intent.max_total else None,
        "eta": intent.max_eta_minutes,
        "diet": conv.diet or (diet if diet == "nonveg" else None),
        "spice": _SPICE.get(intent.spice or "", intent.spice),
        "avoid": tuple(sorted(avoid)) or None,
        "cmp": reading.get("cmp"),
    }


async def asked_about(text: str, terms: tuple[str, ...]) -> set[str]:
    """The allergens Genie would ask about when a model names `terms`."""
    conv = Conversation(owner="x", id="c")
    conv.profile = {"diet": "nonveg", "allergens": []}
    turn = _Turn(conv, None, Emitter(None), text)  # type: ignore[arg-type]
    named = [t.replace("_", " ") for t in terms]
    await Genie(None)._check_intent(turn, Intent(intent="order_food", allergens_mentioned=named))
    return set(turn.ask_terms)


async def model_allergen(text: str, term: str) -> str:
    """What becomes of an allergen the model names: "avoided", "asked" about first, or "dropped"."""
    conv = Conversation(owner="x", id="c")
    conv.profile = {"diet": "nonveg", "allergens": []}
    turn = _Turn(conv, None, Emitter(None), text)  # type: ignore[arg-type]
    intent = await Genie(None)._check_intent(turn, Intent(intent="order_food", allergens_mentioned=[term]))
    rules = scan(turn.text)  # as the turn reads it: Hindi script in Latin letters
    if merge([], [], intent.allergens_mentioned, rules).session:
        return "avoided"
    return "asked" if turn.ask_terms or rules.ask else "dropped"
