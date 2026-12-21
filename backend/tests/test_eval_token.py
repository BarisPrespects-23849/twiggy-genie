"""POST /api/eval/token: the graders' contract."""

from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import AuthToken, User
from app.services.auth import resolve_token
from tests.conftest import auth, eval_token


def test_contract_shape(client: TestClient) -> None:
    resp = client.post(
        "/api/eval/token", json={"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}
    )
    assert resp.status_code == 200
    assert list(resp.json()) == ["token"]
    assert resp.headers["cache-control"] == "no-store"


def test_every_call_creates_a_fresh_isolated_user(client: TestClient, db: Session) -> None:
    profile = {"diet": "jain", "allergens": ["gluten"], "city": "Delhi", "budget": 500}
    tokens = [client.post("/api/eval/token", json=profile).json()["token"] for _ in range(3)]
    ids = {client.get("/api/me", headers=auth(t)).json()["id"] for t in tokens}
    assert len(set(tokens)) == 3 and len(ids) == 3
    assert db.scalar(select(func.count()).select_from(User).where(User.is_eval)) == 3


def test_profile_is_stored_normalised(client: TestClient) -> None:
    token = eval_token(client, diet="non-veg", allergens=["Shellfish", "fish"], city="chennai", budget=750)
    me = client.get("/api/me", headers=auth(token)).json()
    assert me["is_eval"] and me["email"] is None
    assert me["profile"] == {
        "diet": "nonveg",
        "allergens": ["shellfish"],
        "extra_allergens": ["fish"],
        "default_budget": 750,
        "city": "Chennai",
    }
    assert (me["default_address"]["lat"], me["default_address"]["lng"]) == (13.0827, 80.2707)


def test_every_diet_in_the_contract_is_accepted(client: TestClient) -> None:
    for diet in ("veg", "jain", "eggetarian", "nonveg"):
        token = eval_token(client, diet=diet)
        assert client.get("/api/me", headers=auth(token)).json()["profile"]["diet"] == diet


def test_lenient_defaults(client: TestClient) -> None:
    resp = client.post(
        "/api/eval/token", json={"city": "Pune", "allergens": None, "budget": None, "extra": 1}
    )
    assert resp.status_code == 200
    profile = client.get("/api/me", headers=auth(resp.json()["token"])).json()["profile"]
    assert (profile["diet"], profile["allergens"], profile["default_budget"]) == ("veg", [], 500)


def test_invalid_profiles_are_rejected(client: TestClient) -> None:
    for body in ({"diet": "veg"}, {"city": "Atlantis"}, {"city": "Pune", "diet": "keto"},
                 {"city": "Pune", "budget": -10}, {"city": "Pune", "allergens": ["<b>"]}):  # fmt: skip
        resp = client.post("/api/eval/token", json=body)
        assert resp.status_code == 422, body


def test_token_is_a_valid_mcp_bearer_credential(client: TestClient, db: Session) -> None:
    token = eval_token(client)
    principal = resolve_token(db, token)  # the same function the MCP server will use
    assert principal is not None and principal.kind == "eval"
    stored = db.get(AuthToken, principal.token_id)
    assert stored.expires_at > stored.created_at


def test_eval_user_cannot_loosen_its_profile(client: TestClient) -> None:
    token = eval_token(client, allergens=["peanut"])
    resp = client.patch("/api/me/profile", headers=auth(token), json={"allergens": []})
    assert resp.status_code == 403 and resp.json()["error"]["code"] == "SESSION_REQUIRED"
    resp = client.post("/api/me/addresses", headers=auth(token),
                       json={"line1": "221B Baker Street", "city": "Pune"})  # fmt: skip
    assert resp.status_code == 403


def test_endpoint_can_be_disabled(client: TestClient, app) -> None:  # type: ignore[no-untyped-def]
    app.state.settings.eval_token_enabled = False
    try:
        assert client.post("/api/eval/token", json={"city": "Pune"}).status_code == 404
    finally:
        app.state.settings.eval_token_enabled = True
