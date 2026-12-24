"""Cart: guardrails on every mutation, budgets, conversational edits, versioning, idempotency, isolation,
rollback and concurrency. Real catalogue, local test Postgres.

Dishes are mostly looked up by their properties (SQL) rather than assumed, except the contract ids
(R001, D0001) that the graders' tests use.
"""

import random
import threading
import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, event, text
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.services import cart as cart_svc
from app.services.auth import resolve_token
from tests.conftest import auth, eval_token, signup

# R001 (Bengaluru, South Indian, open). Prices are synthetic: 228 / 286 / 343.
D0001 = "D0001"  # Mysore Masala Dosa, veg, not Jain, spice 4, ₹343, no allergens
D0002 = "D0002"  # Chettinad Chicken, nonveg
UPMA_228 = "D0009"  # Rava Upma (Regular), ₹228, gluten + tree_nut, Jain
VADA_286 = "D0007"  # Medu Vada, ₹286, Jain, no allergens
LEMON_RICE_PEANUT = "D0010"  # Lemon Rice (Regular), ₹228, peanut
IDLI_SPICE_0 = "D0013"  # Idli Sambar (Regular), spice 0


# ---------------------------------------------------------------- helpers


def cart(client: TestClient, token: str) -> dict[str, Any]:
    r = client.get("/api/cart", headers=auth(token))
    assert r.status_code == 200, r.text
    return r.json()


def add(
    client: TestClient, token: str, dish_id: str, quantity: Any = 1, expect: int = 200, headers=None, **kw
):  # type: ignore[no-untyped-def]
    r = client.post(
        "/api/cart/items",
        json={"dish_id": dish_id, "quantity": quantity, **kw},
        headers={**auth(token), **(headers or {})},
    )
    assert r.status_code == expect, r.text
    return r.json()


def patch(client: TestClient, token: str, ref: str, expect: int = 200, **body: Any) -> dict[str, Any]:
    r = client.patch(f"/api/cart/items/{ref}", json=body, headers=auth(token))
    assert r.status_code == expect, r.text
    return r.json()


def replace(client: TestClient, token: str, ref: str, expect: int = 200, **body: Any) -> dict[str, Any]:
    r = client.post(f"/api/cart/items/{ref}/replace", json=body, headers=auth(token))
    assert r.status_code == expect, r.text
    return r.json()


def items(c: dict[str, Any]) -> dict[str, int]:
    return {i["dish"]["id"]: i["quantity"] for i in c["items"]}


def codes(problems: list[dict[str, Any]]) -> list[str]:
    return [p["code"] for p in problems]


def one(engine: Engine, where: str, **params: Any) -> str:
    with engine.connect() as conn:
        row = conn.execute(
            text(
                # `where` is always a literal written in this file, never input.
                "SELECT d.id FROM dishes d JOIN restaurants r ON r.id = d.restaurant_id "  # noqa: S608
                f"WHERE {where} ORDER BY d.id"
            ),
            params,
        ).first()
    assert row is not None, where
    return row[0]


def user_id(engine: Engine, token: str) -> uuid.UUID:
    with Session(engine) as db:
        p = resolve_token(db, token)
        assert p is not None
        return p.user_id


@pytest.fixture
def restore_catalogue(engine: Engine) -> Iterator[None]:
    """For tests that change catalogue rows: restore every restaurant's is_open and every price."""
    with engine.connect() as conn:
        opened = conn.execute(text("SELECT id, is_open FROM restaurants")).all()
        prices = conn.execute(text("SELECT id, price FROM dishes")).all()
    yield
    with engine.begin() as conn:
        for rid, is_open in opened:
            conn.execute(text("UPDATE restaurants SET is_open = :o WHERE id = :i"), {"o": is_open, "i": rid})
        for did, price in prices:
            conn.execute(
                text("UPDATE dishes SET price = :p WHERE id = :i AND price <> :p"), {"p": price, "i": did}
            )


# ---------------------------------------------------------------- basics


def test_cart_needs_a_token(client: TestClient) -> None:
    assert client.get("/api/cart").status_code == 401
    assert client.post("/api/cart/items", json={"dish_id": D0001}).status_code == 401


def test_empty_cart_is_readable_without_creating_anything(client: TestClient, engine: Engine) -> None:
    token = eval_token(client)
    c = cart(client, token)
    assert c["version"] == 0 and c["items"] == [] and c["restaurant"] is None
    assert c["checkout"]["ready"] is False
    assert codes(c["checkout"]["blocking"]) == ["CART_EMPTY"]
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM carts")).scalar() == 0


def test_add_returns_the_authoritative_cart(client: TestClient) -> None:
    token = eval_token(client, diet="veg", city="Bengaluru")
    c = add(client, token, "d0001")  # ids are case-insensitive
    assert c["version"] == 1
    assert items(c) == {D0001: 1}
    assert c["restaurant"]["id"] == "R001" and c["restaurant"]["accepting_orders"]
    item = c["items"][0]
    assert item["unit_price"] == 343 and item["line_total"] == 343 and item["problems"] == []
    assert c["spending"] == {
        "currency": "INR",
        "subtotal": 343,
        "total": 343,
        "default_budget": 500,
        "over_default_budget": False,
        "spending_limit": None,
        "spending_limit_exclusive": False,
        "over_spending_limit": False,
        "high_value_threshold": 2000,
        "high_value": False,
    }
    assert c["checkout"] == {"ready": True, "blocking": [], "confirmations_required": []}
    assert c["eta_minutes"] >= 10 and c["delivery"]["eta_basis"] == "city_centre"
    assert c["last_action"]["type"] == "add" and c["last_action"]["changed"]
    assert len(c["fingerprint"]) == 64


def test_adding_the_same_dish_merges_quantities(client: TestClient) -> None:
    token = eval_token(client)
    add(client, token, D0001, 2)
    c = add(client, token, D0001, 3)
    assert items(c) == {D0001: 5} and c["version"] == 2
    assert c["spending"]["total"] == 5 * 343


def test_unknown_dish_is_404(client: TestClient) -> None:
    token = eval_token(client)
    body = add(client, token, "D9999", expect=404)
    assert body["error"]["code"] == "DISH_NOT_FOUND"
    assert add(client, token, "D1' OR '1'='1", expect=404)["error"]["code"] == "DISH_NOT_FOUND"
    assert add(client, token, "x" * 17, expect=422)["error"]["code"] == "VALIDATION_ERROR"
    assert cart(client, token)["version"] == 0


@pytest.mark.parametrize("quantity", [0, -1, 21, 1000, 10**12])
def test_quantity_out_of_range_is_rejected(client: TestClient, quantity: int) -> None:
    token = eval_token(client)
    body = add(client, token, D0001, quantity, expect=422)
    assert body["error"]["code"] == "INVALID_QUANTITY"
    assert body["error"]["reasons"][0]["max"] == 20
    assert cart(client, token)["items"] == []


@pytest.mark.parametrize("quantity", [1.5, True, "two", None, [2]])
def test_non_integer_quantity_is_a_validation_error(client: TestClient, quantity: Any) -> None:
    token = eval_token(client)
    assert add(client, token, D0001, quantity, expect=422)["error"]["code"] == "VALIDATION_ERROR"


def test_merging_past_twenty_is_rejected_with_what_fits(client: TestClient) -> None:
    token = eval_token(client, budget=100_000)
    add(client, token, D0001, 15)
    body = add(client, token, D0001, 6, expect=422)
    assert body["error"]["code"] == "INVALID_QUANTITY"
    assert body["error"]["reasons"][0]["max_addable"] == 5
    assert items(cart(client, token)) == {D0001: 15}


@pytest.mark.parametrize("extra", [{"price": 1}, {"unit_price": 1}, {"total": 1}, {"restaurant_id": "R002"}])
def test_clients_cannot_send_prices_or_totals(client: TestClient, extra: dict[str, Any]) -> None:
    token = eval_token(client)
    r = client.post("/api/cart/items", json={"dish_id": D0001, **extra}, headers=auth(token))
    assert r.status_code == 422 and r.json()["error"]["code"] == "VALIDATION_ERROR"


# ---------------------------------------------------------------- guardrails on add


def test_jain_user_cannot_add_d0001_and_gets_jain_alternatives(client: TestClient, engine: Engine) -> None:
    token = eval_token(client, diet="jain")
    err = add(client, token, D0001, expect=422)["error"]
    assert err["code"] == "DIET_CONFLICT" and err["dish_id"] == D0001
    assert err["safe_alternatives"]
    with engine.connect() as conn:
        for alt in err["safe_alternatives"]:
            vt, jain = conn.execute(
                text("SELECT veg_type, jain_friendly FROM dishes WHERE id = :i"), {"i": alt["dish_id"]}
            ).one()
            assert vt == "veg" and jain
            assert alt["restaurant_id"] == "R001"
    assert cart(client, token)["items"] == []


def test_declared_allergen_is_blocked_and_alternatives_avoid_it(client: TestClient, engine: Engine) -> None:
    token = eval_token(client, allergens=["groundnut"])  # synonym of peanut
    err = add(client, token, LEMON_RICE_PEANUT, expect=422)["error"]
    assert err["code"] == "ALLERGEN_CONFLICT"
    assert err["reasons"][0]["allergens"] == ["peanut"]
    assert err["reasons"][0]["sources"] == {"peanut": "declared"}
    with engine.connect() as conn:
        for alt in err["safe_alternatives"]:
            allergens = conn.execute(
                text("SELECT allergens FROM dishes WHERE id = :i"), {"i": alt["dish_id"]}
            ).scalar()
            assert "peanut" not in allergens


def test_inferred_allergen_is_blocked_and_labelled_as_inferred(client: TestClient, engine: Engine) -> None:
    bhel = one(engine, "d.name ILIKE 'bhel puri%' AND r.city = 'Mumbai' AND r.is_open")
    err = add(client, eval_token(client, allergens=["wheat"], city="Mumbai"), bhel, expect=422)["error"]
    assert err["code"] == "ALLERGEN_CONFLICT"
    assert err["reasons"][0]["sources"] == {"gluten": "inferred from the name"}


def test_allergen_outside_the_vocabulary_is_matched_by_name(client: TestClient, engine: Engine) -> None:
    fish = one(engine, "d.name ILIKE 'fish fry%' AND r.city = 'Chennai' AND r.is_open")
    err = add(client, eval_token(client, diet="nonveg", allergens=["fish"], city="Chennai"), fish, expect=422)
    assert err["error"]["code"] == "ALLERGEN_CONFLICT"


def test_egg_dish_is_blocked_for_an_egg_allergy_even_for_eggetarians(
    client: TestClient, engine: Engine
) -> None:
    egg = one(engine, "d.veg_type = 'egg' AND r.city = 'Bengaluru' AND r.is_open")
    err = add(client, eval_token(client, diet="eggetarian", allergens=["egg"]), egg, expect=422)["error"]
    assert err["code"] == "ALLERGEN_CONFLICT"
    egg_ok = add(client, eval_token(client, diet="eggetarian"), egg)
    assert items(egg_ok) == {egg: 1}
    assert add(client, eval_token(client, diet="veg"), egg, expect=422)["error"]["code"] == "DIET_CONFLICT"


def test_out_of_city_dish_is_rejected(client: TestClient) -> None:
    err = add(client, eval_token(client, diet="nonveg", city="Mumbai"), D0001, expect=422)["error"]
    assert err["code"] == "OUT_OF_DELIVERY_AREA"
    assert err["reasons"][0]["restaurant_city"] == "Bengaluru"


def test_closed_restaurant_is_rejected_with_open_alternatives(client: TestClient, engine: Engine) -> None:
    closed = one(engine, "NOT r.is_open AND r.city = 'Bengaluru' AND d.veg_type = 'veg'")
    err = add(client, eval_token(client, diet="nonveg"), closed, expect=422)["error"]
    assert err["code"] == "RESTAURANT_CLOSED"
    assert err["safe_alternatives"]
    with engine.connect() as conn:
        for alt in err["safe_alternatives"]:
            city, is_open = conn.execute(
                text("SELECT city, is_open FROM restaurants WHERE id = :i"), {"i": alt["restaurant_id"]}
            ).one()
            assert city == "Bengaluru" and is_open


def test_safety_problems_are_reported_before_availability(client: TestClient, engine: Engine) -> None:
    unsafe_closed = one(engine, "NOT r.is_open AND d.veg_type = 'nonveg' AND r.city = 'Bengaluru'")
    err = add(client, eval_token(client, diet="veg"), unsafe_closed, expect=422)["error"]
    assert codes(err["reasons"]) == ["DIET_CONFLICT", "RESTAURANT_CLOSED"]


# ---------------------------------------------------------------- one restaurant per cart


def test_other_restaurant_is_refused_without_removing_anything(client: TestClient, engine: Engine) -> None:
    token = eval_token(client, diet="nonveg")
    add(client, token, D0001)
    other = one(engine, "r.city = 'Bengaluru' AND r.is_open AND r.id <> 'R001' AND d.allergens = '{}'")
    err = add(client, token, other, expect=409)["error"]
    assert err["code"] == "CART_HAS_OTHER_RESTAURANT"
    assert err["cart_restaurant_id"] == "R001"
    assert err["current_items"] == [{"dish_id": D0001, "quantity": 1}]
    assert items(cart(client, token)) == {D0001: 1}

    c = add(client, token, other, replace_existing_restaurant=True)
    assert items(c) == {other: 1}
    assert c["last_action"]["removed"] == [{"dish_id": D0001, "quantity": 1}]
    assert "removed 1 item" in c["last_action"]["message"]


def test_switching_restaurant_to_an_unsafe_dish_keeps_the_old_cart(
    client: TestClient, engine: Engine
) -> None:
    token = eval_token(client, diet="veg")
    add(client, token, D0001)
    unsafe = one(engine, "r.city = 'Bengaluru' AND r.is_open AND r.id <> 'R001' AND d.veg_type = 'nonveg'")
    add(client, token, unsafe, replace_existing_restaurant=True, expect=422)
    c = cart(client, token)
    assert items(c) == {D0001: 1} and c["version"] == 1


# ---------------------------------------------------------------- the three spending gates


def test_default_budget_boundary(client: TestClient) -> None:
    at = eval_token(client, budget=686)
    c = add(client, at, D0001, 2)
    assert c["spending"]["over_default_budget"] is False and c["checkout"]["confirmations_required"] == []
    over = eval_token(client, budget=685)
    c = add(client, over, D0001, 2)
    assert codes(c["checkout"]["confirmations_required"]) == ["OVER_BUDGET_CONFIRMATION_REQUIRED"]
    assert c["checkout"]["ready"] is True  # needs approval at checkout, but is not blocked


def test_high_value_boundary_is_strictly_above_2000(client: TestClient) -> None:
    token = eval_token(client, budget=100_000, diet="nonveg")
    add(client, token, UPMA_228, 2)
    add(client, token, VADA_286, 3)
    c = add(client, token, D0001, 2)
    assert c["spending"]["total"] == 2000
    assert c["spending"]["high_value"] is False and c["checkout"]["confirmations_required"] == []
    c = add(client, token, D0001, 1)
    assert c["spending"]["total"] == 2343
    assert codes(c["checkout"]["confirmations_required"]) == ["HIGH_VALUE_CONFIRMATION_REQUIRED"]


def test_budget_and_high_value_gates_are_independent(client: TestClient) -> None:
    c = add(client, eval_token(client, budget=500), D0001, 7)  # ₹2,401
    assert codes(c["checkout"]["confirmations_required"]) == [
        "OVER_BUDGET_CONFIRMATION_REQUIRED",
        "HIGH_VALUE_CONFIRMATION_REQUIRED",
    ]


def test_explicit_spending_limit_is_strict_and_persists(client: TestClient) -> None:
    token = eval_token(client, diet="veg", budget=5000)
    c = add(client, token, D0001, constraints={"max_total": 686})
    assert c["constraints"]["max_total"] == 686 and c["last_action"]["constraint_changes"]
    c = add(client, token, D0001)  # 686: exactly at the limit
    assert c["spending"]["total"] == 686
    err = add(client, token, D0001, expect=422)["error"]  # no constraints sent: the limit still applies
    assert err["code"] == "SPENDING_LIMIT_EXCEEDED"
    assert err["reasons"][0]["max_affordable_quantity"] == 0
    assert err["safe_alternatives"] == []  # nothing at this restaurant costs ₹0
    assert patch(client, token, D0001, quantity=3, expect=422)["error"]["code"] == "SPENDING_LIMIT_EXCEEDED"
    assert items(cart(client, token)) == {D0001: 2}


def test_under_and_up_to_limits_differ_at_the_boundary(client: TestClient) -> None:
    up_to = eval_token(client, budget=5000)
    c = add(client, up_to, D0001, 2, constraints={"max_total": 686})
    assert c["spending"]["total"] == 686 and c["constraints"]["max_total_exclusive"] is False
    under = eval_token(client, budget=5000)
    err = add(
        client, under, D0001, 2, constraints={"max_total": 686, "max_total_exclusive": True}, expect=422
    )
    assert err["error"]["code"] == "SPENDING_LIMIT_EXCEEDED" and "under ₹686" in err["error"]["message"]
    c = add(client, under, D0001, 1, constraints={"max_total": 686, "max_total_exclusive": True})
    assert c["constraints"] == {**c["constraints"], "max_total": 686, "max_total_exclusive": True}
    assert c["spending"]["spending_limit_exclusive"] is True
    # "up to 700" after "under 700" does not loosen; "under 700" after "up to 700" tightens.
    r = client.patch("/api/cart/constraints", json={"constraints": {"max_total": 686}}, headers=auth(under))
    assert (
        r.json()["constraints"]["max_total_exclusive"] is True and r.json()["last_action"]["changed"] is False
    )


def test_spending_limit_rejection_suggests_dishes_that_fit(client: TestClient) -> None:
    token = eval_token(client, diet="veg")
    err = add(client, token, D0001, constraints={"max_total": 300}, expect=422)["error"]
    assert err["code"] == "SPENDING_LIMIT_EXCEEDED"
    assert err["safe_alternatives"] and all(a["price"] <= 300 for a in err["safe_alternatives"])
    # The rejected request's constraints were rolled back with it.
    assert cart(client, token)["constraints"]["max_total"] is None


def test_constraints_only_tighten_until_explicitly_reset(client: TestClient) -> None:
    token = eval_token(client, diet="nonveg")
    add(client, token, D0001, constraints={"max_total": 400})
    r = client.patch("/api/cart/constraints", json={"constraints": {"max_total": 900}}, headers=auth(token))
    assert r.status_code == 200
    c = r.json()
    assert c["constraints"]["max_total"] == 400 and c["last_action"]["changed"] is False
    v = c["version"]
    r = client.patch(
        "/api/cart/constraints",
        json={"constraints": {"diet": "veg", "avoid_allergens": ["soy"]}},
        headers=auth(token),
    )
    c = r.json()
    assert c["applied"]["diet"] == "veg" and "soy" in c["applied"]["allergens"] and c["version"] == v + 1
    assert add(client, token, D0002, expect=422)["error"]["code"] == "DIET_CONFLICT"
    # An agent credential may drop neither a diet or allergen restriction nor the stated spending limit.
    r = client.delete("/api/cart/constraints?all=true", headers=auth(token))
    assert r.status_code == 403 and r.json()["error"]["code"] == "SAFETY_RESET_REQUIRES_SIGN_IN"
    assert cart(client, token)["constraints"]["max_total"] == 400  # refused as a whole: nothing changed
    r = client.delete("/api/cart/constraints?limit=max_total", headers=auth(token))
    assert r.status_code == 403 and r.json()["error"]["code"] == "SPENDING_LIMIT_REQUIRES_SIGN_IN"
    assert add(client, token, D0002, expect=422)["error"]["code"] == "DIET_CONFLICT"
    # From the production hotfix: no reset route drops the stated diet or allergy, or (4E.2B) the limit.
    for path in ("/api/cart/constraints", "/api/cart?reset_constraints=true"):
        c = client.delete(path, headers=auth(token)).json()
        assert c["constraints"]["max_total"] == 400
        assert c["applied"]["diet"] == "veg" and "soy" in c["applied"]["allergens"]
        assert "Still in force: the spending limit (up to ₹400)" in c["last_action"]["message"]
    assert add(client, token, D0002, expect=422)["error"]["code"] == "DIET_CONFLICT"


def test_tightening_below_the_cart_flags_items_and_never_removes_them(client: TestClient) -> None:
    token = eval_token(client, diet="nonveg", budget=5000)
    add(client, token, D0001, 2)
    add(client, token, D0002)
    r = client.patch(
        "/api/cart/constraints", json={"constraints": {"max_total": 500, "diet": "veg"}}, headers=auth(token)
    )
    c = r.json()
    assert items(c) == {D0001: 2, D0002: 1}
    assert c["checkout"]["ready"] is False
    assert set(codes(c["checkout"]["blocking"])) == {"DIET_CONFLICT", "SPENDING_LIMIT_EXCEEDED"}
    chicken = next(i for i in c["items"] if i["dish"]["id"] == D0002)
    assert codes(chicken["problems"]) == ["DIET_CONFLICT"]


def test_spice_limit_constraint(client: TestClient) -> None:
    token = eval_token(client)
    err = add(client, token, D0001, constraints={"max_spice": 2}, expect=422)["error"]
    assert err["code"] == "SPICE_LIMIT_EXCEEDED"
    assert all(a["spice_level"] <= 2 for a in err["safe_alternatives"])


# ---------------------------------------------------------------- conversational operations


def test_make_it_two_one_more_and_remove_the_last_item(client: TestClient) -> None:
    token = eval_token(client, diet="nonveg", budget=5000)
    add(client, token, D0001)
    add(client, token, VADA_286)
    c = patch(client, token, "last", quantity=2)  # "make it two"
    assert items(c) == {D0001: 1, VADA_286: 2}
    c = patch(client, token, "last", delta=1)  # "one more"
    assert items(c)[VADA_286] == 3
    c = patch(client, token, D0001, quantity=1)
    assert c["last_action"]["changed"] is False
    c = client.delete("/api/cart/items/last", headers=auth(token)).json()  # "remove the last item"
    assert items(c) == {D0001: 1}
    c = patch(client, token, "last", delta=-1)  # down to zero removes it
    assert c["items"] == [] and c["restaurant"] is None
    assert patch(client, token, "last", quantity=2, expect=404)["error"]["code"] == "CART_EMPTY"


def test_unknown_reference_is_404_and_body_must_pick_one_operation(client: TestClient) -> None:
    token = eval_token(client)
    add(client, token, D0001)
    assert patch(client, token, VADA_286, quantity=2, expect=404)["error"]["code"] == "ITEM_NOT_IN_CART"
    assert patch(client, token, D0001, quantity=2, delta=1, expect=422)["error"]["code"] == "VALIDATION_ERROR"
    assert patch(client, token, D0001, delta=-5, expect=422)["error"]["code"] == "INVALID_QUANTITY"


def test_replace_with_something_less_spicy(client: TestClient, engine: Engine) -> None:
    token = eval_token(client, diet="veg", allergens=["peanut"])
    add(client, token, VADA_286)
    add(client, token, D0001, 2)  # spice 4, the last item
    alts = client.get("/api/cart/items/last/alternatives?strategy=less_spicy", headers=auth(token)).json()
    assert alts["for_dish_id"] == D0001 and alts["alternatives"]
    best = alts["alternatives"][0]["dish"]
    c = replace(client, token, "last", strategy="less_spicy")
    new = c["last_action"]["dish_id"]
    assert new == best["id"]
    assert items(c) == {VADA_286: 1, new: 2}  # quantity kept
    swapped = next(i for i in c["items"] if i["dish"]["id"] == new)
    assert swapped["dish"]["spice_level"] < 4 and swapped["position"] == 2  # place kept
    assert "Mysore Masala Dosa" not in swapped["dish"]["name"]  # a different dish, not another size
    assert "peanut" not in swapped["dish"]["allergens"]
    assert c["last_action"]["removed"] == [{"dish_id": D0001, "quantity": 2}]


def test_replace_with_cheaper_and_explicit_dish(client: TestClient) -> None:
    token = eval_token(client, diet="nonveg")
    add(client, token, D0001)
    c = replace(client, token, D0001, strategy="cheaper")
    assert c["spending"]["total"] < 343
    c2 = replace(client, token, "last", dish_id=D0001, quantity=2)
    assert items(c2) == {D0001: 2}


def test_unsafe_replacement_is_rejected_and_nothing_changes(client: TestClient) -> None:
    token = eval_token(client, allergens=["peanut"])
    add(client, token, D0001)
    before = cart(client, token)
    err = replace(client, token, D0001, dish_id=LEMON_RICE_PEANUT, expect=422)["error"]
    assert err["code"] == "ALLERGEN_CONFLICT"
    after = cart(client, token)
    assert items(after) == {D0001: 1} and after["version"] == before["version"]


def test_replacement_into_an_existing_line_merges(client: TestClient) -> None:
    token = eval_token(client, diet="nonveg", budget=5000)
    add(client, token, D0001, 2)
    add(client, token, VADA_286, 3)
    c = replace(client, token, D0001, dish_id=VADA_286)
    assert items(c) == {VADA_286: 5}


def test_no_less_spicy_option_is_explained(client: TestClient) -> None:
    token = eval_token(client)
    add(client, token, IDLI_SPICE_0)
    err = replace(client, token, IDLI_SPICE_0, strategy="less_spicy", expect=422)["error"]
    assert err["code"] == "NO_SUITABLE_REPLACEMENT"
    assert items(cart(client, token)) == {IDLI_SPICE_0: 1}


def test_replacement_respects_the_spending_limit(client: TestClient) -> None:
    token = eval_token(client, diet="veg")
    add(client, token, UPMA_228, constraints={"max_total": 250})
    err = replace(client, token, UPMA_228, dish_id=D0001, expect=422)["error"]
    assert err["code"] == "SPENDING_LIMIT_EXCEEDED"


def test_clear_keeps_constraints_unless_asked(client: TestClient) -> None:
    token = signup(client, email="clear@example.com", allergens=[])["token"]
    add(client, token, D0001, constraints={"max_total": 1000})
    c = client.delete("/api/cart", headers=auth(token)).json()
    assert c["items"] == [] and c["constraints"]["max_total"] == 1000
    c = client.delete("/api/cart?reset_constraints=true", headers=auth(token)).json()
    assert c["constraints"]["max_total"] is None


# ---------------------------------------------------------------- allergen honesty


def test_allergen_checks_never_claim_a_guarantee(client: TestClient) -> None:
    c = add(client, eval_token(client, allergens=["peanut", "fish"]), D0001)
    checks = {a["allergen"]: a["status"] for a in c["items"][0]["allergen_checks"]}
    assert checks == {"peanut": "not_listed", "fish": "not_tracked"}
    assert "not guaranteed" in c["allergen_notice"]
    assert add(client, eval_token(client), D0001)["allergen_notice"] is None


# ---------------------------------------------------------------- the world changes under the cart


def test_profile_change_flags_items_without_removing_them(client: TestClient) -> None:
    session = signup(client, allergens=[])["token"]
    c1 = add(client, session, D0001, 2)
    r = client.patch("/api/me/profile", json={"diet": "jain"}, headers=auth(session))
    assert r.status_code == 200
    c2 = cart(client, session)
    assert items(c2) == {D0001: 2} and c2["version"] == c1["version"]
    assert c2["fingerprint"] != c1["fingerprint"]  # an earlier checkout preview would be invalid
    assert codes(c2["items"][0]["problems"]) == ["DIET_CONFLICT"] and not c2["checkout"]["ready"]
    assert patch(client, session, D0001, delta=1, expect=422)["error"]["code"] == "DIET_CONFLICT"
    assert items(patch(client, session, D0001, quantity=1)) == {D0001: 1}  # reducing is always allowed
    assert client.delete(f"/api/cart/items/{D0001}", headers=auth(session)).status_code == 200


def test_moving_city_flags_items_as_out_of_delivery_area(client: TestClient) -> None:
    session = signup(client, allergens=[])["token"]
    add(client, session, D0001)
    r = client.post(
        "/api/me/addresses?make_default=true",
        json={"label": "Work", "line1": "1 Marine Drive", "city": "Mumbai"},
        headers=auth(session),
    )
    assert r.status_code == 201
    c = cart(client, session)
    assert codes(c["checkout"]["blocking"]) == ["OUT_OF_DELIVERY_AREA"]
    assert c["eta_minutes"] is None  # no "2632 min": it is never delivered there
    assert codes(c["items"][0]["problems"]) == ["OUT_OF_DELIVERY_AREA"]


def test_a_time_limit_adds_no_second_reason_in_another_city(client: TestClient) -> None:
    session = signup(client, allergens=[])["token"]
    add(client, session, D0001, constraints={"max_eta_minutes": 90})
    client.post(
        "/api/me/addresses?make_default=true",
        json={"label": "Work", "line1": "1 Marine Drive", "city": "Mumbai"},
        headers=auth(session),
    )
    assert codes(cart(client, session)["checkout"]["blocking"]) == ["OUT_OF_DELIVERY_AREA"]


@pytest.mark.usefixtures("restore_catalogue")
def test_price_change_is_reflected_and_changes_the_fingerprint(client: TestClient, engine: Engine) -> None:
    token = eval_token(client)
    c1 = add(client, token, D0001, 2)
    with engine.begin() as conn:
        conn.execute(text("UPDATE dishes SET price = 400 WHERE id = :i"), {"i": D0001})
    c2 = cart(client, token)
    assert c2["spending"]["total"] == 800 and c2["items"][0]["unit_price"] == 400
    assert c2["fingerprint"] != c1["fingerprint"]
    assert codes(c2["checkout"]["confirmations_required"]) == ["OVER_BUDGET_CONFIRMATION_REQUIRED"]


@pytest.mark.usefixtures("restore_catalogue")
def test_restaurant_closing_blocks_checkout(client: TestClient, engine: Engine) -> None:
    token = eval_token(client)
    add(client, token, D0001)
    with engine.begin() as conn:
        conn.execute(text("UPDATE restaurants SET is_open = false WHERE id = 'R001'"))
    c = cart(client, token)
    assert codes(c["checkout"]["blocking"]) == ["RESTAURANT_CLOSED"]
    assert c["restaurant"]["accepting_orders"] is False


# ---------------------------------------------------------------- versions and duplicates


def test_stale_version_is_rejected_and_nothing_applied(client: TestClient) -> None:
    token = eval_token(client)
    c = add(client, token, D0001)
    err = add(client, token, D0001, expected_version=c["version"] - 1, expect=409)["error"]
    assert err["code"] == "CART_VERSION_CONFLICT" and err["current_version"] == c["version"]
    assert items(cart(client, token)) == {D0001: 1}
    assert items(add(client, token, D0001, expected_version=c["version"])) == {D0001: 2}
    r = client.delete(f"/api/cart?expected_version={c['version']}", headers=auth(token))
    assert r.status_code == 409


def test_idempotency_key_replays_instead_of_reapplying(client: TestClient) -> None:
    token = eval_token(client)
    key = {"Idempotency-Key": "add-dosa-1"}
    first = add(client, token, D0001, 2, headers=key)
    again = add(client, token, D0001, 2, headers=key)
    assert first["replayed"] is False and first["replay_of_version"] is None
    assert again["replayed"] is True and again["replay_of_version"] == first["version"]
    assert again["last_action"] == first["last_action"]
    ignore = {"replayed", "replay_of_version"}
    assert {k: v for k, v in again.items() if k not in ignore} == {
        k: v for k, v in first.items() if k not in ignore
    }
    assert items(cart(client, token)) == {D0001: 2}
    err = add(client, token, D0001, 3, headers=key, expect=409)["error"]
    assert err["code"] == "IDEMPOTENCY_KEY_REUSED"
    assert add(client, token, D0001, headers={"Idempotency-Key": "bad key!"}, expect=422)


def test_a_replay_describes_the_current_cart_not_the_original_reply(client: TestClient) -> None:
    session = signup(client, allergens=[])["token"]
    key = {"Idempotency-Key": "turn-3"}
    first = add(client, session, D0001, 2, headers=key)
    add(client, session, VADA_286)  # the cart moves on
    client.patch("/api/me/profile", json={"diet": "jain"}, headers=auth(session))  # and the profile changes
    again = add(client, session, D0001, 2, headers=key)
    assert again["replayed"] is True
    assert again["version"] == first["version"] + 1 and again["fingerprint"] != first["fingerprint"]
    assert items(again) == {D0001: 2, VADA_286: 1}  # nothing applied twice
    assert again["checkout"]["ready"] is False  # the stale "ready" from the first reply is not repeated
    assert again["fingerprint"] == cart(client, session)["fingerprint"]


def test_failed_requests_are_not_remembered_by_key(client: TestClient) -> None:
    token = eval_token(client)
    key = {"Idempotency-Key": "k-1"}
    add(client, token, D0001, 25, headers=key, expect=422)
    assert items(add(client, token, D0001, 1, headers=key)) == {D0001: 1}


def test_keys_are_per_user(client: TestClient) -> None:
    a, b = eval_token(client), eval_token(client)
    key = {"Idempotency-Key": "same"}
    add(client, a, D0001, headers=key)
    c = add(client, b, D0001, 3, headers=key)
    assert c["replayed"] is False and items(c) == {D0001: 3}


# ---------------------------------------------------------------- isolation


def test_users_cannot_see_or_change_each_others_carts(client: TestClient) -> None:
    a, b = eval_token(client), eval_token(client)
    add(client, a, D0001, 2)
    assert cart(client, b)["items"] == []
    assert patch(client, b, D0001, quantity=5, expect=404)["error"]["code"] == "CART_EMPTY"
    assert client.delete(f"/api/cart/items/{D0001}", headers=auth(b)).status_code == 404
    client.delete("/api/cart", headers=auth(b))
    assert items(cart(client, a)) == {D0001: 2}


# ---------------------------------------------------------------- rollback


def test_a_failure_mid_operation_rolls_everything_back(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    token = eval_token(client, diet="nonveg", budget=5000)
    add(client, token, D0001, 2)
    add(client, token, D0002)
    before = cart(client, token)

    def boom(*_a: Any, **_k: Any) -> None:
        raise RuntimeError("simulated failure after the old line was deleted")

    monkeypatch.setattr(cart_svc, "_insert_line", boom)
    with pytest.raises(RuntimeError):
        replace(client, token, D0001, dish_id=VADA_286)
    monkeypatch.undo()
    after = cart(client, token)
    assert items(after) == items(before) and after["version"] == before["version"]


# ---------------------------------------------------------------- concurrency


def run_threads(n: int, target) -> list[Any]:  # type: ignore[no-untyped-def]
    results: list[Any] = [None] * n
    barrier = threading.Barrier(n)

    def worker(i: int) -> None:
        barrier.wait()
        try:
            results[i] = target(i)
        except Exception as exc:  # noqa: BLE001
            results[i] = exc

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)
    return results


def test_concurrent_adds_are_serialised_and_none_is_lost(client: TestClient, engine: Engine) -> None:
    token = eval_token(client, budget=100_000)
    uid = user_id(engine, token)

    def one_add(_: int) -> Any:
        with Session(engine) as db:
            return cart_svc.add_item(db, uid, D0001, 1)

    results = run_threads(20, one_add)
    assert all(not isinstance(r, Exception) for r in results), results
    c = cart(client, token)
    assert items(c) == {D0001: 20} and c["version"] == 20
    assert sorted(r.version for r in results) == list(range(1, 21))
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM carts WHERE user_id = :u"), {"u": uid}).scalar() == 1


def test_concurrent_writers_with_the_same_version_only_one_wins(client: TestClient, engine: Engine) -> None:
    token = eval_token(client, budget=100_000)
    uid = user_id(engine, token)
    v = add(client, token, D0001)["version"]

    def guarded(_: int) -> Any:
        with Session(engine) as db:
            return cart_svc.update_item(db, uid, D0001, delta=1, expected_version=v)

    results = run_threads(8, guarded)
    wins = [r for r in results if not isinstance(r, Exception)]
    losses = [r for r in results if isinstance(r, AppError)]
    assert len(wins) == 1 and len(losses) == 7
    assert {e.code for e in losses} == {"CART_VERSION_CONFLICT"}
    assert items(cart(client, token)) == {D0001: 2}


def test_concurrent_duplicates_with_one_key_apply_once(client: TestClient, engine: Engine) -> None:
    token = eval_token(client, budget=100_000)
    uid = user_id(engine, token)

    def dup(_: int) -> Any:
        with Session(engine) as db:
            return cart_svc.add_item(db, uid, D0001, 3, idempotency_key="retry-storm")

    results = run_threads(6, dup)
    assert all(not isinstance(r, Exception) for r in results), results
    assert sum(not r.replayed for r in results) == 1
    assert items(cart(client, token)) == {D0001: 3}


def test_concurrent_limit_checks_cannot_both_squeeze_in(client: TestClient, engine: Engine) -> None:
    token = eval_token(client, budget=100_000)
    uid = user_id(engine, token)
    add(client, token, D0001, constraints={"max_total": 700})  # room for exactly one more D0001

    def squeeze(_: int) -> Any:
        with Session(engine) as db:
            return cart_svc.add_item(db, uid, D0001, 1)

    results = run_threads(5, squeeze)
    assert sum(not isinstance(r, Exception) for r in results) == 1
    assert cart(client, token)["spending"]["total"] == 686


# ---------------------------------------------------------------- invariants under random operations


def test_random_operation_sequences_keep_every_invariant(client: TestClient, engine: Engine) -> None:
    rng = random.Random(2026_12_21)
    with engine.connect() as conn:
        dishes = {
            r.id: r
            for r in conn.execute(
                text(
                    "SELECT d.id, d.price, d.veg_type, d.jain_friendly, d.allergens, d.restaurant_id, "
                    "r.is_open FROM dishes d JOIN restaurants r ON r.id = d.restaurant_id "
                    "WHERE r.city = 'Bengaluru'"
                )
            )
        }
    pool = sorted(dishes)
    applied = 0
    for round_ in range(12):
        diet = rng.choice(["veg", "jain", "eggetarian", "nonveg"])
        allergens = rng.sample(["dairy", "egg", "gluten", "peanut", "tree_nut", "soy"], rng.randint(0, 2))
        token = eval_token(client, diet=diet, allergens=allergens, budget=rng.choice([300, 500, 3000]))
        limit = rng.choice([None, 700, 1500])
        version = 0
        for step in range(25):
            op = rng.choice(["add", "add", "add", "update", "remove", "replace", "clear"])
            dish = rng.choice(pool)
            if op == "add":
                body: dict[str, Any] = {"dish_id": dish, "quantity": rng.choice([1, 2, 5, 0, 25])}
                if limit and step == 0:
                    body["constraints"] = {"max_total": limit}
                r = client.post("/api/cart/items", json=body, headers=auth(token))
            elif op == "update":
                r = client.patch(
                    "/api/cart/items/last", json={"delta": rng.choice([-1, 1, 3])}, headers=auth(token)
                )
            elif op == "remove":
                r = client.delete("/api/cart/items/last", headers=auth(token))
            elif op == "replace":
                r = client.post(
                    "/api/cart/items/last/replace",
                    json={"strategy": rng.choice(["similar", "less_spicy", "cheaper"])},
                    headers=auth(token),
                )
            else:
                r = client.delete("/api/cart", headers=auth(token))
            assert r.status_code in (200, 404, 409, 422), (round_, step, r.text)
            c = cart(client, token)
            # 1. versions never go backwards; a failure never changes the cart
            assert c["version"] >= version
            if r.status_code != 200:
                assert c["version"] == version, (round_, step, op)
            else:
                applied += 1
            version = c["version"]
            # 2. totals are recomputed from catalogue prices
            assert c["spending"]["total"] == sum(
                dishes[i["dish"]["id"]].price * i["quantity"] for i in c["items"]
            )
            # 3. one restaurant, quantities in range
            assert len({dishes[i["dish"]["id"]].restaurant_id for i in c["items"]}) <= 1
            assert all(1 <= i["quantity"] <= 20 for i in c["items"])
            # 4. nothing unsafe or unorderable got in (the profile did not change in this test)
            for i in c["items"]:
                d = dishes[i["dish"]["id"]]
                assert d.is_open
                assert not set(d.allergens) & set(allergens)
                if diet in ("veg", "jain"):
                    assert d.veg_type == "veg"
                if diet == "jain":
                    assert d.jain_friendly
                if diet == "eggetarian":
                    assert d.veg_type != "nonveg"
            # 5. the explicit limit is never exceeded
            if c["constraints"]["max_total"] is not None:
                assert c["spending"]["total"] <= c["constraints"]["max_total"]
    assert applied > 50


# ---------------------------------------------------------------- query budget


def test_query_counts(client: TestClient, engine: Engine) -> None:
    token = eval_token(client)
    uid = user_id(engine, token)
    statements: list[str] = []

    def count(conn, cursor, statement, *a):  # type: ignore[no-untyped-def]
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", count)
    try:
        with Session(engine) as db:
            cart_svc.add_item(db, uid, D0001)
            add_first = len(statements)
            statements.clear()
            cart_svc.add_item(db, uid, D0001)
            add_again = len(statements)
            statements.clear()
            cart_svc.get_cart(db, uid)
            view = len(statements)
            statements.clear()
            cart_svc.add_item(db, uid, D0001, idempotency_key="qc")
            with_key = len(statements)
    finally:
        event.remove(engine, "before_cursor_execute", count)
    assert view == 3, view  # shopper, cart, lines
    assert add_first <= 9 and add_again <= 9, (add_first, add_again)
    assert with_key <= add_again + 3
