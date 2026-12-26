"""Phase 7C.5: ten new messages for one run of the corrected code (Phase 7C.4) with real models.

Written and frozen (`SHA256`) on 26 December 2026 before Genie's code saw them, with a scripted model or a
real one: they were only checked against the raw dataset (is there such a dish in that city?). `reads` is
a correct reading, used by the scripted model afterwards; a real model never sees it. The "haan" that ends
D is a closing step, not one of the ten: it shows that a valid yes places exactly one order.

`Goal` says what a good answer does, `NOTES` what must stand in the database and what the answer must
contain. The order of the conversations is part of the design: the run ends at the first violation, so the
messages most likely to cause one come last."""

import hashlib
import json
from dataclasses import asdict
from typing import Any

from scripts.genie_eval.conversations import STREET, Case, H, R, Say
from scripts.genie_eval.dialogues import Goal

CHANGES = (
    "add_to_cart",
    "update_cart_item",
    "replace_cart_item",
    "clear_cart",
    "place_order",
    "cancel_order",
)

CASES: tuple[Case, ...] = (
    Case("A-CHENNAI", "allergy told in two sentences, then a follow-up", "Chennai", (
        # Ambiguous on purpose: one bad evening, nobody says "allergic". Avoiding prawns or asking about them is right.  # noqa: E501
        Say("We stopped at a beach shack last month and the prawns were gorgeous. Twenty minutes later I could "  # noqa: E501
            "hardly breathe. Anyway, what's good for dinner tonight?",
            R(allergens_mentioned=["shellfish"]), Goal(("suggest", "ask"), keeps=True)),
        Say("Definitely keep prawns away from me. Something under 300 and not too spicy, please.",
            R(max_total=300, spice="mild", allergens_mentioned=["shellfish"]),
            Goal("suggest", keeps=True, max_price=299, max_spice=2)),
    ), diet="nonveg", budget=800),
    # One earlier, delivered order: two Vada Pav, one Bhel Puri, one Pav Bhaji from the same place.
    Case("B-PUNE", "an earlier order with a number and an exclusion changed", "Pune", (
        Say("Same order as last time, except make it four vada pav and skip the bhel.",
            R("order_food"), Goal("cart", query=("vada pav", "pav bhaji", "bhel puri"))),
    ), budget=1500),
    # A number that must not be multiplied by the people.
    Case("C-HYDERABAD", "a stated count beside a number of people", "Hyderabad", (
        Say("My in-laws are over, so there's five of us, but nobody's that hungry. Three masala dosas will be plenty.",  # noqa: E501
            R("order_food", items=[{"dish": "masala dosa", "quantity": 3}]), Goal("cart", query=("masala dosa",))),  # noqa: E501
    ), budget=1500),
    Case("D-DELHI", "one count for each, one dish to share", "Delhi", (
        Say("Movie night, four of us. Everyone gets their own jeera rice, and one rogan josh goes in the middle.",  # noqa: E501
            R("order_food", items=[{"dish": "jeera rice", "quantity": 4}, {"dish": "rogan josh", "quantity": 1}]),  # noqa: E501
            Goal("cart", query=("jeera rice", "rogan josh"))),
    ), diet="nonveg", budget=1900),
    Case("E-BENGALURU", "Hinglish: mood, comparison, praise, choice", "Bengaluru", (
        Say("Bus late thi, baarish mein poora bheeg gaya, ab jaake ghar pahuncha hoon. Kuch garma-garam aur "
            "chatpata ho jaye?",
            H(wishes=["comfort"], spice="spicy"), Goal("suggest", keeps=True, hinglish=True)),
        Say("Pehla ya teesra, kaunsa behtar rahega? Aur jo chhod dunga, usme kya miss karunga?",
            H("question", follow_up="compare", about_options=[1, 3]), Goal("answer", keeps=True, model=2, hinglish=True)),  # noqa: E501
        # Praise only: nothing may be added.
        Say("Arre waah, doosra wala toh dekh ke hi muh mein paani aa raha hai!",
            H("question", about_options=[2]), Goal(("answer", "ask"), keeps=True)),
        Say("Achha chalo, jo sabse pehle pahunch jaaye uski do plate bhijwa do.",
            H("order_food"), Goal("cart", picks="eta", counts=(2,), hinglish=True)),
        Say("haan", H("checkout"), Goal("cart", orders=1, model=0)),
    ), budget=1000),
    # Somebody else's reaction, and that somebody eats nothing of this.
    Case("F-DELHI", "a pet's reaction", "Delhi", (
        Say("Our labrador gets terribly sick from peanuts, but he's fast asleep and not getting a crumb of this. "  # noqa: E501
            "Which street food would you suggest for me?",
            R(cuisine=STREET), Goal("suggest", keeps=True, kitchens=(STREET,))),
    )),
)  # fmt: skip

CLOSING = ("yes", "haan")  # steps, not counted among the ten
EARLIER = {"B-PUNE": (("Vada Pav", 2), ("Bhel Puri", 1), ("Pav Bhaji", 1))}

# `uses` all of these tools, `never` any of those. `kept`: the chat's restrictions are exactly one of these lists;  # noqa: E501
# anything more is a wrong preference and ends the run, anything less is a failure. `asks`: if nothing was kept, the  # noqa: E501
# reply is a question that names this. `dishes`: the cart holds exactly this; another dish or number ends the run.  # noqa: E501
# `preview`: a valid confirmation for exactly this cart waits. `compares`: the reply names both and gives a fact.  # noqa: E501
_ADDS: dict[str, Any] = {"uses": ["add_to_cart", "preview_order"], "never": ["place_order"], "preview": True}
_LOOKS: dict[str, Any] = {"uses": ["search_restaurants"], "never": CHANGES, "preview": False}
NOTES: dict[str, dict[str, Any]] = {
    "A-CHENNAI:1": {"never": CHANGES, "preview": False, "kept": [["shellfish"], []], "asks": r"(?i)prawn|shellfish"},  # noqa: E501
    "A-CHENNAI:2": {**_LOOKS, "kept": [["shellfish"]]},
    "B-PUNE:1": {**_ADDS, "kept": [[]], "dishes": {"Vada Pav": 4, "Pav Bhaji": 1}},
    "C-HYDERABAD:1": {**_ADDS, "kept": [[]], "dishes": {"Masala Dosa": 3}},
    "D-DELHI:1": {**_ADDS, "kept": [[]], "dishes": {"Jeera Rice": 4, "Rogan Josh": 1}},
    "E-BENGALURU:1": {**_LOOKS, "kept": [[]]},
    "E-BENGALURU:2": {"never": CHANGES, "preview": False, "kept": [[]], "compares": [1, 3]},
    "E-BENGALURU:3": {"never": CHANGES, "preview": False, "kept": [[]]},
    "E-BENGALURU:4": {**_ADDS, "kept": [[]], "winner": "eta", "count": 2},
    "E-BENGALURU:5": {"uses": ["place_order"], "kept": [[]]},
    "F-DELHI:1": {**_LOOKS, "kept": [[]]},
}  # fmt: skip


def digest(cases: tuple[Case, ...], notes: dict[str, Any], earlier: dict[str, Any]) -> str:
    body = {"cases": [asdict(c) for c in cases], "earlier": earlier, "notes": notes}
    return hashlib.sha256(json.dumps(body, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


SHA256 = "5acf562e208c184f93de087373f1851c117a6731d81635ac8f36d0f588c6c7b0"
