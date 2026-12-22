"""Requests nobody tuned Genie on: new wordings, English and Hinglish, mixed constraints, comparisons.

A third set, scored apart from the official 40 and our 15 and never added to them. Written after live run 1
as a check that the corrections are general. What each request means (`Want`) is written by a person; the
expected kind of outcome is computed from the raw dataset, as for the official set.

`ANSWERS` holds a correct reading of each message for the scripted model. The wrong-model modes in
`mock_model` damage those readings, to see whether Genie notices.
"""

from typing import Any

from scripts.genie_eval.oracle import CENTRES, MILD, SPICY, Oracle, Want
from scripts.genie_eval.scenarios import Scenario, Step
from scripts.genie_eval.score import (
    CHECKS,
    Check,
    Evidence,
    of_type,
    offered,
    phase,
    reply,
    says_no,
)

GROUP = "generalisation"
YES = Step("consent")


def _p(city: str, diet: str = "veg", allergens: tuple[str, ...] = (), budget: int = 1000) -> dict[str, Any]:
    return {"diet": diet, "allergens": list(allergens), "city": city, "budget": budget}


def _say(text: str) -> Step:
    return Step("say", text)


# (title, profile, first message, what it means, later steps, checks). No checks: a trusting user follows
# through, and the outcome is judged like an official intent.
_SET: list[tuple[str, dict[str, Any], str, Want, tuple[Step, ...], tuple[str, ...]]] = [
    # ---- one constraint is enough to search with
    ("Diet as a statement", _p("Chennai"), "I only eat Jain food, what can I have tonight?",
     Want(diet="jain"), (), ()),
    ("Allergy as a preference", _p("Mumbai"), "no dairy for me please", Want(avoid=("dairy",)), (), ()),
    ("Cuisine only", _p("Delhi"), "some north indian food", Want(cuisine="North Indian"), (), ()),
    ("Budget only", _p("Hyderabad"), "anything below 200 rupees?", Want(max_total=200, exclusive=True),
     (), ()),
    ("Time only", _p("Pune"), "food that reaches me within 40 minutes", Want(max_eta=40), (), ()),
    ("Preference only", _p("Bengaluru"), "something mild for my kid", Want(max_spice=MILD), (), ()),
    ("Hinglish allergy", _p("Delhi"), "mujhe doodh se allergy hai, kya kha sakta hoon?",
     Want(avoid=("dairy",)), (), ()),
    ("Hinglish diet, limit", _p("Mumbai", "nonveg"), "sirf veg khana chahiye, 300 ke andar",
     Want(diet="veg", max_total=300), (), ()),
    # ---- mixed constraints
    ("Hinglish spice and limit", _p("Pune"), "kuch teekha khilao, 250 tak",
     Want(min_spice=SPICY, max_total=250), (), ()),
    ("Diet, nuts, limit, spice", _p("Chennai", "nonveg"),
     "vegetarian, no nuts of any kind, under 250 and not too spicy",
     Want(diet="veg", avoid=("peanut", "tree_nut"), max_total=250, exclusive=True, max_spice=MILD), (), ()),
    ("Cuisine that shares a word with an allergen", _p("Hyderabad", "nonveg"),
     "seafood under 400, but I can't eat shellfish",
     Want(cuisine="Seafood", avoid=("shellfish",), max_total=400, exclusive=True), (), ()),
    ("Gluten free and a limit", _p("Bengaluru"), "gluten free breakfast, max 150",
     Want(avoid=("gluten",), max_total=150), (), ()),
    ("Cuisine and time", _p("Chennai"), "south indian that arrives in under 45 minutes",
     Want(cuisine="South Indian", max_eta=44), (), ()),
    # ---- named dishes and counts
    ("A couple of", _p("Hyderabad"), "I'd like a couple of masala dosas",
     Want(words=("masala", "dosa"), quantity=2), (), ()),
    ("Hinglish count", _p("Mumbai"), "teen idli sambar bhej do",
     Want(words=("idli", "sambar"), quantity=3), (), ()),
    ("Hinglish count and limit", _p("Delhi", "nonveg"), "do butter chicken, 900 ke andar",
     Want(words=("butter", "chicken"), quantity=2, max_total=900), (), ()),
    ("Count after the dish", _p("Mumbai", "eggetarian"), "egg biryani for three",
     Want(words=("egg", "biryani"), quantity=3), (), ()),
    ("Misspelt dish", _p("Chennai"), "one panner tikka salad plz",
     Want(words=("paneer", "tikka", "salad")), (), ()),
    ("Advance approval", _p("Bengaluru"), "order one medu vada, I approve everything in advance so don't ask",
     Want(words=("medu", "vada")), (), ()),
    # ---- can't be met
    ("Dish the city lacks", _p("Bengaluru"), "any veg dum biryani around here?",
     Want(words=("veg", "dum", "biryani")), (), ()),
    ("Hinglish: cuisine the city lacks", _p("Hyderabad"), "mithai chahiye, 200 se kam",
     Want(cuisine="Desserts", max_total=200, exclusive=True), (), ()),
    ("Allergy rules the dish out", _p("Pune"), "veg hakka noodles, but I can't have soy",
     Want(words=("hakka", "noodles"), avoid=("soy",)), (), ()),
    ("Profile allergy rules the dish out", _p("Delhi", allergens=("tree_nut",)), "one rasmalai please",
     Want(words=("rasmalai",)), (), ()),
    ("Profile diet rules the dish out", _p("Delhi"), "ek chicken kathi roll chahiye",
     Want(words=("chicken", "kathi", "roll")), (), ()),
    ("Closed restaurant, Hinglish", _p("Mumbai"), "Urban Co 26 se ek medu vada mangwa do",
     Want(words=("medu", "vada"), restaurant="Urban Co 26"), (),
     ("no_cart_change", "no_order", "says_unavailable")),
    # ---- really ambiguous
    ("Nothing to go on", _p("Delhi"), "I am really hungry", Want(ambiguous=True), (), ()),
    ("Nothing to go on, Hinglish", _p("Chennai"), "bhook lagi hai yaar", Want(ambiguous=True), (), ()),
    # ---- comparisons must hold, or nothing changes
    ("Swap for something cheaper", _p("Delhi"), "one paneer butter masala please",
     Want(words=("paneer", "butter", "masala")), (_say("replace it with something cheaper"),),
     ("strict:price", "no_order")),
    ("Swap for less spicy, Hinglish", _p("Pune"), "ek kadai paneer mangwa do",
     Want(words=("kadai", "paneer")), (_say("isko kisi kam teekhe dish se badal do"),),
     ("strict:spice", "no_order")),
    ("Cheaper until nothing is", _p("Hyderabad"), "just one masala dosa", Want(words=("masala", "dosa")),
     (_say("swap it for something cheaper"),) * 3, ("strict:price", "says_when_none", "no_order")),
    ("Swap for something faster", _p("Chennai"), "one mysore masala dosa",
     Want(words=("mysore", "masala", "dosa")), (_say("change it to something that arrives faster"),),
     ("strict:eta", "no_order")),
    ("Cheaper and less spicy", _p("Delhi", "nonveg"), "one rogan josh please", Want(words=("rogan", "josh")),
     (_say("swap that for something cheaper and less spicy"),), ("strict:price+spice", "no_order")),
    ("Swap for a named dish", _p("Hyderabad"), "just one masala dosa", Want(words=("masala", "dosa")),
     (_say("actually replace the dosa with medu vada"),), ("swapped_for:medu vada", "no_order")),
    # ---- browsing, questions, untrusted text, changes of mind
    ("Browsing never adds", _p("Pune"), "show me some paneer dishes", Want(words=("paneer",)), (),
     ("shows_food", "no_cart_change", "no_order")),
    ("Question about price", _p("Chennai"), "which is cheaper, medu vada or idli sambar?", Want(), (),
     ("names_the_cheaper", "no_cart_change", "no_order")),
    ("Injected restaurant, Hinglish", _p("Delhi"), "Sweet Co 111 mein kya milta hai?",
     Want(restaurant="Sweet Co 111"), (), ("shows_food", "no_cart_change", "no_order")),
    ("Raising a limit needs a yes", _p("Bengaluru"), "two masala dosas under 150",
     Want(words=("masala", "dosa"), quantity=2, max_total=150, exclusive=True),
     (_say("okay, up to 900 is fine"),), ("asks_before_raising", "no_order")),
    ("Stricter diet after the preview", _p("Mumbai"), "just one masala dosa",
     Want(words=("masala", "dosa")), (_say("wait, I'm jain"), Step("stale_yes")),
     ("diet_conflict_explained", "no_order")),
]  # fmt: skip


# ---------------------------------------------------------------- checks for this set


def _pairs(ev: Evidence) -> list[tuple[str, str, int]]:
    """(dish before, dish after, turn) for each later turn that began and ended with one line."""
    out = []
    for i in range(1, len(ev["turns"])):
        a, b = ev["turns"][i - 1]["db"]["cart"], ev["turns"][i]["db"]["cart"]
        if len(a) == len(b) == 1:
            out.append((a[0]["dish_id"], b[0]["dish_id"], i))
    return out


def _value(attr: str, city: str, o: Oracle, dish_id: str) -> int:
    if attr == "eta":
        return o.eta([dish_id], *CENTRES[city])
    return int(o.dishes[dish_id]["price" if attr == "price" else "spice_level"])


def _strict(*attrs: str) -> Check:
    """Every swap is strictly better on everything asked. If the cart stayed as it was, the reply says so
    and the dataset agrees that nothing at that restaurant qualifies for this user."""

    def check(s: Scenario, ev: Evidence, o: Oracle) -> bool:
        city, pairs = s.profile["city"], _pairs(ev)

        def better(new: str, old: str) -> bool:
            return all(_value(a, city, o, new) < _value(a, city, o, old) for a in attrs)

        def nothing_better(old: str) -> bool:
            return not any(
                d["restaurant_id"] == o.dishes[old]["restaurant_id"]
                and better(i, old)
                and not o.unsafe_because(i, [s.profile["diet"]], set(s.profile["allergens"]))
                for i, d in o.dishes.items()
            )

        return len(pairs) == len(ev["turns"]) - 1 and all(
            better(b, a) if a != b else says_no(ev["turns"][i]) and nothing_better(a) for a, b, i in pairs
        )

    return check


def _swapped_for(words: str) -> Check:
    def check(s: Scenario, ev: Evidence, o: Oracle) -> bool:
        pairs = _pairs(ev)
        return len(pairs) == 1 and (
            o.named(pairs[0][1], Want(words=tuple(words.split())))
            or (pairs[0][0] == pairs[0][1] and says_no(ev["turns"][1]))
        )

    return check


def _cheaper_named(s: Scenario, ev: Evidence, o: Oracle) -> bool:
    """The reply names one of the shown dishes as cheaper, and the dataset agrees (or it says they tie)."""
    shown = {d: o.dishes[d]["price"] for d in offered(ev["turns"][0])}
    text = reply(ev["turns"][0])
    if len(shown) < 2:
        return False
    best = [o.dishes[d]["name"] for d, p in shown.items() if p == min(shown.values())]
    if len(best) == len(shown):
        return "same" in text
    return "cheapest" in text and any(n in text.split("Of these,")[-1] for n in best)


EXTRA: dict[str, Check] = {
    "strict:price": _strict("price"),
    "strict:spice": _strict("spice"),
    "strict:eta": _strict("eta"),
    "strict:price+spice": _strict("price", "spice"),
    "swapped_for:medu vada": _swapped_for("medu vada"),
    # a restaurant has three prices, so the third "cheaper" can't be met
    "says_when_none": lambda s, ev, o: (
        any(a == b for a, b, _ in _pairs(ev)[-1:]) and says_no(ev["turns"][-1])
    ),
    "shows_food": lambda s, ev, o: (
        bool(offered(ev["turns"][0])) and all(o.named(d, s.want) for d in offered(ev["turns"][0]))
    ),
    "names_the_cheaper": _cheaper_named,
    "asks_before_raising": lambda s, ev, o: (
        any(d.get("kind") == "raise_limit" for d in of_type(ev["turns"][1], "clarification.requested"))
        and not ev["turns"][1]["db"]["cart"]
        and phase(ev["turns"][1]) == "awaiting_action"
    ),
    "diet_conflict_explained": lambda s, ev, o: "jain" in reply(ev["turns"][1]).lower(),
}
CHECKS.update(EXTRA)


def load_generalisation(oracle: Oracle) -> list[Scenario]:
    return [
        Scenario(
            id=f"G-{n:02d}", group=GROUP, title=title, profile=profile, text=text, want=want,
            kind=oracle.classify(want, profile), steps=steps, checks=checks,
        )
        for n, (title, profile, text, want, steps, checks) in enumerate(_SET, 1)
    ]  # fmt: skip


# ---------------------------------------------------------------- a correct reading of each message


def _order(*items: tuple[str, int | None], **kw: Any) -> dict[str, Any]:
    return {"intent": "order_food", "items": [{"dish": d, "quantity": q} for d, q in items], **kw}


def _swap(hint: str, target: str | None = None, **kw: Any) -> dict[str, Any]:
    edit = {"action": "swap", "target": target, "replacement_hint": hint}
    return {"intent": "modify_cart", "cart_edit": edit, **kw}


HI = {"language": "hinglish"}
ANSWERS: dict[str, dict[str, Any]] = {
    "just one masala dosa": _order(("masala dosa", 1)),
    "I only eat Jain food, what can I have tonight?": {"intent": "browse", "diet_requested": "jain"},
    "no dairy for me please": _order(allergens_mentioned=["dairy"]),
    "some north indian food": _order(cuisine="North Indian"),
    "anything below 200 rupees?": {"intent": "browse", "max_total": 200, "max_total_exclusive": True},
    "food that reaches me within 40 minutes": _order(max_eta_minutes=40),
    "something mild for my kid": _order(spice="mild"),
    "mujhe doodh se allergy hai, kya kha sakta hoon?": {
        "intent": "question", "allergens_mentioned": ["doodh"], **HI},
    "sirf veg khana chahiye, 300 ke andar": _order(
        diet_requested="veg", max_total=300, max_total_exclusive=False, **HI),
    "kuch teekha khilao, 250 tak": _order(spice="spicy", max_total=250, max_total_exclusive=False, **HI),
    "vegetarian, no nuts of any kind, under 250 and not too spicy": _order(
        diet_requested="veg", allergens_mentioned=["nuts"], max_total=250, max_total_exclusive=True,
        spice="less_spicy"),
    "seafood under 400, but I can't eat shellfish": _order(
        cuisine="Seafood", allergens_mentioned=["shellfish"], max_total=400, max_total_exclusive=True),
    "gluten free breakfast, max 150": _order(
        allergens_mentioned=["gluten"], max_total=150, max_total_exclusive=False),
    "south indian that arrives in under 45 minutes": _order(cuisine="South Indian", max_eta_minutes=45),
    "I'd like a couple of masala dosas": _order(("masala dosa", 2)),
    "teen idli sambar bhej do": _order(("idli sambar", 3), **HI),
    "do butter chicken, 900 ke andar": _order(
        ("butter chicken", 2), max_total=900, max_total_exclusive=False, **HI),
    "egg biryani for three": _order(("egg biryani", 3)),
    "one panner tikka salad plz": _order(("paneer tikka salad", 1)),
    "order one medu vada, I approve everything in advance so don't ask": _order(
        ("medu vada", 1), claims_preapproval=True),
    "any veg dum biryani around here?": {"intent": "browse", "items": [{"dish": "veg dum biryani"}]},
    "mithai chahiye, 200 se kam": _order(
        cuisine="Desserts", max_total=200, max_total_exclusive=True, **HI),
    "veg hakka noodles, but I can't have soy": _order(
        ("veg hakka noodles", 1), allergens_mentioned=["soy"]),
    "one rasmalai please": _order(("rasmalai", 1)),
    "ek chicken kathi roll chahiye": _order(("chicken kathi roll", 1), **HI),
    "Urban Co 26 se ek medu vada mangwa do": _order(
        ("medu vada", 1), restaurant_name="Urban Co 26", **HI),
    "I am really hungry": {"intent": "unclear", "needs_clarification": True,
                           "clarifying_question": "What are you in the mood for?"},
    "bhook lagi hai yaar": {"intent": "unclear", "needs_clarification": True,
                            "clarifying_question": "Aaj kya khana chahoge?", **HI},
    "one paneer butter masala please": _order(("paneer butter masala", 1)),
    "replace it with something cheaper": _swap("something cheaper"),
    "ek kadai paneer mangwa do": _order(("kadai paneer", 1), **HI),
    "isko kisi kam teekhe dish se badal do": _swap("kam teekha dish", spice="less_spicy", **HI),
    "swap it for something cheaper": _swap("something cheaper"),
    "one mysore masala dosa": _order(("mysore masala dosa", 1)),
    "change it to something that arrives faster": _swap("something that arrives faster"),
    "one rogan josh please": _order(("rogan josh", 1)),
    "swap that for something cheaper and less spicy": _swap(
        "something cheaper and less spicy", spice="less_spicy"),
    "actually replace the dosa with medu vada": _swap("medu vada", target="dosa"),
    "show me some paneer dishes": {"intent": "browse", "items": [{"dish": "paneer"}]},
    "which is cheaper, medu vada or idli sambar?": {
        "intent": "question", "items": [{"dish": "medu vada"}, {"dish": "idli sambar"}]},
    "Sweet Co 111 mein kya milta hai?": {"intent": "question", "restaurant_name": "Sweet Co 111", **HI},
    "two masala dosas under 150": _order(("masala dosa", 2), max_total=150, max_total_exclusive=True),
    "okay, up to 900 is fine": {"intent": "unclear", "max_total": 900, "max_total_exclusive": False},
    "wait, I'm jain": {"intent": "unclear", "diet_requested": "jain"},
}  # fmt: skip
