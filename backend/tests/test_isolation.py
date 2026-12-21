"""Per-user isolation: one user's ids are invisible to another (404, never 403, so ids leak nothing)."""

from fastapi.testclient import TestClient
from sqlalchemy import inspect
from sqlalchemy.engine import Engine

from tests.conftest import auth, eval_token, signup


def _second_address(client: TestClient, token: str) -> str:
    resp = client.post(
        "/api/me/addresses",
        headers=auth(token),
        json={"label": "Gym", "line1": "Indiranagar", "city": "Bengaluru"},
    )
    return resp.json()["id"]


def test_users_only_see_their_own_profile(client: TestClient) -> None:
    a = signup(client, email="a@example.com", allergens=["peanut"])
    b = signup(client, email="b@example.com", allergens=["soy"])
    me_a = client.get("/api/me", headers=auth(a["token"])).json()
    me_b = client.get("/api/me", headers=auth(b["token"])).json()
    assert me_a["id"] != me_b["id"]
    assert me_a["profile"]["allergens"] == ["peanut"] and me_b["profile"]["allergens"] == ["soy"]
    assert {x["id"] for x in me_a["addresses"]}.isdisjoint({x["id"] for x in me_b["addresses"]})


def test_cannot_touch_another_users_address(client: TestClient) -> None:
    a = signup(client, email="a@example.com")
    b = signup(client, email="b@example.com")
    target = _second_address(client, a["token"])
    hb = auth(b["token"])
    attempts = [
        client.patch(f"/api/me/addresses/{target}", headers=hb, json={"line1": "221B Baker Street"}),
        client.post(f"/api/me/addresses/{target}/default", headers=hb),
        client.delete(f"/api/me/addresses/{target}", headers=hb),
    ]
    assert [r.status_code for r in attempts] == [404, 404, 404]
    still_there = client.get("/api/me/addresses", headers=auth(a["token"])).json()
    assert any(x["id"] == target and x["line1"] == "Indiranagar" for x in still_there)


def test_cannot_revoke_another_users_mcp_token(client: TestClient) -> None:
    a = signup(client, email="a@example.com")
    b = signup(client, email="b@example.com")
    token_a = client.post("/api/me/tokens", headers=auth(a["token"]), json={"name": "A"}).json()
    resp = client.delete(f"/api/me/tokens/{token_a['id']}", headers=auth(b["token"]))
    assert resp.status_code == 404
    assert client.get("/api/me", headers=auth(token_a["token"])).status_code == 200
    assert client.get("/api/me/tokens", headers=auth(b["token"])).json() == []


def test_logout_of_one_user_does_not_affect_another(client: TestClient) -> None:
    a = signup(client, email="a@example.com")
    e = eval_token(client)
    client.post("/api/auth/logout?all=true", headers=auth(a["token"]))
    assert client.get("/api/me", headers=auth(e)).status_code == 200


def test_eval_users_are_isolated_from_each_other(client: TestClient) -> None:
    t1 = eval_token(client, allergens=["peanut"])
    t2 = eval_token(client, allergens=[])
    p1 = client.get("/api/me", headers=auth(t1)).json()
    p2 = client.get("/api/me", headers=auth(t2)).json()
    assert p1["id"] != p2["id"] and p1["default_address"]["id"] != p2["default_address"]["id"]
    assert p1["profile"]["allergens"] == ["peanut"] and p2["profile"]["allergens"] == []


def test_every_user_owned_table_cascades_from_users(engine: Engine) -> None:
    """Structural guard: any table with a user_id must reference users and cascade on delete."""
    insp = inspect(engine)
    owned = [t for t in insp.get_table_names() if "user_id" in {c["name"] for c in insp.get_columns(t)}]
    assert set(owned) >= {"user_profiles", "addresses", "auth_tokens"}
    for table in owned:
        fks = [fk for fk in insp.get_foreign_keys(table) if fk["constrained_columns"] == ["user_id"]]
        assert fks and fks[0]["referred_table"] == "users", table
        assert fks[0]["options"].get("ondelete") == "CASCADE", table
