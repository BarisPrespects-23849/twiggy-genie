"""The no-LLM fast path: predictable turns are handled in code, conservatively, in English and Hinglish."""

import pytest

from app.genie.fastpath import CartLine, FastPath, route

CART = [CartLine("l1", "Paneer Tikka", 1), CartLine("l2", "Garlic Naan", 2)]


@pytest.mark.parametrize(
    "text",
    ["yes", "Yes!", "yes please", "confirm", "go ahead", "place it", "haan", "Haan ji", "theek hai", "kar do",
     "order kar do", "bilkul", "ok"],
)  # fmt: skip
def test_confirmation_yes(text):
    assert route(text, awaiting_confirmation=True, cart=CART) == FastPath("confirm")


@pytest.mark.parametrize(
    "text", ["no", "nahi", "mat karo", "cancel", "abhi nahi", "wait", "nahi, abhi nahi", "no not now"]
)
def test_confirmation_no(text):
    assert route(text, awaiting_confirmation=True, cart=CART) == FastPath("decline")


@pytest.mark.parametrize(
    "text",
    ["yes but make it two", "yes, and add a coke", "haan but cheaper", "I confirm in advance, place it later",
     "yes if it is under 300", "maybe", "hmm ok fine but no onions"],
)  # fmt: skip
def test_anything_more_than_a_bare_answer_is_not_a_yes(text):
    assert route(text, awaiting_confirmation=True, cart=CART) is None


def test_yes_means_nothing_when_no_confirmation_is_pending():
    assert route("yes", awaiting_confirmation=False, cart=CART) is None
    assert route("haan kar do", awaiting_confirmation=False, cart=CART) is None


@pytest.mark.parametrize(
    "text",
    ["where is my order?", "Track my order", "order status", "mera order kahan hai", "kitna time lagega"],
)
def test_tracking(text):
    assert route(text, awaiting_confirmation=False, cart=[]) == FastPath("track")


@pytest.mark.parametrize("text", ["cancel my order", "order cancel kar do", "mera order cancel kar do"])
def test_cancel_order(text):
    assert route(text, awaiting_confirmation=False, cart=[]) == FastPath("cancel_order")


@pytest.mark.parametrize(
    ("text", "qty"),
    [
        ("make it two", 2),
        ("Make it 3", 3),
        ("do kar do", 2),
        ("2 kar do", 2),
        ("teen kar do", 3),
        ("make that four", 4),
    ],
)
def test_quantity_edits_apply_to_the_last_added_line(text, qty):
    assert route(text, awaiting_confirmation=False, cart=CART) == FastPath(
        "set_quantity", {"ref": "l2", "quantity": qty}
    )


def test_one_more():
    assert route("ek aur", awaiting_confirmation=False, cart=CART) == FastPath(
        "set_quantity", {"ref": "l2", "quantity": 3}
    )


def test_make_it_two_with_an_empty_cart_asks_instead_of_guessing():
    result = route("make it two", awaiting_confirmation=False, cart=[])
    assert result is not None and result.action == "ask"


@pytest.mark.parametrize(
    "text", ["make it spicier", "make it 50", "order kar do", "make it two biryanis instead"]
)
def test_unclear_edits_go_to_the_model(text):
    assert route(text, awaiting_confirmation=False, cart=CART) is None


def test_remove_needs_a_unique_match():
    assert route("remove the naan", awaiting_confirmation=False, cart=CART) == FastPath(
        "remove_item", {"ref": "l2"}
    )
    assert route("remove the biryani", awaiting_confirmation=False, cart=CART) is None
    two = [CartLine("a", "Paneer Tikka", 1), CartLine("b", "Paneer Butter Masala", 1)]
    assert route("remove the paneer", awaiting_confirmation=False, cart=two) is None


@pytest.mark.parametrize("text", ["something spicy under 300", "kuch accha mangwa do", "2 paneer biryani"])
def test_real_requests_go_to_the_model(text):
    assert route(text, awaiting_confirmation=False, cart=CART) is None
