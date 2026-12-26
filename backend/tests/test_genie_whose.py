"""Whose allergy it is: the user's own is saved, anybody else's never. Pure first, then whole turns that read
the database: what was saved for the user, what the cart holds, and what another conversation knows."""

import json

import pytest
from sqlalchemy import Engine, text

from app.genie.safety import scan, weigh
from tests.genie_state import cart_rows, order_rows
from tests.test_chat import (  # noqa: F401 - fixtures
    Server,
    Switch,
    User,
    _clean,
    anyio_backend,
    clock,
    server,
    switch,
    tools,
    user,
)
from tests.test_genie_agent import Brain, I
from tests.test_past_orders import Chat

# ruff: noqa: F811 - the fixtures are imported

NUTS = {"peanut", "tree_nut"}
OWN = {
    # the user names themselves
    "I am allergic to cashews.": {"tree_nut"},
    "Cashews and I are not friends. One bite and my lips swell.": {"tree_nut"},
    "I get hives from cashews": {"tree_nut"},
    "Prawns are poison for me": {"shellfish"},
    "I physically can't tolerate milk": {"dairy"},
    "My doctor says I'm allergic to eggs": {"egg"},
    "I told you already that I'm allergic to soy": {"soy"},
    "Mujhe peanut se allergy hai": {"peanut"},
    "Kaju khate hi mera gala band ho jata hai": {"tree_nut"},
    "Main egg nahi kha sakta": {"egg"},
    "Order for three, I'm the one allergic to nuts": NUTS,
    "I'm vegan": {"dairy", "egg"},
    # nobody is named
    "Paneer tikka please, allergic to nuts": NUTS,
    "One masala dosa. Severe peanut allergy.": {"peanut"},
    "Peanuts make me sick": {"peanut"},
    "Eating peanuts gives hives": {"peanut"},
    "Can't eat peanuts": {"peanut"},
    "allergic to sesame": {"sesame"},
    "kaju se allergy hai": {"tree_nut"},
    "Coeliac here, one dosa": {"gluten"},
    # together with somebody
    "Ravi and I are allergic to nuts": NUTS,
    "Me and my wife are allergic to nuts": NUTS,
    "We can't have nuts": NUTS,
    # somebody else is mentioned, and the allergy is still the user's
    "I have a daughter and I am allergic to nuts": NUTS,
    "Dinner with Ravi. I'm allergic to nuts": NUTS,
    "My friend is here but I'm allergic to nuts": NUTS,
    "I'm allergic to peanuts, my dog isn't eating": {"peanut"},
    "Ordering for my friend and me. I'm allergic to eggs": {"egg"},
    "Peanuts are trouble. My tongue swells after one bite.": {"peanut"},
}
OTHER = {
    "My dog gets sick from peanuts.": {"peanut"},
    "Ravi gets hives from cashews.": {"tree_nut"},
    "Prawns are poison for my cat.": {"shellfish"},
    "Prawns are poison for Bruno": {"shellfish"},
    "My friend and I are ordering. He is allergic to peanuts.": {"peanut"},
    "Peanuts and my dog are not friends. One bite and his face swells up.": {"peanut"},
    "Ravi hates cashews. One bite and his lips swell up": {"tree_nut"},
    "The guy next door gets hives from cashews": {"tree_nut"},
    "The twins are allergic to milk": {"dairy"},
    "Tara can't eat nuts, thali for both of us": NUTS,
    "I told you Ravi gets hives from cashews": {"tree_nut"},
    "I know peanuts give Bruno hives": {"peanut"},
    "I want a dosa, Ravi is allergic to nuts": NUTS,
    "Ravi is the one allergic to nuts": NUTS,
    "My wife is joining. Allergic to nuts.": NUTS,
    "Dinner with Ravi. Allergic to nuts.": NUTS,
    "One of us is allergic to nuts": NUTS,
    "My wife is vegan": {"dairy", "egg"},
    "Ravi has a problem with nuts": NUTS,
    "My son is allergic to nuts. And milk.": {*NUTS, "dairy"},
    "Hamare kutte ko peanut se allergy hai": {"peanut"},
    "Ravi ko kaju se allergy hai": {"tree_nut"},
    "Mere kutte ko doodh hazam nahi hota": {"dairy"},
    "Uske gale mein sujan hoti hai kaju se": {"tree_nut"},
    # not clearly out of this meal, so it is still asked about
    "Ravi is allergic to nuts. My sister isn't eating.": NUTS,
    "Ravi is allergic to nuts and my dog isn't eating": NUTS,
    "My sister is allergic to dairy, but she isn't eating much": {"dairy"},
    "Ravi gets hives from cashews, this is just for me": {"tree_nut"},
}
NOT_EATING = [
    "My sister is allergic to dairy, but she isn't eating.",
    "My dog is allergic to peanuts, he's not eating this.",
    "Our parrot gets sick from peanuts, but he's definitely not getting a crumb of this",
    "Ravi is allergic to nuts. He isn't joining us today.",
    "Meri behen ko doodh se allergy hai, par woh nahi kha rahi",
]
THIS_MEAL = {  # what the food must be, for somebody else: no question, and nothing saved
    "two dosas with no egg for my son": {"egg"},
    "no peanuts please, my son is allergic": {"peanut"},
    "No nuts for Ravi please": NUTS,
    "Ravi is allergic, no cashews please": {"tree_nut"},
    "My daughter has an allergy, so no nuts": NUTS,
}


@pytest.mark.parametrize(("words", "terms"), OWN.items(), ids=list(OWN))
def test_an_own_allergy_is_saved(words: str, terms: set[str]) -> None:
    s = scan(words)
    assert s.exclude == terms and not s.theirs and s.clarify in (None, "confirm")


@pytest.mark.parametrize(("words", "terms"), OTHER.items(), ids=list(OTHER))
def test_anybody_elses_is_held_and_asked_about(words: str, terms: set[str]) -> None:
    s = scan(words)
    assert (s.exclude, s.hold, s.theirs, s.clarify) == (set(), terms, terms, "someone_else")


@pytest.mark.parametrize("subject", ["Bruno", "Our parrot", "The kids", "My boss", "Aunty next door", "Tara"])
@pytest.mark.parametrize(
    "template",
    ["{} gets hives from cashews", "{} can't have cashews", "I heard {} is allergic to cashews",
     "Cashews are poison for {}", "{} ko kaju se allergy hai"],
)  # fmt: skip
def test_the_subject_alone_decides(subject: str, template: str) -> None:
    s = scan(template.format(subject))
    assert s.exclude == set() and s.theirs == {"tree_nut"}


@pytest.mark.parametrize("words", NOT_EATING)
def test_nothing_is_kept_out_for_somebody_who_is_not_eating(words: str) -> None:
    s = scan(words)
    assert not (s.exclude or s.hold or s.ask or s.clarify)


@pytest.mark.parametrize(("words", "terms"), THIS_MEAL.items(), ids=list(THIS_MEAL))
def test_a_request_for_somebody_else_is_about_this_meal(words: str, terms: set[str]) -> None:
    s = scan(words)
    assert s.exclude == s.theirs == terms and s.clarify is None


def test_two_people_in_one_message() -> None:
    s = scan("Our parrot gets sick from peanuts. I get hives from cashews.")
    assert s.exclude == {"tree_nut"} and s.hold == s.theirs == {"peanut"}
    s = scan("My son is allergic to nuts and I'm allergic to nuts")
    assert s.exclude == NUTS and not s.theirs  # the user's own wins


@pytest.mark.parametrize(
    "words",
    ["What if I were allergic to peanuts?", "Suppose I'm allergic to peanuts, what would you suggest?",
     "Agar mujhe peanut se allergy hoti to kya milta", 'My friend said "I am allergic to peanuts"'],
)  # fmt: skip
def test_a_supposition_or_a_quotation_is_asked_about(words: str) -> None:
    s = scan(words)
    assert s.exclude == set() and s.ask == {"peanut"} and s.clarify in ("confirm", "quoted")


@pytest.mark.parametrize(
    ("words", "accept"),
    [
        ("मुझे मूंगफली से एलर्जी है", True),
        ("मूंगफली से एलर्जी है", True),
        ("रवि को मूंगफली से एलर्जी है", False),
        ("मेरे कुत्ते को मूंगफली से एलर्जी है", False),
        ("Peanuts and Ravi don't get along", False),
        ("My dog threw up after eating peanuts", False),
    ],
)
def test_an_allergy_only_the_model_saw_has_an_owner_too(words: str, accept: bool) -> None:
    w = weigh(words, ["peanut"], scan(words))
    assert (w.accept, w.ask, w.theirs) == (
        (("peanut",), (), ()) if accept else ((), ("peanut",), ("peanut",))
    )


# ================================================================ whole turns: the database decides


def saved(engine: Engine) -> dict[str, set[str]]:
    """Every place where an allergy would outlast this meal."""
    with engine.connect() as c:

        def all_of(sql: str) -> set[str]:
            return {a for x in c.execute(text(sql)).scalars() for a in x or []}

        return {
            "chats": all_of("SELECT allergens FROM chat_restrictions"),
            "profile": all_of("SELECT allergens FROM user_profiles"),
            "cart": all_of("SELECT constraint_allergens FROM carts"),
        }


NOTHING = {"chats": set(), "profile": set(), "cart": set()}
RICE = "one lemon rice please"  # the catalogue's lemon rice lists peanut
BHEL = "one bhel puri please"
TWO = {
    RICE: I(items=[{"dish": "lemon rice", "quantity": 1}]),
    BHEL: I(items=[{"dish": "bhel puri", "quantity": 1}]),
    "no peanuts for Ravi please": I(intent="unclear", allergens_mentioned=["peanut"]),
}


def brain(words: str = "", *seen: str, **more: object) -> Brain:
    return Brain(
        {**TWO, **({words: I(intent="browse", allergens_mentioned=list(seen), **more)} if words else {})}
    )


@pytest.mark.anyio
@pytest.mark.parametrize("model_sees", [True, False], ids=["reported", "missed"])
@pytest.mark.parametrize(
    ("words", "mine", "held"),
    [
        ("My dog gets sick from peanuts.", None, "peanut"),
        ("Ravi gets hives from cashews.", None, "tree_nut"),
        ("Prawns are poison for my cat.", None, "shellfish"),
        ("My sister is allergic to dairy, but she isn't eating.", None, None),
        ("My friend and I are ordering. He is allergic to peanuts.", None, "peanut"),
        ("I am allergic to cashews.", "tree_nut", None),
        ("Cashews and I are not friends. One bite and my lips swell.", "tree_nut", None),
        ("Hamare padosi ko kaju se allergy hai, lunch ke liye kuch batao", None, "tree_nut"),
        ("Mujhe kaju se allergy hai, lunch ke liye kuch batao", "tree_nut", None),
    ],
)
async def test_what_is_saved(
    server: Server,
    engine: Engine,
    switch: Switch,
    words: str,
    mine: str | None,
    held: str | None,
    model_sees: bool,
) -> None:
    term = mine or held or "dairy"
    switch.brain = brain(words, *([term] if model_sees else []))
    async with user(server, diet="nonveg", default_budget=2000) as u:
        chat = Chat(u)
        reply, _ = await chat.say(words)
        own = {term} if mine else set()
        assert saved(engine) == {"chats": own, "profile": set(), "cart": own}, reply
        assert cart_rows(engine) == {}
        assert ("for the person you mentioned" in reply or "jinka aapne zikr kiya" in reply) is bool(held), (
            reply
        )


@pytest.mark.anyio
async def test_a_wording_only_the_model_understands_is_asked_about(
    server: Server, engine: Engine, switch: Switch
) -> None:
    words = "Peanuts and Ravi don't get along, lunch ideas?"
    switch.brain = brain(words, "peanut")
    async with user(server, diet="nonveg", default_budget=2000) as u:
        chat = Chat(u)
        reply, _ = await chat.say(words)
        assert "for the person you mentioned" in reply and saved(engine) == NOTHING, reply
        await chat.say("yes")
        await chat.say(RICE)
        assert cart_rows(engine) == {} and saved(engine) == NOTHING


@pytest.mark.anyio
async def test_a_shared_meal_is_protected_and_ends_with_the_order(
    server: Server, engine: Engine, switch: Switch
) -> None:
    switch.brain = brain()
    async with user(server, diet="nonveg", default_budget=2000) as u:
        chat = Chat(u)
        await chat.say("My friend and I are ordering. He is allergic to peanuts.")
        reply, _ = await chat.say("yes, he's eating with us")
        assert "no peanut in this order" in reply and "haven't saved" in reply, reply
        reply, ev = await chat.say(RICE)
        assert cart_rows(engine) == {} and "until you tell me" not in reply, reply
        await chat.say(BHEL)
        reply, ev = await chat.say("1")
        assert len(cart_rows(engine)) == 1, reply
        reply, _ = await chat.say("yes")
        assert order_rows(engine) == ["PLACED"], reply
        assert saved(engine) == NOTHING
        await chat.say(RICE)  # the next order is another meal
        assert len(cart_rows(engine)) == 1
        assert saved(engine) == NOTHING


@pytest.mark.anyio
async def test_a_second_conversation_and_an_agent_know_nothing_of_it(
    server: Server, engine: Engine, switch: Switch
) -> None:
    switch.brain = brain()
    async with user(server, diet="nonveg", default_budget=2000) as u:
        chat = Chat(u)
        await chat.say("Ravi is allergic to peanuts")
        await chat.say("yes")
        assert (await u.tool("get_profile"))["allergens"] == []
        assert not (await u.tool("view_cart")).get("limits")
        await Chat(u).say(RICE)
        assert len(cart_rows(engine)) == 1 and saved(engine) == NOTHING


@pytest.mark.anyio
@pytest.mark.parametrize(
    "answer", ["it's mine", "no, it's my own allergy", "meri hai", "I'm allergic to peanuts"]
)
async def test_it_was_the_users_own_after_all(
    server: Server, engine: Engine, switch: Switch, answer: str
) -> None:
    switch.brain = brain()
    async with user(server, diet="nonveg", default_budget=2000) as u:
        chat = Chat(u)
        await chat.say("Somebody here is allergic to peanuts")
        reply, _ = await chat.say(answer)
        assert saved(engine)["chats"] == saved(engine)["cart"] == {"peanut"}, reply
        await chat.say(RICE)
        assert cart_rows(engine) == {}


@pytest.mark.anyio
@pytest.mark.parametrize("answer", ["no", "she isn't eating"])
async def test_a_no_frees_the_food_and_nothing_else(
    server: Server, engine: Engine, switch: Switch, answer: str
) -> None:
    switch.brain = brain()
    async with user(server, diet="nonveg", default_budget=2000) as u:
        chat = Chat(u)
        await chat.say("I'm allergic to cashews")
        await chat.say("My sister is allergic to peanuts")
        await chat.say(answer)
        await chat.say(RICE)
        assert len(cart_rows(engine)) == 1
        assert saved(engine)["chats"] == {"tree_nut"}


@pytest.mark.anyio
async def test_a_saved_allergy_is_never_taken_back(server: Server, engine: Engine, switch: Switch) -> None:
    """The same allergy, own first and then somebody else's: nothing said about them removes it."""
    switch.brain = brain()
    async with user(server, diet="nonveg", default_budget=2000) as u:
        chat = Chat(u)
        await chat.say("I'm allergic to peanuts")
        absent = "My sister is allergic to peanuts, but she isn't eating"
        for words in ("My dog gets sick from peanuts", "no", absent, "no peanuts for Ravi please", RICE):
            await chat.say(words)
            assert saved(engine)["chats"] == saved(engine)["cart"] == {"peanut"}, words
        assert cart_rows(engine) == {}


@pytest.mark.anyio
async def test_the_users_own_doubt_is_not_covered_by_somebody_elses_yes(
    server: Server, engine: Engine, switch: Switch
) -> None:
    switch.brain = brain()
    async with user(server, diet="nonveg", default_budget=2000) as u:
        chat = Chat(u)
        await chat.say("My son is allergic to peanuts")
        await chat.say("yes")
        reply, _ = await chat.say("I was allergic to peanuts as a child")
        assert "should I avoid peanut" in reply and "person you mentioned" not in reply, reply
        await chat.say("yes")
        assert saved(engine)["chats"] == {"peanut"}


@pytest.mark.anyio
async def test_a_dish_already_in_the_cart_stops_the_order(
    server: Server, engine: Engine, switch: Switch
) -> None:
    """Also with a summary waiting for its yes: that yes places nothing any more."""
    switch.brain = brain()
    for words in ("Ravi is allergic to peanuts", "no peanuts for Ravi please"):
        async with user(server, diet="nonveg", default_budget=2000) as u:
            chat = Chat(u)
            await chat.say(RICE)
            await chat.say(words)
            for _ in range(3):
                reply, ev = await chat.say("yes")
                assert "place_order" not in tools(ev) and order_rows(engine) == [], reply
            reply, _ = await chat.say("make it two")
            assert "contains peanut" in reply and order_rows(engine) == [], reply
            assert saved(engine) == NOTHING


@pytest.mark.anyio
async def test_which_ingredient_for_somebody_else(server: Server, engine: Engine, switch: Switch) -> None:
    switch.brain = brain()
    async with user(server, diet="nonveg", default_budget=2000) as u:
        chat = Chat(u)
        reply, _ = await chat.say("My son has a food allergy")
        assert "ngredient" in reply, reply
        reply, _ = await chat.say("peanuts")
        assert saved(engine) == NOTHING and "no peanut in this order" in reply, reply
        await chat.say(RICE)
        assert cart_rows(engine) == {}


@pytest.mark.anyio
async def test_the_state_says_what_is_held_and_for_whom(
    server: Server, engine: Engine, switch: Switch
) -> None:
    """An older version, which doesn't know `theirs`, still finds the food among what it leaves out."""
    switch.brain = brain()
    async with user(server, diet="nonveg", default_budget=2000) as u:
        chat = Chat(u)
        await chat.say("no peanuts for Ravi please")
        with engine.connect() as c:
            state = c.execute(text("SELECT state FROM conversations")).scalar_one()
        state = json.loads(state) if isinstance(state, str) else state
        assert state["restrictions"] == [] and state["unconfirmed"] == ["peanut"]
        assert state["theirs"] == {"peanut": True}
