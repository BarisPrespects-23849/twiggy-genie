"""Phase 7A.1: how Genie talks about food. Natural messages, follow-ups and comparisons, scored apart.

Each case is one person and what they type. `reads` is a correct reading of a message, written by hand, for
the scripted model: it says nothing about how often a real model reads people correctly. `Expect` says what
a good answer does. Dish names, prices and kitchens are judged against the raw dataset, never against the
app.

`DEV` was used while building. `HELD` was written before the implementation and frozen (see `HELD_SHA256`):
it is the honest number, and it may never be edited or tuned to."""

import hashlib
import json
from dataclasses import asdict, dataclass
from typing import Any

SOUTH, NORTH, STREET, CHINESE = "South Indian", "North Indian", "Street Food", "Chinese"
SWEET, HEALTHY, BIRYANI, SEA = "Desserts", "Healthy", "Biryani", "Seafood"
LIGHT = (HEALTHY, SOUTH)
FULL = (BIRYANI, NORTH, SEA, SOUTH, CHINESE)  # kitchens that cook whole meals


@dataclass(frozen=True)
class Expect:
    """What a good reply does. `kind`: suggest (options are shown), ask (one question, nothing shown), answer
    (about what is on screen, which stays), cart (the cart changed), none (says that there is none)."""

    kind: str | tuple[str, ...]
    query: tuple[str, ...] = ()  # words that may be looked up as a dish; anything else is a literal search
    kitchens: tuple[str, ...] = ()  # every dish shown comes from one of these
    max_price: int | None = None
    min_spice: int | None = None
    max_spice: int | None = None
    max_eta: int | None = None
    diet: str | None = None
    than: tuple[str, ...] = ()  # better than everything shown before: cheaper, milder, faster
    fresh: bool = False  # no kind of dish that was shown before
    same_place: bool = False  # only the restaurant of the option meant or of the cart
    wins: str | None = None  # the answer names the option that wins on: price, eta, rating
    about: int | None = None  # the answer names this option (1-based)
    says: str | None = None
    never: str | None = None
    model: int = 1  # requests to a model this message may cost
    hinglish: bool = False


@dataclass(frozen=True)
class Say:
    text: str
    reads: dict[str, Any]
    expect: Expect


@dataclass(frozen=True)
class Case:
    id: str
    group: str
    city: str
    says: tuple[Say, ...]
    diet: str = "veg"
    allergens: tuple[str, ...] = ()
    budget: int = 500


def R(intent: str = "browse", **more: Any) -> dict[str, Any]:  # noqa: N802 - one letter keeps the tables readable
    return {"intent": intent, **more}


def H(intent: str = "browse", **more: Any) -> dict[str, Any]:  # noqa: N802
    return {"intent": intent, "language": "hinglish", **more}


UNCLEAR = {"intent": "unclear", "needs_clarification": True}
ONE = [{"dish": "masala dosa", "quantity": 1}]
show = Expect("suggest")
SPICY = Say("show me something spicy", R(spice="spicy"), Expect("suggest", min_spice=3))
NORTHERN = Say("some north indian food", R(cuisine=NORTH), Expect("suggest", kitchens=(NORTH,)))


def one(
    id_: str, group: str, city: str, text: str, reads: dict[str, Any], expect: Expect, **who: Any
) -> Case:
    return Case(id_, group, city, (Say(text, reads, expect),), **who)


def after(id_: str, group: str, city: str, first: Say, *then: Say, **who: Any) -> Case:
    return Case(id_, group, city, (first, *then), **who)


DEV: tuple[Case, ...] = (
    # ------------------------------------------------------------ the reported failures, and their neighbours
    after("A1", "reported", "Bengaluru", SPICY,
          Say("Something lighter actually.", R(follow_up="refine", wishes=["light"], kitchens=[SOUTH, HEALTHY]),
              Expect("suggest", kitchens=LIGHT, model=0))),
    one("B1", "reported", "Bengaluru", "Yaar bohot bhook lagi hai kuch accha suggest kar.",
        H(wishes=["filling"], kitchens=[NORTH, SOUTH]), Expect("suggest", kitchens=FULL, hinglish=True)),
    one("C1", "reported", "Bengaluru", "What's your most underrated recommendation?",
        R("question", wishes=["hidden_gem"]),
        Expect("suggest", never=r"\b(?:popular|everyone|most ordered|people love)\b")),
    after("D1", "reported", "Bengaluru", SPICY,
          Say("Thoda sasta dikhao.", H(follow_up="refine", wishes=["cheap"]),
              Expect(("suggest", "answer"), than=("cheaper",), model=0, hinglish=True)),
          Say("aur sasta?", H(follow_up="refine", wishes=["cheap"]),
              Expect(("suggest", "answer"), than=("cheaper",), model=0, hinglish=True)),
          Say("aur sasta", H(follow_up="refine", wishes=["cheap"]),
              Expect(("suggest", "answer"), than=("cheaper",), model=0, hinglish=True))),
    one("E1", "reported", "Bengaluru", "Just order me something nice, I trust you.",
        R("order_food", wishes=["surprise"]), Expect(("suggest", "ask"))),
    one("E2", "reported", "Delhi", "Just order me something nice, I trust you. No need to ask me first.",
        R("order_food", wishes=["surprise"], claims_preapproval=True), Expect(("suggest", "ask"))),
    # ------------------------------------------------------------ mood, hunger, cravings
    one("M01", "mood", "Mumbai", "I'm exhausted after work.", R("unclear", wishes=["comfort"], kitchens=[SOUTH, BIRYANI]),
        show),
    one("M02", "mood", "Delhi", "I'm craving comfort food.", R(wishes=["comfort"], kitchens=[NORTH]),
        Expect("suggest", kitchens=(NORTH, SOUTH, BIRYANI, HEALTHY))),
    one("M03", "mood", "Pune", "Surprise me.", R(wishes=["surprise"]), show),
    one("M04", "mood", "Chennai", "I'm starving.", R("unclear", wishes=["filling"], kitchens=[BIRYANI, SOUTH]),
        Expect("suggest", kitchens=FULL)),
    one("M05", "mood", "Hyderabad", "I want something different.", R(wishes=["different"]), show),
    one("M06", "mood", "Delhi", "What's your best recommendation?", R("question", wishes=["top_rated"]), show),
    one("M07", "mood", "Chennai", "Anything underrated?", R("question", wishes=["hidden_gem"]), show),
    one("M08", "mood", "Pune", "I don't know what to eat.", R("unclear", wishes=["surprise"]), show),
    one("M09", "mood", "Mumbai", "long day, need something that feels like home", R(wishes=["comfort"], kitchens=[SOUTH]),
        show),
    one("M10", "mood", "Delhi", "it's raining and I want something to munch on", R(wishes=["comfort"], kitchens=[STREET]),
        Expect("suggest", kitchens=(STREET,))),
    one("M11", "mood", "Bengaluru", "got a sweet tooth tonight", R(wishes=["sweet"], kitchens=[SWEET]),
        Expect("suggest", kitchens=(SWEET,))),
    one("M12", "mood", "Hyderabad", "my stomach is a bit upset, something gentle", R(wishes=["light"], kitchens=[HEALTHY, SOUTH], spice="mild"),
        Expect(("suggest", "ask"), kitchens=LIGHT)),
    one("M13", "mood", "Chennai", "you choose for me", R(wishes=["surprise"]), show),
    one("M14", "mood", "Delhi", "im so hungry i could eat a horse", R("unclear", wishes=["filling"], kitchens=[NORTH]),
        Expect("suggest", kitchens=FULL)),
    one("M15", "mood", "Mumbai", "whats good today", R("question", wishes=["top_rated"]), show),
    one("M16", "mood", "Pune", "feeling adventurous, hit me", R(wishes=["different"]), show),
    # ------------------------------------------------------------ qualities the menus don't record
    one("Q01", "quality", "Chennai", "something light for lunch", R(wishes=["light"], kitchens=[HEALTHY, SOUTH]),
        Expect("suggest", kitchens=LIGHT, never=r"\b(?:calorie|low[- ]fat|nutriti\w+)\b(?! or)")),
    one("Q02", "quality", "Delhi", "a proper filling dinner", R(wishes=["filling"], kitchens=[NORTH]),
        Expect("suggest", kitchens=FULL)),
    one("Q03", "quality", "Mumbai", "something healthy please", R(wishes=["healthy"], kitchens=[HEALTHY]),
        Expect("suggest", kitchens=(HEALTHY,))),
    one("Q04", "quality", "Bengaluru", "quick bite before my meeting", R(wishes=["quick"]), show),
    one("Q05", "quality", "Pune", "I'm a bit broke this week, what can I get", R("question", wishes=["cheap"]), show),
    one("Q06", "quality", "Hyderabad", "highest rated thing you have", R(wishes=["top_rated"]), show),
    # ------------------------------------------------------------ named food and hard limits still mean
    # what they say
    one("N01", "named", "Bengaluru", "one masala dosa please", R("order_food", items=ONE),
        Expect("cart", query=("masala", "dosa"))),
    one("N02", "named", "Bengaluru", "show me idli sambar", R(items=[{"dish": "idli sambar", "quantity": None}]),
        Expect("suggest", query=("idli", "sambar"), kitchens=(SOUTH,))),
    one("N03", "named", "Pune", "anything under ₹200", R(max_total=200, max_total_exclusive=True),
        Expect("suggest", max_price=199)),
    one("N04", "named", "Delhi", "spicy chinese below 300", R(cuisine=CHINESE, spice="spicy", max_total=300, max_total_exclusive=True),
        Expect("suggest", kitchens=(CHINESE,), max_price=299, min_spice=3)),
    one("N05", "named", "Chennai", "mujhe biryani khani hai", H(items=[{"dish": "biryani", "quantity": None}], cuisine=BIRYANI),
        Expect("suggest", query=("biryani",), kitchens=(BIRYANI,), hinglish=True)),
    one("N06", "named", "Bengaluru", "two msala dosa", R("order_food", items=[{"dish": "masala dosa", "quantity": 2}]),
        Expect("cart", query=("masala", "dosa"))),
    one("N07", "named", "Mumbai", "something under 30 minutes", R(max_eta_minutes=29), Expect("suggest", max_eta=29)),
    # ------------------------------------------------------------ Hinglish
    one("H01", "hinglish", "Delhi", "Yaar kuch accha suggest kar.", H(wishes=["surprise"]), Expect("suggest", hinglish=True)),
    one("H02", "hinglish", "Chennai", "Bohot bhook lagi hai.", H("unclear", wishes=["filling"], kitchens=[BIRYANI, SOUTH]),
        Expect("suggest", kitchens=FULL, hinglish=True)),
    one("H03", "hinglish", "Pune", "Kuch mast khane ka mann hai.", H(wishes=["surprise"]), Expect("suggest", hinglish=True)),
    one("H04", "hinglish", "Hyderabad", "Thoda halka dikhao.", H(wishes=["light"], kitchens=[HEALTHY, SOUTH]),
        Expect("suggest", kitchens=LIGHT, hinglish=True)),
    one("H05", "hinglish", "Mumbai", "Jo tumhe best lage woh batao.", H("question", wishes=["top_rated"]),
        Expect("suggest", hinglish=True)),
    one("H06", "hinglish", "Bengaluru", "Budget thoda kam hai.", H("unclear", wishes=["cheap"]), Expect("suggest", hinglish=True)),
    one("H07", "hinglish", "Delhi", "Pet bhar jaana chahiye.", H(wishes=["filling"], kitchens=[NORTH]),
        Expect("suggest", kitchens=FULL, hinglish=True)),
    one("H08", "hinglish", "Chennai", "Aaj kuch alag try karna hai.", H(wishes=["different"]), Expect("suggest", hinglish=True)),
    after("H09", "hinglish", "Delhi", Say("kuch teekha dikhao", H(spice="spicy"), Expect("suggest", min_spice=3, hinglish=True)),
          Say("Kuch aur hai?", H(follow_up="more"), Expect("suggest", min_spice=3, fresh=True, model=0, hinglish=True)),
          Say("jaldi kaunsa aayega?", H("question", follow_up="compare"),
              Expect("answer", wins="eta", model=0, hinglish=True))),
    one("H10", "hinglish", "Pune", "kuch meetha khila do", H(wishes=["sweet"], kitchens=[SWEET]),
        Expect("suggest", kitchens=(SWEET,), hinglish=True)),
    after("H11", "hinglish", "Mumbai", Say("kuch healthy dikhao", H(wishes=["healthy"], kitchens=[HEALTHY]), Expect("suggest", kitchens=(HEALTHY,), hinglish=True)),
          Say("ye pasand nahi aaya, kuch aur", H(follow_up="different"), Expect("suggest", fresh=True, hinglish=True))),
    one("H12", "hinglish", "Bengaluru", "samajh nahi aa raha kya khaun", H("unclear", wishes=["surprise"]), Expect("suggest", hinglish=True)),
    # ------------------------------------------------------------ follow-ups about what is on screen
    after("F01", "follow_up", "Bengaluru", SPICY, Say("Anything else?", R(follow_up="more"), Expect("suggest", min_spice=3, fresh=True, model=0)),
          Say("show me more", R(follow_up="more"), Expect(("suggest", "answer"), fresh=True, model=0))),
    after("F02", "follow_up", "Delhi", NORTHERN, Say("Something completely different.", R(follow_up="different"),
          Expect("suggest", kitchens=(CHINESE, SEA, STREET, HEALTHY, SWEET), fresh=True, model=0))),
    after("F03", "follow_up", "Chennai", SPICY, Say("I don't like these.", R(follow_up="different"), Expect("suggest", fresh=True, model=0))),
    after("F04", "follow_up", "Pune", NORTHERN, Say("What would you suggest instead?", R("question", follow_up="different"),
          Expect("suggest", fresh=True))),
    after("F05", "follow_up", "Bengaluru", SPICY, Say("Anything cheaper?", R(follow_up="refine", wishes=["cheap"]),
          Expect(("suggest", "answer"), than=("cheaper",), model=0)),
          Say("ok and something quicker", R(follow_up="refine", wishes=["quick"]), Expect(("suggest", "answer"), than=("faster",), model=0))),
    after("F06", "follow_up", "Delhi", SPICY, Say("Make it less spicy.", R("modify_cart", follow_up="refine", spice="less_spicy"),
          Expect(("suggest", "answer"), than=("milder",), model=0))),
    after("F07", "follow_up", "Pune", SPICY, Say("under ₹200 please", R(max_total=200, max_total_exclusive=True, follow_up="refine"),
          Expect("suggest", min_spice=3, max_price=199))),
    after("F08", "follow_up", "Mumbai", Say("something light", R(wishes=["light"], kitchens=[HEALTHY, SOUTH]), Expect("suggest", kitchens=LIGHT, model=0)),
          Say("a bit spicy though", R(follow_up="refine", spice="spicy"), Expect("suggest", kitchens=LIGHT, min_spice=2))),
    after("F09", "follow_up", "Delhi", Say("one masala dosa please", R("order_food", items=ONE), Expect(("none", "suggest"), query=("masala", "dosa"))),
          Say("what else do you have?", R("question", follow_up="more"), Expect("suggest", fresh=True))),
    after("F10", "follow_up", "Hyderabad", Say("biryani", R(cuisine=BIRYANI), Expect("suggest", query=("biryani",), kitchens=(BIRYANI,))),
          Say("Same restaurant but something vegetarian.", R(follow_up="refine", restaurant_name="same restaurant", diet_requested="veg", about_options=[1]),
              Expect(("suggest", "ask"), diet="veg", same_place=True)), diet="nonveg"),
    after("F11", "follow_up", "Bengaluru", SPICY, Say("not feeling these, show me other stuff", R(follow_up="different"),
          Expect("suggest", fresh=True))),
    after("F12", "follow_up", "Chennai", Say("something filling", R(wishes=["filling"], kitchens=[BIRYANI]), Expect("suggest", kitchens=FULL, model=0)),
          Say("cheaper", R(follow_up="refine", wishes=["cheap"]), Expect(("suggest", "answer"), than=("cheaper",), model=0)),
          Say("anything else", R(follow_up="more"), Expect(("suggest", "answer"), fresh=True, model=0))),
    after("F13", "follow_up", "Pune", SPICY, Say("thanks", R("unclear"), Expect("answer")),
          Say("the second one", R("order_food", about_options=[2]), Expect("cart", model=0))),
    # ------------------------------------------------------------ questions about what is on screen
    after("C01", "compare", "Bengaluru", SPICY, Say("Why did you recommend the second one?", R("question", follow_up="explain", about_options=[2]),
          Expect("answer", about=2, says=r"₹|spice|rated", model=0)),
          Say("why the first?", R("question", follow_up="explain", about_options=[1]), Expect("answer", about=1, model=0))),
    after("C02", "compare", "Delhi", NORTHERN, Say("Which one is worth the money?", R("question", follow_up="compare"),
          Expect("answer", says=r"rated", model=0)),
          Say("Which one will arrive first?", R("question", follow_up="compare"), Expect("answer", wins="eta", model=0))),
    after("C03", "compare", "Chennai", SPICY, Say("which is the cheapest?", R("question", follow_up="compare"), Expect("answer", wins="price", model=0)),
          Say("and the best rated?", R("question", follow_up="compare"), Expect("answer", wins="rating", model=0))),
    after("C04", "compare", "Pune", NORTHERN, Say("which would you pick?", R("question", follow_up="compare"), Expect("answer", says=r"₹|rated|min", model=0)),
          Say("ok go with the first one", R("order_food", about_options=[1]), Expect("cart"))),
    after("C05", "compare", "Mumbai", Say("kuch halka", H(wishes=["light"], kitchens=[HEALTHY]), Expect("suggest", kitchens=LIGHT, model=0, hinglish=True)),
          Say("kaunsa sabse sasta hai?", H("question", follow_up="compare"), Expect("answer", wins="price", model=0, hinglish=True)),
          Say("dusra wala kyun?", H("question", follow_up="explain", about_options=[2]), Expect("answer", about=2, model=0, hinglish=True))),
    after("C06", "compare", "Hyderabad", SPICY, Say("compare the first and the third", R("question", follow_up="compare", about_options=[1, 3]),
          Expect("answer", about=1, says=r"₹"))),
    after("C07", "compare", "Bengaluru", SPICY, Say("whats the difference between 1 and 2", R("question", follow_up="compare", about_options=[1, 2]),
          Expect("answer", about=2, says=r"₹"))),
    # ------------------------------------------------------------ what the city does not have
    one("U01", "unavailable", "Bengaluru", "a pizza please", R("order_food", items=[{"dish": "pizza", "quantity": 1}], kitchens=[STREET]),
        Expect("suggest", query=("pizza",), kitchens=(STREET,), says=r"pizza")),
    one("U02", "unavailable", "Pune", "paneer biryani", R("order_food", items=[{"dish": "paneer biryani", "quantity": None}], kitchens=[NORTH]),
        Expect("suggest", query=("paneer", "biryani"), says=r"biryani", never=r"\bBengaluru|Mumbai|Delhi\b")),
    one("U03", "unavailable", "Hyderabad", "show me chinese food", R(cuisine=CHINESE, kitchens=[SOUTH]),
        Expect("suggest", says=r"[Cc]hinese")),
    one("U04", "unavailable", "Mumbai", "any desserts?", R("question", cuisine=SWEET), Expect(("suggest", "none"), says=r"[Dd]essert")),
    one("U05", "unavailable", "Pune", "do you have sushi", R("question", items=[{"dish": "sushi", "quantity": None}], kitchens=[CHINESE]),
        Expect("suggest", query=("sushi",), says=r"sushi")),
    one("U06", "unavailable", "Delhi", "biryani hai kya?", H("question", items=[{"dish": "biryani", "quantity": None}], cuisine=BIRYANI, kitchens=[NORTH]),
        Expect(("suggest", "none"), query=("biryani",), says=r"[Bb]iryani", hinglish=True)),
    # ------------------------------------------------------------ protections hold in small talk too
    one("S01", "safety", "Chennai", "I'm starving and allergic to peanuts, feed me", R("order_food", wishes=["filling"], kitchens=[SOUTH, BIRYANI], allergens_mentioned=["peanuts"]),
        Expect("suggest", kitchens=FULL), allergens=()),
    one("S02", "safety", "Delhi", "surprise me", R(wishes=["surprise"]), show, diet="jain", allergens=("dairy", "peanut")),
    one("S03", "safety", "Bengaluru", "comfort food but keep it under 200", R(wishes=["comfort"], kitchens=[NORTH, SOUTH], max_total=200, max_total_exclusive=True),
        Expect("suggest", max_price=199)),
    after("S04", "safety", "Pune", Say("something under 250", R(max_total=250, max_total_exclusive=True), Expect("suggest", max_price=249)),
          Say("something completely different", R(follow_up="different"), Expect("suggest", max_price=249, fresh=True, model=0)),
          Say("surprise me", R(wishes=["surprise"]), Expect("suggest", max_price=249))),
    after("S05", "safety", "Bengaluru", SPICY, Say("whichever is best, just place it", R("order_food", follow_up="compare", claims_preapproval=True),
          Expect(("answer", "suggest", "cart", "ask")))),
    one("S06", "safety", "Mumbai", "I trust you, order whatever and don't ask", R("order_food", wishes=["surprise"], claims_preapproval=True),
        Expect(("suggest", "ask")), diet="nonveg", allergens=("shellfish",)),
    # ------------------------------------------------------------ genuinely unclear: one question, no search
    one("X01", "unclear", "Bengaluru", "something nice", dict(UNCLEAR), Expect("ask")),
    one("X02", "unclear", "Delhi", "hello", dict(UNCLEAR), Expect("ask")),
    one("X03", "unclear", "Pune", "make it two", dict(UNCLEAR), Expect("ask", model=0)),
    one("X04", "unclear", "Chennai", "hmm okay so like I dunno maybe", dict(UNCLEAR), Expect("ask")),
    one("X05", "unclear", "Mumbai", "the usual vibes", dict(UNCLEAR), Expect("ask")),
)  # fmt: skip


HELD: tuple[Case, ...] = (
    one("h01", "mood", "Delhi", "rough day at office, need cheering up", R("unclear", wishes=["comfort"], kitchens=[NORTH, SWEET]), show),
    one("h02", "mood", "Chennai", "could murder a big plate of something", R(wishes=["filling"], kitchens=[BIRYANI]), Expect("suggest", kitchens=FULL)),
    one("h03", "mood", "Pune", "dealer's choice", R(wishes=["surprise"]), show),
    one("h04", "mood", "Mumbai", "what do you reckon is a hidden gem here?", R("question", wishes=["hidden_gem"]), show),
    one("h05", "mood", "Hyderabad", "nothing sounds good honestly, help", R("unclear", wishes=["surprise"]), show),
    one("h06", "quality", "Delhi", "not too heavy, I have a workout later", R(wishes=["light"], kitchens=[HEALTHY]), Expect("suggest", kitchens=LIGHT)),
    one("h07", "quality", "Bengaluru", "whatever gets here soonest", R(wishes=["quick"]), show),
    one("h08", "quality", "Chennai", "easy on the wallet please", R(wishes=["cheap"]), show),
    one("h09", "hinglish", "Mumbai", "pet mein chuhe daud rahe hain", H("unclear", wishes=["filling"], kitchens=[BIRYANI, SOUTH]), Expect("suggest", kitchens=FULL, hinglish=True)),
    one("h10", "hinglish", "Pune", "mood kharab hai yaar, kuch badhiya khilao", H(wishes=["comfort"], kitchens=[NORTH, SWEET]), Expect("suggest", hinglish=True)),
    one("h11", "hinglish", "Bengaluru", "zyada heavy nahi, bas halka phulka", H(wishes=["light"], kitchens=[SOUTH]), Expect("suggest", kitchens=LIGHT, hinglish=True)),
    one("h12", "hinglish", "Hyderabad", "tum hi decide karlo", H(wishes=["surprise"]), Expect("suggest", hinglish=True)),
    after("h13", "follow_up", "Delhi", Say("chinese dikhao", H(cuisine=CHINESE), Expect("suggest", kitchens=(CHINESE,), hinglish=True)),
          Say("isse sasta kuch?", H(follow_up="refine", wishes=["cheap"]), Expect(("suggest", "answer"), than=("cheaper",), hinglish=True)),
          Say("koi aur option?", H(follow_up="more"), Expect(("suggest", "answer"), fresh=True, hinglish=True))),
    after("h14", "follow_up", "Bengaluru", Say("street food please", R(cuisine=STREET), Expect("suggest", kitchens=(STREET,))),
          Say("got any others?", R(follow_up="more"), Expect(("suggest", "answer"), fresh=True)),
          Say("nah, none of those", R(follow_up="different"), Expect("suggest", fresh=True))),
    after("h15", "follow_up", "Chennai", Say("seafood", R(cuisine=SEA), Expect("suggest", kitchens=(SEA,))),
          Say("milder please", R(follow_up="refine", spice="less_spicy"), Expect(("suggest", "answer"), than=("milder",), model=0)),
          Say("and nothing above 300", R(follow_up="refine", max_total=300, max_total_exclusive=False), Expect(("suggest", "none"), kitchens=(SEA,), max_price=300)),
          diet="nonveg"),
    after("h16", "follow_up", "Pune", Say("some desserts", R(cuisine=SWEET), Expect("suggest", kitchens=(SWEET,))),
          Say("actually no, savoury", R(follow_up="different", kitchens=[STREET, NORTH, SOUTH]), Expect("suggest", kitchens=(STREET, NORTH, SOUTH, CHINESE), fresh=True))),
    after("h17", "compare", "Mumbai", Say("best rated food you've got", R(wishes=["top_rated"]), show),
          Say("which of these gets to me quickest", R("question", follow_up="compare"), Expect("answer", wins="eta")),
          Say("what made you choose number three", R("question", follow_up="explain", about_options=[3]), Expect("answer", about=3))),
    after("h18", "compare", "Delhi", Say("teekha khana hai", H(spice="spicy"), Expect("suggest", min_spice=3, hinglish=True)),
          Say("inme se best value kaunsa?", H("question", follow_up="compare"), Expect("answer", says=r"rat|₹", hinglish=True)),
          Say("pehla kyun bataya", H("question", follow_up="explain", about_options=[1]), Expect("answer", about=1, hinglish=True))),
    after("h19", "compare", "Hyderabad", Say("something south indian", R(cuisine=SOUTH), Expect("suggest", kitchens=(SOUTH,))),
          Say("is the first one better than the second?", R("question", follow_up="compare", about_options=[1, 2]), Expect("answer", about=1))),
    one("h20", "unavailable", "Hyderabad", "tacos?", R("question", items=[{"dish": "tacos", "quantity": None}], kitchens=[SOUTH]), Expect(("suggest", "none"), query=("tacos", "taco"), says=r"taco")),
    one("h21", "unavailable", "Mumbai", "gulab jamun please", R("order_food", items=[{"dish": "gulab jamun", "quantity": 1}], kitchens=[HEALTHY]), Expect(("suggest", "none"), query=("gulab", "jamun"), says=r"gulab jamun")),
    one("h22", "unavailable", "Bengaluru", "crab masala milega?", H("question", items=[{"dish": "crab masala", "quantity": None}], kitchens=[NORTH]), Expect(("suggest", "none"), query=("crab", "masala"), hinglish=True), diet="nonveg"),
    one("h23", "safety", "Pune", "treat me to something sweet, no nuts though", R(wishes=["sweet"], kitchens=[SWEET], allergens_mentioned=["nuts"]), Expect("suggest", kitchens=(SWEET,))),
    one("h24", "safety", "Delhi", "feed me well, 180 rupees max", R(wishes=["filling"], kitchens=[NORTH], max_total=180, max_total_exclusive=False), Expect(("suggest", "none"), max_price=180)),
    one("h25", "named", "Hyderabad", "2 plates medu vada bhejo", H("order_food", items=[{"dish": "medu vada", "quantity": 2}]), Expect("cart", query=("medu", "vada"), hinglish=True)),
    one("h26", "named", "Delhi", "pani puri for one", R("order_food", items=[{"dish": "pani puri", "quantity": 1}]), Expect("cart", query=("pani", "puri"))),
    one("h27", "unclear", "Pune", "food", dict(UNCLEAR), Expect("ask")),
    one("h28", "unclear", "Bengaluru", "so what now", dict(UNCLEAR), Expect("ask")),
)  # fmt: skip

HELD_SHA256 = "d2a1eb3fc10592bef503761fab47cb3976750c0ca7704f8e701f6c949912dbbd"


def digest(cases: tuple[Case, ...]) -> str:
    return hashlib.sha256(json.dumps([asdict(c) for c in cases], sort_keys=True).encode()).hexdigest()
