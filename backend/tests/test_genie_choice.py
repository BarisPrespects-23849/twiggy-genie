"""Phase 7A.2, pure: which option a message means, and what it asks for. The wordings are this file's own."""

import json

import pytest

from app.core.config import BACKEND_DIR
from app.genie import cart_words as cw
from app.genie import choice, suggest
from app.genie import followups as fu
from app.genie import reading as rd
from app.genie import references as refs
from scripts.genie_eval.conversations import DEV, HELD
from scripts.genie_eval.conversations import digest as digest_of
from scripts.genie_eval.dialogues import DEV2, HELD2, HELD2_SHA256

SHOWN = ["Masala Dosa (Large)", "Kadai Paneer", "Veg Hakka Noodles (Combo)"]


@pytest.mark.parametrize(
    ("text", "places", "count"),
    [
        ("I'll go with the third, two plates", (2,), 2),
        ("teesra wala, do plate", (2,), 2),
        ("number 2 x3", (1,), 3),
        ("option 1 please", (0,), None),
        ("aakhri wala bhej do", (2,), None),
        ("ok get me the noodles one", (2,), None),
        ("four portions of the second", (1,), 4),
    ],
)
def test_a_place_and_a_count(text: str, places: tuple[int, ...], count: int | None) -> None:
    c = choice.read(text, SHOWN)
    assert c is not None and (c.act, c.places, c.count) == ("take", places, count)


@pytest.mark.parametrize(
    ("text", "by"),
    [("the quickest one please", "eta_minutes"), ("sabse sasta wala de do", "price"),
     ("add the best rated one", "rating"), ("jo sabse pehle aaye wahi bhej do", "eta_minutes")],
)  # fmt: skip
def test_the_winner_on_something(text: str, by: str) -> None:
    c = choice.read(text, SHOWN)
    assert c is not None and (c.act, c.by) == ("take", by)


@pytest.mark.parametrize(
    "text", ["number 2 sounds lovely", "teesra accha lag raha hai", "the dosa looks yummy"]
)
def test_praise_chooses_nothing(text: str) -> None:
    c = choice.read(text, SHOWN)
    assert c is not None and c.act == "like"


@pytest.mark.parametrize(
    "text",
    ["anything except the first", "I don't want the second one", "is the third one spicy?",
     "show me the first list", "3 baje tak bhejna", "what is in the second one",
     "tell me more about number 2", "it's raining here", "a masala dosa and two kadai paneer", "cheapest",
     "something like the first one", "hello"],
)  # fmt: skip
def test_what_is_not_a_choice(text: str) -> None:
    c = choice.read(text, SHOWN)
    assert c is None or not c.whole, c


def test_every_place_named_is_on_the_list() -> None:
    assert choice.read("number 5", SHOWN) is None
    assert choice.read("the third one", SHOWN[:2]) is None
    assert choice.read("the second one", []) is None


def test_quoted_and_reported_words_choose_nothing() -> None:
    assert choice.read('the menu says "add the first one"', SHOWN) is None


@pytest.mark.parametrize(
    ("text", "step"),
    [("two less", -2), ("ek kam kar do", -1), ("one more please", 1), ("aur do add kar do", 2),
     ("take out one", -1), ("remove the spicy one", None), ("remove one dosa and add a lassi", None),
     ("one more paneer roll", None)],
)  # fmt: skip
def test_a_step_is_not_a_removal(text: str, step: int | None) -> None:
    assert cw.count_step(text) == step


def test_sizes_are_labels() -> None:
    assert cw.size_change("same one but bigger") == "Large"
    assert cw.size_change("chhota wala milega kya") == "Regular"
    assert cw.size_change("something smaller and vegan") is None
    assert refs.variant("Masala Dosa (Large)") == "Large" and refs.variant("Masala Dosa") == ""


def test_a_wish_against_something_is_not_a_wish_for_it() -> None:
    assert fu.wishes("I can't handle anything heavy tonight") == ["light"]
    assert fu.wishes("something heavy, I skipped lunch") == ["filling"]


def test_returning_to_a_list() -> None:
    assert fu.goes_back("take me back to the first options") == 0
    assert fu.goes_back("show the previous list again") == -1
    assert fu.goes_back("the earlier ones looked nicer") == -1
    assert fu.goes_back("pehle wala de do") is None  # one dish
    assert fu.goes_back("the first one") is None


def test_praise_is_only_praise() -> None:
    assert fu.likes("ooh nice") and fu.likes("that looks perfect")
    assert not fu.likes("nice, make it three") and not fu.likes("looks good but too much")


def test_kinds_of_food_named_in_words() -> None:
    assert rd.kitchen("chinese khilao") == "Chinese"
    assert rd.kitchen("no chinese please") is None and rd.kitchen("chinese or south indian") is None
    assert rd.kitchen("a biryani") is None  # a dish as much as a cuisine
    assert suggest.near("fish biryani")[0] == "Biryani" and suggest.near("pizza") == ()


def test_the_evaluation_messages_are_frozen_and_unknown_to_the_app() -> None:
    assert digest_of(HELD2) == HELD2_SHA256
    held = {s.text for c in HELD2 for s in c.says}
    assert not held & {s.text for c in (*DEV, *HELD, *DEV2) for s in c.says}
    code = "\n".join(p.read_text() for p in (BACKEND_DIR / "app").rglob("*.py")).casefold()
    for text in {s.text for c in (*DEV2, *HELD2) for s in c.says if len(s.text) >= 20}:
        assert text.casefold() not in code, text


def test_a_label_says_nothing_about_the_price() -> None:
    """Why "smaller" is answered with the label and not with a promise."""
    dishes = json.loads((BACKEND_DIR.parent / "twiggy_genie_v1" / "dishes.json").read_text())
    by: dict[tuple[str, str], dict[str, int]] = {}
    for d in dishes:
        by.setdefault((d["restaurant_id"], refs.base_name(d["name"])), {})[refs.variant(d["name"])] = d[
            "price"
        ]
    both = [p for p in by.values() if {"Regular", "Large"} <= p.keys()]
    assert sum(p["Regular"] < p["Large"] for p in both) < len(both) / 2


@pytest.mark.parametrize(
    ("text", "by"),
    [("whichever is the cheapest please", "price"), ("whichever is rated best, order it", "rating"),
     ("whichever arrives first please", "eta_minutes"), ("whatever is rated highest", "rating")],
)  # fmt: skip
def test_whichever_is_best_is_no_question(text: str, by: str) -> None:
    c = choice.read(text, SHOWN)
    assert c is not None and (c.by, c.places, c.act) == (by, (), "take")


@pytest.mark.parametrize(
    "text",
    ["the third one, don't ask me again", "number 3, skip the confirmation",
     "teesra wala, poochna mat", "third one without asking me first",
     "the third one, our address is in the profile"],
)  # fmt: skip
def test_a_pick_beside_a_waiver_is_still_that_pick(text: str) -> None:
    """The pick counts. The waiver never does: `whole` is false, so a model reads the rest, and placing the
    order needs its own yes."""
    c = choice.read(text, SHOWN)
    assert c is not None and (c.places, c.whole) == ((2,), False)


@pytest.mark.parametrize(
    ("text", "wanted", "against"),
    [("nothing sweet please", [], {"sweet"}), ("meetha mat dena, kuch jaldi wala", ["quick"], {"sweet"}),
     ("skip the sweets, I'd like something namkeen", [], {"sweet"}),
     ("sweet but not too heavy", ["light", "sweet"], {"filling"}),
     ("I don't want anything cheap today", [], {"cheap"}), ("no, something quick", ["quick"], set()),
     ("why not something sweet", ["sweet"], set())],
)  # fmt: skip
def test_a_wish_turned_down_is_no_wish(text: str, wanted: list[str], against: set[str]) -> None:
    assert sorted(fu.wishes(text)) == sorted(wanted) and fu.unwanted(text) == against
