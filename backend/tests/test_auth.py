from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.models import AuthToken, User
from tests.conftest import DEFAULT_PASSWORD, auth, signup


def test_signup_returns_working_session_and_normalised_profile(client: TestClient) -> None:
    body = signup(client, email="Asha@Example.com", diet="Non-Veg", allergens=["Peanuts", "milk"])
    assert body["token"].startswith("tg_") and body["token_type"] == "Bearer"
    me = client.get("/api/me", headers=auth(body["token"])).json()
    assert me["email"] == "asha@example.com"
    assert me["profile"] == {
        "diet": "nonveg",
        "allergens": ["dairy", "peanut"],
        "extra_allergens": [],
        "default_budget": 500,
        "city": "Bengaluru",
    }
    assert me["default_address"]["lat"] == 12.9716  # no coordinates given -> city centre


def test_duplicate_email_is_rejected_case_insensitively(client: TestClient) -> None:
    signup(client, email="dup@example.com")
    resp = client.post(
        "/api/auth/signup",
        json={
            "email": "DUP@example.com",
            "password": DEFAULT_PASSWORD,
            "diet": "veg",
            "address": {"line1": "x", "city": "Pune"},
        },
    )
    assert resp.status_code == 409 and resp.json()["error"]["code"] == "EMAIL_TAKEN"


def test_signup_validation_errors(client: TestClient) -> None:
    base = {"email": "v@example.com", "password": DEFAULT_PASSWORD, "diet": "veg",
            "address": {"line1": "x", "city": "Pune"}}  # fmt: skip
    for patch in ({"password": "short"}, {"diet": "carnivore"}, {"email": "not-an-email"},
                  {"address": {"line1": "x", "city": "Kolkata"}}, {"default_budget": -1}):  # fmt: skip
        resp = client.post("/api/auth/signup", json={**base, **patch})
        assert resp.status_code == 422, patch
        assert resp.json()["error"]["code"] == "VALIDATION_ERROR"


def test_address_far_from_city_is_rejected(client: TestClient) -> None:
    resp = client.post(
        "/api/auth/signup",
        json={
            "email": "far@example.com",
            "password": DEFAULT_PASSWORD,
            "diet": "veg",
            "address": {"line1": "x", "city": "Mumbai", "lat": 28.61, "lng": 77.21},
        },  # fmt: skip
    )
    assert resp.status_code == 422 and resp.json()["error"]["code"] == "ADDRESS_OUTSIDE_CITY"


def test_login_and_generic_failure_messages(client: TestClient) -> None:
    signup(client, email="login@example.com")
    ok = client.post("/api/auth/login", json={"email": "LOGIN@example.com", "password": DEFAULT_PASSWORD})
    assert ok.status_code == 200 and ok.headers["cache-control"] == "no-store"
    wrong_pw = client.post("/api/auth/login", json={"email": "login@example.com", "password": "nope-nope"})
    no_user = client.post("/api/auth/login", json={"email": "ghost@example.com", "password": "nope-nope"})
    assert wrong_pw.status_code == no_user.status_code == 401
    assert wrong_pw.json() == no_user.json()  # no account enumeration through login


def test_secrets_are_never_stored_in_plain_text(client: TestClient, db: Session) -> None:
    token = signup(client, email="hash@example.com")["token"]
    user = db.scalar(select(User).where(User.email == "hash@example.com"))
    assert user.password_hash.startswith("$argon2id$")
    stored = db.scalars(select(AuthToken.token_hash).where(AuthToken.user_id == user.id)).all()
    assert token not in stored and all(len(h) == 64 for h in stored)


def test_logout_revokes_only_that_token(client: TestClient) -> None:
    first = signup(client, email="multi@example.com")["token"]
    second = client.post(
        "/api/auth/login", json={"email": "multi@example.com", "password": DEFAULT_PASSWORD}
    ).json()["token"]
    assert client.post("/api/auth/logout", headers=auth(first)).status_code == 204
    assert client.get("/api/me", headers=auth(first)).status_code == 401
    assert client.get("/api/me", headers=auth(second)).status_code == 200


def test_logout_all_revokes_every_session(client: TestClient) -> None:
    first = signup(client, email="all@example.com")["token"]
    second = client.post(
        "/api/auth/login", json={"email": "all@example.com", "password": DEFAULT_PASSWORD}
    ).json()["token"]
    assert client.post("/api/auth/logout?all=true", headers=auth(second)).status_code == 204
    for token in (first, second):
        assert client.get("/api/me", headers=auth(token)).status_code == 401


def test_expired_token_is_rejected(client: TestClient, db: Session) -> None:
    token = signup(client, email="exp@example.com")["token"]
    db.execute(
        text("UPDATE auth_tokens SET created_at = :c, expires_at = :e"),
        {"c": datetime.now(UTC) - timedelta(days=9), "e": datetime.now(UTC) - timedelta(seconds=1)},
    )
    db.commit()
    assert client.get("/api/me", headers=auth(token)).status_code == 401


def test_malformed_or_missing_credentials(client: TestClient) -> None:
    token = signup(client, email="fmt@example.com")["token"]
    cases = [{}, {"Authorization": token}, {"Authorization": "Basic " + token},
             {"Authorization": "Bearer "}, {"Authorization": "Bearer tg_forged"}]  # fmt: skip
    for headers in cases:
        resp = client.get("/api/me", headers=headers)
        assert resp.status_code == 401, headers
        assert resp.headers["www-authenticate"] == "Bearer"
    assert client.get("/api/me", headers={"Authorization": f"bearer {token}"}).status_code == 200


def test_login_rate_limit(client: TestClient, app) -> None:  # type: ignore[no-untyped-def]
    app.state.settings.auth_rate_limit_per_minute = 3
    try:
        codes = [
            client.post(
                "/api/auth/login", json={"email": "rl@example.com", "password": "whatever1"}
            ).status_code
            for _ in range(4)
        ]
    finally:
        app.state.settings.auth_rate_limit_per_minute = 1000
    assert codes == [401, 401, 401, 429]
