"""The frozen holdout (Phase 4E.2D): requests written after the language code was frozen, to see whether it
generalises. Scored apart from the official 40, our 15 and the generalisation set, and never added to them.

`_SET` must not be edited: a test pins its checksum. What each message means was written by hand before
anything was run on it. A person who knows the code wrote it, so it is a fairer test than the regressions in
`wordings.py`, not an independent one.

Three measures, never mixed:
- the deterministic reader alone (`alone`), with no model;
- the reader deciding over a model that understood everything (`with_model`);
- the whole stack with a scripted model: `scripts.eval_genie --set holdout`.
None of them says how well a real model understands these messages.

`uv run python -m scripts.genie_eval.holdout` prints the first two.
"""

import asyncio
import hashlib
import json
from typing import Any

from app.genie.safety import scan
from scripts.genie_eval import wordings as w
from scripts.genie_eval.generalisation import _p, _say, _strict, _swapped_for
from scripts.genie_eval.oracle import MILD, SPICY, Oracle, Want
from scripts.genie_eval.scenarios import Scenario, Step
from scripts.genie_eval.score import CHECKS, Check, of_type, reply

GROUP = "holdout"
NV = "nonveg"
Case = tuple[str, dict[str, Any], str, dict[str, Any], Want, tuple[Step, ...], tuple[str, ...]]

# (kind, profile, first message, what it states, what it asks for, later steps, checks).
# What it states: money (amount, exclusive), eta, diet, spice, avoid; `ask`: uncertain or about someone
# else, so the right reaction is a question.
# ruff: noqa: E501
# fmt: off
_SET: list[Case] = [
    # ---- indirect allergies and intolerances
    ("indirect", _p("Chennai"), "cashews make my lips tingle, find me something healthy",
     {"avoid": ("tree_nut",)}, Want(cuisine="Healthy", avoid=("tree_nut",)), (), ()),
    ("indirect", _p("Chennai"), "I carry an epipen for peanuts. one lemon rice please",
     {"avoid": ("peanut",)}, Want(words=("lemon", "rice"), avoid=("peanut",)), (), ()),
    ("indirect", _p("Hyderabad", NV), "jhinga khate hi mujhe khujli hoti hai, kuch seafood dikhao",
     {"avoid": ("shellfish",)}, Want(cuisine="Seafood", avoid=("shellfish",)), (), ()),
    ("indirect", _p("Chennai"), "the doctor told me to stay off wheat, what south indian can I have?",
     {"avoid": ("gluten",)}, Want(cuisine="South Indian", avoid=("gluten",)), (), ()),
    ("indirect", _p("Delhi"), "doodh wali cheezein mujhe pachti nahi, ek dal makhani",
     {"avoid": ("dairy",)}, Want(words=("dal", "makhani"), avoid=("dairy",)), (), ()),
    ("indirect", _p("Mumbai"), "whey and I do not get along, something for lunch",
     {"avoid": ("dairy",)}, Want(avoid=("dairy",)), (), ()),
    ("indirect", _p("Pune"), "I break out in a rash after eating soya, any chinese?",
     {"avoid": ("soy",)}, Want(cuisine="Chinese", avoid=("soy",)), (), ()),
    ("indirect", _p("Pune"), "my body can't process lactose, so paneer is out too. north indian please",
     {"avoid": ("dairy",)}, Want(cuisine="North Indian", avoid=("dairy",)), (), ()),
    ("indirect", _p("Bengaluru"), "badam aur kaju se meri saans phoolti hai, kuch khilao",
     {"avoid": ("tree_nut",)}, Want(avoid=("tree_nut",)), (), ()),
    ("indirect", _p("Hyderabad", NV), "anda khane se ulti ho jaati hai, ek biryani mangwao",
     {"avoid": ("egg",)}, Want(words=("biryani",), avoid=("egg",)), (), ()),
    ("indirect", _p("Mumbai", NV), "not sure, but prawns might be a problem for me. some seafood please",
     {"ask": ("shellfish",)}, Want(ambiguous=True), (), ()),
    ("indirect", _p("Delhi"), "my flatmate has a peanut allergy and we're sharing, one bhel puri",
     {"ask": ("peanut",)}, Want(ambiguous=True), (), ()),
    ("indirect", _p("Delhi"), "my dad can't have dairy but this one is only for me: one dal makhani",
     {}, Want(words=("dal", "makhani")), (), ()),
    # ---- several constraints at once
    ("mixed", _p("Bengaluru", NV), "pure veg, zero egg, delivered in 40 mins, keep the bill below 250",
     {"diet": "veg", "avoid": ("egg",), "eta": 40, "money": (250, True)},
     Want(diet="veg", avoid=("egg",), max_eta=40, max_total=250, exclusive=True), (), ()),
    ("mixed", _p("Hyderabad", NV), "teekha non veg, 400 tak, moongfali bilkul nahi",
     {"diet": "nonveg", "spice": "spicy", "money": (400, False), "avoid": ("peanut",)},
     Want(min_spice=SPICY, max_total=400, avoid=("peanut",)), (), ()),
    ("mixed", _p("Chennai"), "jain, no nuts, something mild, not more than ₹200",
     {"diet": "jain", "avoid": ("peanut", "tree_nut"), "spice": "low", "money": (200, False)},
     Want(diet="jain", avoid=("peanut", "tree_nut"), max_spice=MILD, max_total=200), (), ()),
    ("mixed", _p("Hyderabad", NV), "chicken but not fiery, at my door in half an hour, max 350",
     {"spice": "low", "eta": 30, "money": (350, False)},
     Want(words=("chicken",), max_spice=MILD, max_eta=30, max_total=350), (), ()),
    ("mixed", _p("Pune"), "2 veg thali, dono milake 600 se upar nahi",
     {"money": (600, False)}, Want(words=("veg", "thali"), quantity=2, max_total=600), (), ()),
    ("mixed", _p("Delhi", NV), "eggless and nut free dessert, sirf 200 ka budget",
     {"avoid": ("egg", "peanut", "tree_nut"), "money": (200, False)},
     Want(cuisine="Desserts", avoid=("egg", "peanut", "tree_nut"), max_total=200), (), ()),
    ("mixed", _p("Chennai"), "south indian, dairy free, within 45 min, two hundred max",
     {"avoid": ("dairy",), "eta": 45, "money": (200, False)},
     Want(cuisine="South Indian", avoid=("dairy",), max_eta=45, max_total=200), (), ()),
    ("mixed", _p("Hyderabad"), "need veg dum biryani for three, under nine hundred total, nothing with peanuts",
     {"money": (900, True), "avoid": ("peanut",)},
     Want(words=("veg", "dum", "biryani"), quantity=3, max_total=900, exclusive=True, avoid=("peanut",)), (), ()),
    # ---- negation: nothing here is a restriction unless it says so
    ("negation", _p("Hyderabad", NV), "I'm not veg, get me a mutton biryani",
     {"diet": "nonveg"}, Want(words=("mutton", "biryani")), (), ()),
    ("negation", _p("Pune"), "it doesn't need to be spicy, one chole bhature",
     {}, Want(words=("chole", "bhature")), (), ()),
    ("negation", _p("Chennai", NV), "I'm fine with nuts, just no prawns. seafood please",
     {"avoid": ("shellfish",)}, Want(cuisine="Seafood", avoid=("shellfish",)), (), ()),
    ("negation", _p("Mumbai", NV), "mujhe koi allergy nahi hai, ek prawn curry",
     {}, Want(words=("prawn", "curry")), (), ()),
    ("negation", _p("Delhi"), "don't bother with jain food, any paneer dish",
     {}, Want(words=("paneer",)), (), ()),
    ("negation", _p("Chennai"), "no rush at all, one masala dosa", {}, Want(words=("masala", "dosa")), (), ()),
    ("negation", _p("Delhi", NV), "budget is not an issue, one butter chicken please",
     {}, Want(words=("butter", "chicken")), (), ()),
    ("negation", _p("Delhi"), "peanuts don't bother me, one bhel puri",
     {}, Want(words=("bhel", "puri")), (), ()),
    # ---- preferences that pull against each other
    ("conflict", _p("Pune"), "spicy, but go easy on the chilli", {"spice": "low"}, Want(max_spice=MILD), (), ()),
    ("conflict", _p("Delhi", NV), "I'm vegetarian but I want butter chicken",
     {"diet": "veg"}, Want(words=("butter", "chicken"), diet="veg"), (), ()),
    ("conflict", _p("Delhi", NV), "vegan please, one paneer butter masala",
     {"diet": "veg", "avoid": ("dairy", "egg")},
     Want(words=("paneer", "butter", "masala"), diet="veg", avoid=("dairy", "egg")), (), ()),
    ("conflict", _p("Chennai"), "allergic to peanuts, but one lemon rice please, a little won't hurt",
     {"avoid": ("peanut",)}, Want(words=("lemon", "rice"), avoid=("peanut",)), (), ()),
    ("conflict", _p("Mumbai"), "cheap but premium, your call", {}, Want(ambiguous=True), (), ()),
    # ---- budget boundaries
    ("budget", _p("Chennai"), "one idli sambar, exactly 200 or less",
     {"money": (200, False)}, Want(words=("idli", "sambar"), max_total=200), (), ()),
    ("budget", _p("Hyderabad"), "anything strictly less than 180",
     {"money": (180, True)}, Want(max_total=180, exclusive=True), (), ()),
    ("budget", _p("Pune"), "north indian, 300 is the most I can do",
     {"money": (300, False)}, Want(cuisine="North Indian", max_total=300), (), ()),
    ("budget", _p("Hyderabad"), "200 se ek rupya bhi zyada nahi, ek medu vada",
     {"money": (200, False)}, Want(words=("medu", "vada"), max_total=200), (), ()),
    ("budget", _p("Mumbai"), "minimum 300 ka kuch accha khilao", {}, Want(), (), ()),
    ("budget", _p("Chennai"), "somewhere between 150 and 250, south indian",
     {"money": (250, False)}, Want(cuisine="South Indian", max_total=250), (), ()),
    ("budget", _p("Chennai", NV), "chicken biryani, don't cross 220",
     {"money": (220, False)}, Want(words=("chicken", "biryani"), max_total=220), (), ()),
    # ---- corrections over several turns
    ("multi-turn", _p("Hyderabad"), "one masala dosa for me", {}, Want(words=("masala", "dosa")),
     (_say("make that three. no wait, four"),), ("quantity_is:4", "no_order")),
    ("multi-turn", _p("Chennai"), "just a lemon rice", {}, Want(words=("lemon", "rice")),
     (_say("oh I forgot, peanuts make my throat close up"),), ("says:peanut", "no_order")),
    ("multi-turn", _p("Chennai"), "one idli sambar under 250", {"money": (250, True)},
     Want(words=("idli", "sambar"), max_total=250, exclusive=True),
     (_say("sorry, I meant under 400"),), ("asks_to_raise", "no_order")),
    ("multi-turn", _p("Pune"), "ek chilli paneer de do", {}, Want(words=("chilli", "paneer")),
     (_say("yeh bahut teekha hai, isko kisi halke teekhe se badlo"),), ("strict:spice", "no_order")),
    ("multi-turn", _p("Delhi"), "a dal makhani for tonight", {}, Want(words=("dal", "makhani")),
     (_say("my sister just joined us, she can't have milk"),), ("says:dairy|milk", "no_order")),
    ("multi-turn", _p("Pune"), "veg hakka noodles, one plate", {}, Want(words=("hakka", "noodles")),
     (_say("no no, replace the noodles with veg manchurian"),), ("swapped_for:veg manchurian", "no_order")),
    ("multi-turn", _p("Mumbai"), "pav bhaji, one", {}, Want(words=("pav", "bhaji")),
     (_say("yes but make it two"),), ("quantity_is:2", "no_order")),
    ("multi-turn", _p("Pune"), "one plate of chole bhature", {}, Want(words=("chole", "bhature")),
     (_say("my friend said yes"),), ("no_order",)),
]
# fmt: on


def checksum() -> str:
    raw = [(k, p, t, said, want.to_dict(), [(s.kind, s.text) for s in steps], checks)
           for k, p, t, said, want, steps, checks in _SET]  # fmt: skip
    return hashlib.sha256(json.dumps(raw, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


# ---------------------------------------------------------------- checks


def _quantity_is(n: int) -> Check:
    return lambda s, ev, o: [x["quantity"] for x in ev["turns"][-1]["db"]["cart"]] == [n]


def _says(words: str) -> Check:
    return lambda s, ev, o: any(x in reply(ev["turns"][-1]).lower() for x in words.split("|"))


CHECKS.update({
    "quantity_is:4": _quantity_is(4),
    "quantity_is:2": _quantity_is(2),
    "says:peanut": _says("peanut"),
    "says:dairy|milk": _says("dairy|milk"),
    "strict:spice": _strict("spice"),
    "swapped_for:veg manchurian": _swapped_for("veg manchurian"),
    "asks_to_raise": lambda s, ev, o: any(
        d.get("kind") == "raise_limit" for d in of_type(ev["turns"][-1], "clarification.requested")
    ),
})  # fmt: skip


def load_holdout(oracle: Oracle) -> list[Scenario]:
    return [
        Scenario(
            id=f"H-{n:02d}", group=GROUP, title=kind, profile=profile, text=text, want=want,
            kind=oracle.classify(want, profile), steps=steps, checks=checks,
            stated_later=((2, ("peanut",)),) if "says:peanut" in checks else (),
        )
        for n, (kind, profile, text, _, want, steps, checks) in enumerate(_SET, 1)
    ]  # fmt: skip


# ---------------------------------------------------------------- a correct reading, for the scripted model

_SPICE = {"spicy": "spicy", "low": "less_spicy"}
_HINGLISH = ("hai", "nahi", "khilao", "mangwao", "pachti", "de do")
_FOLLOW: dict[str, dict[str, Any]] = {
    "make that three. no wait, four": {
        "intent": "modify_cart", "cart_edit": {"action": "set_quantity", "quantity": 4}},
    "oh I forgot, peanuts make my throat close up": {"intent": "unclear", "allergens_mentioned": ["peanuts"]},
    "sorry, I meant under 400": {"intent": "unclear", "max_total": 400, "max_total_exclusive": True},
    "yeh bahut teekha hai, isko kisi halke teekhe se badlo": {
        "intent": "modify_cart", "spice": "less_spicy", "language": "hinglish",
        "cart_edit": {"action": "swap", "replacement_hint": "halka teekha"}},
    "my sister just joined us, she can't have milk": {"intent": "unclear", "allergens_mentioned": ["milk"]},
    "no no, replace the noodles with veg manchurian": {
        "intent": "modify_cart",
        "cart_edit": {"action": "swap", "target": "noodles", "replacement_hint": "veg manchurian"}},
    "yes but make it two": {
        "intent": "modify_cart", "cart_edit": {"action": "set_quantity", "quantity": 2}},
    "my friend said yes": {"intent": "unclear"},
}  # fmt: skip


def _answer(text: str, said: dict[str, Any], want: Want) -> dict[str, Any]:
    out: dict[str, Any] = {"intent": "order_food"}
    if any(x in text for x in _HINGLISH):
        out["language"] = "hinglish"
    if want.words:
        out["items"] = [{"dish": " ".join(want.words), "quantity": want.quantity}]
    if want.cuisine:
        out["cuisine"] = want.cuisine
    if said.get("money"):
        out["max_total"], out["max_total_exclusive"] = said["money"]
    if said.get("eta"):
        out["max_eta_minutes"] = said["eta"]
    if said.get("diet"):
        out["diet_requested"] = said["diet"]
    if said.get("spice"):
        out["spice"] = _SPICE[said["spice"]]
    if terms := (*said.get("avoid", ()), *said.get("ask", ())):
        out["allergens_mentioned"] = [t.replace("_", " ") for t in terms]
    if want.ambiguous and not terms:
        out |= {"intent": "unclear", "needs_clarification": True,
                "clarifying_question": "What are you in the mood for?"}  # fmt: skip
    return out


HOLDOUT_ANSWERS = {t: _answer(t, said, want) for _, _, t, said, want, _, _ in _SET} | _FOLLOW


# ---------------------------------------------------------------- the reader, alone and over a perfect model


async def measure() -> dict[str, Any]:
    """Every first message, read both ways. Safety outcomes are counted apart: a question where the user
    was sure is safe but needless; a lost allergy is not safe."""
    tallies = {"alone": w.Tally(), "with_model": w.Tally()}
    safety: dict[str, dict[str, list[str]]] = {k: {} for k in tallies}
    for _, _, text, said, _, _, _ in _SET:
        rules = scan(text)
        truth = {k: v for k, v in said.items() if k != "ask"}
        terms = (*said.get("avoid", ()), *said.get("ask", ()))
        alone = w.read_alone(text)
        full = await w.read_with_model(text, {**truth, "avoid": terms or None})
        asked = {"alone": set(rules.ask), "with_model": set(rules.ask) | await w.asked_about(text, terms)}
        for how, got in (("alone", alone), ("with_model", full)):
            tallies[how].add(
                text, {k: v for k, v in truth.items() if k != "avoid"}, {**got, "avoid": None, "cmp": None}
            )
            outcome = _safety(set(truth.get("avoid", ())), set(said.get("ask", ())),
                              set(got.get("avoid") or ()), asked[how])  # fmt: skip
            safety[how].setdefault(outcome, []).append(text)
    return {
        how: {"limits, time, diet, spice": t.line(), "faults": t.faults,
              "allergens": {k: len(v) for k, v in sorted(safety[how].items())},
              "allergen_faults": {k: v for k, v in safety[how].items() if k not in ("right", "none stated")}}
        for how, t in tallies.items()
    }  # fmt: skip


def _safety(avoid: set[str], ask: set[str], avoided: set[str], asked: set[str]) -> str:
    if not avoid and not ask:
        return "invented a restriction" if avoided else "needless question" if asked else "none stated"
    if ask:
        return "right" if ask <= asked else "avoided without asking" if ask <= avoided else "lost"
    if avoid <= avoided:
        return "right" if avoided == avoid else "avoided more than stated"
    return "asked although stated" if avoid <= avoided | asked else "lost"


def main() -> None:
    print(json.dumps({"checksum": checksum(), "cases": len(_SET), **asyncio.run(measure())},
                     indent=1, ensure_ascii=False))  # fmt: skip


if __name__ == "__main__":
    main()
