"""The visitor's address in log-ins and sign-ups through the web app's server (app/core/visitor.py)."""

import time
from collections.abc import Callable, Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.core.config import Settings
from app.core.deploy import production_problems
from app.core.visitor import HEADER, address_group, signature
from app.main import create_app
from tests.conftest import signup
from tests.test_deploy import prod

SECRET = "k" * 32
WEB = "198.51.100.200"  # the web app's server, as Railway's edge reports it
LOGIN = "/api/auth/login"


def signed(
    address: str, *, secret: str = SECRET, method: str = "POST", path: str = LOGIN, age: int = 0
) -> str:
    seconds = str(int(time.time()) - age)
    return f"v1;{seconds};{address};{signature(secret, seconds, method, path, address)}"


def test_the_signature_is_the_one_the_web_app_makes() -> None:
    # The same example as in frontend/src/server/server.test.ts.
    assert signature(SECRET, "1800000000", "POST", LOGIN, "203.0.113.7") == (
        "2ecdfa93a37774bc993680710b12ef5bf8c6086fc8d946120febacb80ad09d37"
    )


@pytest.fixture
def make(settings: Settings, engine: Any) -> Iterator[Callable[..., TestClient]]:
    opened: list[TestClient] = []

    def build(**overrides: Any) -> TestClient:
        values = {
            "railway_public_domain": "twiggy.up.railway.app",
            "auth_rate_limit_per_minute": 3,
            "eval_token_rate_limit_per_minute": 2,
            "web_proxy_secret": Settings(
                _env_file=None, database_url="postgresql://localhost/x", web_proxy_secret=SECRET
            ).web_proxy_secret,
        }
        app = create_app(settings.model_copy(update={**values, **overrides}))
        c = TestClient(app, base_url="https://twiggy.up.railway.app")
        c.__enter__()
        opened.append(c)
        return c

    yield build
    for c in opened:
        c.__exit__(None, None, None)
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE users CASCADE"))


def login(c: TestClient, caller: str = WEB, visitor: str | list[str] | None = None, **more: str) -> int:
    sent = [visitor] if isinstance(visitor, str) else visitor or []
    headers = [("X-Real-IP", caller), *((HEADER, v) for v in sent), *more.items()]
    return c.post(
        LOGIN, json={"email": "nobody@example.com", "password": "whatever1"}, headers=headers
    ).status_code


def test_each_visitor_of_the_web_app_has_an_own_limit(make: Callable[..., TestClient]) -> None:
    c = make()
    assert [login(c, visitor=signed("203.0.113.1")) for _ in range(5)] == [401, 401, 401, 429, 429]
    assert [login(c, visitor=signed("203.0.113.2")) for _ in range(4)] == [401, 401, 401, 429]
    # Used up through the web app, used up directly too: one address, one limit.
    assert login(c, caller="203.0.113.1") == 429
    # And nobody spent what belongs to the web app's own server.
    assert login(c) == 401


def test_log_in_and_sign_up_count_together_and_each_needs_its_own_signature(
    make: Callable[..., TestClient],
) -> None:
    c = make()
    who = "203.0.113.3"

    def join(n: int, header: str) -> int:
        body = {
            "email": f"v{n}@example.com",
            "password": "correct-horse-battery",
            "diet": "veg",
            "address": {"label": "Home", "line1": "1 Test Road", "city": "Pune"},
        }
        return c.post("/api/auth/signup", json=body, headers={"X-Real-IP": WEB, HEADER: header}).status_code

    assert join(1, signed(who, path="/api/auth/signup")) == 201
    assert join(2, signed(who, path="/api/auth/signup")) == 201
    assert login(c, visitor=signed(who)) == 401
    assert login(c, visitor=signed(who)) == 429
    # A signature for a log-in is worth nothing for a sign-up: this one counts for the caller.
    assert join(3, signed(who)) == 201


@pytest.mark.parametrize(
    "header",
    [
        lambda ip: signed(ip, secret="x" * 32),
        lambda ip: signed(ip, age=61),
        lambda ip: signed(ip, age=-90),
        lambda ip: signed(ip, path="/api/auth/signup"),
        lambda ip: signed(ip, method="GET"),
        lambda ip: signed("203.0.113.99").replace("203.0.113.99", ip),
        lambda ip: [signed(ip), signed(ip)],
        lambda ip: signed(ip) + " ",
        lambda ip: signed(ip) + "0",
        lambda ip: signed(ip).upper(),
        lambda ip: signed(f"{ip}.1"),
        lambda ip: signed("::::"),
        lambda ip: f"v1;{int(time.time())};{ip};",
        lambda ip: f"v2{signed(ip)[2:]}",
        lambda ip: ip,
        lambda ip: "",
        lambda ip: "v1;" + "9" * 5000 + f";{ip};" + "0" * 64,
    ],
    ids=["other secret", "old", "from the future", "other path", "other method", "address changed",
         "sent twice", "space", "longer", "capitals", "not an address", "colons only", "no signature",
         "other version", "bare address", "empty", "huge"],
)  # fmt: skip
def test_an_invalid_header_never_opens_another_limit(
    make: Callable[..., TestClient], header: Callable[[str], str | list[str]]
) -> None:
    c = make()
    attacker = "192.0.2.66"
    codes = [login(c, caller=attacker, visitor=header(f"203.0.113.{n}")) for n in range(10, 15)]
    assert codes == [401, 401, 401, 429, 429]
    assert login(c, caller="192.0.2.67") == 401  # and it takes nothing from others


def test_forwarding_headers_and_no_header_count_for_the_caller(make: Callable[..., TestClient]) -> None:
    c = make()
    codes = [
        login(c, caller="192.0.2.70", **{"X-Forwarded-For": f"203.0.113.{n}", "X-Client-IP": f"203.0.113.{n}",
                                         "Forwarded": f"for=203.0.113.{n}"})
        for n in range(5)
    ]  # fmt: skip
    assert codes == [401, 401, 401, 429, 429]


@pytest.mark.parametrize("secret", [None, "", "k" * 31])
def test_without_a_proper_secret_no_signature_counts(
    make: Callable[..., TestClient], secret: str | None
) -> None:
    value = Settings(_env_file=None, database_url="postgresql://localhost/x", web_proxy_secret=secret)
    c = make(web_proxy_secret=value.web_proxy_secret)
    # An empty secret must not mean "signed with nothing".
    codes = [login(c, visitor=signed(f"203.0.113.{n}", secret=secret or "")) for n in range(5)]
    assert codes == [401, 401, 401, 429, 429]


def test_the_header_means_nothing_to_the_graders_endpoint_or_to_mcp(make: Callable[..., TestClient]) -> None:
    c = make()

    def mint(n: int) -> int:
        header = signed(f"203.0.113.{n}", path="/api/eval/token")
        sent = {"X-Real-IP": "192.0.2.80", HEADER: header}
        return c.post("/api/eval/token", json={"city": "Pune"}, headers=sent).status_code

    assert [mint(n) for n in range(4)] == [200, 200, 429, 429]
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    sent = {HEADER: signed("203.0.113.1", path="/mcp"), "Accept": "application/json, text/event-stream"}
    assert c.post("/mcp", json=body, headers=sent).status_code == 401  # it signs nobody in


def test_the_header_signs_nobody_in_and_a_session_works_as_before(make: Callable[..., TestClient]) -> None:
    c = make()
    assert (
        c.get("/api/me", headers={HEADER: signed("203.0.113.1", method="GET", path="/api/me")}).status_code
        == 401
    )
    token = signup(c, email="visitor@example.com")["token"]
    me = c.get("/api/me", headers={"Authorization": f"Bearer {token}"})
    assert me.json()["email"] == "visitor@example.com"
    # Somebody who used up the limit still goes on with the session they have.
    assert c.post("/api/auth/logout", headers={"Authorization": f"Bearer {token}"}).status_code == 204
    assert c.get("/api/me", headers={"Authorization": f"Bearer {token}"}).status_code == 401


def test_a_refused_header_is_logged_without_its_content(
    make: Callable[..., TestClient], caplog: pytest.LogCaptureFixture
) -> None:
    c = make()
    login(c, visitor=signed("203.0.113.1", secret="x" * 32))
    said = [r.getMessage() for r in caplog.records if HEADER in r.getMessage()]
    assert len(said) == 1 and "signature" in said[0]
    assert "203.0.113" not in said[0] and SECRET not in caplog.text


def test_ipv6_counts_by_network_and_mapped_ipv4_as_ipv4(make: Callable[..., TestClient]) -> None:
    assert address_group("2001:db8:1:2::1") == address_group("2001:DB8:1:2:ffff::9") == "2001:db8:1:2::/64"
    assert address_group("2001:db8:1:3::1") != address_group("2001:db8:1:2::1")
    assert address_group("::ffff:203.0.113.7") == address_group("203.0.113.7") == "203.0.113.7"
    assert address_group("testclient") == "testclient"
    c = make()
    codes = [login(c, visitor=signed(f"2001:db8:1:2::{n}")) for n in range(1, 6)]
    assert codes == [401, 401, 401, 429, 429]
    assert login(c, visitor=signed("2001:db8:1:3::1")) == 401


def test_production_refuses_a_short_secret_without_echoing_it() -> None:
    short = "too-short-to-be-safe"
    problems = production_problems(prod(web_proxy_secret=short))
    assert len(problems) == 1 and "WEB_PROXY_SECRET" in problems[0] and short not in problems[0]
    assert production_problems(prod(web_proxy_secret=SECRET)) == []
    assert production_problems(prod()) == []  # the API without a web app
    assert SECRET not in repr(prod(web_proxy_secret=SECRET))
