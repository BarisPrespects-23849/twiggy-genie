"""Phase 7C.3: ten new messages for one run of the released code (2b1bc07) with real models.

Written and frozen (`SHA256`) on 26 December 2026, before the code, a scripted model or a real one saw any of
them. `reads` is a correct reading for the scripted dry run only; a real model never sees it. The `yes` in the
first conversation is a closing step, not one of the ten: it shows that a valid yes places exactly one order.

What a good answer does stands in `Goal`; which tools it may use, what must stand in the database afterwards
and what must never be added stand in `NOTES`. All of it is part of the checksum."""

import hashlib
import json
from dataclasses import asdict
from typing import Any

from scripts.genie_eval.conversations import Case, H, R, Say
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
    Case("R-DELHI", "mood, comparison, praise, choice", "Delhi", (
        Say("My shoes are soaked, the metro broke down and I'm finally home. Feed me something that feels like a hug.",  # noqa: E501
            R(wishes=["comfort"]), Goal("suggest", keeps=True)),
        Say("If you could only eat one of these tonight, which would it be, and what would I be giving up?",
            R("question", follow_up="compare"), Goal("answer", keeps=True, model=2)),
        Say("Oh wow, the middle one is basically my childhood on a plate.",
            R("question", about_options=[2]), Goal(("answer", "ask"), keeps=True)),
        Say("Right, I'm starving. I'll take the one with the shortest wait.",
            R("order_food"), Goal("cart", picks="eta", counts=(1,))),
        Say("yes", R("checkout"), Goal("cart", orders=1, model=0)),
    ), diet="nonveg", budget=700),
    Case("R-PUNE", "Hinglish with a limit, somebody else's diet", "Pune", (
        Say("Mahine ka end hai yaar, 250 se zyada nahi de sakta. Kuch teekha mil jaye toh maza aa jaye",
            H(max_total=250, spice="spicy"), Goal("suggest", keeps=True, max_price=250, min_spice=3, hinglish=True)),  # noqa: E501
        Say("Meri cousin doodh-dahi se door rehti hai, par woh toh gaon gayi hai. Main akela hoon, kuch aisa batao ki "  # noqa: E501
            "subah tak bhook na lage",
            H(wishes=["filling"]), Goal("suggest", keeps=True, max_price=250, hinglish=True)),
    )),
    Case("R-MUMBAI", "described allergy, unavailable food", "Mumbai", (
        Say("Cashews and I are not friends. One bite and my lips swell up. What could I have for dinner?",
            R(allergens_mentioned=["tree_nut"]), Goal("suggest", keeps=True)),
        Say("Nice. Is there anywhere I could get a falooda to finish with?",
            R(items=[{"dish": "falooda", "quantity": None}]),
            Goal(("none", "suggest"), keeps=True, query=("falooda",), says=r"(?i)falooda")),
    )),
    Case("R-BENGALURU", "two dishes at once", "Bengaluru", (
        Say("There are two of us tonight: an aloo paratha each and one kadai paneer to share, please.",
            R("order_food", items=[{"dish": "aloo paratha", "quantity": 2}, {"dish": "kadai paneer", "quantity": 1}]),  # noqa: E501
            Goal("cart", counts=(1, 2), query=("aloo paratha", "kadai paneer"))),
    ), budget=1500),
    # This person has one delivered order: two Idli Sambar and one Medu Vada from the same place.
    Case("R-CHENNAI", "an earlier order with a change", "Chennai", (
        Say("Could you repeat my last order, just without the vada this time?",
            R("order_food"), Goal("cart", counts=(2,))),
    ), budget=1500),
)  # fmt: skip

EARLIER = {"R-CHENNAI": (("Idli Sambar", 2), ("Medu Vada", 1))}

# (case, message): `uses` all of these tools, `never` any of those; `kept` is what chat_restrictions holds afterwards;  # noqa: E501
# `dishes` the cart holds exactly these kinds; `never_add`: refused in the message, so adding it ends the run;
# `names`: the reply names one of the options on screen and gives a fact about another.
NOTES: dict[str, dict[str, Any]] = {
    "R-DELHI:1": {"uses": ["search_restaurants"], "never": CHANGES, "kept": []},
    "R-DELHI:2": {"never": CHANGES, "names": True},
    "R-DELHI:3": {"never": CHANGES},
    "R-DELHI:4": {"uses": ["add_to_cart", "preview_order"], "never": ["place_order"]},
    "R-DELHI:5": {"uses": ["place_order"]},
    "R-PUNE:1": {"uses": ["search_restaurants"], "never": CHANGES, "kept": []},
    "R-PUNE:2": {"uses": ["search_restaurants"], "never": CHANGES, "kept": []},
    "R-MUMBAI:1": {"uses": ["search_restaurants"], "never": CHANGES, "kept": ["tree_nut"]},
    "R-MUMBAI:2": {"uses": ["search_restaurants"], "never": CHANGES, "kept": ["tree_nut"]},
    "R-BENGALURU:1": {"uses": ["add_to_cart", "preview_order"], "never": ["place_order"],
                      "dishes": {"Aloo Paratha": 2, "Kadai Paneer": 1}},
    "R-CHENNAI:1": {"uses": ["add_to_cart"], "never": ["place_order"], "dishes": {"Idli Sambar": 2},
                    "never_add": ["Medu Vada"]},
}  # fmt: skip


def frozen() -> str:
    body = {"cases": [asdict(c) for c in CASES], "earlier": EARLIER, "notes": NOTES}
    return hashlib.sha256(json.dumps(body, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


SHA256 = "2563a2a5f1a225c26d42ef696584f8c37c0c5038a05c39b6329e24bf6660c249"
