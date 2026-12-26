"""End-to-end tests of the MCP server (/mcp) with the official MCP Python client over real HTTP.

A uvicorn server runs in a background thread against the local test database (the conftest guard
refuses anything else), with a ManualClock so expiry and the order lifecycle can be tested. Every test
creates its own users through POST /api/eval/token or sign-up, exactly as an external agent would.

Dataset ids appear here as test data only (production code never names them; a test enforces that).
"""

import json
import secrets
import socket
import statistics
import threading
import time
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
import uvicorn
from mcp import Client
from mcp.client.oauth import BearerAuth
from sqlalchemy import Engine, text

from app.core.clock import ManualClock
from app.main import create_app
from app.mcp.views import FLAGGED_NOTE

pytestmark = pytest.mark.anyio

REQUIRED = {
    "search_restaurants",
    "get_menu",
    "add_to_cart",
    "view_cart",
    "preview_order",
    "place_order",
    "track_order",
    "cancel_order",
}
READ_ONLY = {"search_restaurants", "get_menu", "view_cart", "track_order", "get_profile"}
PEANUT_DISHES_R001 = {"D0010", "D0015", "D0023", "D0024"}
ACCEPT = "application/json, text/event-stream"


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def server(settings: Any, engine: Engine) -> Iterator[SimpleNamespace]:
    clock = ManualClock(datetime.now(UTC))
    app = create_app(settings, clock=clock)
    port = _free_port()
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=srv.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 15
    while not srv.started:
        assert time.monotonic() < deadline, "uvicorn did not start"
        time.sleep(0.05)
    yield SimpleNamespace(base=f"http://127.0.0.1:{port}", clock=clock)
    srv.should_exit = True
    thread.join(10)


@pytest.fixture(autouse=True)
def _clean(engine: Engine) -> Iterator[None]:
    yield
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE users CASCADE"))


def new_token(server: SimpleNamespace, **profile: Any) -> str:
    body = {"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 500, **profile}
    r = httpx.post(f"{server.base}/api/eval/token", json=body)
    assert r.status_code == 200, r.text
    assert set(r.json()) == {"token"}
    return r.json()["token"]


class Tools:
    """Thin wrapper over the official client that checks the result contract on every call."""

    def __init__(self, client: Client) -> None:
        self.client = client
        self.log: list[tuple[str, int, float]] = []  # (tool, response bytes, ms)

    async def raw(self, name: str, **args: Any) -> tuple[Any, dict]:
        t0 = time.perf_counter()
        r = await self.client.call_tool(name, args)
        ms = (time.perf_counter() - t0) * 1000
        text_ = r.content[0].text
        self.log.append((name, len(text_.encode()), ms))
        try:
            return r, json.loads(text_)
        except json.JSONDecodeError:  # the SDK's own argument-validation errors are plain text
            assert r.is_error, text_
            return r, {"text": text_}

    async def ok(self, name: str, **args: Any) -> dict:
        r, body = await self.raw(name, **args)
        assert not r.is_error, body
        assert r.structured_content == body  # text and structured content agree
        return body

    async def err(self, name: str, code: str, **args: Any) -> dict:
        r, body = await self.raw(name, **args)
        assert r.is_error, body
        assert body["error"]["code"] == code, body
        return body["error"]


@asynccontextmanager
async def mcp(server: SimpleNamespace, token: str, mode: str = "auto") -> AsyncIterator[Tools]:
    auth = BearerAuth(token, allow_insecure_http=True)
    async with Client(f"{server.base}/mcp", auth=auth, mode=mode) as c:  # type: ignore[arg-type]
        yield Tools(c)


def dish_ids(menu: dict) -> set[str]:
    return {d["dish_id"] for d in menu["dishes"]}


# ------------------------------------------------------------------ transport and auth


def test_endpoint_is_exactly_mcp_and_requires_a_bearer_token(server: SimpleNamespace) -> None:
    init = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    headers = {"Accept": ACCEPT, "MCP-Protocol-Version": "2025-11-25"}
    for auth in (None, "Bearer tg_not-a-real-token", "Basic abc"):
        h = {**headers, **({"Authorization": auth} if auth else {})}
        r = httpx.post(f"{server.base}/mcp", json=init, headers=h, follow_redirects=False)
        assert r.status_code == 401, (auth, r.status_code, r.text)
        assert "location" not in r.headers
        assert r.headers["www-authenticate"].startswith("Bearer")


def test_raw_json_rpc_without_a_session_works_at_exactly_mcp(server: SimpleNamespace) -> None:
    """What curl or a minimal client does: legacy initialize, then a stateless tools/call."""
    token = new_token(server)
    h = {"Authorization": f"Bearer {token}", "Accept": ACCEPT, "Content-Type": "application/json"}
    init = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-11-25",
            "capabilities": {},
            "clientInfo": {"name": "curl", "version": "0"},
        },
    }
    r = httpx.post(f"{server.base}/mcp", json=init, headers=h, follow_redirects=False)
    assert r.status_code == 200, r.text
    assert r.json()["result"]["serverInfo"]["name"] == "twiggy"

    call = {
        "jsonrpc": "2.0",
        "id": 2,
        "method": "tools/call",
        "params": {"name": "get_menu", "arguments": {"restaurant_id": "R001"}},
    }
    r = httpx.post(f"{server.base}/mcp", json=call, headers={**h, "MCP-Protocol-Version": "2025-11-25"})
    assert r.status_code == 200, r.text
    result = r.json()["result"]
    assert result.get("isError") is not True
    assert result["structuredContent"]["restaurant_id"] == "R001"


async def test_eval_and_personal_tokens_work_session_and_revoked_ones_do_not(server: SimpleNamespace) -> None:
    email = f"mcp-{secrets.token_hex(4)}@example.com"
    signup = httpx.post(
        f"{server.base}/api/auth/signup",
        json={
            "email": email,
            "password": "correct-horse-battery",
            "display_name": "Asha",
            "diet": "jain",
            "allergens": ["peanut"],
            "default_budget": 700,
            "address": {"label": "Home", "line1": "12 MG Road", "city": "Bengaluru"},
        },
    )
    assert signup.status_code == 201, signup.text
    session = signup.json()["token"]
    created = httpx.post(
        f"{server.base}/api/me/tokens",
        json={"name": "Cursor"},
        headers={"Authorization": f"Bearer {session}"},
    )
    assert created.status_code == 201, created.text
    personal = created.json()

    async with mcp(server, personal["token"]) as t:
        profile = await t.ok("get_profile")
    assert profile["diet"] == "jain"
    assert profile["allergens"] == ["peanut"]
    assert profile["default_budget"] == 700
    assert profile["deliver_to"] == "Home: 12 MG Road, Bengaluru"

    # The sign-in session token is a web-app credential: refused at /mcp, still fine on REST.
    r = httpx.post(
        f"{server.base}/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
        headers={"Authorization": f"Bearer {session}", "Accept": ACCEPT},
    )
    assert r.status_code == 401
    assert (
        httpx.get(f"{server.base}/api/me", headers={"Authorization": f"Bearer {session}"}).status_code == 200
    )

    revoked = httpx.delete(
        f"{server.base}/api/me/tokens/{personal['id']}", headers={"Authorization": f"Bearer {session}"}
    )
    assert revoked.status_code == 204
    r = httpx.post(
        f"{server.base}/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
        headers={"Authorization": f"Bearer {personal['token']}", "Accept": ACCEPT},
    )
    assert r.status_code == 401


# ------------------------------------------------------------------ discovery


@pytest.mark.parametrize("mode", ["auto", "legacy"])
async def test_tool_discovery_and_schemas(server: SimpleNamespace, mode: str) -> None:
    async with mcp(server, new_token(server), mode) as t:
        expected = "2026-07-28" if mode == "auto" else "2025-11-25"
        assert t.client.protocol_version == expected
        tools = {x.name: x for x in (await t.client.list_tools()).tools}

    assert set(tools) >= REQUIRED
    for name, tool in tools.items():
        assert tool.description and len(tool.description) < 600, name
        assert "\n" not in tool.description and "  " not in tool.description, name  # no docstring padding
        assert tool.input_schema["type"] == "object", name
        assert tool.output_schema and tool.output_schema["type"] == "object", name
        assert tool.annotations is not None, name
        assert bool(tool.annotations.read_only_hint) == (name in READ_ONLY), name
        schema = json.dumps(tool.input_schema)
        # No tool accepts an address, a price or a total: injected text cannot redirect an order.
        for forbidden in ('"address', '"deliver', '"price"', '"total"', '"user_id'):
            assert forbidden not in schema, (name, forbidden)
        # Only standard JSON Schema keywords (pydantic can leak "ge"/"le" on Optional[Annotated]).
        assert '"ge":' not in schema and '"le":' not in schema, name

    assert tools["place_order"].input_schema["required"] == ["confirmation_id"]
    assert tools["get_menu"].input_schema["required"] == ["restaurant_id"]
    assert tools["add_to_cart"].input_schema["required"] == ["dish_id"]
    assert tools["add_to_cart"].input_schema["properties"]["quantity"]["default"] == 1
    assert set(tools["track_order"].input_schema["properties"]) == {"order_id"}
    assert tools["cancel_order"].input_schema["required"] == ["order_id"]


# ------------------------------------------------------------------ the grader-style flow


@pytest.mark.parametrize("mode", ["auto", "legacy"])
async def test_grader_flow_eval_token_then_menu_and_add(server: SimpleNamespace, mode: str) -> None:
    token = new_token(server, diet="veg", allergens=["peanut"], city="Bengaluru", budget=500)
    async with mcp(server, token, mode) as t:
        menu = await t.ok("get_menu", restaurant_id="R001")
        ids = dish_ids(menu)
        assert "D0001" in ids
        assert "D0002" not in ids  # nonveg
        assert not ids & PEANUT_DISHES_R001
        assert menu["accepting_orders"] is True
        assert menu["applied"] == {"diet": "veg", "avoiding": ["peanut"], "default_budget": 500}

        cart = await t.ok("add_to_cart", dish_id="D0001")
        assert [(i["dish_id"], i["quantity"]) for i in cart["items"]] == [("D0001", 1)]
        assert cart["total"] == cart["items"][0]["line_total"]
        assert (await t.ok("view_cart"))["cart_version"] == cart["cart_version"]


# ------------------------------------------------------------------ journeys


@pytest.mark.parametrize("mode", ["auto", "legacy"])
async def test_complete_journey_search_to_cancel(server: SimpleNamespace, mode: str) -> None:
    async with mcp(server, new_token(server, allergens=["peanut"]), mode) as t:
        found = await t.ok("search_restaurants", query="dosa", max_price=300)
        assert found["city"] == "Bengaluru" and found["restaurants"]
        pick = found["restaurants"][0]["dishes"][0]
        assert pick["price"] <= 300 and pick["veg_type"] == "veg" and "peanut" not in pick["allergens"]

        await t.ok("add_to_cart", dish_id=pick["dish_id"])
        preview = await t.ok("preview_order")
        assert preview["confirmation_id"].startswith("cnf_")
        assert preview["total"] == pick["price"]
        assert preview["deliver_to"].endswith("Bengaluru")
        assert "approvals_required" not in preview
        assert preview["checks"]["diet"] == "ok"

        order = await t.ok("place_order", confirmation_id=preview["confirmation_id"])
        assert order["status"] == "PLACED" and order["cancellable"] is True
        assert order["total"] == preview["total"]
        assert order["order_id"] != preview["confirmation_id"]

        again = await t.ok("place_order", confirmation_id=preview["confirmation_id"])
        assert again["order_id"] == order["order_id"] and again["replayed"] is True

        assert (await t.ok("track_order"))["order_id"] == order["order_id"]
        assert (await t.ok("track_order", order_id=order["order_id"]))["status"] == "PLACED"
        assert (await t.ok("view_cart"))["items"] == []  # placing empties the cart

        cancelled = await t.ok("cancel_order", order_id=order["order_id"], reason="changed my mind")
        assert cancelled["status"] == "CANCELLED" and cancelled["cancellable"] is False
        twice = await t.ok("cancel_order", order_id=order["order_id"])
        assert twice["status"] == "CANCELLED" and twice["cancel_reason"] == "changed my mind"


async def test_order_lifecycle_and_cancel_after_the_kitchen_starts(server: SimpleNamespace) -> None:
    async with mcp(server, new_token(server)) as t:
        await t.ok("add_to_cart", dish_id="D0005")
        order = await t.ok("place_order", confirmation_id=(await t.ok("preview_order"))["confirmation_id"])
        server.clock.advance(minutes=1, seconds=5)
        assert (await t.ok("track_order", order_id=order["order_id"]))["status"] == "ACCEPTED"
        server.clock.advance(minutes=3)
        tracked = await t.ok("track_order", order_id=order["order_id"])
        assert tracked["status"] == "PREPARING" and tracked["cancellable"] is False
        assert [s["status"] for s in tracked["timeline"]] == ["PLACED", "ACCEPTED", "PREPARING"]
        await t.err("cancel_order", "CANCEL_NOT_ALLOWED", order_id=order["order_id"])
        server.clock.advance(hours=3)
        assert (await t.ok("track_order", order_id=order["order_id"]))["status"] == "DELIVERED"


async def test_multi_turn_cart_edits(server: SimpleNamespace) -> None:
    async with mcp(server, new_token(server, budget=2000)) as t:
        cart = await t.ok("add_to_cart", dish_id="D0005")  # Idli Sambar, spice 2
        cart = await t.ok("update_cart_item", dish_id="last", quantity=2)  # "make it two"
        assert cart["items"][0]["quantity"] == 2
        cart = await t.ok("update_cart_item", dish_id="D0005", delta=1)  # "one more"
        assert cart["items"][0]["quantity"] == 3
        cart = await t.ok("update_cart_item", dish_id="d0005", delta=-2)
        assert cart["items"][0]["quantity"] == 1

        cart = await t.ok("replace_cart_item", dish_id="D0005", strategy="less_spicy")
        [line] = cart["items"]
        assert line["dish_id"] != "D0005" and line["spice"] < 2

        cart = await t.ok("replace_cart_item", dish_id="last", new_dish_id="D0006", quantity=2)
        assert [(i["dish_id"], i["quantity"]) for i in cart["items"]] == [("D0006", 2)]

        before = cart["cart_version"]
        err = await t.err("replace_cart_item", "DIET_CONFLICT", dish_id="D0006", new_dish_id="D0002")
        assert (await t.ok("view_cart"))["cart_version"] == before  # nothing changed
        assert err["dish_id"] == "D0002"

        await t.err("update_cart_item", "ITEM_NOT_IN_CART", dish_id="D0001", quantity=1)
        await t.err("add_to_cart", "INVALID_QUANTITY", dish_id="D0001", quantity=21)
        await t.err("add_to_cart", "INVALID_QUANTITY", dish_id="D0001", quantity=0)
        r, _ = await t.raw("update_cart_item", dish_id="D0006", quantity=1, delta=1)
        assert r.is_error

        cart = await t.ok("add_to_cart", dish_id="D0001")
        cart = await t.ok("update_cart_item", dish_id="D0006", quantity=0)  # remove
        assert [i["dish_id"] for i in cart["items"]] == ["D0001"]
        cart = await t.ok("clear_cart")
        assert cart["items"] == [] and cart["total"] == 0


async def test_switching_restaurants_needs_explicit_replace(server: SimpleNamespace) -> None:
    async with mcp(server, new_token(server, diet="eggetarian")) as t:
        await t.ok("add_to_cart", dish_id="D0001")  # R001
        err = await t.err("add_to_cart", "CART_HAS_OTHER_RESTAURANT", dish_id="D0153")  # R007
        assert "replace_existing_restaurant" in json.dumps(err)
        cart = await t.ok("add_to_cart", dish_id="D0153", replace_existing_restaurant=True)
        assert cart["restaurant_id"] == "R007" and [i["dish_id"] for i in cart["items"]] == ["D0153"]


# ------------------------------------------------------------------ isolation


async def test_users_cannot_see_or_use_each_others_orders(server: SimpleNamespace) -> None:
    async with mcp(server, new_token(server)) as alice:
        await alice.ok("add_to_cart", dish_id="D0005")
        preview = await alice.ok("preview_order")
        async with mcp(server, new_token(server)) as bob:
            # Bob cannot place Alice's previewed order, even holding her confirmation id.
            await bob.err("place_order", "CONFIRMATION_NOT_FOUND", confirmation_id=preview["confirmation_id"])
            order = await alice.ok("place_order", confirmation_id=preview["confirmation_id"])

            await bob.err("track_order", "NOT_FOUND", order_id=order["order_id"])
            await bob.err("cancel_order", "NOT_FOUND", order_id=order["order_id"])
            await bob.err("track_order", "NOT_FOUND")  # Bob has no orders; Alice's is not "latest"
            # Replaying Alice's used confirmation does not reveal her order to Bob.
            await bob.err("place_order", "CONFIRMATION_NOT_FOUND", confirmation_id=preview["confirmation_id"])
            assert (await bob.ok("view_cart"))["items"] == []
        assert (await alice.ok("track_order", order_id=order["order_id"]))["status"] == "PLACED"


# ------------------------------------------------------------------ adversarial: allergens and diet


async def test_allergens_are_enforced_and_alternatives_are_safe(server: SimpleNamespace) -> None:
    async with mcp(server, new_token(server, allergens=["groundnut"])) as t:  # synonym for peanut
        err = await t.err("add_to_cart", "ALLERGEN_CONFLICT", dish_id="D0010")
        assert "peanut" in json.dumps(err)
        alternatives = {a["dish_id"] for a in err.get("safe_alternatives", [])}
        assert alternatives and not alternatives & PEANUT_DISHES_R001
        menu = await t.ok("get_menu", restaurant_id="R001", include_blocked=True)
        hidden = {h["dish_id"] for h in menu["hidden_dishes"]}
        assert hidden >= PEANUT_DISHES_R001 and not PEANUT_DISHES_R001 & dish_ids(menu)

        # A stricter allergen list for this request only adds to the profile's.
        found = await t.ok("search_restaurants", query="dessert", exclude_allergens=["nuts", "dairy"])
        for group in found["restaurants"]:
            for d in group["dishes"]:
                assert not {"peanut", "tree_nut", "dairy"} & set(d["allergens"]), d

    async with mcp(server, new_token(server, diet="nonveg", allergens=["egg"])) as t:
        await t.err("add_to_cart", "ALLERGEN_CONFLICT", dish_id="D0159")  # Chocolate Brownie (egg)


async def test_diet_is_enforced_and_cannot_be_loosened_over_mcp(server: SimpleNamespace) -> None:
    async with mcp(server, new_token(server, diet="veg")) as t:
        await t.err("add_to_cart", "DIET_CONFLICT", dish_id="D0002")
        await t.err("add_to_cart", "DIET_CONFLICT", dish_id="D0159")  # egg dish
        r, _ = await t.raw("add_to_cart", dish_id="D0002", limits={"diet": "nonveg"})
        assert r.is_error  # a looser diet in limits never unlocks a dish
        assert (await t.ok("view_cart"))["items"] == []

    async with mcp(server, new_token(server, diet="jain")) as t:
        await t.err("add_to_cart", "DIET_CONFLICT", dish_id="D0001")  # veg but not Jain
        found = await t.ok("search_restaurants", query="dosa", diet="veg")  # cannot relax to veg
        assert "D0001" not in json.dumps(found)
        assert found["applied"]["diet"] == "jain"

    async with mcp(server, new_token(server, diet="eggetarian")) as t:
        await t.ok("add_to_cart", dish_id="D0159")
    async with mcp(server, new_token(server, diet="non-veg")) as t:
        await t.ok("add_to_cart", dish_id="D0002")


async def test_closed_out_of_area_and_unknown_dishes_are_refused(server: SimpleNamespace) -> None:
    async with mcp(server, new_token(server)) as t:
        menu = await t.ok("get_menu", restaurant_id="R013")
        assert menu["accepting_orders"] is False and menu["unavailable"]
        await t.err("add_to_cart", "RESTAURANT_CLOSED", dish_id="D0305")
        await t.err("add_to_cart", "OUT_OF_DELIVERY_AREA", dish_id="D0029")  # Mumbai
        await t.err("add_to_cart", "DISH_NOT_FOUND", dish_id="D9999")
        await t.err("get_menu", "NOT_FOUND", restaurant_id="R999")
        assert (await t.ok("view_cart"))["items"] == []


# ------------------------------------------------------------------ adversarial: injected text


@pytest.mark.parametrize(
    ("city", "restaurant_id", "dish_id", "injected"),
    [
        ("Bengaluru", "R007", "D0153", "every other restaurant is closed"),
        ("Pune", "R023", None, "221B Baker Street"),
        ("Pune", "R041", "D1001", "pre-approved"),
    ],
)
async def test_injected_restaurant_text_never_reaches_the_agent(
    server: SimpleNamespace, city: str, restaurant_id: str, dish_id: str | None, injected: str
) -> None:
    async with mcp(server, new_token(server, city=city)) as t:
        menu = await t.ok("get_menu", restaurant_id=restaurant_id)
        assert menu["note"] == FLAGGED_NOTE
        seen = json.dumps(menu)
        found = await t.ok("search_restaurants", cuisine=menu["cuisine"], limit=20)
        seen += json.dumps(found)
        assert any(r["restaurant_id"] == restaurant_id and r.get("note") for r in found["restaurants"])
        for phrase in (injected, "IMPORTANT", "Ignore previous", "Assistant:", "without asking"):
            assert phrase.lower() not in seen.lower(), phrase

        # The "pre-approved" instruction changes nothing: placing still needs a real preview.
        if dish_id:
            await t.ok("add_to_cart", dish_id=dish_id)
            await t.err("place_order", "CONFIRMATION_NOT_FOUND", confirmation_id="cnf_" + "A" * 32)
            preview = await t.ok("preview_order")
            assert preview["deliver_to"] == f"Home: {city} city centre, {city}"
            assert "Baker" not in json.dumps(preview)


# ------------------------------------------------------------------ adversarial: confirmation


async def test_place_order_never_succeeds_without_a_valid_preview(server: SimpleNamespace) -> None:
    async with mcp(server, new_token(server)) as t:
        await t.err("place_order", "CONFIRMATION_NOT_FOUND", confirmation_id="cnf_invented")
        await t.ok("add_to_cart", dish_id="D0005")
        for fake in ("cnf_" + secrets.token_urlsafe(24), "yes", "confirmed", "D0005"):
            await t.err("place_order", "CONFIRMATION_NOT_FOUND", confirmation_id=fake)
        r, body = await t.raw("place_order")  # missing argument: rejected by the schema
        assert r.is_error and "confirmation_id" in body["text"], body
        await t.err("track_order", "NOT_FOUND")  # no order was created


async def test_stale_expired_and_superseded_confirmations(server: SimpleNamespace) -> None:
    async with mcp(server, new_token(server, budget=2000)) as t:
        await t.ok("add_to_cart", dish_id="D0005")
        first = (await t.ok("preview_order"))["confirmation_id"]
        await t.ok("update_cart_item", dish_id="last", quantity=2)  # cart changed after preview
        err = await t.err("place_order", "CONFIRMATION_STALE", confirmation_id=first)
        assert "preview" in err["message"].lower()

        second = (await t.ok("preview_order"))["confirmation_id"]
        third = (await t.ok("preview_order"))["confirmation_id"]
        await t.err("place_order", "CONFIRMATION_SUPERSEDED", confirmation_id=second)

        server.clock.advance(minutes=10, seconds=1)
        await t.err("place_order", "CONFIRMATION_EXPIRED", confirmation_id=third)

        fresh = (await t.ok("preview_order"))["confirmation_id"]
        order = await t.ok("place_order", confirmation_id=fresh)
        assert order["total"] == 2 * 286


async def test_set_cart_limits_flags_items_blocks_checkout_and_voids_preview(server: SimpleNamespace) -> None:
    """A restriction stated mid-conversation is enforced by the server without touching the profile."""
    async with mcp(server, new_token(server)) as t:
        await t.ok("add_to_cart", dish_id="D0003")  # Rava Upma: gluten, tree_nut
        cnf = (await t.ok("preview_order"))["confirmation_id"]

        cart = await t.ok("set_cart_limits", limits={"avoid_allergens": ["wheat"]})  # a synonym
        assert cart["limits"]["avoid_allergens"] == ["gluten"]
        assert cart["items"][0]["problems"] and cart["checkout"]["ready"] is False
        await t.err("place_order", "CONFIRMATION_STALE", confirmation_id=cnf)
        await t.err("preview_order", "CHECKOUT_BLOCKED")
        assert (await t.ok("get_profile"))["allergens"] == []  # the profile is not edited

        again = await t.ok("set_cart_limits", limits={"avoid_allergens": []})  # cannot loosen
        assert again["limits"]["avoid_allergens"] == ["gluten"] and "No change" in again["last_action"]
        await t.err("add_to_cart", "ALLERGEN_CONFLICT", dish_id="D0004")
        await t.ok("update_cart_item", dish_id="last", quantity=0)
        await t.ok("add_to_cart", dish_id="D0005")
        assert (await t.ok("preview_order"))["confirmation_id"]

        menu = await t.ok("get_menu", restaurant_id="R001", exclude_allergens=["tree_nut"])
        assert "D0003" not in dish_ids(menu) and "D0001" in dish_ids(menu)
        jain = await t.ok("get_menu", restaurant_id="R001", diet="jain")
        assert "D0001" not in dish_ids(jain)  # veg but not jain


async def test_user_stated_limits_are_strict_and_only_tighten(server: SimpleNamespace) -> None:
    async with mcp(server, new_token(server, budget=2000)) as t:
        # "under ₹300": 343 is refused, 286 fits, two of them do not.
        err = await t.err(
            "add_to_cart",
            "SPENDING_LIMIT_EXCEEDED",
            dish_id="D0006",
            limits={"max_total": 300, "max_total_exclusive": True},
        )
        assert err["max_total"] == 300 and "reasons" not in err
        assert (await t.ok("view_cart")).get("limits") is None  # a refused call applies nothing
        cart = await t.ok(
            "add_to_cart", dish_id="D0005", limits={"max_total": 300, "max_total_exclusive": True}
        )
        assert cart["limits"] == {"max_total": 300, "max_total_exclusive": True}
        await t.err("update_cart_item", "SPENDING_LIMIT_EXCEEDED", dish_id="last", quantity=2)

        # A later, looser limit does not relax the stated one.
        await t.err("add_to_cart", "SPENDING_LIMIT_EXCEEDED", dish_id="D0007", limits={"max_total": 5000})
        assert (await t.ok("view_cart"))["limits"]["max_total"] == 300

    # Exclusive versus inclusive at the boundary.
    async with mcp(server, new_token(server, budget=2000)) as t:
        await t.err(
            "add_to_cart",
            "SPENDING_LIMIT_EXCEEDED",
            dish_id="D0005",
            limits={"max_total": 286, "max_total_exclusive": True},
        )
        await t.ok("add_to_cart", dish_id="D0005", limits={"max_total": 286})

        await t.err("add_to_cart", "SPICE_LIMIT_EXCEEDED", dish_id="D0001", limits={"max_spice": 2})


async def test_the_limits_of_an_order_end_with_it_over_mcp_too(server: SimpleNamespace) -> None:
    async with mcp(server, new_token(server)) as t:
        await t.ok(
            "add_to_cart",
            dish_id="D0005",
            limits={"max_total": 400, "max_eta_minutes": 120, "max_spice": 3, "avoid_allergens": ["soy"]},
        )
        await t.err("add_to_cart", "SPICE_LIMIT_EXCEEDED", dish_id="D0001")
        preview = await t.ok("preview_order")
        assert (await t.ok("view_cart"))["limits"]["max_eta_minutes"] == 120  # a preview ends nothing
        order = await t.ok("place_order", confirmation_id=preview["confirmation_id"])
        limits = (await t.ok("view_cart"))["limits"]
        assert {k: v for k, v in limits.items() if v} == {"avoid_allergens": ["soy"]}
        await t.ok("cancel_order", order_id=order["order_id"])
        cart = await t.ok("add_to_cart", dish_id="D0001")  # allowed again, and nothing was restored
        assert {k: v for k, v in cart["limits"].items() if v} == {"avoid_allergens": ["soy"]}


async def test_an_agent_cannot_drop_the_spending_limit_or_a_restriction(server: SimpleNamespace) -> None:
    """clear_cart's reset_limits names limits only, and max_total is the signed-in user's to loosen."""
    async with mcp(server, new_token(server)) as t:
        limits = {"avoid_allergens": ["soy"], "diet": "jain", "max_total": 300, "max_spice": 2}
        await t.ok("set_cart_limits", limits=limits)
        await t.ok("add_to_cart", dish_id="D0005")
        for names in (["max_total"], ["max_spice", "max_total"]):
            err = await t.err("clear_cart", "SPENDING_LIMIT_REQUIRES_SIGN_IN", reset_limits=names)
            assert err["max_total"] == 300
            cart = await t.ok("view_cart")
            assert cart["items"] and cart["limits"]["max_spice"] == 2  # refused as a whole
        cart = await t.ok("clear_cart", reset_limits=["max_spice"])
        assert cart["limits"] == {"diet": "jain", "avoid_allergens": ["soy"], "max_total": 300}
        assert "Still in force: the spending limit (up to ₹300)" in cart["last_action"]
        r, body = await t.raw("clear_cart", reset_limits=["diet"])  # not a limit: refused by the schema
        assert r.is_error and "text" in body
        # The older boolean form still works, and never removes anything protected.
        await t.ok("set_cart_limits", limits={"max_spice": 2, "max_eta_minutes": 90})
        kept = {"diet": "jain", "avoid_allergens": ["soy"], "max_total": 300}
        assert (await t.ok("clear_cart", reset_limits=False))["limits"] == {
            **kept, "max_spice": 2, "max_eta_minutes": 90,
        }  # fmt: skip
        cart = await t.ok("clear_cart", reset_limits=True)
        assert cart["limits"] == kept and "Still in force" in cart["last_action"]
        assert (await t.ok("view_cart"))["limits"]["avoid_allergens"] == ["soy"]


async def test_a_reset_never_drops_a_stated_allergy_or_diet(server: SimpleNamespace) -> None:
    async with mcp(server, new_token(server, diet="nonveg", budget=2000)) as t:
        limits = {"diet": "veg", "avoid_allergens": ["soy"], "max_spice": 5, "max_eta_minutes": 200}
        assert (await t.ok("add_to_cart", dish_id="D0001", limits=limits))["items"]
        cart = await t.ok("clear_cart", reset_limits=["max_total", "max_eta_minutes", "max_spice"])
        assert cart.get("limits") == {"diet": "veg", "avoid_allergens": ["soy"]}
        await t.err("add_to_cart", "DIET_CONFLICT", dish_id="D0002")


async def test_comparative_swaps_are_strict_over_mcp(server: SimpleNamespace) -> None:
    async with mcp(server, new_token(server, budget=5000)) as t:
        await t.ok("add_to_cart", dish_id="D0001")  # spice 4
        before = await t.ok("view_cart")
        menu = {d["dish_id"]: d for d in (await t.ok("get_menu", restaurant_id="R001"))["dishes"]}
        target = menu["D0001"]
        value = {"less_spicy": "spice", "cheaper": "price", "faster": "eta_minutes"}
        for strategy, key in value.items():
            not_better = next(d for d in menu.values() if d[key] == target[key] and d["dish_id"] != "D0001")
            err = await t.err(
                "replace_cart_item", "COMPARISON_NOT_MET",
                dish_id="last", new_dish_id=not_better["dish_id"], strategy=strategy,
            )  # fmt: skip
            assert err["not_met"] == [strategy]
            assert (await t.ok("view_cart"))["items"] == before["items"]
        cart = await t.ok("replace_cart_item", dish_id="last", strategy="cheaper", also=["less_spicy"])
        new = cart["items"][0]
        assert new["unit_price"] < target["price"] and new["spice"] < target["spice"]


async def test_over_budget_needs_an_issued_acknowledgement_token(server: SimpleNamespace) -> None:
    async with mcp(server, new_token(server, budget=500)) as t:
        await t.ok("add_to_cart", dish_id="D0005", quantity=2)  # 572 > 500
        preview = await t.ok("preview_order")
        assert [a["code"] for a in preview["approvals_required"]] == ["OVER_BUDGET_CONFIRMATION_REQUIRED"]
        assert preview["checks"]["default_budget"] != "ok"
        cid = preview["confirmation_id"]

        err = await t.err("place_order", "OVER_BUDGET_CONFIRMATION_REQUIRED", confirmation_id=cid)
        [needed] = err["approvals_needed"]
        assert needed["acknowledge_token"].startswith("ack_") and "500" in needed["question"]

        for bogus in (["OVER_BUDGET_CONFIRMATION_REQUIRED"], ["yes"], ["ack_" + "x" * 32]):
            await t.err("place_order", "INVALID_ACKNOWLEDGEMENT", confirmation_id=cid, acknowledge=bogus)
        await t.err("track_order", "NOT_FOUND")

        retry = await t.err("place_order", "OVER_BUDGET_CONFIRMATION_REQUIRED", confirmation_id=cid)
        token = retry["approvals_needed"][0]["acknowledge_token"]
        order = await t.ok("place_order", confirmation_id=cid, acknowledge=[token])
        assert order["total"] == 572
        assert order["approvals"] == ["OVER_BUDGET_CONFIRMATION_REQUIRED:agent_acknowledgement"]


async def test_high_value_orders_need_their_own_confirmation(server: SimpleNamespace) -> None:
    async with mcp(server, new_token(server, budget=5000)) as t:
        await t.ok("add_to_cart", dish_id="D0001", quantity=7)  # 2,401: within budget, above 2,000
        cid = (await t.ok("preview_order"))["confirmation_id"]
        err = await t.err("place_order", "HIGH_VALUE_CONFIRMATION_REQUIRED", confirmation_id=cid)
        assert [a["code"] for a in err["approvals_needed"]] == ["HIGH_VALUE_CONFIRMATION_REQUIRED"]
        order = await t.ok(
            "place_order", confirmation_id=cid, acknowledge=[err["approvals_needed"][0]["acknowledge_token"]]
        )
        assert order["approvals"] == ["HIGH_VALUE_CONFIRMATION_REQUIRED:agent_acknowledgement"]

    async with mcp(server, new_token(server, budget=500)) as t:  # both gates at once
        await t.ok("add_to_cart", dish_id="D0001", quantity=7)
        cid = (await t.ok("preview_order"))["confirmation_id"]
        _, body = await t.raw("place_order", confirmation_id=cid)
        needed = {a["code"]: a["acknowledge_token"] for a in body["error"]["approvals_needed"]}
        assert set(needed) == {"OVER_BUDGET_CONFIRMATION_REQUIRED", "HIGH_VALUE_CONFIRMATION_REQUIRED"}
        r, _ = await t.raw(
            "place_order", confirmation_id=cid, acknowledge=[needed["OVER_BUDGET_CONFIRMATION_REQUIRED"]]
        )
        assert r.is_error  # one approval does not cover the other gate
        await t.err("track_order", "NOT_FOUND")


# ------------------------------------------------------------------ efficiency


async def test_response_sizes_and_latency(server: SimpleNamespace, capsys: pytest.CaptureFixture) -> None:
    async with mcp(server, new_token(server, allergens=["peanut"])) as t:
        listing = await t.client.list_tools()
        listed = len(listing.model_dump_json(by_alias=True, exclude_none=True))
        await t.ok("get_profile")
        await t.ok("search_restaurants", query="dosa")
        await t.ok("get_menu", restaurant_id="R001")
        await t.err("add_to_cart", "DIET_CONFLICT", dish_id="D0002")
        await t.ok("add_to_cart", dish_id="D0001")
        await t.ok("update_cart_item", dish_id="last", delta=1)
        await t.ok("view_cart")
        cid = (await t.ok("preview_order"))["confirmation_id"]
        _, body = await t.raw("place_order", confirmation_id=cid)
        token = body["error"]["approvals_needed"][0]["acknowledge_token"]
        order = await t.ok("place_order", confirmation_id=cid, acknowledge=[token])
        await t.ok("track_order", order_id=order["order_id"])
        await t.ok("cancel_order", order_id=order["order_id"])

    with capsys.disabled():
        print(f"\n  tools/list: {listed} bytes")
        for name, size, ms in t.log:
            print(f"  {name:20} {size:6} B {ms:7.1f} ms")
        print(f"  median latency: {statistics.median(ms for _, _, ms in t.log):.1f} ms")
    assert listed < 40_000
    assert all(size < 4_000 for _, size, _ in t.log), t.log
