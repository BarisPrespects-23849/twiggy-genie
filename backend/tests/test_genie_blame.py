"""An allergy told in two sentences: the food in one, what happens in the other. Pure, then whole turns: what is
recorded, what is held back, and that no question is repeated word for word. The wordings are this file's own."""  # noqa: E501

import pytest
from sqlalchemy import Engine, text

from app.genie.safety import scan
from tests.genie_state import cart_rows
from tests.test_chat import (  # noqa: F401 - fixtures
    Server,
    Switch,
    _clean,
    anyio_backend,
    clock,
    server,
    switch,
    user,
)
from tests.test_genie_agent import Brain, I
from tests.test_past_orders import Chat

# ruff: noqa: F811 - the fixtures are imported


@pytest.mark.parametrize(
    ("words", "avoid"),
    [
        ("Almonds and me have a history. A tiny bite and my tongue swells. Lunch ideas?", "tree_nut"),
        ("Prawns hate me. My whole face puffs up.", "shellfish"),
        ("My lips swell up every time. It's the walnuts.", "tree_nut"),
        ("Kaju se meri nahi banti. Zara sa bhi kha lun to gala sooj jata hai", "tree_nut"),
        ("Peanuts are poison for me. What's good?", "peanut"),
        ("Egg wali cheezon se meri dushmani hai", "egg"),
        ("Milk is a nightmare. Thoda sa bhi and my stomach cramps", "dairy"),
        ("Crab is off the table. My throat closes.", "shellfish"),
    ],
)
def test_a_food_blamed_in_the_other_sentence_is_avoided(words: str, avoid: str) -> None:
    assert scan(words).exclude == {avoid}


@pytest.mark.parametrize(
    ("words", "held"),
    [
        ("My lips swell up. Maybe it's the walnuts", {"tree_nut"}),
        ("I love prawns. My lips swell up every time I have them.", {"shellfish"}),
        ("My sister's lips swell up if she eats cashews. What can we have?", {"tree_nut"}),
    ],
)
def test_a_food_only_suspected_is_held_and_asked_about(words: str, held: set[str]) -> None:
    found = scan(words)
    assert found.exclude == set() and found.hold == held and found.clarify in ("confirm", "someone_else")


@pytest.mark.parametrize(
    "words",
    [
        "Get me the prawn curry. My throat closes up in the cold.",
        "Cashews. My throat closes up.",
        "Something I ate gave me hives. Get me paneer tikka",
        "No idea why but my lips swell up after eating out",
    ],
)
def test_a_food_with_no_link_is_not_guessed(words: str) -> None:
    found = scan(words)
    assert found.exclude == set() and found.clarify == "which_allergen"


@pytest.mark.parametrize(
    "words", ["Peanut butter and I are best friends. Show me snacks", "Prawns and I are old friends"]
)
def test_friends_are_no_warning(words: str) -> None:
    found = scan(words)
    assert not found.exclude and found.clarify is None


def kept(engine: Engine) -> set[str]:
    with engine.connect() as c:
        rows = c.execute(text("SELECT allergens FROM chat_restrictions")).scalars().all()
    return {a for x in rows for a in x}


@pytest.mark.anyio
@pytest.mark.parametrize("model_sees", [[], ["tree_nut"], ["dairy"]], ids=["nothing", "it", "another"])
async def test_it_is_recorded_whatever_the_model_reads(
    server: Server, engine: Engine, switch: Switch, model_sees: list[str]
) -> None:
    words = "Almonds and me have a history. A tiny bite and my tongue swells. Lunch ideas?"
    switch.brain = Brain({words: I(intent="browse", allergens_mentioned=model_sees)})
    async with user(server, default_budget=2000) as u:
        reply, _ = await Chat(u).say(words)
        assert "tree_nut" in kept(engine) and cart_rows(engine) == {}
        assert "Which ingredient" not in reply


@pytest.mark.anyio
async def test_the_question_is_not_repeated_word_for_word(
    server: Server, engine: Engine, switch: Switch
) -> None:
    first, second = "My throat closes up when I eat out. Lunch ideas?", "just show me something for lunch"
    switch.brain = Brain({first: I(intent="browse"), second: I(intent="browse")})
    async with user(server, default_budget=2000) as u:
        chat = Chat(u)
        one, _ = await chat.say(first)
        two, _ = await chat.say(second)
        assert one != two and cart_rows(engine) == {}
        three, _ = await chat.say("it's the cashews")
        assert kept(engine) == {"tree_nut"}, three
