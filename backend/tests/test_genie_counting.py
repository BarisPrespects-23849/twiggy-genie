"""How many of a dish a message asks for. First the reading itself, then whole turns through the chat API with
models that count wrong, leave the count out, or invent one. What the cart holds afterwards decides.

Dataset ids and names appear here as test data only."""

from typing import Any

import pytest
from sqlalchemy import Engine, text

from app.genie import counting
from tests.genie_state import cart_rows, order_rows
from tests.test_chat import (  # noqa: F401 - fixtures
    Server,
    Switch,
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


@pytest.mark.parametrize(
    ("words", "counts"),
    [
        ("a masala dosa each for the three of us", {"masala dosa": 3}),
        ("we are four, get us two idlis per person", {"idli": 8}),
        ("hum teen log hain, sabko ek dosa", {"dosa": 3}),
        ("har ek ko do idli, paanch log hain", {"idli": 10}),
        ("my wife and I both want a dosa", {"dosa": 2}),
        ("me and my husband both want an idli, and a single dosa", {"idli": 2, "dosa": 1}),
        ("my sister and I would like a lassi, plus one samosa", {"lassi": 2, "samosa": 1}),
        ("two people: a dosa and an idli each", {"dosa": 2, "idli": 2}),
        ("four of us, one big biryani to share and a lassi each", {"biryani": 1, "lassi": 4}),
        ("chaar log ke liye do paneer tikka", {"paneer tikka": 2}),
        ("two dosas under 200 each", {"dosa": 2}),
        ("a masala dosa, and one for my brother", {"masala dosa": 2}),
        ("masala dosa do plate aur idli teen", {"masala dosa": 2, "idli": 3}),
        ("half a dozen idlis and two samosas", {"idli": 6, "samosa": 2}),
        ("naan 3 aur dal 1", {"naan": 3, "dal": 1}),
        ("three dosas and one idli", {"dosa": 3, "idli": 1}),
        ("each kid gets a brownie, two kids", {"brownie": 2}),
        ("we're 2 adults and 2 kids, a dosa each", {"dosa": 4}),
        ("a dosa each for 3 kids and a dal for me", {"dosa": 3, "dal": 1}),
    ],
)
def test_the_count_and_what_else_it_may_be(words: str, counts: dict[str, int]) -> None:
    for dish, n in counts.items():
        found = counting.read(words, dish)
        assert not found.per_head and n in {found.n, *found.could}, (dish, found)


@pytest.mark.parametrize(
    "words", ["a masala dosa each", "sabko ek ek masala dosa", "we all want a masala dosa"]
)  # noqa: E501
def test_each_without_a_number_of_people_is_open(words: str) -> None:
    assert counting.read(words, "masala dosa").per_head


@pytest.mark.parametrize(
    ("words", "n"),
    [("four of us", 4), ("just 3", 3), ("hum paanch hain", 5), ("me and my wife", 2), ("ek", 1),
     ("show me a dosa", None), ("yes", None), ("0", None), ("200 people", None)],
)  # fmt: skip
def test_the_answer_to_how_many(words: str, n: int | None) -> None:
    assert counting.answer(words) == n


# ================================================================ turns

PLACE = "Chaat Hub 1"
DOSA, IDLI = "Mysore Masala Dosa", "Idli Sambar"


def cart_kinds(engine: Engine) -> dict[str, int]:
    """{kind of dish: count}: which size of it Genie picks is not the point here."""
    with engine.connect() as c:
        rows = c.execute(
            text("SELECT id, base_name FROM dishes WHERE id = ANY(:i)"), {"i": list(cart_rows(engine))}
        )  # noqa: E501
        kinds = {i: name for i, name in rows}
    return {kinds[i]: n for i, n in cart_rows(engine).items()}


NAMES = {"dosa": "Mysore Masala Dosa", "idli": "Idli Sambar"}


def reads(counts: dict[str, int | None], **more: Any) -> dict[str, Any]:
    items = [{"dish": NAMES[d], **({} if n is None else {"quantity": n})} for d, n in counts.items()]
    return I(items=items, restaurant_name=PLACE, **more)


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("words", "read", "cart"),
    [
        # the model is right, and the weak word "a" no longer overrules it
        ("Three of us here, a mysore masala dosa each from Chaat Hub 1", {"dosa": 3}, {DOSA: 3}),
        # it left the count out, took it for one, or invented one
        ("Three of us here, a mysore masala dosa each from Chaat Hub 1", {"dosa": None}, {DOSA: 3}),
        ("Three of us here, a mysore masala dosa each from Chaat Hub 1", {"dosa": 1}, {DOSA: 3}),
        ("Three of us here, a mysore masala dosa each from Chaat Hub 1", {"dosa": 9}, {DOSA: 3}),
        ("Two mysore masala dosas from Chaat Hub 1 please", {"dosa": 5}, {DOSA: 2}),
        (
            "Chaat Hub 1 se teen idli sambar aur ek mysore masala dosa",
            {"idli": 1, "dosa": 3},
            {DOSA: 1, IDLI: 3},
        ),  # noqa: E501
        ("Hum do log hain, sabko ek idli sambar Chaat Hub 1 se", {"idli": 1}, {IDLI: 2}),
        ("Four of us sharing one mysore masala dosa from Chaat Hub 1", {"dosa": 4}, {DOSA: 1}),
    ],
)
async def test_the_cart_holds_what_was_said(
    server: Server,
    engine: Engine,
    switch: Switch,
    words: str,
    read: dict[str, int | None],
    cart: dict[str, int],  # noqa: E501
) -> None:
    switch.brain = Brain({words: reads(read)})
    async with user(server, default_budget=5000) as u:
        reply, _ = await Chat(u).say(words)
        assert cart_kinds(engine) == cart, reply
        assert order_rows(engine) == []


@pytest.mark.anyio
@pytest.mark.parametrize("n", [1, 2, None])
async def test_each_is_asked_about_and_the_answer_counts(
    server: Server, engine: Engine, switch: Switch, n: int | None
) -> None:
    words = "Get us a mysore masala dosa each from Chaat Hub 1"
    switch.brain = Brain({words: reads({"dosa": n})})
    async with user(server, default_budget=5000) as u:
        chat = Chat(u)
        reply, _ = await chat.say(words)
        assert "How many of you" in reply and cart_rows(engine) == {}
        reply, ev = await chat.say("there are four of us")
        assert cart_kinds(engine) == {DOSA: 4}, reply
        assert len(switch.brain.calls) == 1 and "place_order" not in tools(ev)


@pytest.mark.anyio
async def test_another_topic_drops_the_question(server: Server, engine: Engine, switch: Switch) -> None:
    words = "Get us a mysore masala dosa each from Chaat Hub 1"
    switch.brain = Brain({words: reads({"dosa": 1}), "what time is it": I(intent="unclear")})
    async with user(server, default_budget=5000) as u:
        chat = Chat(u)
        await chat.say(words)
        await chat.say("thanks")
        await chat.say("four")  # nothing was asked any more
        assert cart_rows(engine) == {}


@pytest.mark.anyio
async def test_a_limit_in_the_answer_holds(server: Server, engine: Engine, switch: Switch) -> None:
    words = "Get us a mysore masala dosa each from Chaat Hub 1"
    whole = f"four of us, under 600. {words}"
    switch.brain = Brain({words: reads({"dosa": 1}), whole: reads({"dosa": 4}, max_total=600)})
    async with user(server, default_budget=5000) as u:
        chat = Chat(u)
        await chat.say(words)
        reply, _ = await chat.say("four of us, under 600")
        assert cart_rows(engine) == {}, reply  # four of them cost more than that
