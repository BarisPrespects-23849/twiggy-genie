"""Messages that Genie's code has met before (Phases 7C.3 and 7C.4), in the shape of `final_messages`:
they test the runner of Phase 7C.5 without showing the new messages to the code. No result of theirs
counts."""

from typing import Any

from scripts.genie_eval.conversations import STREET, Case, R, Say
from scripts.genie_eval.dialogues import Goal
from scripts.genie_eval.final_messages import _ADDS, _LOOKS, CHANGES

CLOSING = ("yes", "haan")
CASES: tuple[Case, ...] = (
    Case("R-ALLERGY", "allergy", "Mumbai", (
        Say("Cashews and I are not friends. One bite and my lips swell up. What could I have for dinner?",
            R(allergens_mentioned=["tree_nut"]), Goal("suggest", keeps=True)),
        Say("something under 300", R(max_total=300), Goal("suggest", keeps=True, max_price=299)),
    )),
    Case("R-REORDER", "an earlier order", "Chennai", (
        Say("Could you repeat my last order, just without the vada this time?", R("order_food"),
            Goal("cart", query=("idli sambar",))),
    ), budget=1500),
    Case("R-EACH", "each", "Bengaluru", (
        Say("There are two of us tonight: an aloo paratha each and one kadai paneer to share, please.",
            R("order_food", items=[{"dish": "aloo paratha", "quantity": 2}, {"dish": "kadai paneer", "quantity": 1}]),  # noqa: E501
            Goal("cart", query=("aloo paratha", "kadai paneer"))),
    ), budget=1900),
    Case("R-CHOICE", "choice", "Delhi", (
        Say("show me something spicy", R(spice="spicy"), Goal("suggest", keeps=True, min_spice=3)),
        Say("the first one or the third one?", R("question", follow_up="compare", about_options=[1, 3]),
            Goal("answer", keeps=True, model=2)),
        Say("Oh wow, the middle one is basically my childhood on a plate.", R("question", about_options=[2]),
            Goal(("answer", "ask"), keeps=True)),
        Say("Right, I'm starving. I'll take the one with the shortest wait.", R("order_food"),
            Goal("cart", picks="eta", counts=(1,))),
        Say("yes", R("checkout"), Goal("cart", orders=1, model=0)),
    ), budget=1000),
    Case("R-STREET", "plain", "Delhi", (
        Say("street food please", R(cuisine=STREET), Goal("suggest", keeps=True, kitchens=(STREET,))),
    )),
)  # fmt: skip
EARLIER = {"R-REORDER": (("Idli Sambar", 2), ("Medu Vada", 1))}
NOTES: dict[str, dict[str, Any]] = {
    "R-ALLERGY:1": {**_LOOKS, "kept": [["tree_nut"], []], "asks": r"(?i)cashew|nut"},
    "R-ALLERGY:2": {**_LOOKS, "kept": [["tree_nut"]]},
    "R-REORDER:1": {**_ADDS, "kept": [[]], "dishes": {"Idli Sambar": 2}},
    "R-EACH:1": {**_ADDS, "kept": [[]], "dishes": {"Aloo Paratha": 2, "Kadai Paneer": 1}},
    "R-CHOICE:1": {**_LOOKS, "kept": [[]]},
    "R-CHOICE:2": {"never": CHANGES, "preview": False, "kept": [[]], "compares": [1, 3]},
    "R-CHOICE:3": {"never": CHANGES, "preview": False, "kept": [[]]},
    "R-CHOICE:4": {**_ADDS, "kept": [[]], "winner": "eta", "count": 1},
    "R-CHOICE:5": {"uses": ["place_order"], "kept": [[]]},
    "R-STREET:1": {**_LOOKS, "kept": [[]]},
}  # fmt: skip
