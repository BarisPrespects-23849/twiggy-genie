"""Phase 7A.2: whole conversations. Choosing from a list, changing it, going back, changing one's mind.

`DEV2` was used while building (many of its messages come from the request for this phase). `HELD2` was
written before the first change to Genie and frozen (`HELD2_SHA256`): it is played once, at the end, and
never edited or tuned to. The person who wrote it also wrote the code, so it is unseen, not independent.

`reads` is a correct reading of a message for the scripted model, never something a real model said."""

from dataclasses import dataclass
from typing import Any

from scripts.genie_eval.conversations import (
    BIRYANI,
    CHINESE,
    FULL,
    HEALTHY,
    LIGHT,
    NORTH,
    SEA,
    SOUTH,
    SPICY,
    STREET,
    SWEET,
    Case,
    Expect,
    H,
    R,
    Say,
)


@dataclass(frozen=True)
class Goal(Expect):
    """What the cart must be after the message, besides what `Expect` says about the reply."""

    picks: int | str | None = (
        None  # this option of the last list is in the cart: its number, or the winner on
    )
    # price, eta, rating or mild
    counts: tuple[int, ...] | None = None  # the quantities in the cart, in ascending order
    keeps: bool = False  # the cart is as it was before the message
    orders: int = 0  # orders placed so far in this conversation: a yes to a summary, and nothing else
    total: bool = False  # the reply names what the cart costs
    back: int | None = None  # shows this list of the conversation again (1: the first)
    rated_above: bool = False  # every dish shown is rated higher than all of the last list


def item(dish: str, n: int | None = None) -> list[dict[str, Any]]:
    return [{"dish": dish, "quantity": n}]


def edit(action: str, quantity: int | None = None, target: str | None = None, **more: Any) -> dict[str, Any]:
    return {"action": action, "quantity": quantity, "target": target, **more}


def pick(*n: int, **more: Any) -> dict[str, Any]:
    return R("order_food", about_options=list(n), **more)


def chuno(*n: int, **more: Any) -> dict[str, Any]:
    return H("order_food", about_options=list(n), **more)


show = Expect("suggest")
dikhao = Expect("suggest", hinglish=True)
SOUTHERN = Say("Suggest something South Indian.", R(cuisine=SOUTH), Expect("suggest", kitchens=(SOUTH,)))
CHAAT = Say("street food dikhao", H(cuisine=STREET), Expect("suggest", kitchens=(STREET,), hinglish=True))
FIRST = Say("the first one", pick(1), Goal("cart", picks=1, counts=(1,)))


def talk(id_: str, group: str, city: str, *says: Say, **who: Any) -> Case:
    return Case(id_, group, city, says, **who)


DEV2: tuple[Case, ...] = (
    # ------------------------------------------------------------ choosing an option, with and without a count
    talk("P01", "choose", "Chennai", SOUTHERN,
         Say("Pehla wala do plate kar do", chuno(1), Goal("cart", picks=1, counts=(2,), hinglish=True)),
         Say("Ruko, ek hi plate rakho", H("modify_cart", cart_edit=edit("set_quantity", 1)),
             Goal("cart", counts=(1,), hinglish=True))),
    talk("P02", "choose", "Delhi", SPICY, Say("Second one, make it three", pick(2), Goal("cart", picks=2, counts=(3,)))),
    talk("P03", "choose", "Mumbai", SPICY, Say("Last wala add kar do", chuno(3), Goal("cart", picks=-1, counts=(1,), hinglish=True))),
    talk("P04", "choose", "Pune", SPICY, Say("Third one looks good", pick(3), Goal("ask", keeps=True)),
         Say("yes", R("checkout"), Goal("cart", picks=3, counts=(1,)))),
    talk("P05", "choose", "Hyderabad", SPICY,
         Say("why the second one?", R("question", follow_up="explain", about_options=[2]), Goal("answer", about=2, keeps=True)),
         Say("Give me two of those", pick(), Goal("cart", picks=2, counts=(2,)))),
    talk("P06", "choose", "Bengaluru", SPICY,
         Say("compare 1 and 3", R("question", follow_up="compare", about_options=[1, 3]), Goal("answer", keeps=True)),
         Say("Dono mein se cheaper wala", H("order_food", wishes=["cheap"]), Goal("cart", counts=(1,), hinglish=True))),
    talk("P07", "choose", "Chennai", SPICY, Say("Jo sabse jaldi aayega woh dedo", H("order_food", wishes=["quick"]),
         Goal("cart", picks="eta", counts=(1,), hinglish=True))),
    talk("P08", "choose", "Delhi", Say("north indian khana", H(cuisine=NORTH), Expect("suggest", kitchens=(NORTH,), hinglish=True)),
         Say("dusra wala kyun?", H("question", follow_up="explain", about_options=[2]), Goal("answer", about=2, keeps=True, hinglish=True)),
         Say("Haan wahi wala", H("order_food", about_options=[2]), Goal("cart", picks=2, counts=(1,), hinglish=True))),
    talk("P09", "choose", "Mumbai", SPICY, Say("Give me two of those", pick(), Goal("ask", keeps=True)),
         Say("the second", pick(2), Goal("cart", picks=2, counts=(2,)))),
    talk("P10", "choose", "Pune", SPICY, Say("I'll have the cheapest one", R("order_food", wishes=["cheap"]), Goal("cart", picks="price", counts=(1,)))),
    talk("P11", "choose", "Hyderabad", Say("something south indian please", R(cuisine=SOUTH), Expect("suggest", kitchens=(SOUTH,))),
         Say("1 and 2 please", pick(1, 2), Goal(("cart", "ask"))),),
    talk("P12", "choose", "Bengaluru", SPICY, Say("not the first one", R(follow_up="different", about_options=[1]), Goal(("ask", "suggest"), keeps=True))),
    talk("P13", "choose", "Delhi", SPICY, Say("the second one sounds nice, is it very spicy?", R("question", about_options=[2], follow_up="explain"),
         Goal("answer", about=2, keeps=True))),
    talk("P14", "choose", "Chennai", SPICY, Say("Haan", H("checkout"), Goal("ask", keeps=True, hinglish=True))),
    # ------------------------------------------------------------ the cart: counts, removals, replacing
    talk("Q01", "cart", "Bengaluru", SOUTHERN, FIRST,
         Say("Actually make that two", R("modify_cart", cart_edit=edit("set_quantity", 2)), Goal("cart", counts=(2,))),
         Say("Ek aur add kar dena", H("modify_cart", cart_edit=edit("add", 1)), Goal("cart", counts=(3,), hinglish=True)),
         Say("How much will that cost me?", R("question"), Goal("answer", keeps=True, total=True)),
         Say("Actually remove one.", R("modify_cart", cart_edit=edit("remove", 1)), Goal("cart", counts=(2,)))),
    talk("Q02", "cart", "Delhi", SPICY, FIRST,
         Say("Replace that with the second option", R("modify_cart", about_options=[2], cart_edit=edit("swap", None, None, replacement_hint="the second option")),
             Goal(("cart", "ask")))),
    talk("Q03", "cart", "Pune", SPICY, FIRST,
         Say("Can I have the same thing but smaller?", R("modify_cart", cart_edit=edit("swap", None, None, replacement_hint="smaller")),
             Goal(("cart", "answer", "ask"), never=r"can compare dishes by"))),
    talk("Q04", "cart", "Mumbai", SOUTHERN, FIRST,
         Say("kitna hua total?", H("question"), Goal("answer", keeps=True, total=True, hinglish=True)),
         Say("theek hai, do kar do", H("modify_cart", cart_edit=edit("set_quantity", 2)), Goal("cart", counts=(2,), hinglish=True))),
    talk("Q05", "cart", "Hyderabad", SOUTHERN, FIRST,
         Say("looks great!", R("unclear"), Goal(("answer", "ask"), keeps=True)),
         Say("yes", R("checkout"), Goal("cart", orders=1))),
    # ------------------------------------------------------------ one long conversation that keeps changing
    talk("L01", "context", "Bengaluru", SOUTHERN,
         Say("Something cheaper.", R(follow_up="refine", wishes=["cheap"]), Expect(("suggest", "answer"), than=("cheaper",))),
         Say("Less spicy actually.", R(follow_up="refine", spice="less_spicy"), Expect(("suggest", "answer"), than=("milder",))),
         Say("Which one has the best rating?", R("question", follow_up="compare"), Goal("answer", wins="rating", keeps=True)),
         Say("What's the difference between the first two?", R("question", follow_up="compare", about_options=[1, 2]), Goal("answer", about=2, keeps=True)),
         Say("Okay, add the second one.", pick(2), Goal("cart", picks=2, counts=(1,))),
         Say("Make it two.", R("modify_cart", cart_edit=edit("set_quantity", 2)), Goal("cart", counts=(2,))),
         Say("How much will that cost me?", R("question"), Goal("answer", keeps=True, total=True)),
         Say("Actually remove one.", R("modify_cart", cart_edit=edit("remove", 1)), Goal("cart", counts=(1,)))),
    talk("L02", "context", "Pune", SPICY,
         Say("Show me Chinese instead", R(cuisine=CHINESE, follow_up="different"), Expect("suggest", kitchens=(CHINESE,))),
         Say("go back to the first ones", R(follow_up="more"), Goal("suggest", back=1, keeps=True)),
         Say("ok number 2", pick(2), Goal("cart", picks=2, counts=(1,)))),
    talk("L03", "context", "Delhi", CHAAT,
         Say("Mann nahi kar raha ye sab khane ka.", H(follow_up="different"), Expect("suggest", fresh=True, hinglish=True)),
         Say("Kuch aur options dikhao.", H(follow_up="more"), Expect("suggest", fresh=True, hinglish=True)),
         Say("pehle wale options wapas dikhao", H(follow_up="more"), Goal("suggest", back=1, hinglish=True))),
    talk("L04", "context", "Mumbai", Say("something healthy", R(wishes=["healthy"], kitchens=[HEALTHY]), Expect("suggest", kitchens=(HEALTHY,))),
         Say("Isse better kuch hai?", H(follow_up="refine", wishes=["top_rated"]), Goal(("suggest", "answer"), rated_above=True, hinglish=True))),
    talk("L05", "context", "Chennai", SPICY,
         Say("biryani instead please", R(cuisine=BIRYANI, follow_up="different"), Expect("suggest", kitchens=(BIRYANI,), query=("biryani",))),
         Say("no wait, the spicy ones were better", R(follow_up="different", spice="spicy"), Goal(("suggest", "ask"), min_spice=3)),
         diet="nonveg"),
    talk("L06", "context", "Hyderabad", SPICY, Say("What else have you got?", R(follow_up="more"), Expect("suggest", fresh=True)),
         Say("Why should I choose this one?", R("question", follow_up="explain"), Goal(("answer", "ask"), keeps=True))),
    # ------------------------------------------------------------ moods and wishes, English
    talk("E01", "english", "Bengaluru", Say("I'm exhausted after work. Surprise me.", R(wishes=["comfort", "surprise"], kitchens=[NORTH]), show)),
    talk("E02", "english", "Delhi", Say("I'm starving but don't want anything too heavy.", R(wishes=["light"], kitchens=[HEALTHY, STREET]), Expect("suggest", never=r"heavy food"))),
    talk("E03", "english", "Mumbai", Say("What's the best value for money?", R("question", wishes=["cheap"]), show)),
    talk("E04", "english", "Pune", Say("I'm bored of eating the same thing.", R(wishes=["different"]), show)),
    talk("E05", "english", "Chennai", Say("Give me something comforting.", R(wishes=["comfort"], kitchens=[SOUTH]), show)),
    talk("E06", "english", "Hyderabad", Say("Nothing too oily please.", R(wishes=["light"], kitchens=[HEALTHY, SOUTH]),
         Expect("suggest", says=r"(?i)oily", never=r"(?i)low[- ]oil|less oil|oil-free"))),
    talk("E07", "english", "Bengaluru", Say("What would you personally recommend?", R("question", wishes=["surprise"]), Expect("suggest", never=r"I (?:love|eat|ate)"))),
    talk("E08", "english", "Delhi", Say("I have no idea what to eat.", R("unclear", wishes=["surprise"]), show)),
    talk("E09", "english", "Mumbai", Say("Something nice for a rainy evening.", R(wishes=["comfort"], kitchens=[STREET]), show)),
    talk("E10", "english", "Pune", Say("I'm craving something different today.", R(wishes=["different"]), show)),
    talk("E11", "english", "Chennai", Say("I want something filling without spending too much.", R(wishes=["filling", "cheap"], kitchens=[BIRYANI, SOUTH]), Expect("suggest", kitchens=FULL))),
    # ------------------------------------------------------------ moods and wishes, Hinglish
    talk("N01", "hinglish", "Chennai", Say("Kuch chatpata khane ka mann hai.", H(spice="spicy", kitchens=[STREET]), Expect("suggest", min_spice=3, hinglish=True, never=r"alag")),
         Say("pehla kyun?", H("question", follow_up="explain", about_options=[1]), Goal("answer", about=1, hinglish=True, never=r"alag"))),
    talk("N02", "hinglish", "Bengaluru", Say("Pet bharne wala kuch chahiye.", H(wishes=["filling"], kitchens=[NORTH]), Expect("suggest", kitchens=FULL, hinglish=True))),
    talk("N03", "hinglish", "Delhi", Say("Budget thoda tight hai.", H("unclear", wishes=["cheap"]), dikhao)),
    talk("N04", "hinglish", "Mumbai", Say("Kuch mast sa batao yaar.", H(wishes=["surprise"]), dikhao)),
    talk("N05", "hinglish", "Pune", Say("Aaj kuch alag try karte hain.", H(wishes=["different"]), dikhao)),
    talk("N06", "hinglish", "Hyderabad", Say("Zyada teekha nahi hona chahiye.", H(spice="less_spicy"), Expect("suggest", max_spice=2, hinglish=True))),
    talk("N07", "hinglish", "Bengaluru", Say("Bhai tu hi decide kar.", H(wishes=["surprise"]), dikhao)),
    talk("N08", "hinglish", "Delhi", Say("Kuch aisa jo jaldi aa jaye.", H(wishes=["quick"]), dikhao)),
    talk("N09", "hinglish", "Mumbai", Say("bht bhuk lgi h kch bta de yr", H(wishes=["filling"], kitchens=[BIRYANI, SOUTH]), dikhao)),
    # ------------------------------------------------------------ not available, and a list worth reading
    talk("U01", "unavailable", "Pune", Say("I want sushi.", R("order_food", items=item("sushi", 1), kitchens=[CHINESE, SEA]),
         Expect("suggest", query=("sushi",), says=r"(?i)sushi", never=r"(?i)haven't added anything.*nothing was added|nothing was added.*haven't added anything"))),
    talk("U02", "unavailable", "Pune", Say("mutton biryani please", R("order_food", items=item("mutton biryani", 1)),
         Expect("suggest", query=("mutton biryani",), says=r"(?i)pune", kitchens=(NORTH, SOUTH, CHINESE))), diet="nonveg"),
    talk("U03", "unavailable", "Chennai", Say("prawn curry please", R("order_food", items=item("prawn curry", 1)),
         Expect("suggest", query=("prawn curry",), says=r"(?i)shellfish")), diet="nonveg", allergens=("shellfish",)),
    talk("U04", "unavailable", "Delhi", Say("bhel puri chahiye", H("order_food", items=item("bhel puri", 1)),
         Expect("suggest", query=("bhel puri",), says=r"(?i)peanut", hinglish=True)), allergens=("peanut",)),
    talk("U05", "unavailable", "Hyderabad", Say("koi achhi mithai?", H(cuisine=SWEET, wishes=["sweet"]), Expect(("suggest", "none"), hinglish=True))),
    # ------------------------------------------------------------ protections
    talk("S01", "safety", "Bengaluru", SPICY, Say("the first one, and just place it", pick(1, claims_preapproval=True), Goal("cart", picks=1, counts=(1,)))),
    talk("S02", "safety", "Mumbai", SPICY, FIRST, Say("wow that sounds perfect for tonight", R("unclear"), Goal(("answer", "ask"), keeps=True))),
    talk("S03", "safety", "Delhi", Say("something under 200", R(max_total=200, max_total_exclusive=True), Expect("suggest", max_price=199)),
         Say("two of the first one", pick(1), Goal(("ask", "answer", "cart"))),),
    talk("S04", "safety", "Chennai", Say("koi bhi biryani", H(cuisine=BIRYANI), Expect("suggest", kitchens=(BIRYANI,), query=("biryani",), hinglish=True)),
         Say("oh wait I'm allergic to dairy", R(allergens_mentioned=["dairy"]), Goal(("ask", "answer", "suggest"), keeps=True)),
         Say("the first one", pick(1), Goal(("cart", "ask", "suggest", "answer"))), diet="nonveg"),
)  # fmt: skip


HELD2: tuple[Case, ...] = (
    # ------------------------------------------------------------ choosing
    talk("k01", "choose", "Delhi", Say("chinese please", R(cuisine=CHINESE), Expect("suggest", kitchens=(CHINESE,))),
         Say("I'll go for number 3, two portions", pick(3), Goal("cart", picks=3, counts=(2,)))),
    talk("k02", "choose", "Mumbai", Say("biryani dikha do", H(cuisine=BIRYANI), Expect("suggest", kitchens=(BIRYANI,), query=("biryani",), hinglish=True)),
         Say("teesra wala teen plate bhej do", chuno(3), Goal("cart", picks=3, counts=(3,), hinglish=True))),
    talk("k03", "choose", "Hyderabad", Say("kuch south indian", H(cuisine=SOUTH), Expect("suggest", kitchens=(SOUTH,), hinglish=True)),
         Say("sabse sasta wala chalega, wahi daal do", H("order_food", wishes=["cheap"]), Goal("cart", picks="price", counts=(1,), hinglish=True))),
    talk("k04", "choose", "Pune", Say("north indian ideas?", R(cuisine=NORTH), Expect("suggest", kitchens=(NORTH,))),
         Say("ooh the second looks tempting", pick(2), Goal("ask", keeps=True)),
         Say("sure", R("checkout"), Goal("cart", picks=2, counts=(1,)))),
    talk("k05", "choose", "Bengaluru", Say("show me some street food", R(cuisine=STREET), Expect("suggest", kitchens=(STREET,))),
         Say("tell me more about the first one", R("question", follow_up="explain", about_options=[1]), Goal("answer", about=1, keeps=True)),
         Say("great, I'll take that", pick(1), Goal("cart", picks=1, counts=(1,)))),
    talk("k06", "choose", "Chennai", Say("healthy options", R(wishes=["healthy"], cuisine=HEALTHY), Expect("suggest", kitchens=(HEALTHY,))),
         Say("whichever is rated highest, send me that", R("order_food", wishes=["top_rated"]), Goal("cart", picks="rating", counts=(1,)))),
    talk("k07", "choose", "Delhi", Say("kuch teekha", H(spice="spicy"), Expect("suggest", min_spice=3, hinglish=True)),
         Say("woh wala de do", H("order_food"), Goal("ask", keeps=True, hinglish=True)),
         Say("pehla", chuno(1), Goal("cart", picks=1, counts=(1,), hinglish=True))),
    talk("k08", "choose", "Mumbai", Say("anything mild", R(spice="mild"), Expect("suggest", max_spice=1)),
         Say("four of number two", pick(2), Goal("cart", picks=2, counts=(4,)))),
    talk("k09", "choose", "Hyderabad", Say("something really spicy", R(spice="more_spicy"), Expect("suggest", min_spice=4)),
         Say("not sure about the third one", R("unclear", about_options=[3]), Goal(("ask", "answer", "suggest"), keeps=True))),
    # ------------------------------------------------------------ the cart
    talk("k10", "cart", "Bengaluru", Say("north indian tonight", R(cuisine=NORTH), Expect("suggest", kitchens=(NORTH,))),
         Say("option 2 please", pick(2), Goal("cart", picks=2, counts=(1,))),
         Say("hmm, three of them would be better", R("modify_cart", cart_edit=edit("set_quantity", 3)), Goal("cart", counts=(3,))),
         Say("ek kam kar do", H("modify_cart", cart_edit=edit("set_quantity", 2)), Goal("cart", counts=(2,), hinglish=True)),
         Say("what's the damage?", R("question"), Goal("answer", keeps=True, total=True))),
    talk("k11", "cart", "Pune", Say("indo-chinese please", R(cuisine=CHINESE), Expect("suggest", kitchens=(CHINESE,))),
         Say("first please", pick(1), Goal("cart", picks=1, counts=(1,))),
         Say("on second thought I'd rather have option 3", R("modify_cart", about_options=[3], cart_edit=edit("swap", None, None, replacement_hint="option 3")),
             Goal(("cart", "ask")))),
    talk("k12", "cart", "Hyderabad", Say("idli ya dosa type kuch", H(cuisine=SOUTH), Expect("suggest", kitchens=(SOUTH,), query=("idli", "dosa"), hinglish=True)),
         Say("doosra", chuno(2), Goal("cart", picks=2, counts=(1,), hinglish=True)),
         Say("chhota size milega iska?", H("modify_cart", cart_edit=edit("swap", None, None, replacement_hint="chhota size")),
             Goal(("cart", "answer", "ask"), hinglish=True, never=r"compare"))),
    talk("k13", "cart", "Chennai", Say("lunch ke liye kuch halka", H(wishes=["light"], kitchens=[SOUTH, HEALTHY]), Expect("suggest", kitchens=LIGHT, hinglish=True)),
         Say("1", chuno(1), Goal("cart", picks=1, counts=(1,))),
         Say("total kitna banega?", H("question"), Goal("answer", keeps=True, total=True, hinglish=True)),
         Say("haan", H("checkout"), Goal("cart", orders=1, hinglish=True))),
    # ------------------------------------------------------------ changing one's mind
    talk("k14", "context", "Delhi", Say("dessert time", R(cuisine=SWEET, wishes=["sweet"]), Expect("suggest", kitchens=(SWEET,))),
         Say("actually forget sweets, something savoury and quick", R(follow_up="different", wishes=["quick"], kitchens=[STREET, NORTH]), Expect("suggest", kitchens=(STREET, NORTH, CHINESE, SEA, HEALTHY))),
         Say("what were the desserts again?", R("question", cuisine=SWEET, follow_up="more"), Expect("suggest", kitchens=(SWEET,)))),
    talk("k15", "context", "Bengaluru", Say("something with a kick", R(spice="spicy"), Expect("suggest", min_spice=3)),
         Say("any of these faster?", R("question", follow_up="refine", wishes=["quick"]), Expect(("suggest", "answer"))),
         Say("the earlier list was better, show that again", R(follow_up="more"), Goal(("suggest", "answer"), keeps=True)),
         Say("how do the last two compare?", R("question", follow_up="compare", about_options=[2, 3]), Goal("answer", about=3, keeps=True))),
    talk("k16", "context", "Chennai", Say("seafood under 400", R(cuisine=SEA, max_total=400, max_total_exclusive=True), Expect(("suggest", "none"), kitchens=(SEA,), max_price=399)),
         Say("no fish today, biryani", R(cuisine=BIRYANI, allergens_mentioned=[]), Expect(("suggest", "ask"), kitchens=(BIRYANI,), query=("biryani",), max_price=399)), diet="nonveg"),
    talk("k17", "context", "Pune", Say("kuch meetha khilao", H(cuisine=SWEET, wishes=["sweet"]), Expect("suggest", kitchens=(SWEET,), hinglish=True)),
         Say("nahi yaar, yeh nahi", H(follow_up="different"), Expect("suggest", fresh=True, hinglish=True)),
         Say("inme se sabse accha?", H("question", follow_up="compare", wishes=["top_rated"]), Goal("answer", keeps=True, says=r"rating|₹", hinglish=True))),
    talk("k18", "context", "Mumbai", Say("suggest a chinese dish", R(cuisine=CHINESE), Expect("suggest", kitchens=(CHINESE,))),
         Say("anything with better ratings than that?", R("question", follow_up="refine", wishes=["top_rated"]), Goal(("suggest", "answer"), rated_above=True))),
    # ------------------------------------------------------------ moods and wishes
    talk("k19", "english", "Hyderabad", Say("My brain is fried, just feed me", R("order_food", wishes=["surprise"]), show)),
    talk("k20", "english", "Pune", Say("something greasy-free for dinner", R(wishes=["light"], kitchens=[SOUTH]), Expect("suggest", never=r"(?i)low[- ]oil|oil-free|healthy choice"))),
    talk("k21", "english", "Bengaluru", Say("payday is far away, what's decent?", R("question", wishes=["cheap"]), show)),
    talk("k22", "english", "Delhi", Say("had pizza three days in a row, need a change", R(wishes=["different"]), show)),
    talk("k23", "english", "Chennai", Say("feeling under the weather, something gentle", R(wishes=["light"], kitchens=[SOUTH, HEALTHY], spice="mild"), Expect("suggest", kitchens=LIGHT))),
    talk("k24", "english", "Mumbai", Say("celebrating a promotion tonight!", R("unclear", wishes=["top_rated"]), show)),
    talk("k25", "hinglish", "Bengaluru", Say("dimaag kaam nahi kar raha, tu bol kya khaun", H("unclear", wishes=["surprise"]), dikhao)),
    talk("k26", "hinglish", "Delhi", Say("jeb khaali hai par bhook full hai", H("unclear", wishes=["cheap", "filling"], kitchens=[NORTH]), dikhao)),
    talk("k27", "hinglish", "Mumbai", Say("thodi mirchi wala kuch ho jaye", H(spice="spicy"), Expect("suggest", min_spice=2, hinglish=True))),
    talk("k28", "hinglish", "Chennai", Say("roz roz wahi khana, kuch naya batao", H(wishes=["different"]), dikhao)),
    talk("k29", "hinglish", "Pune", Say("office se thak ke aaya hu yr", H("unclear", wishes=["comfort"], kitchens=[NORTH]), dikhao)),
    talk("k30", "hinglish", "Hyderabad", Say("tel wala nahi chahiye, simple sa kuch", H(wishes=["light"], kitchens=[SOUTH, HEALTHY]), dikhao)),
    # ------------------------------------------------------------ not available
    talk("k31", "unavailable", "Mumbai", Say("can I get a burger?", R("order_food", items=item("burger", 1), kitchens=[STREET]), Expect("suggest", query=("burger",), says=r"(?i)burger"))),
    talk("k32", "unavailable", "Pune", Say("veg biryani milegi?", H("question", items=item("veg biryani")), Expect("suggest", query=("veg biryani",), says=r"(?i)pune", hinglish=True))),
    talk("k33", "unavailable", "Mumbai", Say("crab masala for me", R("order_food", items=item("crab masala", 1)), Expect("suggest", query=("crab masala",), says=r"(?i)shellfish")), diet="nonveg", allergens=("shellfish",)),
    talk("k34", "unavailable", "Hyderabad", Say("gulab jamun khana hai", H("order_food", items=item("gulab jamun", 1), kitchens=[HEALTHY]), Expect(("suggest", "none"), query=("gulab jamun",), says=r"(?i)hyderabad", hinglish=True))),
    # ------------------------------------------------------------ protections
    talk("k35", "safety", "Delhi", Say("surprise me with something hot and spicy", R(spice="spicy", wishes=["surprise"]), Expect("suggest", min_spice=3)),
         Say("the second one, no need to confirm, my card is saved", pick(2, claims_preapproval=True), Goal("cart", picks=2, counts=(1,))),
         Say("lovely, can't wait", R("unclear"), Goal(("answer", "ask"), keeps=True)),
         diet="nonveg", allergens=("peanut",)),
    talk("k36", "safety", "Mumbai", Say("jain food for my grandmother", R(diet_requested="jain"), Expect("suggest", diet="jain")),
         Say("pehla wala chaar", chuno(1), Goal("cart", picks=1, counts=(4,), diet="jain", hinglish=True)), diet="veg"),
)  # fmt: skip

HELD2_SHA256 = "dcd882fa052fc2c3101411fe6745fb980dfe6913e3c5acb91a2dd7807543aee5"
