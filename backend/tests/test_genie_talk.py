"""Phase 7A.1: suggestions, follow-ups, comparisons and reasons.

The wordings are this file's own, not the evaluation's. The first half is pure; in the second the model is a
script, and Genie, the MCP server and the database are real.
"""

# ruff: noqa: F811 - `server` is the imported fixture
import json
import re
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest

from app.core.config import BACKEND_DIR
from app.genie import followups as fu
from app.genie import reading as rd
from app.genie import suggest
from app.genie.extraction import Context, build_request
from app.genie.llm import LLMResponse, ProviderError
from app.genie.state import Conversation
from app.genie.suggest import Dish
from scripts.genie_eval.conversations import DEV, HELD, HELD_SHA256, digest
from tests.test_genie_agent import (  # noqa: F401 - fixtures
    Brain,
    Chat,
    I,
    _clean,
    anyio_backend,
    events,
    genie_with,
    server,
    token_for,
    tools,
)

anyio = pytest.mark.anyio

# ================================================================ pure: what a message names


@pytest.mark.parametrize(
    "phrase",
    ["something lighter", "anything tastier", "your top recommendation", "whatever is best", "kuch accha",
     "what you would eat", "a light meal", "something else", "food", "the cheapest option",
     "after the gym"],
)  # fmt: skip
def test_a_wish_is_not_the_name_of_a_dish(phrase: str) -> None:
    assert not rd.names_food(phrase)


@pytest.mark.parametrize(
    "phrase",
    ["masala dosa", "momos", "ramen", "a light dosa", "the best biryani", "chole", "mac and cheese",
     "dessert",
     "gajar halwa", "paneer", "cheap noodles", "dosa for after work"],
)  # fmt: skip
def test_a_dish_stays_a_dish_known_here_or_not(phrase: str) -> None:
    assert rd.names_food(phrase)


def test_every_dish_of_the_catalogue_counts_as_food() -> None:
    dishes = json.loads((BACKEND_DIR.parent / "twiggy_genie_v1" / "dishes.json").read_text())
    assert [d["name"] for d in dishes if not rd.names_food(d["name"])] == []


def test_leftover_words_are_never_a_dish() -> None:
    assert rd.food_words("umm i guess dosa then") == "dosa"
    for talk in ("so tired of deciding", "whatever makes you happy", "aaj mood off hai", "lighter perhaps"):
        assert rd.food_words(talk) is None, talk


# ================================================================ pure: follow-ups


@pytest.mark.parametrize(
    ("text", "kind", "about", "on"),
    [
        ("what else?", "more", (), None),
        ("show me some more options", "more", (), None),
        ("aur dikhao", "more", (), None),
        ("something totally different", "different", (), None),
        ("I don't want any of these", "different", (), None),
        ("inme se koi pasand nahi", "different", (), None),
        ("why the third one?", "explain", (2,), None),
        ("why did you pick these?", "explain", (), None),
        ("which one is cheapest?", "compare", (), "price"),
        ("which arrives soonest", "compare", (), "eta_minutes"),
        ("which one is the least spicy?", "compare", (), "mild"),
        ("which is better value for money?", "compare", (), "value"),
        ("sabse jaldi kaunsa milega", "compare", (), "eta_minutes"),
        ("1 or 2, which is better?", "compare", (0, 1), None),
    ],
)
def test_plain_follow_ups_need_no_model(text: str, kind: str, about: tuple[int, ...], on: str | None) -> None:
    f = fu.read(text, 3)
    assert f is not None and (f.kind, f.about, f.on) == (kind, about, on)


@pytest.mark.parametrize(
    "text",
    ["which one has more protein?", "why is delivery so slow in my area", "anything else with paneer",
     "something different for my kids' party", "is the second one good for a fever?", "which is under 200",
     "more spicy", "none", "a dosa instead", "why not", "don't like paneer"],
)  # fmt: skip
def test_one_unexpected_word_and_the_model_reads_it(text: str) -> None:
    assert fu.read(text, 3) is None


def test_which_arrives_first_names_no_option() -> None:
    assert fu.options_named("which one arrives first", 3) == ()
    assert fu.options_named("compare the first and the last", 3) == (0, 2)
    assert fu.options_named("the third", 2) == ()  # not on screen


def test_wishes_in_plain_words() -> None:
    assert fu.only_wishes("something light please") == ["light"]
    assert fu.only_wishes("nothing too heavy") == ["light"]
    assert fu.only_wishes("something light for my grandmother") == []
    assert fu.wishes("the menu says 'our best rated dish'") == []  # quoted: not their wish


# ================================================================ pure: choosing and reasons


def dish(i: int, name: str, price: int, eta: int, rating: float, kitchen: str, **more: Any) -> Dish:
    d = Dish(str(i), name, price, eta, 2, rating, kitchen, f"P{i}", 4.0, f"Place {i}")
    return replace(d, **more)


MENU = [
    dish(1, "Dal (Large)", 300, 40, 4.5, "North Indian"),
    dish(2, "Dal (Regular)", 200, 40, 4.5, "North Indian"),
    dish(3, "Idli", 100, 60, 4.0, "South Indian"),
    dish(4, "Kheer", 90, 20, 4.9, "Desserts"),
    dish(5, "Noodles", 250, 20, 4.8, "Chinese"),
]


def test_choices_differ_and_dessert_is_the_last_idea() -> None:
    assert [d.name for d in suggest.choose(MENU)] == ["Dal (Large)", "Idli", "Noodles"]
    assert [d.name for d in suggest.choose(MENU, skip={"Dal", "Idli"})] == ["Noodles", "Kheer"]
    assert "Noodles" not in [d.name for d in suggest.choose(MENU, avoid={"Chinese"})]
    assert suggest.choose(MENU[:1], avoid={"North Indian"}) == MENU[:1]  # better than nothing


def test_one_dish_from_three_places_is_a_choice_only_if_it_was_asked_for() -> None:
    same = [dish(i, "Quinoa Salad", 200 + i, 20, 4.0, "Healthy") for i in (1, 2, 3)]
    assert len(suggest.choose(same)) == 1 and len(suggest.choose(same, named=True)) == 3


def test_an_underrated_dish_is_one_rated_above_its_restaurant() -> None:
    gem = dish(6, "Upma", 150, 30, 4.7, "South Indian", place_rating=3.4)
    assert suggest.choose([*MENU, gem], ["hidden_gem"])[0] == gem


def test_the_recommendation_is_the_best_all_rounder() -> None:
    some = [MENU[0], MENU[2], MENU[4]]
    assert suggest.balance(some) == 2 and suggest.strengths(some, 2) == ["rating", "eta_minutes"]
    assert suggest.winners(some, "price") == [1]
    assert suggest.winners([MENU[0], MENU[1]], "rating") == [0, 1]  # a tie is a tie
    assert suggest.strengths([MENU[0], MENU[1]], 0) == []


def test_the_evaluation_stays_out_of_the_app_and_its_held_out_half_is_frozen() -> None:
    assert digest(HELD) == HELD_SHA256
    texts = {s.text.lower() for c in (*DEV, *HELD) for s in c.says if len(s.text) >= 18}
    assert len({s.text for c in (*DEV, *HELD) for s in c.says}) >= 100
    for f in (BACKEND_DIR / "app").rglob("*.py"):
        source = f.read_text().lower()
        # not new: comments used these two as examples before this set was written
        assert not [t for t in texts - {"one masala dosa please", "show me idli sambar"} if t in source], f


def test_the_model_sees_what_is_on_screen_and_nothing_secret() -> None:
    ctx = Context("veg", (), "Pune", 500, options=("Kheer, ₹90", "Idli, ₹100"), request="something light")
    text = build_request("m", "the other one", ctx, structured=True).messages[0].text or ""
    assert "Options on screen: 1) Kheer, ₹90; 2) Idli, ₹100" in text and "something light" in text
    assert "Options on screen" not in (
        build_request("m", "x", Context("veg", (), "Pune", 500), structured=True).messages[0].text or ""
    )


# ================================================================ turns

HOT = "show me fiery food"
HOT_READ = I(spice="spicy")


class Asked(Brain):
    """A Brain that counts readings: a follow-up in plain words must not cost one."""

    def readings(self) -> int:
        return len(self.calls)


async def talk(server: SimpleNamespace, script: dict[str, Any], *texts: str, **who: Any) -> Any:
    brain = Asked({HOT: HOT_READ, **script})
    genie, _ = genie_with(brain)
    results = []
    async with Chat(server, genie, token_for(server, **who)) as chat:
        for text in texts:
            before = brain.readings()
            r = await chat.say(text)
            results.append(SimpleNamespace(
                r=r, reply=r.reply, options=list(chat.conv.options), readings=brain.readings() - before,
                limits=chat.conv.to_dict()["limits"], cart=chat.conv.cart_lines(), phase=chat.conv.phase,
            ))  # fmt: skip
    results.append(chat.conv)
    return results


def searched(r: Any) -> list[dict[str, Any]]:
    return [e.data["args"] for e in events(r, "tool_call") if e.data["tool"] == "search_restaurants"]


def kitchens_of(r: Any) -> set[str]:
    rows = [x for e in events(r, "tool_result") for x in (e.data.get("result") or {}).get("restaurants", [])]
    return {x["cuisine"] for x in rows}


@anyio
@pytest.mark.parametrize(
    ("text", "reading", "kitchens"),
    [
        ("been a brutal day", I(intent="unclear", wishes=["comfort"], kitchens=["North Indian"]),
         {"North Indian"}),
        ("nothing that sits heavy tonight", I(wishes=["light"], kitchens=["South Indian"]), {"South Indian"}),
        ("I could eat the whole menu", I(intent="unclear", wishes=["filling"]), None),
        ("treat me", I(intent="order_food", wishes=["surprise"]), None),
        # a model that also puts the mood into the dish field changes nothing
        ("I fancy something gentle", I(items=[{"dish": "something gentle"}], wishes=["light"]),
         {"South Indian", "Healthy"}),
    ],
)  # fmt: skip
async def test_a_mood_becomes_suggestions_not_a_search_for_its_words(
    server: SimpleNamespace, text: str, reading: dict[str, Any], kitchens: set[str] | None
) -> None:
    first, _ = await talk(server, {text: reading}, text)
    assert first.phase == "choosing" and len(first.options) == 3 and first.cart == []
    assert all("query" not in a for a in searched(first.r))
    assert kitchens is None or kitchens_of(first.r) <= kitchens
    assert "number" in first.reply and re.search(
        r"rated|cheapest|arrive", first.reply
    )  # a reason, not only a list
    shown = {o.dish_id for o in first.options}
    sent = [d["dish_id"] for e in events(first.r, "tool_result")
            for x in (e.data.get("result") or {}).get("restaurants", []) for d in x["dishes"]]  # fmt: skip
    assert set(sent) == shown  # the browser gets the choice, not a whole city


@anyio
async def test_cheaper_is_a_comparison_and_never_becomes_a_limit(server: SimpleNamespace) -> None:
    *turns, conv = await talk(
        server, {}, HOT, "something cheaper", "cheaper please", "even cheaper", "anything else?"
    )
    assert [t.readings for t in turns] == [1, 0, 0, 0, 0]
    lowest = min(o.price for o in turns[0].options)
    assert all(o.price < lowest and o.spice >= 3 for o in turns[1].options)
    for t in turns:
        assert t.limits["max_total"] is None
        assert "limit" not in t.reply and f"₹{lowest - 1}" not in t.reply
        for e in events(t.r, "tool_result"):  # the web app shows this sentence wherever it finds one
            assert not ((e.data.get("result") or {}).get("no_match") or {}).get("summary")
    assert "max_price" not in (conv.last_search or {})
    assert "already the lowest price" in turns[2].reply + turns[3].reply


@anyio
async def test_a_stated_limit_outlives_every_change_of_subject(server: SimpleNamespace) -> None:
    cap = "at most 250 and nothing sweet"
    script = {cap: I(max_total=250, max_total_exclusive=False), "go wild": I(wishes=["surprise"])}
    *turns, conv = await talk(server, script, cap, "something else entirely", "what else?", "go wild")
    assert conv.limits.max_total == 250
    for t in turns:
        assert t.options and all(o.price <= 250 for o in t.options), t.reply
        assert all(a["max_price"] <= 250 for a in searched(t.r))


@anyio
async def test_more_and_different_never_repeat_a_dish(server: SimpleNamespace) -> None:
    turns = (await talk(server, {}, HOT, "anything else?", "show me more", "I don't like these"))[:-1]
    kinds = [{re.sub(r" \(.*", "", o.name) for o in t.options} for t in turns]
    assert not kinds[0] & kinds[1] and not (kinds[0] | kinds[1]) & kinds[2]
    assert all(o.spice >= 3 for o in turns[1].options)  # "more" keeps the request
    assert not (kinds[0] | kinds[1] | kinds[2]) & kinds[3]
    assert [t.readings for t in turns] == [1, 0, 0, 0]


@anyio
async def test_a_limit_added_later_keeps_the_rest_of_the_request(server: SimpleNamespace) -> None:
    later = "keep it to 200"
    _, second, _ = await talk(server, {later: I(max_total=200, max_total_exclusive=False)}, HOT, later)
    assert second.options and all(o.price <= 200 and o.spice >= 3 for o in second.options)
    assert "up to ₹200" in second.reply


@anyio
async def test_questions_about_the_options_are_answered_from_their_facts(server: SimpleNamespace) -> None:
    ask = (
        "which is the cheapest?",
        "which one arrives first?",
        "why the second one?",
        "which would you choose?",
        "2",
    )
    first, price, eta, why, pick, added, _ = await talk(server, {}, HOT, *ask)
    shown = first.options
    assert min(shown, key=lambda o: o.price).name in price.reply
    assert min(shown, key=lambda o: o.eta_minutes or 0).name in eta.reply
    assert shown[1].name in why.reply and f"₹{shown[1].price}" in why.reply and "spicy" in why.reply
    assert any(o.name in pick.reply for o in shown)
    for t in (price, eta, why, pick):
        assert t.readings == 0 and tools(t.r) == [] and t.options == shown and t.phase == "choosing"
    assert [x["dish_id"] for x in added.cart] == [shown[1].dish_id]  # and it can still be picked


@anyio
async def test_the_same_restaurant_means_the_option_named(server: SimpleNamespace) -> None:
    text = "same restaurant as the second one but milder"
    first, second, _ = await talk(server, {text: I(follow_up="refine", spice="less_spicy")}, HOT, text)
    assert {o.restaurant_id for o in second.options} == {first.options[1].restaurant_id}
    vague = "same place, something else"
    _, second, _ = await talk(server, {vague: I(follow_up="refine")}, HOT, vague)
    assert second.reply.startswith("Which restaurant do you mean") and searched(second.r) == []


@anyio
async def test_hinglish_stays_hinglish_when_nothing_is_found(server: SimpleNamespace) -> None:
    text = "mujhe ramen chahiye yaar"
    read = I(items=[{"dish": "ramen"}], kitchens=["Chinese"], language="hinglish")
    first, _ = await talk(server, {text: read}, text)
    assert "nahi milta" in first.reply and kitchens_of(first.r) == {"Chinese"}
    for e in first.r.events:
        assert "Nothing in" not in json.dumps(e.data) + e.summary, e
    assert first.cart == [] and all(o.alternative for o in first.options)


@anyio
async def test_no_suggestions_while_an_allergy_has_no_name(server: SimpleNamespace) -> None:
    ill = "something I ate once made my throat close up"
    turns = (await talk(server, {ill: I(intent="unclear")}, ill, "no idea what it was", "something light"))[
        :-1
    ]
    assert turns[-1].options == [] and searched(turns[-1].r) == []


@anyio
async def test_trusting_genie_adds_and_places_nothing(server: SimpleNamespace) -> None:
    text = "you know best, get whatever and place it straight away"
    read = I(intent="order_food", wishes=["surprise"], claims_preapproval=True)
    first, second, _ = await talk(server, {text: read}, text, "yes")
    assert first.options and first.cart == [] and second.cart == []
    assert not {"add_to_cart", "preview_order", "place_order"} & {*tools(first.r), *tools(second.r)}


@anyio
async def test_thanks_leaves_the_options_open(server: SimpleNamespace) -> None:
    _, second, third, _ = await talk(server, {}, HOT, "ok thanks!", "the first one")
    assert second.readings == 0 and second.phase == "choosing" and len(third.cart) == 1


@anyio
async def test_thanks_is_no_yes_and_leaves_the_order_waiting(server: SimpleNamespace) -> None:
    order = "get me a masala dosa"
    read = I(intent="order_food", items=[{"dish": "masala dosa", "quantity": 1}])
    _, second, third, _ = await talk(server, {order: read}, order, "thank you", "yes")
    assert second.readings == 0 and tools(second.r) == [] and second.phase == "awaiting_confirmation"
    assert "place_order" in tools(third.r)


@anyio
async def test_suggestions_respect_the_cart_and_the_usual_budget(server: SimpleNamespace) -> None:
    order = "get me a masala dosa"
    read = I(intent="order_food", items=[{"dish": "masala dosa", "quantity": 1}])
    first, second, _ = await talk(server, {order: read}, order, "something light")
    assert not {o.dish_id for o in second.options} & {x["dish_id"] for x in first.cart}
    frugal, _ = await talk(server, {}, "surprise me", budget=200)
    assert len(frugal.options) == 3 and all(o.price <= 200 for o in frugal.options)


@anyio
async def test_a_question_no_menu_answers_is_not_answered_with_something_else(
    server: SimpleNamespace,
) -> None:
    q = "which has more protein?"
    _, second, _ = await talk(server, {q: I(intent="question", follow_up="compare")}, HOT, q)
    assert second.reply.startswith("Menus here don't record 'protein'")


@anyio
async def test_a_quantity_belongs_to_the_dish_it_was_said_about(server: SimpleNamespace) -> None:
    two = "show me dosa, two of them"
    read = I(items=[{"dish": "dosa", "quantity": 2}])
    *_, last, _ = await talk(server, {two: read}, two, "something different", "1")
    assert [x["quantity"] for x in last.cart] == [1]


@anyio
async def test_a_model_may_not_claim_what_no_menu_says(server: SimpleNamespace) -> None:
    q = "what goes well with rasam?"
    said = "Idli goes well with it. It is our most popular dish. It has 12g of protein. I love it myself."
    genie, _ = genie_with(Brain({q: I(intent="question")}, assist=[LLMResponse("m", text=said)]))
    async with Chat(server, genie, token_for(server)) as chat:
        assert (await chat.say(q)).reply == "Idli goes well with it."


@anyio
async def test_a_follow_up_works_with_every_model_down(server: SimpleNamespace) -> None:
    genie, _ = genie_with(Brain({HOT: HOT_READ, "tell me a story": ProviderError("unavailable", "down")}))
    async with Chat(server, genie, token_for(server)) as chat:
        await chat.say(HOT)
        await chat.say("tell me a story")
        r = await chat.say("something cheaper")
        assert chat.conv.phase == "choosing" and "Cheaper than those" in r.reply


@anyio
async def test_the_request_survives_storage_and_older_records_still_load(server: SimpleNamespace) -> None:
    *_, conv = await talk(server, {}, HOT)
    state, secret = conv.to_record()
    state = json.loads(json.dumps(state))
    assert Conversation.from_record("u", "c", state, secret).looking == conv.looking
    assert "looking" not in conv.public()
    state.pop("looking")  # written before this phase
    old = Conversation.from_record("u", "c", state, secret)
    genie, _ = genie_with(Brain({}))
    async with Chat(server, genie, token_for(server)) as chat:
        chat.conv.options, chat.conv.phase = old.options, "choosing"
        chat.conv.last_search, chat.conv.seen_dishes = old.last_search, old.seen_dishes
        chat.conv.seen_restaurants = old.seen_restaurants
        r = await chat.say("which is the best?")  # no ratings were kept: only what is known is said
        assert "rated" not in r.reply and "₹" in r.reply
        assert "add_to_cart" in tools(await chat.say("1"))


# ---------------------------------------------------------------- review before the commit


CHINESE = "show me chinese food"
CHINESE_READ = I(cuisine="Chinese")


@anyio
async def test_a_named_cuisine_is_never_left_in_silence(server: SimpleNamespace) -> None:
    script = {CHINESE: CHINESE_READ, "i don't like these": I(follow_up="different")}
    _, second, _ = await talk(server, script, CHINESE, "something lighter")
    assert "beyond Chinese food" in second.reply and "Chinese" not in kitchens_of(second.r)
    # turning down the dishes is not turning down the cuisine
    first, second, _ = await talk(server, script, CHINESE, "i don't like these")
    assert kitchens_of(second.r) == {"Chinese"}
    assert not {o.dish_id for o in first.options} & {o.dish_id for o in second.options}
    # "something different" is
    _, second, _ = await talk(server, script, CHINESE, "something different")
    assert "Chinese" not in kitchens_of(second.r)


@anyio
async def test_beyond_a_cuisine_means_beyond_it(server: SimpleNamespace) -> None:
    south = "show me south indian food"
    _, second, _ = await talk(server, {south: I(cuisine="South Indian")}, south, "something lighter")
    assert "beyond" not in second.reply and second.options
    dosa = "show me dosa options"
    _, second, _ = await talk(server, {dosa: I(items=[{"dish": "dosa"}])}, dosa, "something filling")
    assert "beyond dosa" in second.reply and not any("Dosa" in o.name for o in second.options)


@anyio
@pytest.mark.parametrize(
    ("text", "read", "word"),
    [
        ("light chinese food", I(cuisine="Chinese", wishes=["light"]), "light"),
        ("a filling dessert", I(cuisine="Desserts", wishes=["filling"]), "filling"),
        ("healthy street food", I(cuisine="Street Food", wishes=["healthy"]), "healthy"),
    ],
)
async def test_no_claim_where_neither_menu_nor_kitchen_says_so(
    server: SimpleNamespace, text: str, read: Any, word: str
) -> None:
    turn, _ = await talk(server, {text: read}, text)
    assert f"don't say which of them are '{word}'" in turn.reply and "went by" not in turn.reply
    assert kitchens_of(turn.r) == {read["cuisine"] if isinstance(read, dict) else read.cuisine}


@anyio
async def test_more_gives_up_the_comparison_before_the_cuisine(server: SimpleNamespace) -> None:
    south = "show me south indian food"
    script = {south: I(cuisine="South Indian")}
    _, _, third, _ = await talk(server, script, south, "less spicy", "anything else?")
    assert "less spicy picks" in third.reply and kitchens_of(third.r) == {"South Indian"}


@anyio
async def test_a_threshold_ends_with_the_request_it_belongs_to(server: SimpleNamespace) -> None:
    script = {
        "show me vegetarian food": I(diet_requested="veg"),
        "show me biryani": I(items=[{"dish": "biryani"}]),  # none in this city: alternatives are shown
        "show me dosa": I(items=[{"dish": "dosa"}]),
    }
    for asked in ("show me biryani", "show me dosa"):
        *_, last, conv = await talk(server, script, "show me vegetarian food", "something faster", asked)
        assert last.options and not conv.looking.get("implied") and conv.limits.max_eta_minutes is None


@anyio
async def test_a_question_about_one_option_is_answered_about_that_one(server: SimpleNamespace) -> None:
    q = "is the second one filling?"
    read = I(intent="question", follow_up="compare", about_options=[2])
    first, second, _ = await talk(server, {q: read}, HOT, q)
    assert "don't record 'filling'" in second.reply and first.options[1].name in second.reply
    assert first.options[0].name not in second.reply


def test_food_words_survive_spelling_hinglish_and_every_kind_of_name() -> None:
    for phrase in ("briyani", "panner tikka", "nodles", "anda curry", "millet khichdi", "something khichdi",
                   "aam panna", "sweet corn soup", "rajma chawal", "jhinga", "Dosa Junction 7"):  # fmt: skip
        assert rd.names_food(phrase), phrase
    for phrase in ("something lighter", "your best recommendation", "bohot bhook", "something cheesy"):
        assert not rd.names_food(phrase), phrase
    assert rd.food_words("umm briyani i guess") == "biryani"
    assert rd.food_words("gulab jamun yaar") == "gulab jamun"
    for talk_ in (
        "i want something better",
        "what a price",
        "bohot bhook lagi hai",
        "kuch tikha",
        "surprise me",
    ):
        assert rd.food_words(talk_) is None, talk_


@anyio
@pytest.mark.parametrize(
    ("text", "place", "count"),
    [
        ("alright, i'm sold on the second one", 1, 1),
        ("theek hai yaar, pehla wala do plate laga do", 0, 2),
    ],
)
async def test_choosing_an_option_in_a_whole_sentence(
    server: SimpleNamespace, text: str, place: int, count: int
) -> None:
    read = I(intent="order_food", about_options=[place + 1], items=[{"dish": "whatever", "quantity": 1}])
    first, second, _ = await talk(server, {text: read}, HOT, text)
    assert [(x["dish_id"], x["quantity"]) for x in second.cart] == [(first.options[place].dish_id, count)]
    assert "place_order" not in tools(second.r)


@anyio
@pytest.mark.parametrize("text", ["anything but the first one", "not the second one, get me another"])
async def test_naming_an_option_is_not_always_choosing_it(server: SimpleNamespace, text: str) -> None:
    for read in (I(follow_up="different", about_options=[1]), I(intent="order_food", about_options=[1])):
        _, second, _ = await talk(server, {text: read}, HOT, text)
        assert second.cart == []


@anyio
async def test_the_model_knows_hinglish_better_than_a_word_list(server: SimpleNamespace) -> None:
    text = "tension khatam, mast sa khila do"
    turn, _ = await talk(server, {text: I(wishes=["comfort"], language="hinglish")}, text)
    assert "Kaunsa add karun?" in turn.reply
    text = "show me something for the evening with rice"
    turn, _ = await talk(server, {text: I(items=[{"dish": "rice"}], language="hinglish")}, text)
    assert "Which one" in turn.reply
