"""Phase 7A.2, whole turns: choosing from a list, counts, going back, praise, and what a new rule does to a
list on screen. The model is a script; Genie, the MCP server and the database are real."""

# ruff: noqa: F811 - `server` is the imported fixture
import re
from types import SimpleNamespace
from typing import Any

import pytest

from app.genie.llm import LLMResponse, ProviderError
from app.genie.state import Conversation
from tests.test_genie_agent import (  # noqa: F401 - fixtures
    Brain,
    Chat,
    I,
    _clean,
    anyio_backend,
    checks,
    genie_with,
    orders,
    server,
    token_for,
    tools,
)

pytestmark = pytest.mark.anyio
ASK = "north indian food please"
FIRST = {ASK: I(intent="browse", cuisine="North Indian")}
CHANGES = {"add_to_cart", "update_cart_item", "replace_cart_item", "clear_cart"}


def cart(chat: Chat) -> dict[str, int]:
    return {x["dish_id"]: x["quantity"] for x in chat.conv.cart_lines()}


async def opened(server: SimpleNamespace, more: dict[str, Any] | None = None, **profile: Any) -> Any:
    genie, _ = genie_with(Brain({**FIRST, **(more or {})}))
    return Chat(server, genie, token_for(server, city="Delhi", **profile))


# ================================================================ the two failures of the live run

CASUAL = "let me go with the first, two plates, my cousin is over"


@pytest.mark.parametrize("label", ["order_food", "modify_cart", "unclear"])
@pytest.mark.parametrize("about", [[1], []])
async def test_a_pick_with_a_wrong_label_and_an_empty_cart(
    server: SimpleNamespace, label: str, about: list[int]
) -> None:
    edit = (
        {"action": "set_quantity", "target": "the first", "quantity": 2} if label == "modify_cart" else None
    )
    async with await opened(server, {CASUAL: I(intent=label, about_options=about, cart_edit=edit)}) as chat:
        await chat.say(ASK)
        first = chat.conv.options[0].dish_id
        r = await chat.say(CASUAL)
        assert cart(chat) == {first: 2} and chat.conv.phase == "awaiting_confirmation"
        assert "place_order" not in tools(r) and await orders(chat) == 0


async def test_a_craving_is_not_read_as_a_wish_for_a_change(server: SimpleNamespace) -> None:
    said = "aaj masaledar khane ka dil hai"
    wrong = I(intent="browse", spice="spicy", wishes=["different"], language="hinglish")
    genie, _ = genie_with(Brain({said: wrong, "why number 1?": I(intent="question")}))
    async with Chat(server, genie, token_for(server, city="Delhi")) as chat:
        r = await chat.say(said)
        assert all((o.spice or 0) >= 3 for o in chat.conv.options)
        assert r.reply.startswith("Teekhe mein") and "alag" not in r.reply
        r = await chat.say("why number 1?")
        assert "kuch teekha" in r.reply and "alag" not in r.reply


# ================================================================ which one, and how many


@pytest.mark.parametrize(
    ("text", "place", "count"),
    [("teesra wala, do plate", 2, 2), ("number 2 x3", 1, 3), ("I'll go for the first", 0, 1),
     ("four portions of the second", 1, 4)],
)  # fmt: skip
async def test_plain_picks_need_no_model(server: SimpleNamespace, text: str, place: int, count: int) -> None:
    async with await opened(server) as chat:
        await chat.say(ASK)
        wanted = chat.conv.options[place].dish_id
        await chat.say(text)  # the script would fail on an unexpected request
        assert cart(chat) == {wanted: count}


async def test_a_place_that_is_not_there_is_asked_about(server: SimpleNamespace) -> None:
    async with await opened(server, {"number 5": I(intent="order_food")}) as chat:
        await chat.say(ASK)
        await chat.say("number 5")
        assert cart(chat) == {} and len(chat.conv.options) == 3


async def test_praise_asks_and_a_yes_fills_the_cart_only(server: SimpleNamespace) -> None:
    async with await opened(server) as chat:
        await chat.say(ASK)
        third = chat.conv.options[2]
        r = await chat.say("ooh the third looks yummy")
        assert not CHANGES & set(tools(r)) and r.phase == "awaiting_action" and third.name in r.reply
        r = await chat.say("yes")
        assert cart(chat) == {third.dish_id: 1} and r.phase == "awaiting_confirmation"
        assert await orders(chat) == 0


async def test_a_no_to_that_question_leaves_the_list(server: SimpleNamespace) -> None:
    async with await opened(server) as chat:
        await chat.say(ASK)
        second = chat.conv.options[1].dish_id
        await chat.say("the third sounds nice")
        r = await chat.say("no")
        assert cart(chat) == {} and r.phase == "choosing"
        await chat.say("2")
        assert cart(chat) == {second: 1}


async def test_the_count_survives_the_question_which_one(server: SimpleNamespace) -> None:
    async with await opened(server) as chat:
        await chat.say(ASK)
        second, third = (o.dish_id for o in chat.conv.options[1:])
        r = await chat.say("gimme three of those")
        assert not CHANGES & set(tools(r)) and "Which one" in r.reply
        await chat.say("the second one")
        assert cart(chat) == {second: 3}
        await chat.say("clear the cart")
        r = await chat.say("option 3")  # a new choice: the three was for the other one
        assert cart(chat) == {third: 1}, r.reply


@pytest.mark.parametrize("text", ["yes", "gimme three of those", "1 and 3 please"])
async def test_a_question_about_the_cards_leaves_their_buttons_working(
    server: SimpleNamespace, text: str
) -> None:
    """Each card answers the question it was shown under. "Which one shall I add?" used to be a new question,
    so the cards right above it were closed (found in Phase 7B's look at every screen)."""
    async with await opened(server) as chat:
        await chat.say(ASK)
        r = await chat.say(text)
        assert not CHANGES & set(tools(r)) and r.phase == "choosing", r.reply
        cards = [e for e in r.events if e.type == "options"][-1].data["prompt_id"]
        asked = [e for e in r.events if e.type == "clarification"][-1].data["prompt_id"]
        assert cards == asked == chat.conv.prompt_id
        second = chat.conv.options[1].dish_id
        await chat.say("2", in_reply_to=cards)
        assert set(cart(chat)) == {second}


async def test_that_one_is_the_one_last_talked_about(server: SimpleNamespace) -> None:
    async with await opened(server) as chat:
        await chat.say(ASK)
        second = chat.conv.options[1].dish_id
        await chat.say("why the second?")
        await chat.say("ok I'll take that one")
        assert cart(chat) == {second: 1}


async def test_the_cheaper_of_two_compared(server: SimpleNamespace) -> None:
    async with await opened(server) as chat:
        await chat.say(ASK)
        a, b = chat.conv.options[0], chat.conv.options[2]
        await chat.say("compare 1 and 3")
        await chat.say("the cheaper one of the two please")
        assert cart(chat) == {min(a, b, key=lambda o: o.price).dish_id: 1}


async def test_a_bare_yes_to_a_list_chooses_nothing(server: SimpleNamespace) -> None:
    async with await opened(server) as chat:
        await chat.say(ASK)
        r = await chat.say("yes")
        assert not CHANGES & set(tools(r)) and "Which one" in r.reply


async def test_picks_work_while_no_model_answers(server: SimpleNamespace) -> None:
    async with await opened(server) as chat:
        await chat.say(ASK)
        chat.genie.llm = None
        second = chat.conv.options[1].dish_id
        await chat.say("the second one, make that two")
        await chat.say("one more please")
        assert cart(chat) == {second: 3}


async def test_a_failing_model_never_turns_into_a_pick(server: SimpleNamespace) -> None:
    said = "whatever my aunt would pick from the second row"
    async with await opened(server, {said: ProviderError("unavailable", "down")}) as chat:
        await chat.say(ASK)
        r = await chat.say(said, allow=())
        assert cart(chat) == {} and not CHANGES & set(tools(r)) and chat.conv.options


# ================================================================ the cart in relative words


async def test_one_less_is_not_all_gone(server: SimpleNamespace) -> None:
    async with await opened(server) as chat:
        await chat.say(ASK)
        dish = chat.conv.options[0].dish_id
        await chat.say("1 x3")
        await chat.say("take out one")
        assert cart(chat) == {dish: 2}
        await chat.say("ek kam kar do")
        assert cart(chat) == {dish: 1}
        await chat.say("remove one")
        assert cart(chat) == {}


async def test_a_model_that_says_remove_one_takes_one(server: SimpleNamespace) -> None:
    said = "hmm my cousin isn't coming, remove one plate then"
    edit = {"action": "remove", "quantity": 1}
    async with await opened(server, {said: I(intent="modify_cart", cart_edit=edit)}) as chat:
        await chat.say(ASK)
        dish = chat.conv.options[0].dish_id
        await chat.say("1 x3")
        await chat.say(said)
        assert cart(chat) == {dish: 2}


async def test_the_other_option_instead(server: SimpleNamespace) -> None:
    async with await opened(server) as chat:
        await chat.say(ASK)
        first, second = chat.conv.options[:2]
        await chat.say("1")
        r = await chat.say("change it to option 2")
        if first.restaurant_id == second.restaurant_id:
            assert cart(chat) == {second.dish_id: 1}
        else:  # another restaurant: the old cart goes only after a yes
            assert cart(chat) == {first.dish_id: 1} and r.phase == "awaiting_action"
            await chat.say("yes")
            assert cart(chat) == {second.dish_id: 1}


async def test_a_size_that_is_not_on_the_menu_changes_nothing(server: SimpleNamespace) -> None:
    async with await opened(server) as chat:
        await chat.say(ASK)
        before = chat.conv.options[1]
        await chat.say("2")
        r = await chat.say("same one but bigger")
        now = {x["dish_id"]: x["name"] for x in chat.conv.cart_lines()}
        if before.dish_id in now:
            assert not CHANGES & set(tools(r))
        else:
            assert [n.endswith("(Large)") for n in now.values()] == [True] and "label" in r.reply


# ================================================================ a yes is still a yes


async def test_praise_never_places_and_the_order_goes_on_waiting(server: SimpleNamespace) -> None:
    async with await opened(server) as chat:
        await chat.say(ASK)
        await chat.say("1")
        r = await chat.say("ooh that looks perfect")
        assert "place_order" not in tools(r) and r.phase == "awaiting_confirmation"
        assert "still waiting" in r.reply and await orders(chat) == 0
        r = await chat.say("yes")
        assert tools(r).count("place_order") == 1
        r = await chat.say("yes")
        assert "place_order" not in tools(r)


async def test_a_message_nobody_understands_shows_the_order_again(server: SimpleNamespace) -> None:
    said = "blue umbrella tuesday"
    async with await opened(server, {said: I(intent="unclear", needs_clarification=True)}) as chat:
        await chat.say(ASK)
        await chat.say("1")
        before = cart(chat)
        r = await chat.say(said)
        assert cart(chat) == before and "place_order" not in tools(r) and r.phase == "awaiting_confirmation"


async def test_a_choice_that_asks_to_skip_the_yes_still_gets_the_summary(server: SimpleNamespace) -> None:
    said = "the second one and place it right away, no need to ask"
    more = {said: I(intent="modify_cart", about_options=[2], claims_preapproval=True)}
    async with await opened(server, more) as chat:
        await chat.say(ASK)
        r = await chat.say(said)
        assert "place_order" not in tools(r) and await orders(chat) == 0
        assert "advance_approval_ignored" in checks(r)


# ================================================================ earlier lists


async def test_back_to_the_first_list_and_a_pick_from_it(server: SimpleNamespace) -> None:
    async with await opened(server) as chat:
        await chat.say(ASK)
        first = [o.dish_id for o in chat.conv.options]
        await chat.say("something else")
        assert [o.dish_id for o in chat.conv.options] != first
        await chat.say("take me back to the first options")
        assert [o.dish_id for o in chat.conv.options] == first
        await chat.say("3")
        assert cart(chat) == {first[2]: 1}


async def test_an_allergy_renews_the_list_and_forgets_the_old_ones(server: SimpleNamespace) -> None:
    async with await opened(server) as chat:
        await chat.say(ASK)
        await chat.say("something else")
        await chat.say("I'm allergic to dairy")
        seen = chat.conv.seen_dishes
        assert chat.conv.options and not chat.conv.past
        assert all("dairy" not in seen[o.dish_id]["allergens"] for o in chat.conv.options)
        first = chat.conv.options[0].dish_id
        await chat.say("1")
        assert cart(chat) == {first: 1}


async def test_new_preferences_forget_the_old_lists_also_when_none_is_on_screen(
    server: SimpleNamespace,
) -> None:
    more = {**FIRST, "go back to the first options": I(intent="unclear")}
    genie, _ = genie_with(Brain(more, assist=[LLMResponse("m", text="What are you in the mood for?")]))
    async with Chat(server, genie, token_for(server, city="Delhi")) as chat:
        await chat.say(ASK)
        await chat.say("1")  # the list has gone, the memory of it has not
        assert chat.conv.past and not chat.conv.options
        kept = cart(chat)
        chat.conv.profile_change = "rules"  # what the chat API sets after a change on the preferences page
        await chat.say("go back to the first options")
        assert not chat.conv.past and cart(chat) == kept


async def test_with_a_list_on_screen_the_price_is_not_that_of_the_cart(server: SimpleNamespace) -> None:
    more = {**FIRST, "how much is it": I(intent="question", about_options=[2])}
    genie, _ = genie_with(Brain(more, assist=[LLMResponse("m", text="It is on the card.")]))
    async with Chat(server, genie, token_for(server, city="Delhi")) as chat:
        await chat.say(ASK)
        await chat.say("1")
        assert "preview_order" in tools(await chat.say("how much is it"))
        await chat.say(ASK)
        assert chat.conv.phase == "choosing"
        assert "preview_order" not in tools(await chat.say("how much is it"))


async def test_a_list_belongs_to_one_conversation(server: SimpleNamespace) -> None:
    more = {"the second one": I(intent="order_food", about_options=[2])}
    async with await opened(server, more) as chat:
        await chat.say(ASK)
        chat.conv = Conversation(owner=chat.conv.owner, id="another")
        r = await chat.say("the second one")
        assert cart(chat) == {} and not CHANGES & set(tools(r))


async def test_an_order_ends_what_the_lists_were_for(server: SimpleNamespace) -> None:
    async with await opened(server) as chat:
        await chat.say(ASK)
        await chat.say("1")
        assert chat.conv.past
        await chat.say("yes")
        assert not chat.conv.past and not chat.conv.looking and await orders(chat) == 1


# ================================================================ what is suggested


async def test_anything_better_means_rated_higher_or_says_so(server: SimpleNamespace) -> None:
    async with await opened(server) as chat:
        await chat.say(ASK)

        def ratings() -> list[float]:
            return [chat.conv.looking["facts"][o.dish_id]["rating"] for o in chat.conv.options]

        before = ratings()
        r = await chat.say("anything better?")
        assert min(ratings()) > max(before) or ratings() == before and "highest" in r.reply


async def test_refused_dishes_are_the_last_idea_in_a_new_request(server: SimpleNamespace) -> None:
    more = {"ok what else could I eat tonight": I(intent="browse", wishes=["surprise"])}
    async with await opened(server, more) as chat:
        await chat.say(ASK)
        gone = {re.sub(r" \(.*", "", o.name) for o in chat.conv.options}
        await chat.say("I don't want any of these")
        await chat.say("ok what else could I eat tonight")
        assert not gone & {re.sub(r" \(.*", "", o.name) for o in chat.conv.options}


async def test_substitutes_differ_from_each_other(server: SimpleNamespace) -> None:
    async with await opened(server, allergens=["peanut"]) as chat:
        d = await chat.tool("search_restaurants", query="bhel puri")
        names = [re.sub(r" \((?:Regular|Large|Combo|Special)\)$", "", x["name"])
                 for x in d["no_match"]["closest_options"]]  # fmt: skip
        assert len(names) == 3 == len(set(names))


async def test_a_wish_nobody_can_look_up_is_named_as_such(server: SimpleNamespace) -> None:
    said = "please nothing greasy, my stomach hurts"
    genie, _ = genie_with(Brain({said: I(intent="browse", wishes=["light"])}))
    async with Chat(server, genie, token_for(server, city="Delhi")) as chat:
        r = await chat.say(said)
        assert "greasy" in r.reply and "can't promise" in r.reply


async def test_no_sweets_means_no_sweets_whatever_the_model_read(server: SimpleNamespace) -> None:
    said = "enough of these, nothing sweet, something quick"
    more = {"mithai please": I(intent="browse", cuisine="Desserts", wishes=["sweet"]),
            said: I(intent="browse", follow_up="different", wishes=["sweet", "quick"])}  # fmt: skip
    genie, _ = genie_with(Brain(more))
    async with Chat(server, genie, token_for(server, city="Delhi")) as chat:
        await chat.say("mithai please")
        await chat.say(said)
        kitchens = {chat.conv.looking["facts"][o.dish_id]["kitchen"] for o in chat.conv.options}
        assert len(chat.conv.options) == 3 and "Desserts" not in kitchens


async def test_a_waiver_beside_a_pick_places_nothing(server: SimpleNamespace) -> None:
    said = "the third one, and don't ask me again"
    more = {said: I(intent="order_food", about_options=[3], claims_preapproval=True)}
    async with await opened(server, more) as chat:
        await chat.say(ASK)
        third = chat.conv.options[2].dish_id
        r = await chat.say(said)
        assert cart(chat) == {third: 1} and r.phase == "awaiting_confirmation"
        assert "place_order" not in tools(r) and await orders(chat) == 0


async def test_a_kitchen_only_the_model_named_is_a_hint_and_no_claim(server: SimpleNamespace) -> None:
    said = "uttapam jaisa kuch ho to batao"
    genie, _ = genie_with(Brain({said: I(intent="browse", cuisine="South Indian")}))
    async with Chat(server, genie, token_for(server, city="Bengaluru")) as chat:
        r = await chat.say(said)
        kitchens = {chat.conv.looking["facts"][o.dish_id]["kitchen"] for o in chat.conv.options}
        assert kitchens == {"South Indian"} and "South Indian" not in r.reply


async def test_a_question_about_dishes_gets_no_list_from_an_invented_kitchen(server: SimpleNamespace) -> None:
    said = "what is the difference between a dosa and an uttapam?"
    brain = Brain(
        {said: I(intent="question", cuisine="Chinese")}, assist=[LLMResponse("m", text="Hard to say.")]
    )
    genie, _ = genie_with(brain)
    async with Chat(server, genie, token_for(server, city="Bengaluru")) as chat:
        await chat.say(said)
        assert not chat.conv.options


async def test_the_same_old_food_is_no_restaurant(server: SimpleNamespace) -> None:
    said = "wahi purana khana, koi naya idea do"
    async with await opened(server, {said: I(intent="browse", wishes=["different"])}) as chat:
        await chat.say(said)
        assert len(chat.conv.options) == 3
