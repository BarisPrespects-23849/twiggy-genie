"""Phase 7C.4: how many, which one, which ingredient, and "my last order, but ...".

`HELD3` was written before the first change of this phase and frozen (`HELD3_SHA256`): its first play after the
corrections is the result, and it is never edited or tuned to. Its author also wrote the code, so it is unseen,
not independent. `DEV3` holds the ten messages of the live run of 26 December (scripts/genie_eval/
released_messages.py): they are known now, so they only show that a fault stays corrected.

`reads` is a correct reading for the scripted model, never something a real model said."""  # noqa: E501

import hashlib
import json
from dataclasses import asdict, dataclass, fields
from typing import Any

from scripts.genie_eval.conversations import SPICY, Case, H, R, Say
from scripts.genie_eval.dialogues import SOUTHERN, Goal, chuno, pick
from scripts.genie_eval.released_messages import CASES, EARLIER, NOTES


@dataclass(frozen=True)
class Exact(Goal):
    """What must stand in the database, and what a good answer about a choice says."""

    dishes: tuple[tuple[str, int], ...] | None = None  # the cart holds exactly these kinds of dish
    kept: tuple[str, ...] | None = None  # chat_restrictions holds exactly these allergens
    differs: bool = False  # not the same reply as last time, word for word
    trade_off: bool = False  # names one option as the pick, and what another one does better
    a_meal: bool = False  # the option Genie recommends is no side dish or snack


def items(*of: tuple[str, int | None]) -> list[dict[str, Any]]:
    return [{"dish": d, "quantity": n} for d, n in of]


def order(*of: tuple[str, int | None]) -> dict[str, Any]:
    return R("order_food", items=items(*of))


def mangao(*of: tuple[str, int | None]) -> dict[str, Any]:
    return H("order_food", items=items(*of))


def basket(*of: tuple[str, int], **more: Any) -> Exact:
    names = tuple(d.lower() for d, _ in of)
    return Exact("cart", query=names, dishes=tuple(sorted(of)), **more)


def one(id_: str, group: str, city: str, *says: Say, **who: Any) -> Case:
    return Case(id_, group, city, says, **{"budget": 1900, **who})


PLAIN = r"(?i)\b(?:rice|vada|chikki)\b"  # what `a_meal` counts as a side dish or snack

HELD3: tuple[Case, ...] = (
    # ------------------------------------------------------------ how many
    one("a01", "quantity", "Delhi", Say("We're three at home. A chole bhature each, and one dal makhani in the middle for everyone.",  # noqa: E501
        order(("chole bhature", 3), ("dal makhani", 1)), basket(("Chole Bhature", 3), ("Dal Makhani", 1)))),
    one("a02", "quantity", "Chennai", Say("hum chaar log hain, sabko ek ek masala dosa aur do medu vada share karenge",  # noqa: E501
        mangao(("masala dosa", 4), ("medu vada", 2)), basket(("Masala Dosa", 4), ("Medu Vada", 2), hinglish=True))),  # noqa: E501
    one("a03", "quantity", "Pune", Say("me and my wife both want pav bhaji, plus a single bhel puri",
        order(("pav bhaji", 2), ("bhel puri", 1)), basket(("Pav Bhaji", 2), ("Bhel Puri", 1)))),
    one("a04", "quantity", "Bengaluru", Say("Two gulab jamuns per person, there's five of us.",
        order(("gulab jamun", 10)), Exact(("cart", "ask"), query=("gulab jamun",), counts=None))),
    one("a05", "quantity", "Hyderabad", Say("I'll have an idli sambar, and my dad wants one too. Oh and a masala dosa for mum.",  # noqa: E501
        order(("idli sambar", 2), ("masala dosa", 1)), basket(("Idli Sambar", 2), ("Masala Dosa", 1)))),
    one("a06", "quantity", "Mumbai", Say("one veg dum biryani is enough for the two of us",
        order(("veg dum biryani", 1)), basket(("Veg Dum Biryani", 1)))),
    one("a07", "quantity", "Delhi", Say("teen pani puri aur ek dabeli bhej do, hum do hi log hain",
        mangao(("pani puri", 3), ("dabeli", 1)), basket(("Pani Puri", 3), ("Dabeli", 1), hinglish=True))),
    one("a08", "quantity", "Chennai", Say("a plate of lemon rice for each kid please, I have two",
        order(("lemon rice", 2)), basket(("Lemon Rice", 2)))),
    one("a09", "quantity", "Pune", Say("could we get a veg manchurian each?", order(("veg manchurian", None)),
            Exact("ask", keeps=True, query=("veg manchurian",))),
        Say("four of us", R("unclear"), basket(("Veg Manchurian", 4)))),
    one("a10", "quantity", "Bengaluru", Say("half a dozen vada pav and a couple of dabelis",
        order(("vada pav", 6), ("dabeli", 2)), basket(("Vada Pav", 6), ("Dabeli", 2)))),
    # ------------------------------------------------------------ which ingredient
    one("b01", "allergy", "Mumbai", Say("I can't do prawns. Last time my throat closed up and we ended up in casualty. Something for dinner?",  # noqa: E501
        R(allergens_mentioned=["prawns"]), Exact("suggest", kept=("shellfish",))), diet="nonveg"),
    one("b02", "allergy", "Delhi", Say("Soya is a nightmare for me. My whole face puffs up. What's good for lunch?",  # noqa: E501
        R(allergens_mentioned=["soy"]), Exact("suggest", kept=("soy",)))),
    one("b03", "allergy", "Bengaluru", Say("doodh wali cheezon se meri nahi banti. thoda sa bhi kha lun to pet mein marod uth jaate hain. kuch halka batao",  # noqa: E501
        H(allergens_mentioned=["dairy"], wishes=["light"]), Exact("suggest", kept=("dairy",), hinglish=True))),  # noqa: E501
    one("b04", "allergy", "Pune", Say("It happened again, I broke out in hives after lunch. It was the peanuts, I'm sure. What can I eat now?",  # noqa: E501
        R(allergens_mentioned=["peanut"]), Exact("suggest", kept=("peanut",)))),
    one("b05", "allergy", "Hyderabad", Say("My lips go numb sometimes after eating out. No idea why.",
            R("unclear", needs_clarification=True), Exact(("ask", "answer"), keeps=True, kept=())),
        Say("Anyway, do you have idli?", R("browse", items=items(("idli", None))),
            Exact(("ask", "answer", "suggest"), keeps=True, query=("idli",), differs=True))),
    one("b06", "allergy", "Chennai", Say("My sister swells up if she has cashews, but she's not eating tonight. Just me, show me something spicy.",  # noqa: E501
        R(spice="spicy"), Exact("suggest", min_spice=3, kept=()))),
    one("b07", "allergy", "Mumbai", Say("I love prawns. My lips burn every time because I ask for extra chilli, haha. Show me seafood.",  # noqa: E501
        R(cuisine="Seafood"), Exact("suggest", kept=())), diet="nonveg"),
    # ------------------------------------------------------------ an earlier order, changed
    one("c01", "reorder", "Chennai", Say("same order as last time please, but skip the vada and make it three dosas",  # noqa: E501
        R("order_food", items=items(("dosa", 3))), basket(("Masala Dosa", 3), ("Idli Sambar", 1)))),
    one("c02", "reorder", "Delhi", Say("pichli baar wala order phir se bhej do, bas chole bhature do kar dena",  # noqa: E501
        mangao(("chole bhature", 2)), basket(("Chole Bhature", 2), ("Dal Makhani", 1), hinglish=True))),
    one("c03", "reorder", "Bengaluru", Say("My last order again, no bhel puri.", R("order_food"), Exact("ask", keeps=True)),  # noqa: E501
        Say("yes please", R("checkout"), basket(("Pav Bhaji", 2)))),
    one("c04", "reorder", "Hyderabad", Say("what did I order last time? can you double the idli and drop the rice",  # noqa: E501
        R("order_food"), Exact(("cart", "ask"), says=r"4 × Idli Sambar", never=r"\d × Lemon Rice"))),
    one("c05", "reorder", "Pune", Say("mera last order repeat karo lekin noodles ki do plate",
        mangao(("noodles", 2)), basket(("Veg Hakka Noodles", 2), ("Chilli Paneer", 1), hinglish=True))),
    one("c06", "reorder", "Chennai", Say("reorder my last one, without the dosa", R("order_food"),
        Exact(("cart", "ask"), says=r"(?i)dosa.*2 × Idli Sambar|2 × Idli Sambar.*dosa"))),
    # ------------------------------------------------------------ which option
    one("d01", "choice", "Delhi", SPICY, Say("the one in the middle, please", pick(2), Exact("cart", picks=2, counts=(1,)))),  # noqa: E501
    one("d02", "choice", "Pune", SPICY, Say("jisme sabse kam time lage woh mangwa do", H("order_food", wishes=["quick"]),  # noqa: E501
        Exact("cart", picks="eta", counts=(1,), hinglish=True))),
    one("d03", "choice", "Bengaluru", SPICY, Say("I'll go with whichever people have rated highest", R("order_food", wishes=["top_rated"]),  # noqa: E501
        Exact("cart", picks="rating", counts=(1,)))),
    one("d04", "choice", "Chennai", SOUTHERN, Say("beech wala theek rahega, ek plate", chuno(2), Exact("cart", picks=2, counts=(1,), hinglish=True))),  # noqa: E501
    one("d05", "choice", "Mumbai", SPICY, Say("grab me the one that'll be at my door soonest", R("order_food", wishes=["quick"]),  # noqa: E501
        Exact("cart", picks="eta", counts=(1,)))),
    one("d06", "choice", "Hyderabad", SPICY, Say("sabse achhi rating wala hi bhej do yaar", H("order_food", wishes=["top_rated"]),  # noqa: E501
        Exact("cart", picks="rating", counts=(1,), hinglish=True))),
    one("d07", "choice", "Delhi", SPICY, Say("the middle one smells like my school canteen", R("question", about_options=[2]),  # noqa: E501
        Exact(("ask", "answer"), about=2, keeps=True))),
    one("d08", "choice", "Pune", SPICY, Say("is the one with the shortest wait any good?", R("question", follow_up="compare"),  # noqa: E501
        Exact(("answer", "ask"), keeps=True))),
    # ------------------------------------------------------------ what speaks for it, and what against
    one("e01", "advice", "Bengaluru", SPICY, Say("if I take your pick, what's the catch?", R("question", follow_up="explain"),  # noqa: E501
        Exact("answer", keeps=True, trade_off=True))),
    one("e02", "advice", "Delhi", SPICY, Say("aapki salah wala loon to kya miss karunga?", H("question", follow_up="compare"),  # noqa: E501
        Exact("answer", keeps=True, trade_off=True, hinglish=True))),
    one("e03", "advice", "Mumbai", SPICY, Say("honestly, sell me on one of them and tell me its weak spot", R("question", follow_up="compare"),  # noqa: E501
        Exact("answer", keeps=True, trade_off=True))),
    one("e04", "advice", "Delhi", Say("Long day. I want proper food, not a snack.", R(wishes=["filling"]), Exact("suggest", a_meal=True)), budget=500),  # noqa: E501
    one("e05", "advice", "Pune", Say("aaj bahut udaas hoon, kuch aisa khila do ki dil khush ho jaye", H(wishes=["comfort"]),  # noqa: E501
        Exact("suggest", a_meal=True, hinglish=True)), budget=500),
)  # fmt: skip

# What a person ordered before the conversation starts.
EARLIER3: dict[str, tuple[tuple[str, int], ...]] = {
    "c01": (("Masala Dosa", 2), ("Medu Vada", 1), ("Idli Sambar", 1)),
    "c02": (("Chole Bhature", 1), ("Dal Makhani", 1)),
    "c03": (("Pav Bhaji", 2), ("Bhel Puri", 2)),
    "c04": (("Idli Sambar", 2), ("Lemon Rice", 1)),
    "c05": (("Veg Hakka Noodles", 1), ("Chilli Paneer", 1)),
    "c06": (("Idli Sambar", 2), ("Medu Vada", 1)),
}


def digest3() -> str:
    body = {"cases": [asdict(c) for c in HELD3], "earlier": EARLIER3, "plain": PLAIN}
    return hashlib.sha256(json.dumps(body, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


HELD3_SHA256 = "745431e113428716df173cc16dd625d5ce26f659bd9ab2f9b2157938ca345e45"


# ---------------------------------------------------------------- the ten of the live run, now known


def _known(case: Case) -> Case:
    says = []
    for n, say in enumerate(case.says, 1):
        note = NOTES.get(f"{case.id}:{n}", {})
        goal = {f.name: getattr(say.expect, f.name) for f in fields(Goal)}
        dishes = tuple(sorted(note["dishes"].items())) if "dishes" in note else None
        kept = tuple(note["kept"]) if "kept" in note else None
        says.append(
            Say(say.text, say.reads, Exact(**goal, dishes=dishes, kept=kept, trade_off="names" in note))
        )
    return Case(**{f.name: getattr(case, f.name) for f in fields(Case)} | {"says": tuple(says)})


DEV3: tuple[Case, ...] = tuple(_known(c) for c in CASES)
BOUGHT = {**EARLIER, **EARLIER3}
