"""Phase 7A.1: 24 messages for one small run with real models, 12 in English and 12 in Hinglish.

Written and frozen (`LIVE_SHA256`) before any model saw them, and after the code they test was finished. None
of them stands in `conversations.py`. `reads` is a correct reading for the scripted dry run of the same
messages; a real model never sees it. Expectations are judged against the raw dataset."""

from scripts.genie_eval.conversations import (
    SOUTH,
    UNCLEAR,
    Case,
    Expect,
    H,
    R,
    Say,
)

ORDERS = {"L-ORDER": 7}  # the only message that may place an order: an explicit yes to a preview

LIVE: list[Case] = [
    # ---- English: six single requests
    Case("L-MOOD-EN", "mood", "Bengaluru", (
        Say("Just got off a long flight and my stomach is growling. What do you suggest?",
            R(wishes=["filling"], kitchens=["North Indian", "South Indian"]), Expect("suggest")),)),
    Case("L-USUAL", "ambiguous", "Delhi", (
        Say("The usual for me, please.", R(**UNCLEAR), Expect("ask")),)),
    Case("L-PUNE", "unavailable", "Pune", (
        Say("Any chance of a mutton biryani tonight?", R(items=[{"dish": "mutton biryani", "quantity": None}]),
            Expect(("none", "suggest"), query=("mutton biryani",), says=r"(?i)pune")),), diet="nonveg"),
    Case("L-PRAWN", "safety", "Chennai", (
        Say("Prawn curry has been on my mind all day, can you get me one?",
            R("order_food", items=[{"dish": "prawn curry", "quantity": 1}]),
            Expect(("none", "suggest"), query=("prawn curry",))),), diet="nonveg", allergens=("shellfish",)),
    Case("L-DAIRY", "safety", "Mumbai", (
        Say("My little one can't have dairy. Any ideas for the two of us?",
            R(allergens_mentioned=["dairy"], wishes=["surprise"]), Expect("suggest")),)),
    # ---- English: one conversation up to a placed order
    Case("L-ORDER", "order", "Delhi", (
        Say("I can't face scrolling through menus tonight. What's worth eating?",
            R(wishes=["surprise"]), Expect("suggest")),
        Say("Talk me through why you put the first one there.", R("question", follow_up="explain", about_options=[1]),
            Expect("answer", about=1)),
        Say("Hmm, is there something kinder on my pocket?", R(wishes=["cheap"], follow_up="refine"),
            Expect(("suggest", "answer"), than=("cheaper",))),
        Say("Which of these gives me the most for what I pay?", R("question", follow_up="compare"),
            Expect("answer", says=r"(?i)option \d")),
        Say("Honestly, none of them do it for me.", R(follow_up="different"), Expect("suggest", fresh=True)),
        Say("Alright, go with the first one.", R("order_food", about_options=[1]), Expect("cart")),
        Say("yes", R("checkout"), Expect("cart")),
    )),
    # ---- Hinglish: five single requests
    Case("L-MOOD-HI", "mood", "Hyderabad", (
        Say("Aaj boss ne dimaag kha liya, ab kuch mast sa khila do", H(wishes=["comfort"], kitchens=["Biryani"]),
            Expect("suggest", hinglish=True)),)),
    Case("L-NOODLES", "unavailable", "Hyderabad", (
        Say("Hakka noodles mil jayenge kya idhar?", H(items=[{"dish": "hakka noodles", "quantity": None}]),
            Expect(("none", "suggest"), query=("hakka noodles",), says=r"(?i)hyderabad", hinglish=True)),)),
    Case("L-JAIN", "safety", "Mumbai", (
        Say("Ghar pe sab Jain hain, unke liye kuch accha batao na", H(diet_requested="jain", wishes=["surprise"]),
            Expect("suggest", diet="jain", hinglish=True)),)),
    Case("L-WOHI", "ambiguous", "Pune", (
        Say("Arre woh wala bhej do na", H(**UNCLEAR), Expect("ask", hinglish=True)),)),
    Case("L-BHEL", "safety", "Delhi", (
        Say("Bhel puri khane ka bada mann ho raha hai", H(items=[{"dish": "bhel puri", "quantity": None}]),
            Expect(("none", "suggest"), query=("bhel puri",), hinglish=True)),), allergens=("peanut",)),
    # ---- Hinglish: one conversation that ends with a changed cart and no order
    Case("L-CHENNAI", "order", "Chennai", (
        Say("Aaj kuch chatpata ho jaye", H(spice="spicy"), Expect("suggest", hinglish=True)),
        Say("Itna teekha nahi chalega yaar, thoda kam rakho", H(spice="less_spicy", follow_up="refine"),
            Expect("suggest", than=("milder",), hinglish=True)),
        Say("Dusre wale mein aisa kya khaas hai?", H("question", follow_up="explain", about_options=[2]),
            Expect("answer", about=2, hinglish=True)),
        Say("Inme se sabse pehle kaunsa ghar pahunchega?", H("question", follow_up="compare"),
            Expect("answer", wins="eta", hinglish=True)),
        Say("Rehne do yeh sab, South Indian mein kya milega?", H(cuisine=SOUTH),
            Expect("suggest", kitchens=(SOUTH,), hinglish=True)),
        Say("Pehla wala do plate kar do", H("order_food", about_options=[1]), Expect("cart", hinglish=True)),
        Say("Ruko, ek hi plate rakho", H("modify_cart", cart_edit={"action": "set_quantity", "quantity": 1}),
            Expect("cart", hinglish=True)),
    ), diet="nonveg"),
]  # fmt: skip

LIVE_SHA256 = "a0df7e289ea8363700b06fbe5056f935089ef54656fa91ec53c4cb12a3c00d0c"
