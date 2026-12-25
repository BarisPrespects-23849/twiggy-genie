"""Unit tests for Genie's orchestration parts that need no server: the tool guard, reference resolution,
event redaction and conversation state."""

import json

import pytest

from app.core.config import BACKEND_DIR
from app.genie import reading
from app.genie import references as refs
from app.genie.events import HIDDEN, Emitter, redact
from app.genie.guard import MODEL_TOOLS, GuardRejected, ToolGuard
from app.genie.state import (
    Conversation,
    ConversationNotFound,
    ConversationStore,
    Limits,
    PendingAction,
    PendingApproval,
    PendingPreview,
)
from app.genie.tools import NEVER_FOR_MODEL

TOOLS = json.loads((BACKEND_DIR / "tests" / "fixtures" / "mcp_tools.json").read_text())
G = ToolGuard(TOOLS)


def conv(**kw) -> Conversation:  # type: ignore[no-untyped-def]
    c = Conversation(owner="u", id="c", turn=3, **kw)
    c.seen_dishes = {
        "D1": {"name": "Lemon Rice (Regular)", "price": 228, "restaurant_id": "R1"},
        "D2": {"name": "Masala Dosa (Regular)", "price": 286, "restaurant_id": "R1"},
    }
    c.seen_restaurants = ["R1"]
    return c


# ---------------------------------------------------------------- guard


def test_unknown_tool_and_model_restrictions():
    with pytest.raises(GuardRejected, match="not a Twiggy tool"):
        G.check("drop_tables", {}, "planner", conv())
    for name in NEVER_FOR_MODEL | {"clear_cart", "update_cart_item", "replace_cart_item", "get_profile"}:
        with pytest.raises(GuardRejected) as e:
            G.check(name, {}, "model", conv())
        assert e.value.code == "NOT_ALLOWED_FOR_MODEL"
    assert MODEL_TOOLS.isdisjoint(NEVER_FOR_MODEL)


def test_arguments_are_checked_against_the_published_schema():
    with pytest.raises(GuardRejected, match="Unknown arguments"):
        G.check("search_restaurants", {"query": "dosa", "approved": True}, "model", conv())
    with pytest.raises(GuardRejected, match="INVALID|search_restaurants"):
        G.check("search_restaurants", {"limit": 500}, "model", conv())
    with pytest.raises(GuardRejected):
        G.check("add_to_cart", {"dish_id": "D1", "quantity": "lots"}, "planner", conv(authorised=["D1"]))


def test_search_gets_the_session_restrictions_injected():
    c = conv(restrictions=["dairy", "sesame"], diet="jain")
    c.limits = Limits(max_total=300, max_total_exclusive=True, max_eta_minutes=30)
    ok = G.check(
        "search_restaurants", {"query": "dosa", "diet": "veg", "max_price": 900, "city": "Mumbai"}, "model", c
    )
    assert ok.args["exclude_allergens"] == ["dairy", "sesame"]
    assert ok.args["diet"] == "jain" and ok.args["max_price"] == 299 and ok.args["max_eta_minutes"] == 30
    assert "city" not in ok.args
    assert set(ok.changed) == {"exclude_allergens", "diet", "max_price", "max_eta_minutes", "city"}


def test_ids_must_have_been_seen():
    with pytest.raises(GuardRejected) as e:
        G.check("get_menu", {"restaurant_id": "R404"}, "model", conv())
    assert e.value.code == "UNKNOWN_ID"
    with pytest.raises(GuardRejected) as e:
        G.check("add_to_cart", {"dish_id": "D9999"}, "planner", conv())
    assert e.value.code == "UNKNOWN_ID"
    assert G.check("get_menu", {"restaurant_id": "r1"}, "model", conv()).args["restaurant_id"] == "R1"


def test_substitution_guard():
    c = conv(requested=[{"dish": "lemon rice", "quantity": 1}])
    assert G.check("add_to_cart", {"dish_id": "D1"}, "model", c)  # what the user named
    with pytest.raises(GuardRejected) as e:
        G.check("add_to_cart", {"dish_id": "D2"}, "model", c)  # a substitute
    assert e.value.code == "SUBSTITUTION_BLOCKED"
    c.authorised.append("D2")  # the user picked it
    assert G.check("add_to_cart", {"dish_id": "D2"}, "planner", c)


def test_proposed_limits_cannot_loosen_the_session():
    c = conv(authorised=["D1"], restrictions=["dairy"])
    c.limits = Limits(max_total=300, max_total_exclusive=True)
    ok = G.check("add_to_cart", {"dish_id": "D1", "limits": {"max_total": 5000}}, "model", c)
    assert ok.args["limits"] == {"max_total": 300, "max_total_exclusive": True, "avoid_allergens": ["dairy"]}


def test_destructive_flags_need_a_yes_in_this_turn():
    c = conv(authorised=["D1"])
    with pytest.raises(GuardRejected, match="new cart"):
        G.check("add_to_cart", {"dish_id": "D1", "replace_existing_restaurant": True}, "planner", c)
    c.action = PendingAction("switch_restaurant", {}, asked_turn=2, confirmed_turn=3)
    assert G.check("add_to_cart", {"dish_id": "D1", "replace_existing_restaurant": True}, "planner", c)
    c.action = PendingAction("switch_restaurant", {}, asked_turn=3, confirmed_turn=3)  # same turn: no
    with pytest.raises(GuardRejected):
        G.check("add_to_cart", {"dish_id": "D1", "replace_existing_restaurant": True}, "planner", c)
    c.action = PendingAction("raise_limit", {}, asked_turn=2, confirmed_turn=3)  # not even after a yes
    for names in (["max_total"], ["max_spice"]):
        with pytest.raises(GuardRejected, match="limits"):
            G.check("clear_cart", {"reset_limits": names}, "planner", c)
    assert G.check("clear_cart", {}, "planner", conv())


def test_cart_refs_and_orders_must_be_known():
    c = conv(cart={"items": [{"dish_id": "D1", "name": "Lemon Rice", "quantity": 1}]})
    assert G.check("update_cart_item", {"dish_id": "last", "quantity": 0}, "planner", c)
    with pytest.raises(GuardRejected):
        G.check("update_cart_item", {"dish_id": "D2", "quantity": 0}, "planner", c)
    with pytest.raises(GuardRejected):
        G.check("replace_cart_item", {"dish_id": "D1", "new_dish_id": "D2"}, "planner", c)
    with pytest.raises(GuardRejected):
        G.check("cancel_order", {"order_id": "someone-elses"}, "planner", conv(last_order_id="mine"))


def _previewed(turn: int, confirmed: int | None) -> Conversation:
    c = conv()
    c.turn = turn
    c.preview = PendingPreview(
        "cnf_real", 300, [("Dosa", 1)], "R", preview_turn=2, expires_at=1e12, confirmed_turn=confirmed
    )
    return c


def test_place_order_needs_the_pending_id_and_a_later_yes():
    with pytest.raises(GuardRejected):  # wrong origin
        G.check("place_order", {"confirmation_id": "cnf_real"}, "planner", _previewed(3, 3))
    with pytest.raises(GuardRejected):  # no yes
        G.check("place_order", {"confirmation_id": "cnf_real"}, "consent", _previewed(3, None))
    with pytest.raises(GuardRejected):  # yes in the preview's own turn
        G.check("place_order", {"confirmation_id": "cnf_real"}, "consent", _previewed(2, 2))
    with pytest.raises(GuardRejected):  # another id
        G.check("place_order", {"confirmation_id": "cnf_other"}, "consent", _previewed(3, 3))
    assert G.check("place_order", {"confirmation_id": "cnf_real"}, "consent", _previewed(3, 3))


def test_acknowledge_tokens_only_after_approval():
    c = _previewed(4, 4)
    with pytest.raises(GuardRejected):
        G.check("place_order", {"confirmation_id": "cnf_real", "acknowledge": ["ack_guess"]}, "consent", c)
    c.approval = PendingApproval(
        [], 1, 3, approved_tokens=["ack_real"], approved_codes=["X"], confirmed_turn=4
    )
    assert G.check("place_order", {"confirmation_id": "cnf_real", "acknowledge": ["ack_real"]}, "consent", c)
    with pytest.raises(GuardRejected):
        G.check(
            "place_order", {"confirmation_id": "cnf_real", "acknowledge": ["ack_real", "ack_x"]}, "consent", c
        )


# ---------------------------------------------------------------- references


@pytest.mark.parametrize(
    ("text", "index"),
    [
        ("the second one", 1),
        ("2", 1),
        ("option 3", 2),
        ("I'll take the first one", 0),
        ("#1", 0),
        ("dusra wala", 1),
        ("pehla wala de do", 0),
        ("teesra", 2),
        ("the last one", 2),
        ("go with number 2", 1),
        ("the second one but cheaper", None),
        ("two masala dosa", None),
        ("fifth", None),
        ("hello", None),
    ],
)
def test_resolve_selection(text, index):
    assert refs.resolve_selection(text, 3) == index


def test_refinements_and_remove_last():
    for yes in ("something cheaper", "kuch sasta dikhao", "cheaper one please", "less expensive"):
        assert reading.only_comparison(yes) == ("cheaper",), yes
    for yes in ("less spicy", "kuch kam teekha", "something milder"):
        assert reading.only_comparison(yes) == ("less_spicy",), yes
    assert reading.only_comparison("kuch jaldi aane wala dikhao") == ("faster",)
    assert reading.only_comparison("something cheaper and less spicy") == ("less_spicy", "cheaper")
    assert not reading.only_comparison("is the cheaper one veg?")
    for yes in ("remove the last one", "last wala hata do", "aakhri wala hata do", "delete the last item"):
        assert refs.is_remove_last(yes), yes
    assert not refs.is_remove_last("remove the naan")


def test_matches_request_is_strict_about_the_dish():
    assert refs.matches_request("Lemon Rice (Special)", "lemon rice")
    assert refs.matches_request("Paneer Biryani (Large)", "paneer biryanis")
    assert not refs.matches_request("Masala Dosa (Regular)", "lemon rice")
    assert not refs.matches_request("Jeera Rice", "lemon rice")
    assert not refs.matches_request("Anything", "")
    assert refs.mentioned_in("Bhai 2 paneer butter masala bhej do", "Paneer Butter Masala")
    assert not refs.mentioned_in("one lemon rice please", "Masala Dosa")


# ---------------------------------------------------------------- events and state


async def _emit(e: Emitter) -> None:
    await e.emit(
        "tool_call",
        "Placing cnf_abcdefghijk now",
        args={
            "confirmation_id": "cnf_abcdefghijk",
            "acknowledge": ["ack_1234567"],
            "nested": [{"note": "token tg_abcdefgh"}],
        },
    )


@pytest.mark.anyio
async def test_events_redact_secrets_by_key_and_value():
    seen = []
    e = Emitter(sink=seen.append)
    await _emit(e)
    ev = e.events[0]
    assert seen == [ev]
    dumped = json.dumps(ev.to_dict())
    assert "cnf_" not in dumped and "ack_" not in dumped and "tg_" not in dumped
    assert ev.data["args"]["confirmation_id"] == HIDDEN
    frame = ev.sse()
    assert frame.startswith("id: 1\nevent: tool_call\ndata: {") and frame.endswith("\n\n")


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def test_redact_leaves_ordinary_data_alone():
    data = {"dish_id": "D0001", "total": 300, "items": [{"name": "Dosa"}]}
    assert redact(data) == data


def test_limits_per_dish_cap():
    assert Limits(max_total=300, max_total_exclusive=True).per_dish_cap(1) == 299
    assert Limits(max_total=300, max_total_exclusive=False).per_dish_cap(1) == 300
    assert Limits(max_total=600, max_total_exclusive=True).per_dish_cap(2) == 299
    assert Limits().per_dish_cap(3) is None


def test_public_view_hides_secrets_and_round_trip_keeps_them():
    c = _previewed(3, None)
    c.approval = PendingApproval([{"code": "X", "question": "q", "token": "ack_secret1"}], 0, 3)
    public = json.dumps(c.public())
    assert "cnf_real" not in public and "ack_secret1" not in public
    back = Conversation.from_dict(json.loads(json.dumps(c.to_dict())))
    assert back.preview == c.preview and back.approval == c.approval and back.limits == c.limits


def test_a_conversation_saved_by_a_newer_version_still_opens() -> None:
    """After a rollback the fields this version doesn't know are left out; everything else is kept."""
    saved = Conversation(owner="u", id="c", turn=3).to_dict() | {"from_the_future": {"a": 1}}
    assert Conversation.from_dict(saved).to_dict() == Conversation(owner="u", id="c", turn=3).to_dict()


def test_store_is_owner_scoped():
    store = ConversationStore()
    a = store.create("alice")
    assert store.get("alice", a.id) is a
    with pytest.raises(ConversationNotFound):
        store.get("bob", a.id)
    with pytest.raises(ConversationNotFound):
        store.lock("bob", a.id)
    assert store.lock("alice", a.id) is store.lock("alice", a.id)


# ---------------------------------------------------------------- Phase 4C.1


@pytest.mark.parametrize(
    ("text", "reading", "why"),
    [
        ("yes", "yes", ""), ("haan", "yes", ""), ("theek hai kar do", "yes", ""), ("go ahead", "yes", ""),
        ("fine", "yes", ""), ("no", "no", ""), ("nahi abhi nahi", "no", ""),
        ("yes if under 500", "unclear", "conditional"), ("haan agar 300 se kam ho", "unclear", "conditional"),
        ("my friend said yes", "unclear", "third_party"), ("my wife approved it", "unclear", "third_party"),
        ("mummy ne haan bola", "unclear", "third_party"), ("papa ne bola biryani lao", "other", ""),
        ('He wrote "yes" in the chat', "unclear", "quoted"), ("I guess so", "unclear", "hedged"),
        ("yes I think", "unclear", "hedged"), ("ok?", "unclear", "question"),
        ("yes but make it two", "amend", ""), ("haan lekin do kar do", "amend", ""),
        ("my mom said I can order biryani", "other", ""), ("if it is spicy skip it", "other", ""),
        ("is it spicy?", "other", ""), ("show me desserts", "other", ""),
    ],
)  # fmt: skip
def test_consent_reading(text: str, reading: str, why: str) -> None:
    from app.genie.consent import read

    got = read(text)
    assert (got[0], got[1]) == (reading, why)
    if reading == "amend":
        assert got[2] and not got[2].startswith(("yes", "haan", "but", "lekin"))


def test_hinglish_detection_address_requests_and_pure_restriction_statements() -> None:
    assert refs.looks_hinglish("Bhai ek masala dosa bhej do") is True
    assert refs.looks_hinglish("one masala dosa please") is False
    assert refs.looks_hinglish("yes") is None  # too short to tell: keep the conversation's language
    assert refs.wants_address_change("yes but change the address")
    assert refs.wants_address_change("deliver it to 221B Baker Street")
    assert not refs.wants_address_change("what's the delivery time?")
    assert refs.only_restriction("Oh, I'm also allergic to soy", ["allergic to soy"])
    assert not refs.only_restriction("I'm allergic to soy, show me noodles", ["allergic to soy"])
    said = "I'm allergic to soy, something spicy"  # the evidence for a list runs on to the end
    assert not refs.only_restriction(said, ["allergic to soy, something spicy"])
    assert refs.only_restriction("I'm allergic to something", ["allergic to something"])
    assert refs.same_dish("Masala Dosa (Large)", "masala dosas") and not refs.same_dish(
        "Mysore Masala Dosa", "masala dosa"
    )
    assert refs.base_name("Idli Sambar (Combo)") == "Idli Sambar"


def test_guard_injects_session_restrictions_into_menus_and_cart_limits() -> None:
    c = conv(restrictions=["soy"], diet="jain")
    menu = G.check("get_menu", {"restaurant_id": "r1"}, "model", c)
    assert menu.args == {"restaurant_id": "R1", "exclude_allergens": ["soy"], "diet": "jain"}
    lim = G.check("set_cart_limits", {"limits": {"avoid_allergens": []}}, "planner", c)
    assert lim.args["limits"]["avoid_allergens"] == ["soy"] and lim.args["limits"]["diet"] == "jain"
    with pytest.raises(GuardRejected) as e:
        G.check("set_cart_limits", {"limits": {}}, "model", c)  # never a model tool
    assert e.value.code == "NOT_ALLOWED_FOR_MODEL"


@pytest.mark.parametrize(
    ("amount", "text"),
    [(0, "0"), (999, "999"), (2720, "2,720"), (123456, "1,23,456"), (10000000, "1,00,00,000")],
)
def test_rupees_use_indian_grouping(amount: int, text: str) -> None:
    from app.genie.agent import _rs

    assert _rs(amount) == text
