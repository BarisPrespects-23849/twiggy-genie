"""Phase 7A.4 (D): foods a person doesn't want. Not an allergy and not a diet: it shapes what Genie offers,
for this order or this conversation, goes by the names on the menu, and is only lifted out loud.

`SEEN` are regression cases: the wordings that showed the fault after the 7A.3 live run."""

# ruff: noqa: F811 - `server` is the imported fixture
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import Engine, text

from app.genie import leaveout
from app.genie.agent import TurnResult
from app.genie.state import Conversation
from tests.genie_state import cart_rows, order_rows
from tests.test_genie_agent import (  # noqa: F401 - fixtures
    Brain,
    Chat,
    I,
    _clean,
    anyio_backend,
    genie_with,
    server,
    token_for,
    tools,
)
from tests.test_genie_picking import ASK, FIRST

pytestmark = pytest.mark.anyio
MORE = "something else"

SEEN = [
    ("Without paneer.", {"paneer": False}), ("Anything except chicken.", {"chicken": False}),
    ("No mushrooms please.", {"mushroom": False}), ("Paneer nahi chahiye.", {"paneer": False}),
    ("Something vegetarian but not dosa.", {"dosa": False}),
    ("I don't feel like eating rice today.", {"rice": False}),
]  # fmt: skip
OTHERS = [
    ("skip the paneer tonight", {"paneer": False}), ("nothing with potatoes, please", {"potato": False}),
    ("I'm sick of biryani", {"biryani": False}), ("no more noodles for me", {"noodle": False}),
    ("chawal ke alawa kuch bhi", {"rice": False}), ("aloo mat dena", {"potato": False}),
    ("I can't stand mutton", {"mutton": True}), ("mujhe paneer pasand nahi", {"paneer": True}),
    ("we never eat mutton", {"mutton": True}),
    ("no paneer, rice or dosa please", {"paneer": False, "rice": False, "dosa": False}),
    ("chicken aur mutton chhod ke", {"chicken": False, "mutton": False}),
    ("not a fan of dosa", {"dosa": True}), ("bina paneer ke kuch dikhao", {"paneer": False}),
    ("I hate paneer but not today", {"paneer": False}),
]  # fmt: skip
NOTHING = [
    "why is there no biryani?", "do you have no dosa at all?", "if there's no biryani, a dosa is fine",
    "no, a dosa please", "paneer butter masala please", "nahi yaar, ek dosa",
    "apart from the dosa, add a naan too", "not bad, that dosa", "biryani nahi mili kal",
    'my mum said "no rice for you"', "paneer hai kya?",
]  # fmt: skip


@pytest.mark.parametrize(("said", "foods"), [*SEEN, *OTHERS])
def test_what_is_turned_down_and_for_how_long(said: str, foods: dict[str, bool]) -> None:
    assert leaveout.read(said).foods == foods


@pytest.mark.parametrize("said", NOTHING)
def test_what_turns_nothing_down(said: str) -> None:
    assert leaveout.read(said).foods == {}


# ================================================================ whole turns


def careless(said: str, food: str) -> dict[str, Any]:
    """The mistake models make: the food that is not wanted, reported as the food that is."""
    return I(intent="browse", items=[{"dish": food, "quantity": 1}])


async def chat_with(server: SimpleNamespace, table: dict[str, Any], **who: Any) -> Chat:
    genie, _ = genie_with(Brain({**FIRST, **table}))
    return Chat(server, genie, token_for(server, **{"city": "Delhi", "diet": "nonveg", "budget": 900, **who}))


def offered(r: TurnResult) -> list[str]:
    """The dishes on the cards of this turn."""
    return [o["name"] for e in r.events if e.type == "options" for o in e.data["options"]]


@pytest.mark.parametrize(("said", "foods"), [x for x in [*SEEN, *OTHERS] if x[1] != {"mushroom": False}])
@pytest.mark.parametrize("first", [True, False])
async def test_it_holds_through_everything_that_follows(
    server: SimpleNamespace, engine: Engine, said: str, foods: dict[str, bool], first: bool
) -> None:
    """Refinements, other options, alternatives and earlier lists: the food stays out until the order."""
    async with await chat_with(server, {said: careless(said, next(iter(foods)))}) as chat:
        if not first:
            await chat.say(ASK)
        r = await chat.say(said)
        assert chat.conv.left_out == foods, r.reply
        assert cart_rows(engine) == {} and next(iter(foods)) in r.reply, r.reply
        seen = 0
        for more in (MORE, "anything cheaper?", "something faster", "go back to the first ones", MORE):
            r = await chat.say(more)
            for name in offered(r):
                seen += 1
                assert not leaveout.shows(name, foods), (more, name, r.reply)
        assert seen  # there was something to look at


async def test_an_ingredient_no_menu_shows_is_not_promised(server: SimpleNamespace) -> None:
    said = SEEN[2][0]
    async with await chat_with(server, {said: careless(said, "mushroom")}) as chat:
        r = await chat.say(said)
        assert "don't say" in r.reply and "Leaving out mushroom" not in r.reply


async def test_a_dish_without_an_ingredient_is_added_with_the_honest_note(
    server: SimpleNamespace, engine: Engine
) -> None:
    said = "one jeera rice without onions"
    async with await chat_with(server, {said: I(items=[{"dish": "jeera rice", "quantity": 1}])}) as chat:
        r = await chat.say(said)
        assert "onion" in r.reply, r.reply
        assert list(cart_rows(engine).values()) in ([1], []) and order_rows(engine) == []


async def test_asking_for_it_again_lifts_it_out_loud(server: SimpleNamespace) -> None:
    again = "ok show me paneer dishes after all"
    table = {again: I(intent="browse", items=[{"dish": "paneer", "quantity": 1}])}
    async with await chat_with(server, table) as chat:
        await chat.say(ASK)
        await chat.say("Without paneer.")
        r = await chat.say(again)
        assert chat.conv.left_out == {} and "asked me to leave out paneer" in r.reply
        assert any("Paneer" in n for n in offered(r))


async def test_only_that_food_is_there_so_genie_says_so(server: SimpleNamespace) -> None:
    """Nothing is relaxed silently: a search that finds only that food offers something else openly."""
    ask = "seafood please"
    async with await chat_with(server, {ask: I(intent="browse", cuisine="Seafood")}, city="Mumbai") as chat:
        await chat.say("no fish, rice or prawns please")
        r = await chat.say(ask)
        assert not any(leaveout.shows(n, chat.conv.left_out) for n in offered(r)), r.reply
        assert chat.conv.left_out, r.reply


async def test_this_order_ends_with_the_order_and_a_dislike_with_the_chat(
    server: SimpleNamespace, engine: Engine
) -> None:
    async with await chat_with(server, {}) as chat:
        await chat.say(ASK)
        await chat.say("skip the paneer tonight")
        await chat.say("I can't stand mutton")
        await chat.say(MORE)
        await chat.say("1")
        assert len(cart_rows(engine)) == 1 and chat.conv.left_out == {"paneer": False, "mutton": True}
        r = await chat.say("yes please, place it")
        assert order_rows(engine) == ["PLACED"], r.reply
        assert chat.conv.left_out == {"mutton": True}
        with engine.connect() as c:  # neither is a restriction: the profile and the other chats don't know it
            assert c.execute(text("SELECT count(*) FROM chat_restrictions")).scalar_one() == 0
            assert c.execute(text("SELECT allergens FROM user_profiles")).scalar_one() == []
    assert Conversation(owner="x", id="y").left_out == {}


@pytest.mark.parametrize("pick", ["1", "2", "3"])
@pytest.mark.parametrize("swap", ["something cheaper instead", "swap it for something less spicy"])
async def test_a_swap_never_brings_it_back(
    server: SimpleNamespace, engine: Engine, pick: str, swap: str
) -> None:
    async with await chat_with(server, {}) as chat:
        await chat.say(ASK)
        await chat.say(pick)
        mine = cart_rows(engine)
        await chat.say("no rice or paneer for me please")
        r = await chat.say(swap)
        assert cart_rows(engine) == mine, r.reply  # offered, not done
        assert not any(leaveout.shows(n, ["rice", "paneer"]) for n in offered(r)), r.reply
        assert offered(r) or "nothing" in r.reply, r.reply


async def test_an_allergy_is_still_an_allergy(server: SimpleNamespace, engine: Engine) -> None:
    """ "No peanuts" with an allergy goes to the server's rules, not to the dislikes."""
    said = "no peanuts please, I'm allergic"
    async with await chat_with(server, {said: I(intent="unclear", allergens_mentioned=["peanut"])}) as chat:
        await chat.say(said)
        assert chat.conv.left_out == {} and "peanut" in chat.conv.restrictions


async def test_a_diet_is_still_a_diet(server: SimpleNamespace) -> None:
    said = "Something vegetarian but not dosa."
    async with await chat_with(
        server, {said: I(intent="browse", items=[{"dish": "dosa", "quantity": 1}], diet_requested="veg")}
    ) as chat:
        await chat.say(said)
        assert chat.conv.diet == "veg" and chat.conv.left_out == {"dosa": False}


async def test_what_is_in_the_cart_already_is_named_not_removed(
    server: SimpleNamespace, engine: Engine
) -> None:
    async with await chat_with(server, {}) as chat:
        await chat.say(ASK)
        first = chat.conv.options[0]
        assert "Paneer" in first.name
        await chat.say("1")
        r = await chat.say("Paneer nahi chahiye.")
        assert cart_rows(engine) == {first.dish_id: 1} and first.name in r.reply, r.reply
        assert order_rows(engine) == []


async def test_a_saved_conversation_keeps_it(server: SimpleNamespace) -> None:
    conv = Conversation(owner="x", id="y", left_out={"paneer": False, "rice": True})
    assert Conversation.from_dict(conv.to_dict()).left_out == conv.left_out
