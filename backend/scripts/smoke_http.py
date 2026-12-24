"""End-to-end HTTP smoke test of Phases 1–2 on a real database (local Postgres or Neon).

    DATABASE_URL=postgresql://localhost/twiggy_dev uv run python -m scripts.smoke_http   # local
    ALLOW_REMOTE_DATABASE=true uv run python -m scripts.smoke_http   # Neon, from .env: a deliberate choice

Outside production the app refuses a remote database unless ALLOW_REMOTE_DATABASE=true
(app/core/dbguard.py), so a Neon run is always an explicit decision.

Safety:
- Creates its own temporary users (eval tokens, plus one sign-up with a random @example.com email) and
  never writes to any other row. The catalogue is only read.
- At the end, even after a failure, it deletes exactly the user ids it created (cascading to their
  tokens, carts, confirmations and orders) and then verifies that no row for those ids remains.
- Prints no credentials or tokens.
"""

import argparse
import os
import secrets
import statistics
import sys
import time
import uuid
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import create_engine, text

from app.core.config import get_settings, to_sqlalchemy_url
from app.core.dbguard import check_database_target
from app.main import create_app

GATE = "OVER_BUDGET_CONFIRMATION_REQUIRED"
SIM_SPEED = 10.0  # 1 real second = 10 simulated seconds: accepted after 6 s, preparing after 12 s
USER_TABLES = (
    "users",
    "user_profiles",
    "addresses",
    "auth_tokens",
    "carts",
    "cart_idempotency",
    "checkout_previews",
    "orders",
)

checks: list[tuple[str, bool, str]] = []
latency: dict[str, list[float]] = defaultdict(list)
created: list[uuid.UUID] = []


def check(name: str, ok: bool, detail: str = "") -> bool:
    checks.append((name, bool(ok), detail))
    print(f"{'PASS' if ok else 'FAIL'}  {name}{'  — ' + detail if detail and not ok else ''}")
    return bool(ok)


class Api:
    def __init__(self, client: TestClient) -> None:
        self.c = client

    def call(self, label: str, method: str, path: str, token: str | None = None, **kw: Any) -> Any:
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        t = time.perf_counter()
        r = self.c.request(method, path, headers=headers, **kw)
        latency[label].append((time.perf_counter() - t) * 1000)
        return r

    def user(self, **profile: Any) -> str:
        r = self.call("eval token", "POST", "/api/eval/token", json=profile)
        assert r.status_code == 200, r.text
        token = r.json()["token"]
        created.append(uuid.UUID(self.call("GET /api/me", "GET", "/api/me", token).json()["id"]))
        return token


def code(r: Any) -> str | None:
    try:
        return r.json()["error"]["code"]
    except Exception:  # noqa: BLE001
        return None


def run(api: Api) -> None:
    # ---- users and profile
    a = api.user(diet="veg", allergens=["groundnut"], city="Bangalore", budget=500)
    me = api.call("GET /api/me", "GET", "/api/me", a).json()
    check(
        "fresh eval user with a normalised profile",
        me["is_eval"]
        and me["profile"]["diet"] == "veg"
        and "peanut" in me["profile"]["allergens"]
        and me["default_address"]["city"] == "Bengaluru"
        and me["profile"]["default_budget"] == 500,
    )
    email = f"smoke-{secrets.token_hex(6)}@example.com"  # RFC 2606 reserved domain: never delivered
    r = api.call(
        "sign-up",
        "POST",
        "/api/auth/signup",
        json={
            "email": email,
            "password": secrets.token_urlsafe(18),
            "diet": "veg",
            "default_budget": 500,
            "address": {"label": "Home", "line1": "1 Smoke Test Road", "city": "Bengaluru"},
        },
    )
    session = r.json().get("token") if r.status_code in (200, 201) else None
    if session:
        created.append(uuid.UUID(api.call("GET /api/me", "GET", "/api/me", session).json()["id"]))
    check("password sign-up", session is not None, f"HTTP {r.status_code}")

    # ---- discovery
    r = api.call("search", "POST", "/api/catalogue/search", a, json={"query": "dosa"})
    dishes = r.json().get("dishes", []) if r.status_code == 200 else []
    check(
        "search returns safe dishes",
        r.status_code == 200
        and dishes
        and all(d["veg_type"] == "veg" and "peanut" not in d["allergens"] for d in dishes),
    )
    r = api.call("menu", "GET", "/api/restaurants/R001/menu", a)
    ids = {d["id"] for d in r.json().get("dishes", [])}
    check(
        "menu hides unsafe dishes",
        r.status_code == 200 and "D0001" in ids and "D0002" not in ids and "D0010" not in ids,
    )

    # ---- cart
    r = api.call("cart add", "POST", "/api/cart/items", a, json={"dish_id": "D0001", "quantity": 1})
    check("add to cart", r.status_code == 200 and r.json()["items"][0]["quantity"] == 1)
    r = api.call("cart change", "PATCH", "/api/cart/items/D0001", a, json={"quantity": 2})
    check("change quantity", r.status_code == 200 and r.json()["items"][0]["quantity"] == 2)
    r = api.call("cart replace", "POST", "/api/cart/items/D0001/replace", a, json={"strategy": "less_spicy"})
    items = r.json().get("items", []) if r.status_code == 200 else []
    check(
        "replace with a less spicy dish",
        len(items) == 1
        and items[0]["dish"]["id"] != "D0001"
        and items[0]["dish"]["spice_level"] < 4
        and items[0]["quantity"] == 2,
        f"HTTP {r.status_code}",
    )
    api.call("cart clear", "DELETE", "/api/cart", a)

    # ---- guardrail rejections
    r = api.call("cart add (rejected)", "POST", "/api/cart/items", a, json={"dish_id": "D0002"})
    check("diet rejection (non-veg for a veg user)", r.status_code == 422 and code(r) == "DIET_CONFLICT")
    r = api.call("cart add (rejected)", "POST", "/api/cart/items", a, json={"dish_id": "D0010"})
    check("allergen rejection (peanut)", r.status_code == 422 and code(r) == "ALLERGEN_CONFLICT")
    r = api.call(
        "cart add (rejected)",
        "POST",
        "/api/cart/items",
        a,
        json={"dish_id": "D0001", "constraints": {"max_total": 300}},
    )
    check("stated spending limit rejection", r.status_code == 422 and code(r) == "SPENDING_LIMIT_EXCEEDED")
    api.call("cart constraints reset", "DELETE", "/api/cart/constraints?limit=max_spice", a)

    # ---- checkout: budget gate, invalid and stale confirmations
    api.call("cart add", "POST", "/api/cart/items", a, json={"dish_id": "D0001", "quantity": 2})  # ₹686
    r = api.call("preview", "POST", "/api/checkout/preview", a)
    p = r.json()
    check(
        "preview: itemised summary with a confirmation id",
        r.status_code == 200
        and p["confirmation_id"].startswith("cnf_")
        and p["total"] == 686
        and p["expires_in_seconds"] == 600
        and p["delivery_address"]["city"] == "Bengaluru",
    )
    check(
        "preview flags the default-budget gate",
        [x["code"] for x in p["approvals_required"]] == ["OVER_BUDGET_CONFIRMATION_REQUIRED"],
    )
    r = api.call(
        "place (refused)", "POST", "/api/checkout/place", a, json={"confirmation_id": p["confirmation_id"]}
    )
    check(
        "over budget: refused until approved",
        r.status_code == 409 and code(r) == "OVER_BUDGET_CONFIRMATION_REQUIRED",
    )
    r = api.call(
        "place (refused)",
        "POST",
        "/api/checkout/place",
        a,
        json={"confirmation_id": p["confirmation_id"], "acknowledge": [GATE]},
    )
    check("a gate code is not an approval", r.status_code == 422 and code(r) == "INVALID_ACKNOWLEDGEMENT")
    r = api.call("place (refused)", "POST", "/api/checkout/place", a, json={})
    check("missing confirmation rejected", r.status_code == 422 and code(r) == "CONFIRMATION_REQUIRED")
    r = api.call(
        "place (refused)",
        "POST",
        "/api/checkout/place",
        a,
        json={"confirmation_id": "cnf_" + secrets.token_urlsafe(24)},
    )
    check("invented confirmation rejected", r.status_code == 404 and code(r) == "CONFIRMATION_NOT_FOUND")
    r = api.call(
        "place (refused)",
        "POST",
        "/api/checkout/place",
        a,
        json={"confirmation_id": p["confirmation_id"], "approved": True},
    )
    check("an 'approved' flag is rejected", r.status_code == 422)
    api.call("cart change", "PATCH", "/api/cart/items/D0001", a, json={"quantity": 1})  # ₹343, within budget
    r = api.call(
        "place (refused)", "POST", "/api/checkout/place", a, json={"confirmation_id": p["confirmation_id"]}
    )
    check(
        "stale confirmation rejected after a cart change",
        r.status_code == 409 and code(r) == "CONFIRMATION_STALE",
    )

    # ---- placement and duplicates
    cid = api.call("preview", "POST", "/api/checkout/preview", a).json()["confirmation_id"]
    r = api.call("place", "POST", "/api/checkout/place", a, json={"confirmation_id": cid})
    order = r.json()
    check("order placed", r.status_code == 200 and order["status"] == "PLACED" and order["total"] == 343)
    cart = api.call("GET /api/cart", "GET", "/api/cart", a).json()
    check("cart emptied by placement", cart["items"] == [])
    with ThreadPoolExecutor(6) as pool:
        replies = list(
            pool.map(
                lambda _: api.call(
                    "place (replay)", "POST", "/api/checkout/place", a, json={"confirmation_id": cid}
                ),
                range(6),
            )
        )
    check(
        "duplicate submissions return the same order",
        all(
            x.status_code == 200 and x.json()["order_id"] == order["order_id"] and x.json()["replayed"]
            for x in replies
        ),
    )
    history = api.call("history", "GET", "/api/orders", a).json()["orders"]
    check("exactly one order exists", [o["order_id"] for o in history] == [order["order_id"]])

    # ---- tracking and cancellation
    r = api.call("track", "GET", f"/api/orders/{order['order_id']}", a)
    check("track", r.status_code == 200 and r.json()["status"] in ("PLACED", "ACCEPTED"))
    r = api.call(
        "cancel", "POST", f"/api/orders/{order['order_id']}/cancel", a, json={"reason": "smoke test"}
    )
    check("cancel while PLACED/ACCEPTED", r.status_code == 200 and r.json()["status"] == "CANCELLED")
    r = api.call("cancel", "POST", f"/api/orders/{order['order_id']}/cancel", a)
    check("second cancel is idempotent", r.status_code == 200 and r.json()["status"] == "CANCELLED")

    api.call("cart add", "POST", "/api/cart/items", a, json={"dish_id": "D0001"})
    cid2 = api.call("preview", "POST", "/api/checkout/preview", a).json()["confirmation_id"]
    order2 = api.call("place", "POST", "/api/checkout/place", a, json={"confirmation_id": cid2}).json()
    time.sleep(13)  # at SIM_SPEED 10 the kitchen starts after 12 s
    hist = {o["order_id"]: o["status"] for o in api.call("history", "GET", "/api/orders", a).json()["orders"]}
    check(
        "history shows the live status without tracking",
        hist.get(order2["order_id"]) == "PREPARING",
        str(hist),
    )
    r = api.call("cancel (refused)", "POST", f"/api/orders/{order2['order_id']}/cancel", a)
    check("cancel refused once preparing", r.status_code == 409 and code(r) == "CANCEL_NOT_ALLOWED")
    tl = api.call("track", "GET", f"/api/orders/{order2['order_id']}", a).json()["timeline"]
    check("timeline", [t["status"] for t in tl if t["reached"]] == ["PLACED", "ACCEPTED", "PREPARING"])

    # ---- staged approval end to end (the server-side stage; not proof of human consent)
    c = api.user(diet="veg", city="Bengaluru", budget=500)
    api.call("cart add", "POST", "/api/cart/items", c, json={"dish_id": "D0001", "quantity": 2})
    cid3 = api.call("preview", "POST", "/api/checkout/preview", c).json()["confirmation_id"]
    need = api.call(
        "place (refused)", "POST", "/api/checkout/place", c, json={"confirmation_id": cid3}
    ).json()
    token = need["error"]["approvals_needed"][0]["acknowledge_token"]
    r = api.call(
        "place", "POST", "/api/checkout/place", c, json={"confirmation_id": cid3, "acknowledge": [token]}
    )
    check(
        "over-budget order placed after the approval stage",
        r.status_code == 200 and r.json()["approvals"][0]["via"] == "agent_acknowledgement",
    )

    # ---- cross-user isolation
    b = api.user(diet="nonveg", city="Mumbai", budget=800)
    check(
        "another user cannot read the order",
        api.call("track", "GET", f"/api/orders/{order['order_id']}", b).status_code == 404,
    )
    check(
        "another user cannot cancel the order",
        api.call("cancel (refused)", "POST", f"/api/orders/{order2['order_id']}/cancel", b).status_code
        == 404,
    )
    r = api.call("place (refused)", "POST", "/api/checkout/place", b, json={"confirmation_id": cid})
    check("another user cannot replay the confirmation", r.status_code == 404)
    check(
        "another user's history is empty", api.call("history", "GET", "/api/orders", b).json()["orders"] == []
    )
    r = api.call("cart add (rejected)", "POST", "/api/cart/items", b, json={"dish_id": "D0001"})
    check("out-of-city dish rejected", r.status_code == 422 and code(r) == "OUT_OF_DELIVERY_AREA")


def cleanup(engine: Any) -> list[str]:
    """Delete exactly the users this run created; return any rows that are left."""
    if not created:
        return []
    with engine.begin() as conn:
        deleted = conn.execute(text("DELETE FROM users WHERE id = ANY(:ids)"), {"ids": created}).rowcount
    print(f"cleanup: deleted {deleted} of {len(created)} temporary users (cascading to their data)")
    left = []
    with engine.connect() as conn:
        for t in USER_TABLES:
            col = "id" if t == "users" else "user_id"
            sql = f"SELECT count(*) FROM {t} WHERE {col} = ANY(:ids)"  # noqa: S608 - fixed table names
            n = conn.execute(text(sql), {"ids": created}).scalar()
            if n:
                left.append(f"{t}: {n}")
    return left


def main() -> int:
    argparse.ArgumentParser(description=__doc__.split("\n")[0]).parse_args()  # --help must not start a run
    settings = get_settings().model_copy(update={"sim_speed": SIM_SPEED})
    # Every address is checked before the first connection, which the timing below makes. The runtime role
    # cannot delete users (deploy/app_role_grants.sql), so when the app runs as that role,
    # SMOKE_CLEANUP_DATABASE_URL names an owner connection for the cleanup.
    owner_url = os.environ.get("SMOKE_CLEANUP_DATABASE_URL")
    check_database_target(settings)
    if owner_url:
        check_database_target(settings.model_copy(update={"database_url": SecretStr(owner_url)}))
    engine = create_engine(settings.sqlalchemy_url, connect_args={"prepare_threshold": None})
    with engine.connect() as conn:
        rtt = []
        for _ in range(10):
            t = time.perf_counter()
            conn.execute(text("SELECT 1"))
            rtt.append((time.perf_counter() - t) * 1000)
    left: list[str] = []
    try:
        with TestClient(create_app(settings)) as client:
            run(Api(client))
    except Exception as exc:  # noqa: BLE001
        check("run completed", False, f"{type(exc).__name__}: {exc}")
    finally:
        cleanup_engine = (
            create_engine(to_sqlalchemy_url(owner_url), connect_args={"prepare_threshold": None})
            if owner_url
            else engine
        )
        left = cleanup(cleanup_engine)
        check("cleanup left nothing behind", not left, "; ".join(left))
    print(f"\nDB round trip (SELECT 1, pooled): p50 {statistics.median(rtt):.0f} ms")
    print(f"{'request':32} {'n':>3} {'p50 ms':>8} {'max ms':>8}")
    for label, xs in sorted(latency.items(), key=lambda kv: -statistics.median(kv[1])):
        print(f"{label:32} {len(xs):3} {statistics.median(xs):8.0f} {max(xs):8.0f}")
    failed = [n for n, ok, _ in checks if not ok]
    print(f"\n{len(checks) - len(failed)}/{len(checks)} checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
