"""Independent constraint management and who may weaken what (the 4D hardening pass).

- Each request constraint (spending, delivery time, spice, diet, each allergen) is released on its own;
  releasing one never touches another.
- The profile is the safety floor whatever is released.
- Removing a diet, an allergen or a stated spending limit needs a signed-in session. Agent credentials
  (eval tokens, personal MCP tokens) may drop the delivery-time and spice limits; the per-turn `genie`
  tokens are refused by every REST route.
- Spending, delivery-time and spice limits end when the order they were stated for is placed (time and spice
  since Phase 7B): never because the cart was emptied, a placement failed or an approval was left open, and
  cancelling the order does not bring them back. Diet, allergies and the profile stay.
- The older reset forms, which name nothing, still work: they drop what the credential may drop.
- Any change that affects checkout invalidates an outstanding confirmation id.

Dataset ids appear here as test data only (a guard test keeps them out of app/).
"""

import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from app.services import auth as auth_svc
from app.services import cart as cart_svc
from app.services import checkout as checkout_svc
from app.services import conversations as store
from tests.conftest import auth, eval_token, signup

D0001 = "D0001"  # Mysore Masala Dosa: veg, not Jain, spice 4, ₹343, no allergens
D0002 = "D0002"  # Chettinad Chicken: nonveg
D0005 = "D0005"  # Idli Sambar: veg, Jain, spice 2, ₹286, no allergens
D0009 = "D0009"  # Rava Upma (Regular): veg, Jain, spice 2, ₹228, gluten + tree_nut
D0010 = "D0010"  # Lemon Rice (Regular): veg, Jain, ₹228, peanut

ALL_LIMITS = {
    "diet": "jain",
    "avoid_allergens": ["gluten", "sesame"],
    "max_total": 400,
    "max_eta_minutes": 120,
    "max_spice": 3,
}


def constraints(client: TestClient, token: str) -> dict[str, Any]:
    return client.get("/api/cart", headers=auth(token)).json()["constraints"]


def tighten(client: TestClient, token: str, **limits: Any) -> dict[str, Any]:
    r = client.patch("/api/cart/constraints", json={"constraints": limits}, headers=auth(token))
    assert r.status_code == 200, r.text
    return r.json()


def release(client: TestClient, token: str, query: str, expect: int = 200) -> dict[str, Any]:
    r = client.delete(f"/api/cart/constraints?{query}", headers=auth(token))
    assert r.status_code == expect, r.text
    return r.json()


def add(client: TestClient, token: str, dish: str, expect: int = 200) -> dict[str, Any]:
    r = client.post("/api/cart/items", json={"dish_id": dish}, headers=auth(token))
    assert r.status_code == expect, r.text
    return r.json()


def session_user(client: TestClient, email: str = "release@example.com", **profile: Any) -> str:
    return signup(client, email=email, **profile)["token"]  # veg, peanut, ₹500 unless overridden


# ---------------------------------------------------------------- independence


def test_each_constraint_is_released_on_its_own_and_the_profile_always_applies(client: TestClient) -> None:
    token = session_user(client)
    tighten(client, token, **ALL_LIMITS)
    before = constraints(client, token)
    assert before["avoid_allergens"] == ["gluten"] and before["avoid_other"] == ["sesame"]

    c = release(client, token, "allergen=gluten")
    assert c["last_action"]["constraint_changes"] == [
        "no longer avoiding (request only): gluten; your profile allergens still apply"
    ]
    assert c["constraints"] == {**before, "avoid_allergens": []}  # nothing else moved
    add(client, token, D0009)  # gluten is no longer avoided; tree nut never was

    c = release(client, token, "limit=max_total")
    assert c["constraints"] == {**before, "avoid_allergens": [], "max_total": None}  # safety untouched

    c = release(client, token, "limit=max_spice")
    assert c["constraints"]["max_spice"] is None and c["constraints"]["max_eta_minutes"] == 120
    assert c["constraints"]["diet"] == "jain" and c["constraints"]["avoid_other"] == ["sesame"]

    c = release(client, token, "diet=true")
    assert c["constraints"]["diet"] is None and c["constraints"]["avoid_other"] == ["sesame"]
    assert c["constraints"]["max_eta_minutes"] == 120
    assert add(client, token, D0002, expect=422)["error"]["code"] == "DIET_CONFLICT"  # profile: veg

    c = release(client, token, "all=true")
    assert c["constraints"] == {
        "diet": None, "avoid_allergens": [], "avoid_other": [], "max_total": None,
        "max_total_exclusive": False, "max_eta_minutes": None, "max_spice": None,
    }  # fmt: skip
    assert add(client, token, D0010, expect=422)["error"]["code"] == "ALLERGEN_CONFLICT"  # profile: peanut


def test_releasing_what_is_not_set_changes_nothing(client: TestClient) -> None:
    token = session_user(client)
    tighten(client, token, max_total=400)
    version = client.get("/api/cart", headers=auth(token)).json()["version"]
    c = release(client, token, "limit=max_spice&allergen=dairy&diet=true")
    assert c["last_action"]["changed"] is False and c["version"] == version
    assert c["constraints"]["max_total"] == 400


def test_allergen_words_are_normalised_like_the_profile(client: TestClient) -> None:
    token = session_user(client, allergens=[])
    tighten(client, token, avoid_allergens=["nuts"])
    assert constraints(client, token)["avoid_allergens"] == ["peanut", "tree_nut"]
    c = release(client, token, "allergen=peanuts")
    assert c["constraints"]["avoid_allergens"] == ["tree_nut"]
    assert release(client, token, "allergen=%3Cscript%3E", expect=422)["error"]["code"] == "INVALID_ALLERGEN"


def test_the_older_release_that_names_nothing_drops_only_what_the_credential_may(client: TestClient) -> None:
    for token, spending in ((session_user(client), None), (eval_token(client, diet="veg"), 400)):
        tighten(client, token, **ALL_LIMITS)
        c = release(client, token, "")
        assert c["constraints"]["max_total"] == spending  # an agent keeps it, the signed-in user drops it
        assert c["constraints"]["max_spice"] is None and c["constraints"]["max_eta_minutes"] is None
        assert c["constraints"]["diet"] == "jain" and c["constraints"]["avoid_allergens"] == ["gluten"]
        said = c["last_action"]["message"]
        assert "the requested diet (jain)" in said and "avoiding gluten, sesame" in said
        assert ("the spending limit (up to ₹400)" in said) == (spending is not None)
    release(client, token, "limit=diet", expect=422)  # diet is not a limit; it needs diet=true


def test_resetting_limits_with_the_cart_never_touches_safety(client: TestClient) -> None:
    token = eval_token(client, diet="veg")
    tighten(client, token, **ALL_LIMITS)
    c = client.delete("/api/cart?reset_constraints=true", headers=auth(token)).json()
    assert c["constraints"]["max_total"] == 400 and c["constraints"]["max_spice"] is None
    assert c["constraints"]["max_eta_minutes"] is None
    assert c["constraints"]["diet"] == "jain" and c["constraints"]["avoid_allergens"] == ["gluten"]
    assert c["constraints"]["avoid_other"] == ["sesame"]


# ---------------------------------------------------------------- confirmations


def test_a_release_invalidates_an_outstanding_confirmation(client: TestClient) -> None:
    token = session_user(client)
    tighten(client, token, max_total=400)
    add(client, token, D0005)
    cid = client.post("/api/checkout/preview", headers=auth(token)).json()["confirmation_id"]
    release(client, token, "limit=max_total")
    r = client.post("/api/checkout/place", json={"confirmation_id": cid}, headers=auth(token))
    assert r.status_code == 409 and r.json()["error"]["code"] == "CONFIRMATION_STALE"

    cid = client.post("/api/checkout/preview", headers=auth(token)).json()["confirmation_id"]
    release(client, token, "limit=max_spice")  # nothing to remove: the confirmation stays valid
    r = client.post("/api/checkout/place", json={"confirmation_id": cid}, headers=auth(token))
    assert r.status_code == 200, r.text


# ---------------------------------------------------------------- the permissions matrix


def _mcp_token(client: TestClient, session: str) -> str:
    r = client.post("/api/me/tokens", json={"name": "cursor"}, headers=auth(session))
    assert r.status_code in (200, 201), r.text
    return r.json()["token"]


@pytest.mark.parametrize("kind", ["eval", "mcp"])
def test_agent_credentials_never_drop_safety_or_the_spending_limit(client: TestClient, kind: str) -> None:
    token = eval_token(client) if kind == "eval" else _mcp_token(client, session_user(client))
    tighten(client, token, **ALL_LIMITS)
    before = constraints(client, token)
    for query in ("diet=true", "allergen=gluten", "allergen=all", "all=true", "limit=max_total&diet=true"):
        err = release(client, token, query, expect=403)["error"]
        assert err["code"] == "SAFETY_RESET_REQUIRES_SIGN_IN", query
        assert constraints(client, token) == before, query  # refused as a whole
    for query in ("limit=max_total", "limit=max_total&limit=max_spice"):
        err = release(client, token, query, expect=403)["error"]
        assert err["code"] == "SPENDING_LIMIT_REQUIRES_SIGN_IN" and err["max_total"] == 400, query
        assert constraints(client, token) == before, query  # refused as a whole
    c = release(client, token, "limit=max_eta_minutes&limit=max_spice")
    assert c["constraints"]["diet"] == "jain" and c["constraints"]["avoid_allergens"] == ["gluten"]
    assert c["constraints"]["max_total"] == 400 and c["constraints"]["max_spice"] is None
    assert release(client, token, "all=true", expect=403)["error"]["code"] == "SAFETY_RESET_REQUIRES_SIGN_IN"

    # Paths that need a signed-in session refuse agent credentials outright.
    session_only = [
        ("PATCH", "/api/me/profile", {"allergens": []}),
        ("POST", "/api/checkout/approve", {"confirmation_id": "cnf_x", "code": "OVER_BUDGET"}),
        ("DELETE", "/api/chat/restrictions?all=true", None),
        ("POST", "/api/me/tokens", {"name": "x"}),
        ("POST", "/api/me/addresses", {"label": "Work", "line1": "1 Road", "city": "Bengaluru"}),
    ]
    for method, path, body in session_only:
        r = client.request(method, path, json=body, headers=auth(token))
        assert r.status_code == 403 and r.json()["error"]["code"] == "SESSION_REQUIRED", (path, r.text)


def test_all_is_allowed_when_nothing_protected_is_set(client: TestClient) -> None:
    token = eval_token(client)
    tighten(client, token, max_eta_minutes=90, max_spice=2)
    c = release(client, token, "all=true")
    assert c["constraints"]["max_eta_minutes"] is None and c["constraints"]["max_spice"] is None
    tighten(client, token, max_total=400)
    err = release(client, token, "all=true", expect=403)["error"]
    assert err["code"] == "SPENDING_LIMIT_REQUIRES_SIGN_IN"


# ---------------------------------------------------------------- how long the limits of an order last


def _place(client: TestClient, token: str) -> dict[str, Any]:
    cid = client.post("/api/checkout/preview", headers=auth(token)).json()["confirmation_id"]
    r = client.post("/api/checkout/place", json={"confirmation_id": cid}, headers=auth(token))
    assert r.status_code == 200, r.text
    return r.json()


def test_an_agent_cannot_get_around_the_limit_by_starting_over(client: TestClient) -> None:
    token = eval_token(client)
    tighten(client, token, max_total=300)
    add(client, token, D0005)
    for path in ("/api/cart", "/api/cart?reset_constraints=true", f"/api/cart/items/{D0005}"):
        assert client.delete(path, headers=auth(token)).status_code in (200, 404)
        r = client.post(
            "/api/cart/items",
            json={"dish_id": D0001, "constraints": {"max_total": 5000}, "replace_existing_restaurant": True},
            headers=auth(token),
        )
        assert r.status_code == 422 and r.json()["error"]["code"] == "SPENDING_LIMIT_EXCEEDED", path


LIMITS = {"max_total": 400, "max_total_exclusive": True, "max_eta_minutes": 120, "max_spice": 3}
NONE_LEFT = {"max_total": None, "max_total_exclusive": False, "max_eta_minutes": None, "max_spice": None}


def in_force(client: TestClient, token: str) -> dict[str, Any]:
    c = constraints(client, token)
    return {k: c[k] for k in LIMITS}


def test_the_limits_of_an_order_end_with_it_and_nothing_else_does(client: TestClient) -> None:
    token = eval_token(client, diet="nonveg", budget=300)
    tighten(client, token, **{**ALL_LIMITS, "max_total": 290})
    add(client, token, D0005)
    order = _place(client, token)
    c = constraints(client, token)
    assert in_force(client, token) == NONE_LEFT
    assert c["diet"] == "jain" and c["avoid_allergens"] == ["gluten"] and c["avoid_other"] == ["sesame"]
    # The profile budget (300) was never part of it: a dearer order still needs its own approval.
    add(client, token, D0005, expect=200)
    client.patch("/api/cart/items/last", json={"quantity": 2}, headers=auth(token))
    cid = client.post("/api/checkout/preview", headers=auth(token)).json()["confirmation_id"]
    r = client.post("/api/checkout/place", json={"confirmation_id": cid}, headers=auth(token))
    assert r.status_code == 409 and r.json()["error"]["code"] == "OVER_BUDGET_CONFIRMATION_REQUIRED"
    assert order["total"] <= 290


def test_the_profile_is_untouched_when_the_limits_end(client: TestClient) -> None:
    token = session_user(client)
    before = client.get("/api/me", headers=auth(token)).json()
    tighten(client, token, **ALL_LIMITS)
    add(client, token, D0005)
    _place(client, token)
    assert client.get("/api/me", headers=auth(token)).json() == before
    add(client, token, D0010, expect=422)  # the profile's peanut allergy
    add(client, token, D0009, expect=422)  # the gluten stated for this chat


def test_cancelling_the_order_does_not_bring_its_limits_back(client: TestClient) -> None:
    token = eval_token(client)
    tighten(client, token, **LIMITS)
    add(client, token, D0005)
    order = _place(client, token)
    r = client.post(f"/api/orders/{order['order_id']}/cancel", headers=auth(token))
    assert r.status_code == 200 and r.json()["status"] == "CANCELLED"
    assert in_force(client, token) == NONE_LEFT
    add(client, token, D0001)  # spice 4: refused while "at most 3" was in force


def test_an_approval_left_open_keeps_every_limit(client: TestClient) -> None:
    token = eval_token(client, budget=200)  # Idli Sambar at ₹286 needs an approval
    tighten(client, token, **LIMITS)
    add(client, token, D0005)
    cid = client.post("/api/checkout/preview", headers=auth(token)).json()["confirmation_id"]
    r = client.post("/api/checkout/place", json={"confirmation_id": cid}, headers=auth(token))
    assert r.status_code == 409 and r.json()["error"]["code"] == "OVER_BUDGET_CONFIRMATION_REQUIRED"
    assert in_force(client, token) == LIMITS
    client.delete("/api/cart", headers=auth(token))  # walked away
    assert in_force(client, token) == LIMITS


def test_a_placement_that_fails_halfway_keeps_every_limit(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    token = eval_token(client)
    tighten(client, token, **LIMITS)
    add(client, token, D0005)
    cid = client.post("/api/checkout/preview", headers=auth(token)).json()["confirmation_id"]

    def boom(*_a: Any, **_k: Any) -> None:
        raise RuntimeError("simulated crash after the limits were cleared")

    monkeypatch.setattr(checkout_svc, "order_out", boom)
    with pytest.raises(RuntimeError):
        client.post("/api/checkout/place", json={"confirmation_id": cid}, headers=auth(token))
    monkeypatch.undo()
    assert in_force(client, token) == LIMITS
    assert client.get("/api/orders", headers=auth(token)).json()["orders"] == []
    r = client.post("/api/checkout/place", json={"confirmation_id": cid}, headers=auth(token))
    assert r.status_code == 200 and in_force(client, token) == NONE_LEFT


def test_a_stale_confirmation_keeps_every_limit(client: TestClient) -> None:
    token = eval_token(client)
    tighten(client, token, **LIMITS)
    add(client, token, D0005)
    cid = client.post("/api/checkout/preview", headers=auth(token)).json()["confirmation_id"]
    tighten(client, token, max_spice=2)
    r = client.post("/api/checkout/place", json={"confirmation_id": cid}, headers=auth(token))
    assert r.json()["error"]["code"] == "CONFIRMATION_STALE"
    assert in_force(client, token) == {**LIMITS, "max_spice": 2}


def test_a_refused_or_replayed_placement_does_not_end_a_limit(client: TestClient) -> None:
    token = eval_token(client)
    tighten(client, token, max_total=400, max_eta_minutes=120)
    add(client, token, D0005)
    cid = client.post("/api/checkout/preview", headers=auth(token)).json()["confirmation_id"]
    assert (
        client.post(
            "/api/checkout/place", json={"confirmation_id": "cnf_" + "x" * 32}, headers=auth(token)
        ).status_code
        == 404
    )
    c = constraints(client, token)
    assert c["max_total"] == 400 and c["max_eta_minutes"] == 120
    assert (
        client.post("/api/checkout/place", json={"confirmation_id": cid}, headers=auth(token)).status_code
        == 200
    )
    tighten(client, token, max_total=350, max_eta_minutes=100, max_spice=4)  # stated for the next order
    r = client.post("/api/checkout/place", json={"confirmation_id": cid}, headers=auth(token))
    c = constraints(client, token)
    assert r.json()["replayed"] is True
    assert (c["max_total"], c["max_eta_minutes"], c["max_spice"]) == (350, 100, 4)


def test_approving_a_new_limit_sets_exactly_that_amount_and_voids_the_confirmation(
    client: TestClient, engine: Engine
) -> None:
    token = session_user(client, allergens=[])
    uid = uuid.UUID(client.get("/api/me", headers=auth(token)).json()["id"])
    tighten(client, token, max_total=300, avoid_allergens=["soy"])
    add(client, token, D0005)
    cid = client.post("/api/checkout/preview", headers=auth(token)).json()["confirmation_id"]
    with Session(engine) as db:
        out = cart_svc.approve_spending_limit(db, uid, 400, exclusive=True)
    assert out.constraints.max_total == 400 and out.constraints.max_total_exclusive is True
    assert out.constraints.avoid_allergens == ["soy"] and len(out.items) == 1  # nothing else moved
    r = client.post("/api/checkout/place", json={"confirmation_id": cid}, headers=auth(token))
    assert r.json()["error"]["code"] == "CONFIRMATION_STALE"


def test_genie_turn_credentials_are_refused_by_every_rest_route(client: TestClient, engine: Engine) -> None:
    session = session_user(client)
    me = client.get("/api/me", headers=auth(session)).json()
    with Session(engine) as db:
        raw, _ = auth_svc.mint_genie_token(db, uuid.UUID(me["id"]))
    for method, path in [
        ("GET", "/api/cart"),
        ("DELETE", "/api/cart/constraints?limit=max_total"),
        ("DELETE", "/api/cart?reset_constraints=true"),
        ("PATCH", "/api/cart/constraints"),
        ("PATCH", "/api/me/profile"),
        ("POST", "/api/checkout/approve"),
        ("POST", "/api/checkout/place"),
        ("DELETE", "/api/chat/restrictions?all=true"),
        ("GET", "/api/me"),
    ]:
        r = client.request(method, path, json={}, headers=auth(raw))
        assert r.status_code == 401, (method, path, r.status_code)


# ---------------------------------------------------------------- chat restrictions, released per item


def _remember(engine: Engine, user_id: uuid.UUID, allergens: list[str], diet: str | None) -> uuid.UUID:
    """One finished chat turn that stated these restrictions (as the runner records it)."""
    from datetime import UTC, datetime

    now = datetime.now(UTC)
    with Session(engine) as db:
        cid = store.create(db, user_id).id
        c = store.claim(db, user_id, cid, client_message_id="msg-0001", text="hi", in_reply_to=None, now=now,
                        received={})  # fmt: skip
        store.finish(
            db, user_id, cid, c.turn.id, status="completed", now=now, reply="ok", prompt_id=None,
            phase="idle", error_code=None, state={"restrictions": allergens, "diet": diet}, secrets={},
            completed=("turn.completed", "done", {"status": "completed"}),
        )  # fmt: skip
    return cid


def test_clearing_one_chat_allergy_keeps_the_diet_other_allergies_and_every_limit(
    client: TestClient, engine: Engine
) -> None:
    token = session_user(client, allergens=[])
    uid = uuid.UUID(client.get("/api/me", headers=auth(token)).json()["id"])
    cid = _remember(engine, uid, ["dairy", "sesame"], "jain")
    tighten(client, token, avoid_allergens=["dairy", "sesame"], diet="jain", max_total=300, max_spice=2)

    r = client.delete("/api/chat/restrictions?allergen=sesame", headers=auth(token))
    assert r.status_code == 200 and r.json()["allergens"] == ["dairy"] and r.json()["diet"] == "jain"
    c = constraints(client, token)
    assert c["avoid_other"] == [] and c["avoid_allergens"] == ["dairy"] and c["diet"] == "jain"
    assert c["max_total"] == 300 and c["max_spice"] == 2
    with Session(engine) as db:
        state = store.get(db, uid, cid).state
    assert state["restrictions"] == ["dairy"] and state["diet"] == "jain"

    r = client.delete("/api/chat/restrictions?diet=true", headers=auth(token))
    assert r.json() == {**r.json(), "allergens": ["dairy"], "diet": None}
    c = constraints(client, token)
    assert c["diet"] is None and c["avoid_allergens"] == ["dairy"] and c["max_total"] == 300

    r = client.delete("/api/chat/restrictions?all=true", headers=auth(token))
    assert r.json()["allergens"] == [] and r.json()["diet"] is None
    c = constraints(client, token)
    assert c["avoid_allergens"] == [] and c["max_total"] == 300 and c["max_spice"] == 2  # limits stay
    assert client.delete("/api/chat/restrictions", headers=auth(token)).status_code == 422


def test_deleting_a_conversation_keeps_its_restrictions_in_force(client: TestClient, engine: Engine) -> None:
    token = session_user(client, allergens=[])
    uid = uuid.UUID(client.get("/api/me", headers=auth(token)).json()["id"])
    cid = _remember(engine, uid, ["sesame"], None)
    tighten(client, token, avoid_allergens=["sesame"])
    assert client.delete(f"/api/conversations/{cid}", headers=auth(token)).status_code == 204
    assert client.get("/api/chat/restrictions", headers=auth(token)).json()["allergens"] == ["sesame"]
    assert constraints(client, token)["avoid_other"] == ["sesame"]  # the shared cart keeps it
    with engine.begin() as conn:
        assert conn.execute(text("SELECT count(*) FROM conversations")).scalar() == 0
