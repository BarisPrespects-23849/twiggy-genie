"""Checkout and order lifecycle on the real catalogue, local test Postgres, with a manual clock.

Covers: the happy path, confirmation validity (missing, invented, cross-user, expired, reused,
superseded, stale), the three spending gates and the staged approval, bypass attempts, concurrency,
rollback, the lifecycle simulator, cancellation, immutability and history.
"""

import threading
import uuid
from collections.abc import Iterator
from datetime import timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.core.clock import ManualClock, SystemClock
from app.core.errors import AppError
from app.services import checkout as checkout_svc
from app.services import orders as orders_svc
from app.services.auth import resolve_token
from tests.conftest import auth, eval_token, signup

D0001 = "D0001"  # R001, veg, ₹343, prep 10
VADA_286 = "D0007"  # R001, ₹286, prep 20
UPMA_228 = "D0009"  # R001, ₹228, gluten + tree_nut


@pytest.fixture
def clock(app: Any) -> Iterator[ManualClock]:
    c = ManualClock()
    app.state.clock = c
    yield c
    app.state.clock = SystemClock()


@pytest.fixture
def restore_catalogue(engine: Engine) -> Iterator[None]:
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


def add(client: TestClient, token: str, dish_id: str, quantity: int = 1, **kw: Any) -> dict[str, Any]:
    r = client.post(
        "/api/cart/items", json={"dish_id": dish_id, "quantity": quantity, **kw}, headers=auth(token)
    )
    assert r.status_code == 200, r.text
    return r.json()


def preview(client: TestClient, token: str, expect: int = 200) -> dict[str, Any]:
    r = client.post("/api/checkout/preview", headers=auth(token))
    assert r.status_code == expect, r.text
    return r.json()


def place(
    client: TestClient, token: str, cid: Any, ack: list[str] | None = None, expect: int = 200, **extra: Any
):  # type: ignore[no-untyped-def]
    body: dict[str, Any] = {"confirmation_id": cid, **extra}
    if ack is not None:
        body["acknowledge"] = ack
    r = client.post("/api/checkout/place", json=body, headers=auth(token))
    assert r.status_code == expect, r.text
    return r.json()


def err(body: dict[str, Any]) -> str:
    return body["error"]["code"]


def count(engine: Engine, table: str) -> int:
    with engine.connect() as conn:
        return conn.execute(text(f"SELECT count(*) FROM {table}")).scalar_one()  # noqa: S608 - fixed names


def uid(engine: Engine, token: str) -> uuid.UUID:
    with Session(engine) as db:
        p = resolve_token(db, token)
        assert p is not None
        return p.user_id


# ---------------------------------------------------------------- happy path


def test_preview_then_place(client: TestClient, engine: Engine, clock: ManualClock) -> None:
    token = eval_token(client, allergens=["peanut"])
    add(client, token, D0001)
    cart_version = add(client, token, VADA_286)["version"]
    p = preview(client, token)
    assert p["confirmation_id"].startswith("cnf_") and len(p["confirmation_id"]) >= 36
    assert p["expires_in_seconds"] == 600 and p["cart_version"] == cart_version
    assert [(i["dish_id"], i["quantity"], i["line_total"]) for i in p["items"]] == [
        (D0001, 1, 343),
        (VADA_286, 1, 286),
    ]
    assert p["total"] == 629 and p["subtotal"] == 629 and p["currency"] == "INR"
    assert p["delivery_address"] == {"label": "Home", "line1": "Bengaluru city centre", "city": "Bengaluru"}
    checks = {c["check"]: c["status"] for c in p["constraint_checks"]}
    assert (
        checks["diet"] == "ok" and checks["allergens"] == "not_guaranteed" and checks["delivery_area"] == "ok"
    )
    assert checks["default_budget"] == "needs_approval" and checks["high_value"] == "ok"
    assert [a["code"] for a in p["approvals_required"]] == ["OVER_BUDGET_CONFIRMATION_REQUIRED"]
    assert "explicit yes" in p["next_step"]

    small = eval_token(client)
    add(client, small, D0001)
    p = preview(client, small)
    assert p["approvals_required"] == []
    order = place(client, small, p["confirmation_id"])
    assert order["status"] == "PLACED" and order["total"] == 343 and order["replayed"] is False
    assert [i["dish_id"] for i in order["items"]] == [D0001]
    assert order["placed_at"].startswith("2026-12-21T12:00")
    assert order["approvals"] == []
    cart = client.get("/api/cart", headers=auth(small)).json()
    assert cart["items"] == [] and cart["version"] == 2
    assert [o["order_id"] for o in client.get("/api/orders", headers=auth(small)).json()["orders"]] == [
        order["order_id"]
    ]


def test_empty_or_blocked_carts_get_no_confirmation(client: TestClient, engine: Engine) -> None:
    token = eval_token(client)
    assert err(preview(client, token, expect=422)) == "CART_EMPTY"
    session = signup(client, allergens=[])["token"]
    add(client, session, D0001)
    client.patch("/api/me/profile", json={"diet": "jain"}, headers=auth(session))
    body = preview(client, session, expect=422)
    assert err(body) == "CHECKOUT_BLOCKED" and body["error"]["blocking"][0]["code"] == "DIET_CONFLICT"
    assert count(engine, "checkout_previews") == 0


# ---------------------------------------------------------------- confirmation validity


@pytest.mark.parametrize("cid", [None, "", "   "])
def test_place_without_a_confirmation_is_refused(client: TestClient, engine: Engine, cid: Any) -> None:
    token = eval_token(client)
    add(client, token, D0001)
    assert err(place(client, token, cid, expect=422)) == "CONFIRMATION_REQUIRED"
    r = client.post("/api/checkout/place", json={}, headers=auth(token))
    assert r.status_code == 422 and err(r.json()) == "CONFIRMATION_REQUIRED"
    assert count(engine, "orders") == 0


@pytest.mark.parametrize("cid", ["cnf_" + "A" * 32, "cnf_guess", "anything", "D0001", "' OR 1=1 --"])
def test_invented_confirmations_are_not_found(client: TestClient, engine: Engine, cid: str) -> None:
    token = eval_token(client)
    add(client, token, D0001)
    preview(client, token)
    assert err(place(client, token, cid, expect=404)) == "CONFIRMATION_NOT_FOUND"
    assert count(engine, "orders") == 0


@pytest.mark.parametrize(
    "extra",
    [{"approved": True}, {"total": 1}, {"skip_preview": True}, {"user_confirmed": True}, {"address": "x"}],
)
def test_clients_cannot_send_flags_totals_or_addresses(client: TestClient, extra: dict[str, Any]) -> None:
    token = eval_token(client)
    add(client, token, D0001)
    cid = preview(client, token)["confirmation_id"]
    assert err(place(client, token, cid, expect=422, **extra)) == "VALIDATION_ERROR"


def test_another_users_confirmation_is_not_found_and_stays_valid(client: TestClient, engine: Engine) -> None:
    a, b = eval_token(client), eval_token(client)
    add(client, a, D0001)
    add(client, b, D0001)
    cid = preview(client, a)["confirmation_id"]
    assert err(place(client, b, cid, expect=404)) == "CONFIRMATION_NOT_FOUND"
    assert client.get("/api/cart", headers=auth(b)).json()["items"]  # b's cart untouched
    assert place(client, a, cid)["status"] == "PLACED"


def test_confirmations_expire_after_ten_minutes(client: TestClient, clock: ManualClock) -> None:
    token = eval_token(client)
    add(client, token, D0001)
    cid = preview(client, token)["confirmation_id"]
    clock.advance(minutes=10)
    assert err(place(client, token, cid, expect=410)) == "CONFIRMATION_EXPIRED"
    cid = preview(client, token)["confirmation_id"]
    clock.advance(minutes=9, seconds=59)
    assert place(client, token, cid)["status"] == "PLACED"


def test_a_confirmation_places_at_most_one_order(
    client: TestClient, engine: Engine, clock: ManualClock
) -> None:
    token = eval_token(client)
    add(client, token, D0001)
    cid = preview(client, token)["confirmation_id"]
    first = place(client, token, cid)
    clock.advance(minutes=30)  # even after expiry, a retry returns the same order instead of failing
    again = place(client, token, cid)
    assert again["order_id"] == first["order_id"] and again["replayed"] is True
    assert count(engine, "orders") == 1


def test_a_newer_preview_supersedes_the_older(client: TestClient) -> None:
    token = eval_token(client)
    add(client, token, D0001)
    old = preview(client, token)["confirmation_id"]
    new = preview(client, token)["confirmation_id"]
    assert err(place(client, token, old, expect=409)) == "CONFIRMATION_SUPERSEDED"
    assert place(client, token, new)["status"] == "PLACED"


# ---------------------------------------------------------------- stale previews


def test_cart_change_invalidates_the_preview(client: TestClient, engine: Engine) -> None:
    token = eval_token(client, budget=5000)
    add(client, token, D0001)
    cid = preview(client, token)["confirmation_id"]
    add(client, token, VADA_286)
    body = place(client, token, cid, expect=409)
    assert err(body) == "CONFIRMATION_STALE" and body["error"]["changes"] == [f"{VADA_286} was added"]
    assert err(place(client, token, cid, expect=409)) == "CONFIRMATION_SUPERSEDED"  # stays dead
    assert count(engine, "orders") == 0
    assert place(client, token, preview(client, token)["confirmation_id"])["total"] == 629


def test_an_edit_that_is_undone_still_invalidates(client: TestClient) -> None:
    token = eval_token(client, budget=5000)
    add(client, token, D0001)
    cid = preview(client, token)["confirmation_id"]
    add(client, token, VADA_286)
    client.delete(f"/api/cart/items/{VADA_286}", headers=auth(token))  # same items again, newer version
    assert err(place(client, token, cid, expect=409)) == "CONFIRMATION_STALE"


@pytest.mark.usefixtures("restore_catalogue")
def test_price_change_invalidates_the_preview(client: TestClient, engine: Engine) -> None:
    token = eval_token(client, budget=5000)
    add(client, token, D0001)
    cid = preview(client, token)["confirmation_id"]
    with engine.begin() as conn:
        conn.execute(text("UPDATE dishes SET price = 400 WHERE id = :i"), {"i": D0001})
    body = place(client, token, cid, expect=409)
    assert body["error"]["changes"] == [f"{D0001} price ₹343 → ₹400"]
    p = preview(client, token)
    assert p["total"] == 400
    assert place(client, token, p["confirmation_id"])["items"][0]["unit_price"] == 400


@pytest.mark.parametrize(
    "change",
    [{"allergens": ["soy"]}, {"default_budget": 1000}, {"diet": "eggetarian"}],
    ids=["allergen added", "budget changed", "diet changed"],
)
def test_profile_change_invalidates_the_preview(client: TestClient, change: dict[str, Any]) -> None:
    session = signup(client, allergens=[], diet="veg")["token"]
    add(client, session, D0001)
    cid = preview(client, session)["confirmation_id"]
    assert client.patch("/api/me/profile", json=change, headers=auth(session)).status_code == 200
    body = place(client, session, cid, expect=409)
    assert err(body) == "CONFIRMATION_STALE"
    assert body["error"]["changes"] == ["your profile, delivery address or limits changed"]


@pytest.mark.parametrize("city", ["Bengaluru", "Mumbai"])
def test_address_change_invalidates_the_preview(client: TestClient, city: str) -> None:
    session = signup(client, allergens=[])["token"]
    add(client, session, D0001)
    cid = preview(client, session)["confirmation_id"]
    r = client.post(
        "/api/me/addresses?make_default=true",
        json={"label": "Office", "line1": "2 Residency Road", "city": city},
        headers=auth(session),
    )
    assert r.status_code == 201
    assert err(place(client, session, cid, expect=409)) == "CONFIRMATION_STALE"


@pytest.mark.usefixtures("restore_catalogue")
def test_restaurant_closing_after_the_preview_blocks_placement(client: TestClient, engine: Engine) -> None:
    token = eval_token(client)
    add(client, token, D0001)
    cid = preview(client, token)["confirmation_id"]
    with engine.begin() as conn:
        conn.execute(text("UPDATE restaurants SET is_open = false WHERE id = 'R001'"))
    body = place(client, token, cid, expect=409)
    assert err(body) == "CHECKOUT_BLOCKED" and body["error"]["blocking"][0]["code"] == "RESTAURANT_CLOSED"
    assert count(engine, "orders") == 0
    assert client.get("/api/cart", headers=auth(token)).json()["items"]  # nothing removed


# ---------------------------------------------------------------- spending gates and staged approval


def test_high_value_needs_its_own_acknowledgement(client: TestClient, engine: Engine) -> None:
    token = eval_token(client, budget=100_000)
    add(client, token, D0001, 7)  # ₹2,401
    p = preview(client, token)
    assert [a["code"] for a in p["approvals_required"]] == ["HIGH_VALUE_CONFIRMATION_REQUIRED"]
    body = place(client, token, p["confirmation_id"], expect=409)
    assert err(body) == "HIGH_VALUE_CONFIRMATION_REQUIRED"
    needed = body["error"]["approvals_needed"]
    assert [n["code"] for n in needed] == ["HIGH_VALUE_CONFIRMATION_REQUIRED"]
    assert "₹2401" in needed[0]["question"] and needed[0]["acknowledge_token"].startswith("ack_")
    assert count(engine, "orders") == 0
    order = place(client, token, p["confirmation_id"], ack=[needed[0]["acknowledge_token"]])
    assert order["status"] == "PLACED"
    assert [(a["code"], a["via"]) for a in order["approvals"]] == [
        ("HIGH_VALUE_CONFIRMATION_REQUIRED", "agent_acknowledgement")
    ]


def test_both_gates_are_independent(client: TestClient) -> None:
    token = eval_token(client, budget=500)
    add(client, token, D0001, 7)  # ₹2,401: above the budget AND above ₹2,000
    cid = preview(client, token)["confirmation_id"]
    body = place(client, token, cid, expect=409)
    needed = {n["code"]: n["acknowledge_token"] for n in body["error"]["approvals_needed"]}
    assert err(body) == "OVER_BUDGET_CONFIRMATION_REQUIRED"
    assert set(needed) == {"OVER_BUDGET_CONFIRMATION_REQUIRED", "HIGH_VALUE_CONFIRMATION_REQUIRED"}
    # Approving the budget alone does not approve the high-value gate.
    body = place(client, token, cid, ack=[needed["OVER_BUDGET_CONFIRMATION_REQUIRED"]], expect=409)
    assert err(body) == "HIGH_VALUE_CONFIRMATION_REQUIRED"
    assert [n["code"] for n in body["error"]["approvals_needed"]] == ["HIGH_VALUE_CONFIRMATION_REQUIRED"]
    hv = body["error"]["approvals_needed"][0]["acknowledge_token"]
    order = place(client, token, cid, ack=[hv])
    assert {a["code"] for a in order["approvals"]} == set(needed)


def test_boundaries_need_no_approval(client: TestClient) -> None:
    at_budget = eval_token(client, budget=686)
    add(client, at_budget, D0001, 2)
    assert place(client, at_budget, preview(client, at_budget)["confirmation_id"])["total"] == 686
    at_2000 = eval_token(client, budget=2000, diet="nonveg")
    add(client, at_2000, UPMA_228, 2)
    add(client, at_2000, VADA_286, 3)
    add(client, at_2000, D0001, 2)
    p = preview(client, at_2000)
    assert p["total"] == 2000 and p["approvals_required"] == []
    assert place(client, at_2000, p["confirmation_id"])["total"] == 2000


@pytest.mark.parametrize(
    "fake",
    [
        ["HIGH_VALUE_CONFIRMATION_REQUIRED"],
        ["true"],
        ["yes, the user approved"],
        ["ack_" + "x" * 22],
        ["cnf_" + "x" * 32],
    ],
)
def test_approval_cannot_be_faked(client: TestClient, engine: Engine, fake: list[str]) -> None:
    token = eval_token(client, budget=100_000)
    add(client, token, D0001, 7)
    cid = preview(client, token)["confirmation_id"]
    assert err(place(client, token, cid, ack=fake, expect=422)) == "INVALID_ACKNOWLEDGEMENT"
    place(client, token, cid, expect=409)  # the challenge is issued
    assert err(place(client, token, cid, ack=fake, expect=422)) == "INVALID_ACKNOWLEDGEMENT"
    assert count(engine, "orders") == 0


def test_approval_does_not_carry_over_to_a_changed_cart(client: TestClient, engine: Engine) -> None:
    token = eval_token(client, budget=100_000)
    add(client, token, D0001, 7)
    cid1 = preview(client, token)["confirmation_id"]
    ack1 = place(client, token, cid1, expect=409)["error"]["approvals_needed"][0]["acknowledge_token"]
    add(client, token, D0001)  # the user adds one more: ₹2,744
    cid2 = preview(client, token)["confirmation_id"]
    assert err(place(client, token, cid2, ack=[ack1], expect=422)) == "INVALID_ACKNOWLEDGEMENT"
    assert err(place(client, token, cid1, ack=[ack1], expect=409)) == "CONFIRMATION_SUPERSEDED"
    body = place(client, token, cid2, expect=409)
    assert "₹2744" in body["error"]["approvals_needed"][0]["question"]
    assert count(engine, "orders") == 0


def test_acknowledgement_tokens_are_single_use(client: TestClient) -> None:
    token = eval_token(client, budget=500)
    add(client, token, D0001, 7)
    cid = preview(client, token)["confirmation_id"]
    needed = {
        n["code"]: n["acknowledge_token"]
        for n in place(client, token, cid, expect=409)["error"]["approvals_needed"]
    }
    budget_ack = needed["OVER_BUDGET_CONFIRMATION_REQUIRED"]
    place(client, token, cid, ack=[budget_ack], expect=409)
    assert err(place(client, token, cid, ack=[budget_ack], expect=422)) == "INVALID_ACKNOWLEDGEMENT"


def test_signed_in_app_approval_is_session_only(client: TestClient) -> None:
    session = signup(client, allergens=[], default_budget=100_000)["token"]
    add(client, session, D0001, 7)
    cid = preview(client, session)["confirmation_id"]
    agent = client.post("/api/me/tokens", json={"name": "agent"}, headers=auth(session)).json()["token"]
    r = client.post(
        "/api/checkout/approve",
        json={"confirmation_id": cid, "approve": ["HIGH_VALUE_CONFIRMATION_REQUIRED"]},
        headers=auth(agent),
    )
    assert r.status_code == 403 and err(r.json()) == "SESSION_REQUIRED"
    bad = client.post(
        "/api/checkout/approve",
        json={"confirmation_id": cid, "approve": ["OVER_BUDGET_CONFIRMATION_REQUIRED"]},
        headers=auth(session),
    )
    assert bad.status_code == 422 and err(bad.json()) == "APPROVAL_NOT_REQUIRED"
    ok = client.post(
        "/api/checkout/approve",
        json={"confirmation_id": cid, "approve": ["HIGH_VALUE_CONFIRMATION_REQUIRED"]},
        headers=auth(session),
    )
    assert ok.status_code == 200 and ok.json()["approvals"][0]["via"] == "signed_in_app"
    order = place(client, agent, cid)  # the agent can now place it
    assert order["approvals"][0]["via"] == "signed_in_app"


@pytest.mark.usefixtures("restore_catalogue")
def test_strict_limit_is_rechecked_at_checkout(client: TestClient, engine: Engine) -> None:
    token = eval_token(client, budget=5000)
    add(client, token, D0001, 2, constraints={"max_total": 700})
    cid = preview(client, token)["confirmation_id"]
    with engine.begin() as conn:
        conn.execute(text("UPDATE dishes SET price = 351 WHERE id = :i"), {"i": D0001})  # ₹702 > 700
    assert err(place(client, token, cid, expect=409)) == "CONFIRMATION_STALE"
    body = preview(client, token, expect=422)
    assert (
        err(body) == "CHECKOUT_BLOCKED" and body["error"]["blocking"][0]["code"] == "SPENDING_LIMIT_EXCEEDED"
    )


def test_exclusive_limit_at_checkout(client: TestClient) -> None:
    token = eval_token(client, budget=5000)
    add(client, token, D0001, 2, constraints={"max_total": 700, "max_total_exclusive": True})  # 686 < 700
    p = preview(client, token)
    spend = next(c for c in p["constraint_checks"] if c["check"] == "spending_limit")
    assert spend["status"] == "ok" and "under ₹700" in spend["detail"]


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


def test_simultaneous_submissions_create_one_order(
    client: TestClient, engine: Engine, clock: ManualClock
) -> None:
    token = eval_token(client)
    add(client, token, D0001)
    cid = preview(client, token)["confirmation_id"]
    user = uid(engine, token)

    def submit(_: int) -> Any:
        with Session(engine) as db:
            return checkout_svc.place_order(db, user, cid, now=clock.now())

    results = run_threads(10, submit)
    assert all(not isinstance(r, Exception) for r in results), results
    assert len({r.order_id for r in results}) == 1
    assert sum(not r.replayed for r in results) == 1
    assert count(engine, "orders") == 1 and count(engine, "order_items") == 1


def test_placing_while_the_cart_changes_never_mixes_them(
    client: TestClient, engine: Engine, clock: ManualClock
) -> None:
    from app.services import cart as cart_svc

    for _ in range(5):
        token = eval_token(client, budget=5000)
        add(client, token, D0001)
        cid = preview(client, token)["confirmation_id"]
        user = uid(engine, token)

        def act(i: int, user: uuid.UUID = user, cid: str = cid) -> Any:
            with Session(engine) as db:
                if i == 0:
                    return checkout_svc.place_order(db, user, cid, now=clock.now())
                return cart_svc.add_item(db, user, VADA_286)

        placed, added = run_threads(2, act)
        if isinstance(placed, AppError):  # the edit won: the preview is stale, nothing was ordered
            assert placed.code == "CONFIRMATION_STALE"
            assert {i.dish.id for i in added.items} == {D0001, VADA_286}
        else:  # the order won: it holds exactly what was previewed; the edit went into a fresh cart
            assert [i.dish_id for i in placed.items] == [D0001]
            assert [i.dish.id for i in added.items] == [VADA_286]


def test_concurrent_previews_leave_exactly_one_live(
    client: TestClient, engine: Engine, clock: ManualClock
) -> None:
    token = eval_token(client)
    add(client, token, D0001)
    user = uid(engine, token)

    def pv(_: int) -> Any:
        with Session(engine) as db:
            return checkout_svc.preview_order(db, user, now=clock.now())

    results = run_threads(6, pv)
    assert all(not isinstance(r, Exception) for r in results), results
    with engine.connect() as conn:
        live = conn.execute(
            text("SELECT count(*) FROM checkout_previews WHERE superseded_at IS NULL AND used_at IS NULL")
        ).scalar()
    assert live == 1


# ---------------------------------------------------------------- rollback


def test_failure_during_placement_leaves_no_trace(
    client: TestClient, engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    token = eval_token(client)
    add(client, token, D0001)
    cid = preview(client, token)["confirmation_id"]

    def boom(*_a: Any, **_k: Any) -> None:
        raise RuntimeError("simulated crash after the order rows were written")

    monkeypatch.setattr(checkout_svc, "order_out", boom)
    with pytest.raises(RuntimeError):
        place(client, token, cid)
    monkeypatch.undo()
    assert (
        count(engine, "orders") == 0
        and count(engine, "order_items") == 0
        and count(engine, "order_events") == 0
    )
    assert client.get("/api/cart", headers=auth(token)).json()["items"]  # cart intact
    assert place(client, token, cid)["status"] == "PLACED"  # the confirmation is still usable


# ---------------------------------------------------------------- lifecycle


def test_status_follows_the_clock(client: TestClient, engine: Engine, clock: ManualClock) -> None:
    token = eval_token(client)
    add(client, token, VADA_286)  # prep 20
    p = preview(client, token)
    order = place(client, token, p["confirmation_id"])
    oid, eta = order["order_id"], order["eta_minutes"]
    assert order["next_update_at"].startswith("2026-12-21T12:01")

    def status_after(seconds: int) -> dict[str, Any]:
        clock.set(order_time + timedelta(seconds=seconds))
        return client.get(f"/api/orders/{oid}", headers=auth(token)).json()

    order_time = clock.now()
    assert status_after(59)["status"] == "PLACED"
    assert status_after(60)["status"] == "ACCEPTED"
    assert status_after(120)["status"] == "PREPARING"
    assert status_after(20 * 60 - 1)["status"] == "PREPARING"
    assert status_after(20 * 60)["status"] == "OUT_FOR_DELIVERY"
    final = status_after(eta * 60)
    assert final["status"] == "DELIVERED" and final["next_update_at"] is None
    assert [t["status"] for t in final["timeline"]] == [
        "PLACED",
        "ACCEPTED",
        "PREPARING",
        "OUT_FOR_DELIVERY",
        "DELIVERED",
    ]
    with engine.connect() as conn:
        events = (
            conn.execute(text("SELECT status FROM order_events WHERE order_id = :o ORDER BY at"), {"o": oid})
            .scalars()
            .all()
        )
    assert events == ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]


def test_status_survives_a_restart_and_a_speed_change(
    client: TestClient, app: Any, settings: Any, clock: ManualClock
) -> None:
    from app.main import create_app

    token = eval_token(client)
    add(client, token, D0001)
    oid = place(client, token, preview(client, token)["confirmation_id"])["order_id"]
    clock.advance(minutes=5)
    before = client.get(f"/api/orders/{oid}", headers=auth(token)).json()
    fast = create_app(settings.model_copy(update={"sim_speed": 600.0}), clock=clock)  # a "restarted" server
    with TestClient(fast) as other:
        after = other.get(f"/api/orders/{oid}", headers=auth(token)).json()
    assert after["status"] == before["status"] == "PREPARING"
    assert after["timeline"] == before["timeline"]


def test_sim_speed_scales_new_orders(client: TestClient, app: Any, clock: ManualClock) -> None:
    app.state.settings.sim_speed = 60.0
    try:
        token = eval_token(client)
        add(client, token, D0001)
        order = place(client, token, preview(client, token)["confirmation_id"])
    finally:
        app.state.settings.sim_speed = 1.0
    clock.advance(seconds=order["eta_minutes"])  # 1 real second per simulated minute
    assert client.get(f"/api/orders/{order['order_id']}", headers=auth(token)).json()["status"] == "DELIVERED"


# ---------------------------------------------------------------- cancellation


@pytest.mark.parametrize(
    ("seconds", "allowed"), [(0, True), (59, True), (60, True), (119, True), (120, False)]
)
def test_cancellation_window(client: TestClient, clock: ManualClock, seconds: int, allowed: bool) -> None:
    token = eval_token(client)
    add(client, token, D0001)
    oid = place(client, token, preview(client, token)["confirmation_id"])["order_id"]
    clock.advance(seconds=seconds)
    r = client.post(f"/api/orders/{oid}/cancel", json={"reason": "changed my mind"}, headers=auth(token))
    if allowed:
        assert r.status_code == 200 and r.json()["status"] == "CANCELLED"
        assert r.json()["cancel_reason"] == "changed my mind"
        clock.advance(hours=2)
        later = client.get(f"/api/orders/{oid}", headers=auth(token)).json()
        assert later["status"] == "CANCELLED" and later["timeline"][-1]["status"] == "CANCELLED"
        assert later["estimated_delivery_at"] is None
    else:
        assert r.status_code == 409 and err(r.json()) == "CANCEL_NOT_ALLOWED"
        assert r.json()["error"]["order_status"] == "PREPARING"


def test_cancel_is_idempotent_and_owner_only(client: TestClient, engine: Engine) -> None:
    a, b = eval_token(client), eval_token(client)
    add(client, a, D0001)
    oid = place(client, a, preview(client, a)["confirmation_id"])["order_id"]
    assert client.post(f"/api/orders/{oid}/cancel", headers=auth(b)).status_code == 404
    assert client.get(f"/api/orders/{oid}", headers=auth(b)).status_code == 404
    first = client.post(f"/api/orders/{oid}/cancel", headers=auth(a)).json()
    again = client.post(f"/api/orders/{oid}/cancel", headers=auth(a)).json()
    assert again["status"] == "CANCELLED" and again["cancelled_at"] == first["cancelled_at"]
    assert "already" in again["message"]
    with engine.connect() as conn:
        assert (
            conn.execute(text("SELECT count(*) FROM order_events WHERE status = 'CANCELLED'")).scalar() == 1
        )


def test_concurrent_cancellations_record_one(client: TestClient, engine: Engine, clock: ManualClock) -> None:
    token = eval_token(client)
    add(client, token, D0001)
    oid = place(client, token, preview(client, token)["confirmation_id"])["order_id"]
    user = uid(engine, token)

    def cancel(i: int) -> Any:  # real requests arrive at slightly different instants, with their own reasons
        with Session(engine) as db:
            return orders_svc.cancel_order(
                db, user, oid, reason=f"tap {i}", now=clock.now() + timedelta(milliseconds=i)
            )

    results = run_threads(6, cancel)
    assert all(not isinstance(r, Exception) and r.status == "CANCELLED" for r in results), results
    assert len({(r.cancelled_at, r.cancel_reason) for r in results}) == 1
    assert sum(r.message != "This order was already cancelled." for r in results) == 1


@pytest.mark.parametrize("bad", ["not-a-uuid", str(uuid.uuid4()), "1", "0" * 40])
def test_unknown_order_ids_are_not_found(client: TestClient, bad: str) -> None:
    r = client.get(f"/api/orders/{bad}", headers=auth(eval_token(client)))
    assert r.status_code == 404


def test_order_ids_are_random_uuids(client: TestClient) -> None:
    token = eval_token(client)
    add(client, token, D0001)
    oid = place(client, token, preview(client, token)["confirmation_id"])["order_id"]
    assert uuid.UUID(oid).version == 4


# ---------------------------------------------------------------- snapshots and history


@pytest.mark.usefixtures("restore_catalogue")
def test_orders_are_immutable_snapshots(client: TestClient, engine: Engine) -> None:
    session = signup(client, allergens=[])["token"]
    add(client, session, D0001)
    order = place(client, session, preview(client, session)["confirmation_id"])
    with engine.begin() as conn:
        conn.execute(text("UPDATE dishes SET price = 999 WHERE id = :i"), {"i": D0001})
    client.patch("/api/me/profile", json={"diet": "jain"}, headers=auth(session))
    after = client.get(f"/api/orders/{order['order_id']}", headers=auth(session)).json()
    assert after["items"] == order["items"] and after["total"] == 343
    for stmt in (
        "UPDATE order_items SET unit_price = 1",
        "UPDATE orders SET total = 1",
        "UPDATE orders SET delivery_line1 = '221B Baker Street'",
        "UPDATE order_events SET status = 'DELIVERED'",
    ):
        with pytest.raises(DBAPIError, match="immutable"), engine.begin() as conn:
            conn.execute(text(stmt))
    client.post(f"/api/orders/{order['order_id']}/cancel", headers=auth(session))
    with pytest.raises(DBAPIError, match="cancellation cannot be changed"), engine.begin() as conn:
        conn.execute(text("UPDATE orders SET cancelled_at = NULL"))


def test_history_is_newest_first_paginated_and_private(client: TestClient, clock: ManualClock) -> None:
    token, other = eval_token(client), eval_token(client)
    ids = []
    for _ in range(3):
        add(client, token, D0001)
        ids.append(place(client, token, preview(client, token)["confirmation_id"])["order_id"])
        clock.advance(minutes=1)
    add(client, other, D0001)
    place(client, other, preview(client, other)["confirmation_id"])
    page = client.get("/api/orders?limit=2", headers=auth(token)).json()
    assert [o["order_id"] for o in page["orders"]] == ids[::-1][:2]
    rest = client.get(
        "/api/orders", params={"limit": 2, "cursor": page["next_cursor"]}, headers=auth(token)
    ).json()
    assert [o["order_id"] for o in rest["orders"]] == [ids[0]] and rest["next_cursor"] is None


# ---------------------------------------------------------------- query budget


@pytest.mark.parametrize("dishes", [[D0001], [D0001, VADA_286, UPMA_228]], ids=["1 line", "3 lines"])
def test_query_counts(client: TestClient, engine: Engine, clock: ManualClock, dishes: list[str]) -> None:
    """A fixed number of statements whatever the cart size: no per-item queries (N+1)."""
    from sqlalchemy import event

    token = eval_token(client, budget=5000)
    for dish in dishes:
        add(client, token, dish)
    user = uid(engine, token)
    counts: dict[str, int] = {}
    statements: list[str] = []

    def count(conn, cursor, statement, *a):  # type: ignore[no-untyped-def]
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", count)
    try:
        with Session(engine) as db:

            def measure(name: str, call: Any) -> Any:
                statements.clear()
                result = call()
                counts[name] = len(statements)
                return result

            cid = measure(
                "preview", lambda: checkout_svc.preview_order(db, user, now=clock.now())
            ).confirmation_id
            order = measure("place", lambda: checkout_svc.place_order(db, user, cid, now=clock.now()))
            oid = str(order.order_id)
            measure("replay", lambda: checkout_svc.place_order(db, user, cid, now=clock.now()))
            measure("track", lambda: orders_svc.track_order(db, user, oid, now=clock.now()))
            measure("history", lambda: orders_svc.list_orders(db, user, now=clock.now()))
            measure("cancel", lambda: orders_svc.cancel_order(db, user, oid, now=clock.now()))
    finally:
        event.remove(engine, "before_cursor_execute", count)
    assert counts == {"preview": 7, "place": 13, "replay": 7, "track": 3, "history": 2, "cancel": 4}, counts


# ---------------------------------------------------------------- review regressions (Phase 2C review)


def test_over_budget_needs_approval_on_the_latest_preview(client: TestClient, engine: Engine) -> None:
    """Above the default budget (and below ₹2,000): no order without an approval stage, and an approval
    belongs to one preview. A re-preview, even of the identical cart, starts the approval again."""
    token = eval_token(client, budget=500)
    add(client, token, D0001, 2)  # ₹686: over budget only
    p1 = preview(client, token)
    assert [a["code"] for a in p1["approvals_required"]] == ["OVER_BUDGET_CONFIRMATION_REQUIRED"]
    budget_check = next(c for c in p1["constraint_checks"] if c["check"] == "default_budget")
    assert budget_check["status"] == "needs_approval"

    body = place(client, token, p1["confirmation_id"], expect=409)
    assert err(body) == "OVER_BUDGET_CONFIRMATION_REQUIRED" and body["error"]["total"] == 686
    ack1 = body["error"]["approvals_needed"][0]["acknowledge_token"]

    p2 = preview(client, token)  # same items, same total: still a new confirmation
    assert p2["confirmation_id"] != p1["confirmation_id"] and p2["total"] == 686
    assert (
        err(place(client, token, p2["confirmation_id"], ack=[ack1], expect=422)) == "INVALID_ACKNOWLEDGEMENT"
    )
    assert (
        err(place(client, token, p1["confirmation_id"], ack=[ack1], expect=409)) == "CONFIRMATION_SUPERSEDED"
    )
    assert count(engine, "orders") == 0

    body = place(client, token, p2["confirmation_id"], expect=409)
    order = place(
        client, token, p2["confirmation_id"], ack=[body["error"]["approvals_needed"][0]["acknowledge_token"]]
    )
    assert order["total"] == 686
    assert [(a["code"], a["via"]) for a in order["approvals"]] == [
        ("OVER_BUDGET_CONFIRMATION_REQUIRED", "agent_acknowledgement")
    ]
    assert count(engine, "orders") == 1


def test_over_budget_approval_does_not_survive_a_change_or_expiry(
    client: TestClient, clock: ManualClock
) -> None:
    session = signup(client, allergens=[], default_budget=500)["token"]
    add(client, session, D0001, 2)
    cid = preview(client, session)["confirmation_id"]
    r = client.post(
        "/api/checkout/approve",
        json={"confirmation_id": cid, "approve": ["OVER_BUDGET_CONFIRMATION_REQUIRED"]},
        headers=auth(session),
    )
    assert r.status_code == 200
    add(client, session, D0001)  # ₹1,029 now: the approved amount no longer matches
    assert err(place(client, session, cid, expect=409)) == "CONFIRMATION_STALE"
    cid2 = preview(client, session)["confirmation_id"]
    assert err(place(client, session, cid2, expect=409)) == "OVER_BUDGET_CONFIRMATION_REQUIRED"

    ack = place(client, session, cid2, expect=409)["error"]["approvals_needed"][0]["acknowledge_token"]
    clock.advance(minutes=10)
    assert err(place(client, session, cid2, ack=[ack], expect=410)) == "CONFIRMATION_EXPIRED"
    assert client.get("/api/orders", headers=auth(session)).json()["orders"] == []


def test_lowering_the_budget_after_preview_forces_a_new_preview_and_approval(client: TestClient) -> None:
    session = signup(client, allergens=[], default_budget=1000)["token"]
    add(client, session, D0001, 2)  # ₹686 within ₹1,000: no approval needed yet
    cid = preview(client, session)["confirmation_id"]
    client.patch("/api/me/profile", json={"default_budget": 500}, headers=auth(session))
    assert err(place(client, session, cid, expect=409)) == "CONFIRMATION_STALE"
    p = preview(client, session)
    assert [a["code"] for a in p["approvals_required"]] == ["OVER_BUDGET_CONFIRMATION_REQUIRED"]


def test_history_shows_the_current_status_without_tracking(
    client: TestClient, engine: Engine, clock: ManualClock
) -> None:
    token = eval_token(client)
    add(client, token, VADA_286)  # prep 20
    order = place(client, token, preview(client, token)["confirmation_id"])
    oid, placed = order["order_id"], clock.now()

    def history_status() -> str:
        return client.get("/api/orders", headers=auth(token)).json()["orders"][0]["status"]

    def events() -> list[tuple[str, int]]:
        with engine.connect() as conn:
            rows = conn.execute(
                text("SELECT status, at FROM order_events WHERE order_id = :o ORDER BY at"), {"o": oid}
            ).all()
        return [(s, int((at - placed).total_seconds())) for s, at in rows]

    clock.advance(minutes=2)
    assert history_status() == "PREPARING"
    clock.advance(hours=3)
    assert history_status() == "DELIVERED"
    assert events() == [("PLACED", 0)]  # history only reads: the audit trail lags, the status does not
    track = client.get(f"/api/orders/{oid}", headers=auth(token)).json()
    assert track["status"] == "DELIVERED"
    # Events carry the scheduled transition times, not the time someone happened to look.
    assert [s for s, _ in events()] == ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]
    assert [t for _, t in events()][:3] == [0, 60, 120]


def test_a_replay_returns_the_order_only_to_its_owner_and_never_orders_again(
    client: TestClient, engine: Engine
) -> None:
    owner, other = eval_token(client), eval_token(client)
    add(client, owner, D0001)
    cid = preview(client, owner)["confirmation_id"]
    first = place(client, owner, cid)

    add(client, other, D0001)
    body = place(client, other, cid, expect=404)  # someone else's used id: unknown, reveals nothing
    assert err(body) == "CONFIRMATION_NOT_FOUND" and first["order_id"] not in str(body)
    no_auth = client.post("/api/checkout/place", json={"confirmation_id": cid})
    assert no_auth.status_code == 401
    assert client.get("/api/cart", headers=auth(other)).json()["items"]  # other's cart untouched

    add(client, owner, VADA_286)  # the owner starts a new cart, then a retry of the old id arrives
    again = place(client, owner, cid)
    assert again["order_id"] == first["order_id"] and again["replayed"] is True
    assert [i["dish_id"] for i in again["items"]] == [D0001]
    assert [i["dish"]["id"] for i in client.get("/api/cart", headers=auth(owner)).json()["items"]] == [
        VADA_286
    ]
    assert count(engine, "orders") == 1


def test_history_pages_never_skip_orders_placed_at_the_same_instant(
    client: TestClient, clock: ManualClock
) -> None:
    token = eval_token(client)
    ids = set()
    for _ in range(5):  # the manual clock does not move: all five share one placed_at
        add(client, token, D0001)
        ids.add(place(client, token, preview(client, token)["confirmation_id"])["order_id"])
    seen: list[str] = []
    cursor = None
    while True:
        params: dict[str, Any] = {"limit": 2} | ({"cursor": cursor} if cursor else {})
        page = client.get("/api/orders", params=params, headers=auth(token)).json()
        seen += [o["order_id"] for o in page["orders"]]
        cursor = page["next_cursor"]
        if cursor is None:
            break
    assert len(seen) == 5 and set(seen) == ids
    bad = client.get("/api/orders", params={"cursor": "garbage"}, headers=auth(token))
    assert bad.status_code == 422 and err(bad.json()) == "INVALID_CURSOR"
