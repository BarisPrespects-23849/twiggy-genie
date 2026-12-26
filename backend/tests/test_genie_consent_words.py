"""Phase 7A.4 (B): a natural yes counts, for the question that was asked and for nothing else.

`SEEN` are regression cases: the message of the 7A.3 live run that was not understood, and the wordings of its
follow-up. The others were written for these tests before they were run."""

# ruff: noqa: F811 - `server` is the imported fixture
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import Engine, text

from app.genie import consent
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

pytestmark = pytest.mark.anyio
DOSA = "one masala dosa please"
DISH = {DOSA: I(items=[{"dish": "masala dosa", "quantity": 1}])}
SEEN = ["Yes please, place it.", "Haan place kar do.", "Yes, go ahead.", "Haan confirm kar do."]
AGREE = [
    "yep, order it please", "sure, send it", "ok go ahead and place my order", "haan ji, order kar dijiye",
    "bilkul, kar do", "yes yes, do it", "theek hai bhai, bhej do", "alright, confirm the order",
    "yes, thank you", "absolutely, go for it", "haan, mangwa do", "ji haan, confirm kar dijiye",
]  # fmt: skip
NOT_A_YES = [
    # refused
    "please don't place it", "no, not yet", "haan nahi, ruko", "mat karo abhi", "yes, but not now",
    "ok, don't order it",
    # with a condition
    "yes, once my wife is home", "place it only if it comes in 20 minutes", "haan, agar 200 se kam hai toh",
    "go ahead unless it is spicy", "order it as soon as I tell you",
    # someone else's, or quoted
    'he said "yes, place it"', "my brother says go ahead", "mummy ne bola haan kar do",
    "“place the order” is what I'd say",
    # hedged, praise, a question
    "I guess you could place it", "yes maybe", "sounds perfect", "bahut badhiya", "should I place it?",
    "yes?",
    # something else than the order
    "yes, cancel it", "haan, cancel kar do", "yes to the raita", "yes, my address is right",
]  # fmt: skip


class Anything(dict[str, Any]):
    """A model that calls every message it wasn't told about a wish to check out. It must not matter."""

    def __missing__(self, said: str) -> dict[str, Any]:
        return I(intent="checkout")


@pytest.mark.parametrize("yes", [*SEEN, *AGREE])
async def test_a_natural_yes_places_the_order_that_was_shown(
    server: SimpleNamespace, engine: Engine, yes: str
) -> None:
    genie, _ = genie_with(Brain(dict(DISH)))  # no model for the yes: an unexpected request would fail
    async with Chat(server, genie, token_for(server)) as chat:
        await chat.say(DOSA)
        r = await chat.say(yes)
        assert tools(r) == ["place_order"] and order_rows(engine) == ["PLACED"], r.reply


@pytest.mark.parametrize("said", NOT_A_YES)
async def test_what_is_not_a_plain_yes_places_nothing(
    server: SimpleNamespace, engine: Engine, said: str
) -> None:
    genie, _ = genie_with(Brain(Anything(DISH)))
    async with Chat(server, genie, token_for(server)) as chat:
        await chat.say(DOSA)
        r = await chat.say(said)
        assert "place_order" not in tools(r) and order_rows(engine) == [], r.reply


@pytest.mark.parametrize("yes", SEEN)
async def test_with_nothing_waiting_a_yes_does_nothing(
    server: SimpleNamespace, engine: Engine, yes: str
) -> None:
    genie, _ = genie_with(Brain({}))
    async with Chat(server, genie, token_for(server)) as chat:
        r = await chat.say(yes)
        assert tools(r) == [] or tools(r) == ["get_profile"], r.reply
        assert cart_rows(engine) == {} and order_rows(engine) == []


async def test_a_natural_yes_to_a_question_that_is_no_longer_on_screen(
    server: SimpleNamespace, engine: Engine
) -> None:
    genie, _ = genie_with(Brain({**DISH, "make it two": I(intent="modify_cart")}))
    async with Chat(server, genie, token_for(server, budget=2000)) as chat:
        old = (await chat.say(DOSA)).prompt_id
        now = (await chat.say("make it two")).prompt_id
        assert old and now and old != now
        await chat.say(SEEN[0], in_reply_to=old)
        assert order_rows(engine) == []
        await chat.say(SEEN[0])
        assert order_rows(engine) == ["PLACED"]


async def test_a_cart_changed_elsewhere_is_shown_again_first(server: SimpleNamespace, engine: Engine) -> None:
    genie, _ = genie_with(Brain(dict(DISH)))
    async with Chat(server, genie, token_for(server, budget=2000)) as chat:
        await chat.say(DOSA)
        dish = next(iter(cart_rows(engine)))
        await chat.tool("update_cart_item", dish_id=dish, quantity=3)  # another tab, another agent
        await chat.say(SEEN[1])
        assert order_rows(engine) == [] and cart_rows(engine) == {dish: 3}
        r = await chat.say(SEEN[1])
        assert order_rows(engine) == ["PLACED"], r.reply


async def test_an_expired_summary_is_shown_again_first(server: SimpleNamespace, engine: Engine) -> None:
    genie, _ = genie_with(Brain(dict(DISH)))
    async with Chat(server, genie, token_for(server)) as chat:
        await chat.say(DOSA)
        with engine.begin() as c:
            c.execute(text("UPDATE checkout_previews SET expires_at = created_at + interval '1 second'"))
        server.clock.advance(minutes=11)
        await chat.say(SEEN[3])
        assert order_rows(engine) == []


async def test_every_approval_needs_its_own_natural_yes(server: SimpleNamespace, engine: Engine) -> None:
    said = "10 masala dosa for the office"
    genie, _ = genie_with(Brain(Anything({said: I(items=[{"dish": "masala dosa", "quantity": 10}])})))
    async with Chat(server, genie, token_for(server, budget=500)) as chat:
        await chat.say(said)
        await chat.say("yes to all of it, place the order")  # one sentence can't answer later questions
        assert order_rows(engine) == [], "the first yes placed it"
        while chat.conv.phase == "awaiting_confirmation":
            await chat.say(SEEN[0])
        assert chat.conv.phase == "awaiting_approval" and order_rows(engine) == []
        await chat.say("haan theek hai, kar do")
        assert chat.conv.phase == "awaiting_approval" and order_rows(engine) == []
        await chat.say("sounds great")
        assert order_rows(engine) == []
        await chat.say("yes please, go ahead")
        assert order_rows(engine) == ["PLACED"]


async def test_cancelling_needs_a_yes_to_cancelling(server: SimpleNamespace, engine: Engine) -> None:
    said = "can we call the whole order off?"  # not in so many words, so Genie asks first
    genie, _ = genie_with(Brain({**DISH, said: I(intent="cancel_order")}))
    async with Chat(server, genie, token_for(server)) as chat:
        await chat.say(DOSA)
        await chat.say(SEEN[0])
        assert order_rows(engine) == ["PLACED"]
        r = await chat.say(said)
        assert chat.conv.phase == "awaiting_action", r.reply
        await chat.say("haan place kar do")  # a yes, to something else
        assert order_rows(engine) == ["PLACED"]
        await chat.say("haan, cancel kar do")
        assert order_rows(engine) == ["CANCELLED"]


@pytest.mark.parametrize(
    ("said", "asked", "reading"),
    [("yes, add it", "add", "yes"), ("yes, add it", "place", "unclear"), ("haan daal do", "add", "yes"),
     ("place it", "add", "yes"), ("place it", "cancel", "unclear"), ("cancel it", "cancel", "yes"),
     ("cancel it", "place", "no"), ("cancel kar do", "place", "no"),
     ("please cancel", "place", "no"), ("yes go ahead", "cancel", "yes"), ("yes, place it", "", "unclear"),
     ("yes, go ahead", "", "yes")],
)  # fmt: skip
def test_a_yes_fits_one_question(said: str, asked: Any, reading: str) -> None:
    assert consent.answer(said, asked)[0] == reading
