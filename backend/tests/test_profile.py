from fastapi.testclient import TestClient

from tests.conftest import auth, signup


def test_profile_update(client: TestClient) -> None:
    token = signup(client)["token"]
    resp = client.patch(
        "/api/me/profile",
        headers=auth(token),
        json={"diet": "jain", "allergens": ["gluten", "fish"], "default_budget": "1,500"},
    )
    assert resp.status_code == 200
    assert resp.json()["profile"] == {
        "diet": "jain",
        "allergens": ["gluten"],
        "extra_allergens": ["fish"],
        "default_budget": 1500,
        "city": "Bengaluru",
    }


def test_profile_patch_rejects_unknown_fields(client: TestClient) -> None:
    token = signup(client)["token"]
    resp = client.patch("/api/me/profile", headers=auth(token), json={"is_eval": True})
    assert resp.status_code == 422


def test_addresses_default_switch_moves_city(client: TestClient) -> None:
    token = signup(client)["token"]
    new = client.post(
        "/api/me/addresses",
        headers=auth(token),
        json={
            "label": "Work",
            "line1": "Bandra Kurla Complex",
            "city": "Mumbai",
            "lat": 19.066,
            "lng": 72.868,
        },
    )
    assert new.status_code == 201 and not new.json()["is_default"]
    resp = client.post(f"/api/me/addresses/{new.json()['id']}/default", headers=auth(token))
    assert resp.status_code == 200
    me = client.get("/api/me", headers=auth(token)).json()
    assert me["profile"]["city"] == "Mumbai"
    assert sum(a["is_default"] for a in me["addresses"]) == 1


def test_default_address_cannot_be_deleted(client: TestClient) -> None:
    body = signup(client)
    default_id = body["user"]["default_address"]["id"]
    resp = client.delete(f"/api/me/addresses/{default_id}", headers=auth(body["token"]))
    assert resp.status_code == 409 and resp.json()["error"]["code"] == "DEFAULT_ADDRESS"


def test_address_update_validates_coordinates(client: TestClient) -> None:
    body = signup(client)
    address_id = body["user"]["default_address"]["id"]
    far = client.patch(
        f"/api/me/addresses/{address_id}", headers=auth(body["token"]), json={"lat": 19.07, "lng": 72.87}
    )
    assert far.status_code == 422
    half = client.patch(f"/api/me/addresses/{address_id}", headers=auth(body["token"]), json={"lat": 12.95})
    assert half.status_code == 422


def test_mcp_tokens_mint_list_revoke(client: TestClient) -> None:
    session = signup(client)["token"]
    created = client.post("/api/me/tokens", headers=auth(session), json={"name": "Claude"})
    assert created.status_code == 201 and created.headers["cache-control"] == "no-store"
    mcp = created.json()["token"]
    listed = client.get("/api/me/tokens", headers=auth(session)).json()
    assert [t["name"] for t in listed] == ["Claude"] and "token" not in listed[0]
    assert client.get("/api/me", headers=auth(mcp)).status_code == 200
    assert client.delete(f"/api/me/tokens/{created.json()['id']}", headers=auth(session)).status_code == 204
    assert client.get("/api/me", headers=auth(mcp)).status_code == 401


def test_mcp_token_can_read_but_never_loosen_or_mint(client: TestClient) -> None:
    session = signup(client, allergens=["peanut"])["token"]
    mcp = client.post("/api/me/tokens", headers=auth(session), json={}).json()["token"]
    assert client.patch("/api/me/profile", headers=auth(mcp), json={"allergens": []}).status_code == 403
    assert client.post("/api/me/tokens", headers=auth(mcp), json={}).status_code == 403
    assert client.get("/api/me", headers=auth(mcp)).json()["profile"]["allergens"] == ["peanut"]
