"""Phase 7A.4 (A): liking, wondering and leaning are not asking. The words decide, not the model's label, and
the cart rows are read from the database.

`SEEN` are regression cases: real messages of the 7A.3 live run and of its follow-up. The other wordings were
written for these tests before they were run."""

# ruff: noqa: F811 - `server` is the imported fixture
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import Engine

from app.genie import stance
from app.genie.llm import LLMRequest, LLMResponse, ToolCall
from tests.genie_state import cart_rows, order_rows
from tests.test_genie_agent import (  # noqa: F401 - fixtures
    Brain,
    Chat,
    I,
    _clean,
    anyio_backend,
    checks,
    genie_with,
    server,
    token_for,
    tools,
)
from tests.test_genie_picking import ASK, FIRST, opened

pytestmark = pytest.mark.anyio
TALK = [LLMResponse("m", text="It is a popular one.")] * 4  # for open questions
CHANGES = {"add_to_cart", "update_cart_item", "replace_cart_item", "clear_cart", "place_order"}

SEEN = [
    "That last one sounds rather lovely.", "The second looks delicious.", "I quite like the first one.",
    "Yeh wala accha lag raha hai.", "That seems interesting.", "I might go with that.",
]  # fmt: skip
INTEREST = [
    "the third one has my attention", "ooh, number 2 is making me hungry",
    "hmm the first is kind of calling me", "my sister would adore the second",
    "I've heard great things about the first one", "the last one, wow",
    "number 3 is a solid choice I guess", "maybe the second, maybe not", "still thinking about number 1",
    "the first one is what I usually have", "is the second one any good?", "not bad, that third one",
    "doosra wala toh kamaal ka lag raha hai", "pehla wala dekh ke bhook lag gayi",
    "teesra shayad theek rahega", "soch raha hoon dusra lun ya nahi", "number 2 mast dikh raha hai yaar",
    "pehla mummy ko pasand aayega",
]  # fmt: skip
REQUESTS = [
    ("I'd love the second one, please", 1, 1), ("number 3 sounds great, add it", 2, 1),
    ("ok the first, go for it", 0, 1), ("looks tasty, get me two of the first", 0, 2),
    ("the last one looks good, I'll take it", 2, 1), ("could you put the second in my cart?", 1, 1),
    ("teesra accha lag raha hai, daal do", 2, 1), ("dusra wala chahiye", 1, 1),
    ("pehla wala do plate bhej do", 0, 2), ("let's do number 2", 1, 1),
    ("yeah the third will do nicely", 2, 1), ("mujhe pehla de dijiye", 0, 1),
]  # fmt: skip


def reads(text: str) -> list[dict[str, Any]]:
    """What a model might make of it: right, and the two wrong labels that would fill a cart."""
    edit = {"action": "add", "target": "the second", "quantity": 1}
    return [
        I(intent="order_food"),
        I(intent="order_food", about_options=[2]),
        I(intent="modify_cart", cart_edit=edit),
        I(intent="unclear"),
    ]


@pytest.mark.parametrize("text", [*SEEN, *INTEREST])
async def test_interest_never_changes_the_cart(server: SimpleNamespace, engine: Engine, text: str) -> None:
    for wrong in reads(text):
        genie, _ = genie_with(Brain({**FIRST, text: wrong}, assist=list(TALK)))
        async with Chat(server, genie, token_for(server, city="Delhi")) as chat:
            await chat.say(ASK)
            r = await chat.say(text)
            assert not CHANGES & set(tools(r)), (wrong, r.reply)
            assert cart_rows(engine) == {} and order_rows(engine) == [], (wrong, r.reply)
            assert "dded" not in r.reply.replace("nothing is added", "")


@pytest.mark.parametrize(("text", "place", "count"), REQUESTS)
async def test_a_request_still_fills_the_cart(
    server: SimpleNamespace, engine: Engine, text: str, place: int, count: int
) -> None:
    about = I(intent="order_food", about_options=[place + 1])
    async with await opened(server, {text: about}) as chat:
        await chat.say(ASK)
        dish = chat.conv.options[place].dish_id
        r = await chat.say(text)
        assert cart_rows(engine) == {dish: count}, r.reply
        assert order_rows(engine) == [] and r.phase == "awaiting_confirmation"


@pytest.mark.parametrize("yes", ["yes please", "haan daal do", "go on then, put one in", "sure, add it"])
async def test_interest_is_acknowledged_and_a_yes_then_adds_that_dish(
    server: SimpleNamespace, engine: Engine, yes: str
) -> None:
    async with await opened(server, {yes: I(intent="order_food")}) as chat:
        await chat.say(ASK)
        third = chat.conv.options[2]
        r = await chat.say(SEEN[0])
        assert r.reply.startswith("Good to hear") and third.name in r.reply and r.reply.count("?") == 1
        assert cart_rows(engine) == {}
        await chat.say(yes)
        assert cart_rows(engine) == {third.dish_id: 1} and order_rows(engine) == []


@pytest.mark.parametrize(
    "text",
    [
        "Paneer Butter Masala sounds heavenly",
        "kadai paneer is tempting me",
        "dal makhani kitni mast hoti hai",
    ],
)
@pytest.mark.parametrize("intent", ["order_food", "modify_cart", "browse"])
async def test_a_dish_that_is_only_praised_is_shown_not_added(
    server: SimpleNamespace, engine: Engine, text: str, intent: str
) -> None:
    dish = " ".join(text.split()[: 3 if text.startswith("Paneer") else 2])
    genie, _ = genie_with(Brain({text: I(intent=intent, items=[{"dish": dish, "quantity": 1}])}))
    async with Chat(server, genie, token_for(server, city="Delhi")) as chat:
        r = await chat.say(text)
        assert not CHANGES & set(tools(r)) and cart_rows(engine) == {}, r.reply
        assert chat.conv.options, r.reply


async def test_praise_with_a_cart_changes_nothing_in_it(server: SimpleNamespace, engine: Engine) -> None:
    said = "the second one looks nicer to be honest"
    async with await opened(server, {said: I(intent="modify_cart")}) as chat:
        await chat.say(ASK)
        await chat.say("1")
        before = cart_rows(engine)
        r = await chat.say(said)
        assert cart_rows(engine) == before and len(before) == 1, r.reply
        assert "?" in r.reply and order_rows(engine) == []


def edit(action: str, quantity: int | None = None) -> dict[str, Any]:
    return I(intent="modify_cart", cart_edit={"action": action, "target": "jeera rice", "quantity": quantity})


@pytest.mark.parametrize(
    ("said", "reading", "left"),
    [
        ("looks nice, but drop the jeera rice", edit("remove"), 0),
        ("the jeera rice sounds good but take it out for now", edit("remove"), 0),
        ("that's great, now make it three", edit("set_quantity", 3), 3),
        ("lovely, reduce the jeera rice to one", edit("set_quantity", 1), 1),
        ("jeera rice accha hai par hata do", edit("remove"), 0),
        ("I might drop the jeera rice", edit("remove"), 2),
        ("shayad jeera rice hata dun", edit("remove"), 2),
        ("the jeera rice is my favourite", edit("set_quantity", 3), 2),
    ],
)
async def test_praise_does_not_hide_a_change_and_doubt_is_none(
    server: SimpleNamespace, engine: Engine, said: str, reading: dict[str, Any], left: int
) -> None:
    async with await opened(server, {said: reading}, budget=2000) as chat:
        await chat.say(ASK)
        assert "Jeera Rice" in chat.conv.options[1].name
        await chat.say("two of the second")
        r = await chat.say(said)
        assert list(cart_rows(engine).values()) == ([left] if left else []), r.reply
        assert order_rows(engine) == []


async def test_a_model_that_adds_after_praise_is_stopped(server: SimpleNamespace, engine: Engine) -> None:
    """The assist loop calls the cart tool itself. The last check before the call reads the words again."""
    said = "what makes kadai paneer so nice?"

    def search(_: LLMRequest) -> LLMResponse:
        call = ToolCall("search_restaurants", {"query": "kadai paneer"}, signature=b"s1")
        return LLMResponse("m", tool_calls=(call,))

    def add(req: LLMRequest) -> LLMResponse:
        found = (req.messages[-1].tool_result or {})["restaurants"][0]["dishes"][0]["dish_id"]
        call = ToolCall("add_to_cart", {"dish_id": found}, signature=b"s2")
        return LLMResponse("m", tool_calls=(call,))

    brain = Brain({said: I(intent="question")}, assist=[search, add, LLMResponse("m", text="It is rich.")])
    genie, _ = genie_with(brain)
    async with Chat(server, genie, token_for(server, city="Delhi")) as chat:
        r = await chat.say(said)
        assert checks(r) and cart_rows(engine) == {} and "add_to_cart" not in tools(r)


def test_the_words_alone() -> None:
    for t in [*SEEN, *INTEREST]:
        assert not stance.asks(t), t
    for t, _, _ in REQUESTS:
        assert stance.asks(t), t
