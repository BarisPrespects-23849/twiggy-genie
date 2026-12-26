"""Phase 7A.4 (C): going back to a list Genie showed before. Which list is read from the words and the
conversation; two possible lists are asked about. Whatever is shown again was looked up again.

`SEEN` are regression cases: the message of the 7A.3 live run and the wordings of its follow-up."""

# ruff: noqa: F811 - `server` is the imported fixture
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import Engine, text

from app.genie import earlier
from tests.genie_state import cart_rows, order_rows
from tests.test_genie_agent import (  # noqa: F401 - fixtures
    Chat,
    I,
    _clean,
    anyio_backend,
    server,
    tools,
)
from tests.test_genie_picking import ASK, opened

pytestmark = pytest.mark.anyio
MORE = "something else"

FIRST = [
    "Go back to the original recommendations.", "the very first options again please",
    "sabse pehle wale dikhao", "what did you suggest at the start? show me those",
    "shuru wale options dobara dikhao",
]  # fmt: skip
BEFORE = [
    "Show me the previous options.", "The ones before these.", "can I see the last list again?",
    "pichle wale options dikhao", "inse pehle jo dikhaye the", "back to the older suggestions please",
]  # fmt: skip
UNSURE = [
    "Jo pehle dikhaye the wahi.", "Pehle wale options dikhao.",
    "Nahi yaar, jo pehle dikhaye the wahi theek the", "arre pehle wale hi dikha do",
    "jo pehle bataye the wo dikhao na",
]  # fmt: skip
SEEN = {FIRST[0], *BEFORE[:2], *UNSURE[:3]}  # for the record; nothing depends on it
NOT_BACK = [
    "something other than the previous options", "I ate the first one last week", "pehle wala add kar do",
    "is the first one spicy?", "cheaper than the earlier ones", "first show me something sweet",
    "the previous order was cold", "pehle starter dikhao", "none of the earlier ones please",
]  # fmt: skip


def names(chat: Chat) -> list[str]:
    return [o.name for o in chat.conv.options]


async def three_lists(chat: Chat) -> list[list[str]]:
    lists = []
    for said in (ASK, MORE, MORE):
        await chat.say(said)
        lists.append(names(chat))
    assert len({tuple(x) for x in lists}) == 3 and all(lists)
    return lists


@pytest.mark.parametrize("said", FIRST)
async def test_back_to_the_first_list(server: SimpleNamespace, said: str) -> None:
    async with await opened(server) as chat:
        lists = await three_lists(chat)
        r = await chat.say(said)
        assert names(chat) == lists[0], r.reply


@pytest.mark.parametrize("said", BEFORE)
async def test_back_to_the_list_before_this_one(server: SimpleNamespace, said: str) -> None:
    async with await opened(server) as chat:
        lists = await three_lists(chat)
        r = await chat.say(said)
        assert names(chat) == lists[1], r.reply


@pytest.mark.parametrize("said", UNSURE)
@pytest.mark.parametrize(
    ("answer", "which"),
    [("the first ones", 0), ("sabse pehle wale", 0), ("inse just pehle wale", 1), ("the previous ones", 1)],
)
async def test_two_possible_lists_are_asked_about(
    server: SimpleNamespace, engine: Engine, said: str, answer: str, which: int
) -> None:
    async with await opened(server) as chat:
        lists = await three_lists(chat)
        r = await chat.say(said)
        assert r.reply.count("?") == 1 and lists[0][0] in r.reply and lists[1][0] in r.reply
        assert cart_rows(engine) == {} and not {"add_to_cart"} & set(tools(r))
        r = await chat.say(answer)
        assert names(chat) == lists[which], r.reply


@pytest.mark.parametrize("said", [*FIRST, *BEFORE, *UNSURE])
async def test_with_one_earlier_list_nothing_is_unclear(server: SimpleNamespace, said: str) -> None:
    async with await opened(server) as chat:
        await chat.say(ASK)
        first = names(chat)
        await chat.say(MORE)
        r = await chat.say(said)
        assert names(chat) == first, r.reply


@pytest.mark.parametrize("said", [FIRST[0], BEFORE[0], UNSURE[0]])
async def test_without_an_earlier_list_genie_says_so(
    server: SimpleNamespace, engine: Engine, said: str
) -> None:
    async with await opened(server) as chat:
        await chat.say(ASK)
        r = await chat.say(said)
        assert len(chat.conv.options) == 3 and cart_rows(engine) == {}, r.reply


KITCHENS = {f"{c} food please": I(intent="browse", cuisine=c) for c in ("Chinese", "Street Food", "Healthy")}


async def test_the_first_list_is_kept_however_many_follow(server: SimpleNamespace) -> None:
    async with await opened(server, KITCHENS) as chat:  # fmt: skip
        await chat.say(ASK)
        first = names(chat)
        for said in ("Chinese food please", "Street Food food please", "Healthy food please", MORE, MORE):
            await chat.say(said)
        await chat.say(FIRST[0])
        assert names(chat) == first


async def test_a_pick_from_the_list_that_came_back(server: SimpleNamespace, engine: Engine) -> None:
    async with await opened(server) as chat:
        await three_lists(chat)
        await chat.say(FIRST[0])
        second = chat.conv.options[1].dish_id
        await chat.say("the second one please")
        assert cart_rows(engine) == {second: 1} and order_rows(engine) == []


# ================================================================ nothing old is shown as if it were new


async def change(engine: Engine, sql: str, **values: Any) -> None:
    with engine.begin() as c:
        assert c.execute(text(sql), values).rowcount == 1


async def test_a_closed_kitchen_and_a_new_price(server: SimpleNamespace, engine: Engine) -> None:
    async with await opened(server) as chat:
        await chat.say(ASK)
        gone, dearer, same = chat.conv.options
        await chat.say(MORE)
        closed = "UPDATE restaurants SET is_open = :o WHERE id = :r"
        price = "UPDATE dishes SET price = price + :d WHERE id = :i"
        await change(engine, closed, o=False, r=gone.restaurant_id)
        await change(engine, price, d=7, i=dearer.dish_id)
        try:
            r = await chat.say(BEFORE[0])
        finally:
            await change(engine, closed, o=True, r=gone.restaurant_id)
            await change(engine, price, d=-7, i=dearer.dish_id)
        assert names(chat) == [dearer.name, same.name], r.reply
        assert chat.conv.options[0].price == dearer.price + 7
        assert gone.name in r.reply and f"₹{dearer.price + 7}" in r.reply and f"₹{dearer.price}" in r.reply


async def test_a_new_diet_or_allergy_applies_to_the_old_list(server: SimpleNamespace, engine: Engine) -> None:
    said = "oh, and I'm allergic to dairy"
    async with await opened(server, {said: I(intent="unclear", allergens_mentioned=["dairy"])}) as chat:
        await three_lists(chat)
        await chat.say(said)
        r = await chat.say(FIRST[0])
        with engine.connect() as c:
            for o in chat.conv.options:
                has = c.execute(
                    text("SELECT allergens FROM dishes WHERE id = :i"), {"i": o.dish_id}
                ).scalar_one()
                assert "dairy" not in has, (o.name, r.reply)


async def test_a_new_limit_applies_to_the_old_list(server: SimpleNamespace) -> None:
    async with await opened(server, {"keep it under 230": I(intent="browse", max_total=230)}) as chat:
        await chat.say(ASK)
        assert any(o.price >= 230 for o in chat.conv.options)
        await chat.say("keep it under 230")
        await chat.say(MORE)
        r = await chat.say(FIRST[0])
        assert all(o.price < 230 for o in chat.conv.options), r.reply


# ================================================================ the words alone


def test_the_words_alone() -> None:
    for t in FIRST:
        assert earlier.goes_back(t) == earlier.FIRST and not earlier.either(t), t
    for t in BEFORE:
        assert earlier.goes_back(t) == earlier.PREVIOUS, t
    for t in UNSURE:
        assert earlier.goes_back(t) is not None and earlier.either(t), t
    for t in NOT_BACK:
        assert earlier.goes_back(t) is None, t
