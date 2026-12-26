"""Messages typed in Hindi script. Genie's own rules read them in Latin letters, so an allergy, a yes and a no
count without a model, and against a model that reads them wrongly. Pure first, then whole turns that read the
database."""

import json
import re
from pathlib import Path

import pytest
from sqlalchemy import Engine

from app.genie import consent
from app.genie.hindi import CONSONANTS, VOWELS, WORDS, latin
from app.genie.safety import scan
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
from tests.test_chat_consistency import button
from tests.test_for_others import dish, this_order
from tests.test_genie_agent import Brain, I
from tests.test_genie_whose import NOTHING, RICE, brain, saved
from tests.test_past_orders import Chat

# ruff: noqa: F811 - the fixtures are imported

HERE = Path(__file__).parent
SPOKEN = json.loads((HERE / "fixtures" / "spoken_hindi.json").read_text("utf-8"))
WEB = HERE.parents[1] / "frontend" / "src" / "lib" / "voice" / "roman.ts"


@pytest.mark.parametrize("said", SPOKEN, ids=lambda s: s["roman"])
def test_typed_and_spoken_hindi_are_spelled_alike(said):
    assert latin(said["hindi"]) == said["roman"]


@pytest.mark.skipif(not WEB.exists(), reason="the web app is not here")
def test_both_sides_use_the_same_tables():
    source = re.sub(r"//.*", "", WEB.read_text("utf-8"))
    for name, mine in (("WORDS", WORDS), ("CONSONANTS", CONSONANTS), ("VOWELS", VOWELS)):
        body = source.split(f"const {name}", 1)[1].split("= {", 1)[1].split("\n};", 1)[0]
        assert dict(re.findall(r'"?([^\s",:{}]+)"?:\s*"([^"]*)"', body)) == mine, name


def test_anything_else_stays_as_it_is():
    for words in ("I'm allergic to peanuts", "ek dosa aur ek chai ₹300", "எனக்கு வேர்க்கடலை ஒவ்வாமை"):
        assert latin(words) == words
    assert latin("२ डोसा, peanut नहीं।") == "2 dosa, peanut nahi."


OWN = {
    "मुझे मूंगफली से एलर्जी है": {"peanut"},
    "मुझे peanut से allergy है": {"peanut"},
    "मैं मूंगफली नहीं खा सकता": {"peanut"},
    "मुझे काजू खाने से खुजली होती है": {"tree_nut"},
    "काजू खाते ही मेरा गला बंद हो जाता है": {"tree_nut"},
    "मुझे दूध और अंडे से एलर्जी है": {"dairy", "egg"},
    "मुझे दूध पचता नहीं है": {"dairy"},
    "मुझे अंडे से एलर्जी है, दो डोसा भेज दो": {"egg"},
    "बिना मूंगफली के कुछ भेजो": {"peanut"},
    "मूंगफली मत डालना": {"peanut"},
    "सोया से दिक्कत है मुझे": {"soy"},
    "मुझे झींगे से प्रॉब्लम है": {"shellfish"},
    "मुझे सोया से रिएक्शन होता है": {"soy"},
    "डॉक्टर ने मुझे दूध मना किया है": {"dairy"},
}
THEIRS = {
    "मेरी बेटी मूंगफली नहीं खा सकती": {"peanut"},
    "मम्मी दूध नहीं पीती": {"dairy"},
    "मेरे बेटे को मूंगफली से एलर्जी है": {"peanut"},
    "मेरी बहन को दूध से एलर्जी है": {"dairy"},
    "रवि को काजू से एलर्जी है": {"tree_nut"},
    "मेरे दोस्त को अंडे से एलर्जी है": {"egg"},
    "मेरे कुत्ते को मूंगफली से एलर्जी है": {"peanut"},
}


@pytest.mark.parametrize(("words", "terms"), OWN.items())
def test_an_own_allergy_is_understood(words, terms):
    got = scan(latin(words))
    assert got.exclude == terms and not got.theirs


@pytest.mark.parametrize(("words", "terms"), THEIRS.items())
def test_somebody_elses_is_held_and_asked_about(words, terms):
    got = scan(latin(words))
    assert got.theirs == got.hold == terms and not got.exclude


@pytest.mark.parametrize(
    "words",
    [
        "क्या इसमें मूंगफली है?",
        "मुझे मूंगफली चाट चाहिए",
        "अगर मुझे मूंगफली से एलर्जी होती तो?",
        "मुझे मूंगफली से एलर्जी नहीं है",
    ],
)
def test_a_question_a_wish_or_a_supposition_is_no_allergy(words):
    assert not scan(latin(words)).exclude


@pytest.mark.parametrize(
    ("words", "reading"),
    [
        ("हाँ", "yes"), ("हाँ, ऑर्डर कर दो", "yes"), ("ठीक है", "yes"), ("नहीं", "no"), ("अभी नहीं", "no"),
        ("मत करो", "no"), ("हाँ?", "unclear"), ("शायद", "unclear"), ("अच्छा है", "unclear"),
        ("हाँ लेकिन एक और डोसा", "amend"),
    ],
)  # fmt: skip
def test_a_yes_and_a_no_are_as_strict_as_in_latin_letters(words, reading):
    assert consent.answer(latin(words), "place")[0] == reading


# ================================================================ whole turns


@pytest.mark.anyio
@pytest.mark.parametrize("model", ["silent", "wrong", "away"])
async def test_an_allergy_counts_whatever_the_model_does(
    server: Server, engine: Engine, switch: Switch, model: str
) -> None:
    words = "मुझे मूंगफली से एलर्जी है"
    wrong = {words: I(intent="order_food", items=[{"dish": "lemon rice"}], allergens_mentioned=["dairy"])}
    switch.brain = None if model == "away" else Brain(wrong) if model == "wrong" else brain(words)
    async with user(server, diet="nonveg", default_budget=2000) as u:
        reply, _ = await Chat(u).say(words)
        assert saved(engine)["chats"] == saved(engine)["cart"] == {"peanut"}, reply
        assert cart_rows(engine) == {}
        r = await button(u, "POST", "cart/items", 422, dish_id=dish(engine, peanut=True), quantity=1)
        assert r["error"]["code"] == "ALLERGEN_CONFLICT"


@pytest.mark.anyio
async def test_a_companions_allergy_ends_with_the_order(
    server: Server, engine: Engine, switch: Switch
) -> None:
    switch.brain = brain()
    async with user(server, diet="nonveg", default_budget=2000) as u:
        chat = Chat(u)
        await chat.say("मेरे बेटे को मूंगफली से एलर्जी है")
        assert saved(engine) == NOTHING and await this_order(u) == []
        await chat.say("हाँ")
        assert saved(engine) == NOTHING and await this_order(u) == ["peanut"]
        await chat.say(RICE)
        assert cart_rows(engine) == {}


@pytest.mark.anyio
async def test_an_order_needs_a_whole_yes_in_hindi_too(
    server: Server, engine: Engine, switch: Switch
) -> None:
    words = "एक lemon rice भेज दो"
    switch.brain = Brain({words: I(items=[{"dish": "lemon rice", "quantity": 1}])})
    async with user(server, diet="nonveg", default_budget=2000) as u:
        chat = Chat(u)
        await chat.say(words)
        assert len(cart_rows(engine)) == 1
        for weak in ("अच्छा है", "शायद"):
            _, ev = await chat.say(weak)
            assert "place_order" not in tools(ev) and order_rows(engine) == []
        await chat.say("हाँ")
        assert order_rows(engine) == ["PLACED"]


@pytest.mark.anyio
async def test_the_model_reads_what_was_written(server: Server, switch: Switch) -> None:
    words = "आज मन थोड़ा उदास है, कुछ बताओ ना"
    switch.brain = brain(words)
    async with user(server, diet="nonveg") as u:
        await Chat(u).say(words)
    assert switch.brain.calls and all(c.endswith(f":{words}") for c in switch.brain.calls)
