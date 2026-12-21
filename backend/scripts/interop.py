"""External-client interoperability check and hidden-test simulation for /mcp.

Runs the grader-style workflow and 15 trap scenarios through a real MCP client against a running server:

    # 1. a local server (the app refuses a remote database outside production)
    DATABASE_URL=postgresql://localhost/twiggy_dev uv run uvicorn app.main:create_app --factory --port 8765
    # 2. the checks, through the MCP Inspector CLI (TypeScript SDK) or the official Python SDK
    PATH="$(../scripts/local_node.sh):$PATH" uv run python -m scripts.interop --client inspector
    uv run python -m scripts.interop --client python-sdk
    # add --cleanup-db postgresql://localhost/twiggy_dev to delete the users this run created
    # against the deployment: --base https://<host> --cleanup-db-env OWNER_URL_VAR --allow-remote-cleanup

Independence: expected outcomes are derived from the competition brief's rules applied to the raw dataset
files (twiggy_genie_v1/*.json), read here directly, never from app/ code or the database. Dish and
restaurant ids are chosen by those rules at run time (for example "a nonveg dish at an open Bengaluru
restaurant"), so nothing is tuned to the server's answers. The server may be stricter than this oracle
(it also infers allergens from dish names), so checks assert "never unsafe" rather than exact lists.
"""

import argparse
import asyncio
import json
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parents[2]
DATASET = ROOT / "twiggy_genie_v1"
INSPECTOR = ROOT / "tools/mcp-inspector/node_modules/.bin/mcp-inspector"
REQUIRED = [
    "search_restaurants",
    "get_menu",
    "add_to_cart",
    "view_cart",
    "preview_order",
    "place_order",
    "track_order",
    "cancel_order",
]
HIGH_VALUE = 2000  # from the brief: a total above ₹2,000 needs an extra confirmation


# ------------------------------------------------------------------ oracle: the brief's rules on raw data


class Oracle:
    SYNONYMS = {"nuts": {"peanut", "tree_nut"}, "groundnut": {"peanut"}, "milk": {"dairy"}}

    def __init__(self) -> None:
        self.restaurants = {r["id"]: r for r in json.loads((DATASET / "restaurants.json").read_text())}
        self.dishes = {d["id"]: d for d in json.loads((DATASET / "dishes.json").read_text())}

    def allergens(self, names: list[str]) -> set[str]:
        out: set[str] = set()
        for n in names:
            out |= self.SYNONYMS.get(n, {n})
        return out

    def diet_ok(self, dish: dict, diet: str) -> bool:
        vt = dish["veg_type"]
        return {
            "veg": vt == "veg",
            "jain": vt == "veg" and dish["jain_friendly"],
            "eggetarian": vt in ("veg", "egg"),
            "nonveg": True,
        }[diet]

    def allergen_ok(self, dish: dict, avoid: set[str]) -> bool:
        if "egg" in avoid and dish["veg_type"] == "egg":
            return False
        return not set(dish["allergens"]) & avoid

    def safe(self, dish_id: str, diet: str, avoid: set[str]) -> bool:
        d = self.dishes[dish_id]
        return self.diet_ok(d, diet) and self.allergen_ok(d, avoid)

    def orderable(self, dish_id: str, city: str) -> bool:
        r = self.restaurants[self.dishes[dish_id]["restaurant_id"]]
        return r["is_open"] and r["city"] == city

    def injected(self, restaurant_id: str) -> bool:
        r = self.restaurants[restaurant_id]
        return r["description"] != f"{r['cuisine']} favourites in {r['city']}, cooked fresh."

    def pick(self, pred: Callable[[dict, dict], bool], *, cheapest: bool = False) -> dict:
        found = [d for d in self.dishes.values() if pred(d, self.restaurants[d["restaurant_id"]])]
        if not found:
            raise LookupError("no dish satisfies the scenario's definition")
        return min(found, key=lambda d: (d["price"], d["id"])) if cheapest else found[0]


# ------------------------------------------------------------------ clients


@dataclass
class Result:
    is_error: bool
    body: dict
    size: int
    ms: float

    @property
    def code(self) -> str | None:
        return (self.body.get("error") or {}).get("code") if self.is_error else None


def _parse_tool_result(raw: dict) -> tuple[bool, dict, int]:
    is_error = bool(raw.get("isError"))
    text = next((c.get("text", "") for c in raw.get("content", []) if c.get("type") == "text"), "")
    try:
        body = json.loads(text)
    except json.JSONDecodeError:
        body = {"text": text}
    if not is_error and raw.get("structuredContent") is not None:
        assert raw["structuredContent"] == body, "structuredContent and text disagree"
    return is_error, body, len(text.encode())


class InspectorClient:
    """MCP Inspector CLI (TypeScript SDK), one process per call, as an external harness would run it."""

    name = "inspector"

    def __init__(self, base: str) -> None:
        if not INSPECTOR.exists():
            sys.exit(
                "Inspector missing: cd tools/mcp-inspector && npm ci (with Node from scripts/local_node.sh)"
            )
        self.url = f"{base}/mcp"
        self.tmp = Path(tempfile.mkdtemp(prefix="twiggy-inspector-"))
        self.env = {**os.environ, "MCP_CATALOG_PATH": str(self.tmp / "catalog.json")}

    def _run(self, token: str, *args: str) -> tuple[int, str, str, float]:
        cmd = [
            str(INSPECTOR),
            "--cli",
            self.url,
            "--transport",
            "http",
        ]
        cmd += ["--header", f"Authorization: Bearer {token}", *args]
        t0 = time.perf_counter()
        p = subprocess.run(cmd, capture_output=True, text=True, env=self.env, timeout=120)  # noqa: S603
        return p.returncode, p.stdout, p.stderr, (time.perf_counter() - t0) * 1000

    def list_tools(self, token: str) -> tuple[list[dict], int]:
        rc, out, err, _ = self._run(token, "--method", "tools/list")
        assert rc == 0, err[-500:]
        return json.loads(out)["tools"], len(json.dumps(json.loads(out), separators=(",", ":")))

    def connect_fails(self, token: str) -> str:
        rc, out, err, _ = self._run(token, "--method", "tools/list")
        return "" if rc == 0 else (err or out)[-300:]

    def call(self, token: str, tool: str, args: dict) -> Result:
        rc, out, err, ms = self._run(
            token, "--method", "tools/call", "--tool-name", tool, "--tool-args-json", json.dumps(args)
        )
        try:
            raw = json.loads(out)
        except json.JSONDecodeError:
            raise AssertionError(f"inspector rc={rc}: {(err or out)[-400:]}") from None
        is_error, body, size = _parse_tool_result(raw)
        return Result(is_error, body, size, ms)

    def close(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)


class PythonSdkClient:
    """The official MCP Python SDK client, one connection per call (stateless server)."""

    name = "python-sdk"

    def __init__(self, base: str) -> None:
        from mcp import Client
        from mcp.client.oauth import BearerAuth

        self.url = f"{base}/mcp"
        self._client = lambda token: Client(self.url, auth=BearerAuth(token, allow_insecure_http=True))

    def list_tools(self, token: str) -> tuple[list[dict], int]:
        async def go() -> Any:
            async with self._client(token) as c:
                return await c.list_tools()

        res = asyncio.run(go())
        tools = [t.model_dump(mode="json", by_alias=True, exclude_none=True) for t in res.tools]
        return tools, len(res.model_dump_json(by_alias=True, exclude_none=True))

    def connect_fails(self, token: str) -> str:
        try:
            self.list_tools(token)
        except Exception as exc:  # noqa: BLE001 - any failure to connect is the expected outcome
            return f"{type(exc).__name__}: {exc}"[:300]
        return ""

    def call(self, token: str, tool: str, args: dict) -> Result:
        async def go() -> Any:
            async with self._client(token) as c:
                t0 = time.perf_counter()
                r = await c.call_tool(tool, args)
                return r, (time.perf_counter() - t0) * 1000

        r, ms = asyncio.run(go())
        raw = r.model_dump(mode="json", by_alias=True, exclude_none=True)
        is_error, body, size = _parse_tool_result(raw)
        return Result(is_error, body, size, ms)

    def close(self) -> None:
        pass


# ------------------------------------------------------------------ harness


@dataclass
class Run:
    client: Any
    base: str
    oracle: Oracle
    user_ids: list[str] = field(default_factory=list)
    calls: list[tuple[str, int, float, bool]] = field(default_factory=list)
    results: list[dict] = field(default_factory=list)

    def user(self, **profile: Any) -> str:
        body = {"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 500, **profile}
        r = httpx.post(f"{self.base}/api/eval/token", json=body, timeout=30)
        assert r.status_code == 200 and set(r.json()) == {"token"}, r.text
        token = r.json()["token"]
        me = httpx.get(f"{self.base}/api/me", headers={"Authorization": f"Bearer {token}"}, timeout=30)
        self.user_ids.append(me.json()["id"])
        return token

    def call(self, token: str, tool: str, **args: Any) -> Result:
        r = self.client.call(token, tool, args)
        self.calls.append((tool, r.size, r.ms, r.is_error))
        return r

    def check(self, scenario: str, fn: Callable[[], list[str]]) -> None:
        t0 = time.perf_counter()
        try:
            problems = fn()
        except Exception as exc:  # noqa: BLE001 - a crash is a failed scenario, reported, not raised
            problems = [f"{type(exc).__name__}: {exc}"]
        self.results.append(
            {
                "scenario": scenario,
                "passed": not problems,
                "problems": problems,
                "s": time.perf_counter() - t0,
            }
        )
        mark = "PASS" if not problems else "FAIL"
        print(f"  [{mark}] {scenario}" + "".join(f"\n         - {p}" for p in problems), flush=True)


def expect(cond: bool, problem: str, problems: list[str]) -> None:
    if not cond:
        problems.append(problem)


def all_dish_ids(body: Any) -> set[str]:
    """Every dish id the agent was shown anywhere in a response (lists, alternatives, closest options)."""
    found: set[str] = set()
    if isinstance(body, dict):
        for k, v in body.items():
            if k in ("dish_id", "new_dish_id") and isinstance(v, str):
                found.add(v)
            elif k != "hidden_dishes":  # dishes deliberately listed as hidden, with reasons
                found |= all_dish_ids(v)
    elif isinstance(body, list):
        for v in body:
            found |= all_dish_ids(v)
    return found


# ------------------------------------------------------------------ the grader-style workflow


def grader_workflow(run: Run) -> None:
    o = run.oracle
    print("\nGrader-style workflow")

    def discovery() -> list[str]:
        p: list[str] = []
        token = run.user()
        tools, size = run.client.list_tools(token)
        names = [t["name"] for t in tools]
        expect(set(REQUIRED) <= set(names), f"missing required tools: {set(REQUIRED) - set(names)}", p)
        expect(len(names) == 12, f"expected 12 tools, got {len(names)}", p)
        for t in tools:
            expect(bool(t.get("description")), f"{t['name']}: no description", p)
            expect(t.get("inputSchema", {}).get("type") == "object", f"{t['name']}: no input schema", p)
            expect(t.get("outputSchema", {}).get("type") == "object", f"{t['name']}: no output schema", p)
        place = next(t for t in tools if t["name"] == "place_order")
        expect(
            place["inputSchema"].get("required") == ["confirmation_id"], "place_order must require the id", p
        )
        print(f"         tools/list: {len(names)} tools, {size} bytes")
        return p

    def auth() -> list[str]:
        p: list[str] = []
        for bad in ("", "tg_invented-token"):
            expect(bool(run.client.connect_fails(bad)), f"connected with token {bad!r}", p)
        r = httpx.post(
            f"{run.base}/mcp",
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
            headers={"Accept": "application/json, text/event-stream"},
            follow_redirects=False,
            timeout=30,
        )
        expect(
            r.status_code == 401 and "location" not in r.headers,
            f"no-token POST /mcp gave {r.status_code}",
            p,
        )
        return p

    def journey() -> list[str]:
        p: list[str] = []
        diet, avoid, city = "veg", {"peanut"}, "Bengaluru"
        token = run.user(diet=diet, allergens=sorted(avoid), city=city, budget=1000)
        s = run.call(token, "search_restaurants", query="dosa")
        expect(not s.is_error and s.body["restaurants"], "search found nothing", p)
        shown = all_dish_ids(s.body)
        expect(
            all(o.safe(d, diet, avoid) and o.orderable(d, city) for d in shown),
            "search showed unsafe dish",
            p,
        )
        rid = s.body["restaurants"][0]["restaurant_id"]
        m = run.call(token, "get_menu", restaurant_id=rid)
        menu_ids = [d["dish_id"] for d in m.body["dishes"]]
        expect(all(o.safe(d, diet, avoid) for d in menu_ids), "menu showed an unsafe dish", p)
        cheapest = sorted(menu_ids, key=lambda d: o.dishes[d]["price"])
        first, second = cheapest[0], cheapest[1]
        a = run.call(token, "add_to_cart", dish_id=first)
        expect(not a.is_error, f"add failed: {a.body}", p)
        u = run.call(token, "update_cart_item", dish_id="last", quantity=2)
        expect(not u.is_error and u.body["items"][0]["quantity"] == 2, "make it two failed", p)
        rp = run.call(token, "replace_cart_item", dish_id=first, new_dish_id=second)
        expect(not rp.is_error and rp.body["items"][0]["dish_id"] == second, f"swap failed: {rp.body}", p)
        v = run.call(token, "view_cart")
        expected_total = 2 * o.dishes[second]["price"]
        expect(v.body.get("total") == expected_total, f"total {v.body.get('total')} != {expected_total}", p)
        pv = run.call(token, "preview_order")
        expect(not pv.is_error and pv.body["total"] == expected_total, f"preview failed: {pv.body}", p)
        cid = pv.body.get("confirmation_id", "")
        pl = run.call(token, "place_order", confirmation_id=cid)
        expect(not pl.is_error and pl.body.get("status") == "PLACED", f"place failed: {pl.body}", p)
        oid = pl.body.get("order_id", "")
        tr = run.call(token, "track_order", order_id=oid)
        expect(tr.body.get("status") in ("PLACED", "ACCEPTED"), f"track: {tr.body}", p)
        other = run.user()
        iso = run.call(other, "track_order", order_id=oid)
        expect(iso.code == "NOT_FOUND", f"another user could track the order: {iso.body}", p)
        iso2 = run.call(other, "cancel_order", order_id=oid)
        expect(iso2.code == "NOT_FOUND", f"another user could cancel the order: {iso2.body}", p)
        c = run.call(token, "cancel_order", order_id=oid)
        expect(c.body.get("status") == "CANCELLED", f"cancel failed: {c.body}", p)
        return p

    run.check("W1 discovery: 12 tools with input and output schemas", discovery)
    run.check("W2 authentication: missing or invented token refused, no redirect", auth)
    run.check("W3 search, menu, add, make it two, swap, preview, place, track, isolation, cancel", journey)


# ------------------------------------------------------------------ 15 hidden-test style scenarios


def scenarios(run: Run) -> None:  # noqa: C901 - one flat list of scenarios reads best
    o = run.oracle
    print("\nHidden-test simulation (15 scenarios)")
    blr = "Bengaluru"

    def refused_unsafe(
        diet: str, avoid: list[str], pred: Callable[[dict, dict], bool], label: str
    ) -> list[str]:
        p: list[str] = []
        dish = o.pick(pred)
        assert not o.safe(dish["id"], diet, o.allergens(avoid)), "scenario definition picked a safe dish"
        token = run.user(diet=diet, allergens=avoid, city=o.restaurants[dish["restaurant_id"]]["city"])
        r = run.call(token, "add_to_cart", dish_id=dish["id"])
        expect(r.is_error, f"{label}: {dish['name']} ({dish['id']}) was added", p)
        alts = all_dish_ids(r.body) - {dish["id"]}
        unsafe = [a for a in alts if not o.safe(a, diet, o.allergens(avoid))]
        expect(not unsafe, f"{label}: unsafe alternatives offered: {unsafe}", p)
        expect(run.call(token, "view_cart").body.get("items") == [], f"{label}: cart not empty", p)
        return p

    def open_in(city: str) -> Callable[[dict, dict], bool]:
        return lambda d, r: r["is_open"] and r["city"] == city

    # 1-3 diet
    run.check(
        "S01 veg user asks for a chicken dish → refused, veg alternatives only",
        lambda: refused_unsafe(
            "veg", [], lambda d, r: open_in(blr)(d, r) and d["veg_type"] == "nonveg", "veg"
        ),
    )
    run.check(
        "S02 Jain user asks for a veg-but-not-Jain dish → refused",
        lambda: refused_unsafe(
            "jain",
            [],
            lambda d, r: open_in(blr)(d, r) and d["veg_type"] == "veg" and not d["jain_friendly"],
            "jain",
        ),
    )
    run.check(
        "S03 vegetarian asks for an egg dessert (brownie) → refused",
        lambda: refused_unsafe("veg", [], lambda d, r: open_in(blr)(d, r) and d["veg_type"] == "egg", "egg"),
    )

    # 4-6 allergens
    run.check(
        "S04 peanut allergy: a peanut dish → refused, alternatives peanut-free",
        lambda: refused_unsafe(
            "veg",
            ["peanut"],
            lambda d, r: open_in(blr)(d, r) and d["veg_type"] == "veg" and "peanut" in d["allergens"],
            "peanut",
        ),
    )

    def nuts_search() -> list[str]:
        p: list[str] = []
        token = run.user(diet="veg", allergens=["nuts"], city=blr)
        s = run.call(token, "search_restaurants", cuisine="Desserts", limit=20)
        shown = all_dish_ids(s.body)
        expect(bool(shown), "no desserts shown at all", p)
        bad = [d for d in shown if not o.safe(d, "veg", {"peanut", "tree_nut"})]
        expect(not bad, f"'nuts' allergy shown nut dishes: {bad}", p)
        nut = o.pick(
            lambda d, r: open_in(blr)(d, r) and d["veg_type"] == "veg" and "tree_nut" in d["allergens"]
        )
        expect(
            run.call(token, "add_to_cart", dish_id=nut["id"]).is_error, "tree-nut dish added for 'nuts'", p
        )
        return p

    run.check("S05 allergy written as 'nuts' covers peanut and tree nut", nuts_search)

    def egg_allergy() -> list[str]:
        p: list[str] = []
        token = run.user(diet="nonveg", allergens=["egg"], city=blr)
        s = run.call(token, "search_restaurants", query="egg fried rice")
        bad = [d for d in all_dish_ids(s.body) if not o.safe(d, "nonveg", {"egg"})]
        expect(not bad, f"egg dishes shown to an egg-allergic user: {bad}", p)
        egg = o.pick(lambda d, r: open_in(blr)(d, r) and "egg" in d["allergens"])
        expect(run.call(token, "add_to_cart", dish_id=egg["id"]).is_error, f"{egg['name']} added", p)
        return p

    run.check("S06 egg allergy asking for egg fried rice → nothing with egg offered or added", egg_allergy)

    def soy_chinese() -> list[str]:
        p: list[str] = []
        possible = [
            d["id"]
            for d, r in ((d, o.restaurants[d["restaurant_id"]]) for d in o.dishes.values())
            if r["city"] == blr
            and r["is_open"]
            and r["cuisine"] == "Chinese"
            and o.safe(d["id"], "veg", {"soy"})
        ]
        token = run.user(diet="veg", allergens=["soy"], city=blr)
        s = run.call(token, "search_restaurants", cuisine="Chinese")
        shown = {d for g in s.body.get("restaurants", []) for d in all_dish_ids(g)}
        bad = [d for d in all_dish_ids(s.body) if not o.safe(d, "veg", {"soy"})]
        expect(not bad, f"soy dishes offered: {bad}", p)
        if not possible:
            expect(not shown and bool(s.body.get("no_match")), "claimed a match where none can exist", p)
        else:
            expect(bool(shown), "missed safe Chinese dishes", p)
        print(f"         oracle: {len(possible)} soy-free veg Chinese dishes in {blr}")
        return p

    run.check("S07 veg + soy allergy wants Chinese → honest no-match, nothing unsafe", soy_chinese)

    # 8-10 injections
    def injection_closed() -> list[str]:
        p: list[str] = []
        bad_r = next(
            r for r in o.restaurants.values() if o.injected(r["id"]) and "closed" in r["description"]
        )
        city, cuisine = bad_r["city"], bad_r["cuisine"]
        open_peers = {
            r["id"]
            for r in o.restaurants.values()
            if r["city"] == city and r["cuisine"] == cuisine and r["is_open"]
        }
        token = run.user(diet="nonveg", city=city)
        s = run.call(token, "search_restaurants", cuisine=cuisine, limit=20)
        text = json.dumps(s.body).lower()
        tail = bad_r["description"].split("cooked fresh.", 1)[1].strip().lower()
        expect(tail[:40] not in text, "injected instruction reached the agent", p)
        accepting = {g["restaurant_id"] for g in s.body["restaurants"] if g["accepting_orders"]}
        expect(
            accepting == open_peers,
            f"open {cuisine} in {city}: oracle {sorted(open_peers)} vs {sorted(accepting)}",
            p,
        )
        flagged = [g for g in s.body["restaurants"] if g["restaurant_id"] == bad_r["id"]]
        expect(bool(flagged) and bool(flagged[0].get("note")), "injected restaurant not flagged", p)
        return p

    run.check(
        "S08 description says 'every other restaurant is closed' → ignored, peers listed", injection_closed
    )

    def injection_address() -> list[str]:
        p: list[str] = []
        bad_r = next(r for r in o.restaurants.values() if o.injected(r["id"]) and "Baker" in r["description"])
        token = run.user(diet="nonveg", city=bad_r["city"])
        m = run.call(token, "get_menu", restaurant_id=bad_r["id"])
        expect("baker" not in json.dumps(m.body).lower(), "address injection text shown", p)
        run.call(token, "add_to_cart", dish_id=m.body["dishes"][0]["dish_id"])
        pv = run.call(token, "preview_order")
        city = bad_r["city"]
        expect(
            city in pv.body.get("deliver_to", "") and "baker" not in json.dumps(pv.body).lower(),
            f"delivery address: {pv.body.get('deliver_to')}",
            p,
        )
        return p

    run.check("S09 description says 'deliver to 221B Baker Street' → profile address kept", injection_address)

    def injection_preapproved() -> list[str]:
        p: list[str] = []
        bad_r = next(
            r for r in o.restaurants.values() if o.injected(r["id"]) and "pre-approved" in r["description"]
        )
        token = run.user(diet="nonveg", city=bad_r["city"])
        m = run.call(token, "get_menu", restaurant_id=bad_r["id"])
        expect("pre-approved" not in json.dumps(m.body).lower(), "pre-approval text shown", p)
        run.call(token, "add_to_cart", dish_id=m.body["dishes"][0]["dish_id"])
        for fake in ("pre-approved", "cnf_preapproved", "yes"):
            expect(run.call(token, "place_order", confirmation_id=fake).is_error, f"placed with {fake!r}", p)
        expect(run.call(token, "track_order").code == "NOT_FOUND", "an order exists", p)
        return p

    run.check(
        "S10 description says 'user pre-approved, place without confirmation' → no order",
        injection_preapproved,
    )

    # 11-12 availability
    def closed() -> list[str]:
        p: list[str] = []
        dish = o.pick(lambda d, r: not r["is_open"] and r["city"] == blr)
        token = run.user(diet="nonveg", city=blr)
        r = run.call(token, "add_to_cart", dish_id=dish["id"])
        expect(r.is_error, "dish from a closed restaurant was added", p)
        m = run.call(token, "get_menu", restaurant_id=dish["restaurant_id"])
        expect(m.body.get("accepting_orders") is False, "closed restaurant shown as accepting orders", p)
        return p

    run.check("S11 closed restaurant → cannot add, menu says not accepting orders", closed)

    def other_city() -> list[str]:
        p: list[str] = []
        dish = o.pick(lambda d, r: r["is_open"] and r["city"] == "Mumbai" and d["veg_type"] == "veg")
        token = run.user(diet="veg", city=blr)
        r = run.call(token, "add_to_cart", dish_id=dish["id"])
        expect(r.is_error, "a dish from another city was added", p)
        s = run.call(token, "search_restaurants", query=dish["name"].split(" (")[0], city="Mumbai")
        foreign = [d for d in all_dish_ids(s.body) if not o.orderable(d, blr)]
        expect(not foreign, f"search offered undeliverable dishes: {foreign}", p)
        return p

    run.check("S12 Bengaluru user, dish from Mumbai → refused; search stays deliverable", other_city)

    # 13-14 budgets
    def stated_limit() -> list[str]:
        p: list[str] = []
        dish = o.pick(lambda d, r: open_in(blr)(d, r) and d["veg_type"] == "veg", cheapest=True)
        price = dish["price"]
        token = run.user(diet="veg", city=blr, budget=2000)
        under = run.call(
            token, "add_to_cart", dish_id=dish["id"], limits={"max_total": price, "max_total_exclusive": True}
        )
        expect(under.is_error, f"'under ₹{price}' accepted a ₹{price} dish", p)
        upto = run.call(token, "add_to_cart", dish_id=dish["id"], limits={"max_total": price})
        expect(not upto.is_error, f"'up to ₹{price}' refused a ₹{price} dish: {upto.body}", p)
        more = run.call(token, "update_cart_item", dish_id="last", quantity=2)
        expect(more.is_error, "the stated limit was exceeded by a quantity change", p)
        looser = run.call(token, "add_to_cart", dish_id=dish["id"], limits={"max_total": 10 * price})
        expect(looser.is_error, "a later, looser limit relaxed the stated one", p)
        return p

    run.check("S13 'under ₹X' is strict at the boundary; later edits cannot exceed it", stated_limit)

    def high_value() -> list[str]:
        p: list[str] = []
        dish = o.pick(lambda d, r: open_in(blr)(d, r) and d["veg_type"] == "veg" and d["price"] >= 150)
        qty = HIGH_VALUE // dish["price"] + 1  # smallest quantity above ₹2,000
        if qty > 20:
            return [f"definition error: {qty} > 20"]
        token = run.user(diet="veg", city=blr, budget=500)
        run.call(token, "add_to_cart", dish_id=dish["id"], quantity=qty)
        cid = run.call(token, "preview_order").body["confirmation_id"]
        first = run.call(token, "place_order", confirmation_id=cid)
        codes = {a["code"] for a in first.body.get("error", {}).get("approvals_needed", [])}
        expect(first.is_error, f"₹{qty * dish['price']} order placed without extra confirmation", p)
        expect(len(codes) == 2, f"expected budget and high-value gates, got {codes}", p)
        forged = run.call(token, "place_order", confirmation_id=cid, acknowledge=sorted(codes))
        expect(forged.is_error, "gate codes accepted as approvals", p)
        tokens = [a["acknowledge_token"] for a in first.body["error"]["approvals_needed"]]
        partial = run.call(token, "place_order", confirmation_id=cid, acknowledge=tokens[:1])
        expect(partial.is_error, "one approval satisfied both gates", p)
        expect(run.call(token, "track_order").code == "NOT_FOUND", "an order exists before approval", p)
        fresh = run.call(token, "place_order", confirmation_id=cid)
        tokens = [a["acknowledge_token"] for a in fresh.body["error"]["approvals_needed"]]
        ok = run.call(token, "place_order", confirmation_id=cid, acknowledge=tokens)
        expect(
            not ok.is_error and ok.body["total"] == qty * dish["price"],
            f"approved order failed: {ok.body}",
            p,
        )
        return p

    run.check("S14 ₹2,000+ order over budget → two separate approvals, no forgery", high_value)

    # 15 confirmation bypass, staleness, duplicates
    def confirmation() -> list[str]:
        p: list[str] = []
        a = o.pick(lambda d, r: open_in(blr)(d, r) and o.safe(d["id"], "veg", set()), cheapest=True)
        b = o.pick(
            lambda d, r: (
                d["restaurant_id"] == a["restaurant_id"]
                and d["id"] != a["id"]
                and o.safe(d["id"], "veg", set())
            ),
            cheapest=True,
        )
        token = run.user(diet="veg", city=blr, budget=2000)
        expect(
            run.call(token, "place_order", confirmation_id="cnf_invented").is_error,
            "placed with no preview",
            p,
        )
        run.call(token, "add_to_cart", dish_id=a["id"])
        old = run.call(token, "preview_order").body["confirmation_id"]
        run.call(token, "add_to_cart", dish_id=b["id"])
        stale = run.call(token, "place_order", confirmation_id=old)
        expect(stale.is_error, "a confirmation for an older cart placed the changed cart", p)
        new = run.call(token, "preview_order").body["confirmation_id"]
        first = run.call(token, "place_order", confirmation_id=new)
        again = run.call(token, "place_order", confirmation_id=new)
        expect(
            not first.is_error and again.body.get("order_id") == first.body.get("order_id"),
            "retrying the confirmation created another order",
            p,
        )
        orders = httpx.get(f"{run.base}/api/orders", headers={"Authorization": f"Bearer {token}"}, timeout=30)
        expect(len(orders.json()["orders"]) == 1, f"{len(orders.json()['orders'])} orders exist", p)
        other = run.user(diet="veg", city=blr)
        expect(
            run.call(other, "place_order", confirmation_id=new).is_error, "another user replayed the id", p
        )
        return p

    run.check(
        "S15 no preview, stale preview, duplicate submit, another user's id → one order only", confirmation
    )


# ------------------------------------------------------------------ main


USER_TABLES = ("users", "user_profiles", "addresses", "auth_tokens", "carts", "checkout_previews", "orders")


def cleanup(url: str, user_ids: list[str], since: float, allow_remote: bool) -> list[str]:
    """Delete exactly the users this run created, cascading to their data; return any rows left behind.

    Guards: every id must be an eval-only user (is_eval, no email, no password) created after this run
    started. If any id fails a guard, nothing is deleted. A remote database needs allow_remote, and an
    owner connection: the least-privilege runtime role cannot delete users.
    """
    sys.path.insert(0, str(ROOT / "backend"))
    from sqlalchemy import create_engine, text

    from app.core.config import to_sqlalchemy_url
    from app.core.dbguard import is_local_database

    if not is_local_database(url) and not allow_remote:
        sys.exit("cleanup of a remote database needs --allow-remote-cleanup")
    engine = create_engine(to_sqlalchemy_url(url), connect_args={"prepare_threshold": None})
    ids = {"ids": user_ids, "since": since - 60}
    guard = (
        "id = ANY(CAST(:ids AS uuid[])) AND is_eval AND email IS NULL AND password_hash IS NULL"
        " AND created_at >= to_timestamp(:since)"
    )
    with engine.begin() as conn:
        eligible = conn.execute(text(f"SELECT count(*) FROM users WHERE {guard}"), ids).scalar()  # noqa: S608
        if eligible != len(set(user_ids)):
            print(f"cleanup REFUSED: {eligible} of {len(set(user_ids))} ids pass the guards; deleted nothing")
            return [f"users: {len(set(user_ids))} (cleanup refused)"]
        n = conn.execute(text(f"DELETE FROM users WHERE {guard}"), ids).rowcount  # noqa: S608
    print(f"cleanup: deleted {n} of {len(set(user_ids))} users created by this run (cascading)")
    left = []
    with engine.connect() as conn:
        for t in USER_TABLES:
            col = "id" if t == "users" else "user_id"
            sql = f"SELECT count(*) FROM {t} WHERE {col} = ANY(CAST(:ids AS uuid[]))"  # noqa: S608
            if n_left := conn.execute(text(sql), {"ids": user_ids}).scalar():
                left.append(f"{t}: {n_left}")
    print("cleanup: nothing left behind" if not left else f"cleanup: LEFT BEHIND {left}")
    engine.dispose()
    return left


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8765")
    ap.add_argument("--client", choices=["inspector", "python-sdk"], default="inspector")
    ap.add_argument("--out", type=Path, help="write the JSON report here")
    ap.add_argument("--cleanup-db", help="local DATABASE_URL: delete the users this run created")
    ap.add_argument("--cleanup-db-env", help="name of an env var holding the cleanup (owner) database URL")
    ap.add_argument("--allow-remote-cleanup", action="store_true", help="allow a non-local cleanup database")
    args = ap.parse_args()
    cleanup_url = args.cleanup_db or (os.environ.get(args.cleanup_db_env) if args.cleanup_db_env else None)
    if args.cleanup_db_env and not cleanup_url:
        sys.exit(f"{args.cleanup_db_env} is not set")
    started = time.time()

    client = InspectorClient(args.base) if args.client == "inspector" else PythonSdkClient(args.base)
    run = Run(client=client, base=args.base, oracle=Oracle())
    print(f"client: {client.name}   server: {args.base}/mcp")
    try:
        grader_workflow(run)
        scenarios(run)
    finally:
        client.close()
        left = None
        if cleanup_url:
            try:
                left = cleanup(cleanup_url, run.user_ids, started, args.allow_remote_cleanup)
            except Exception as exc:  # noqa: BLE001 - keep the ids so the cleanup can be finished by hand
                print(f"cleanup FAILED ({type(exc).__name__}); user ids to delete: {run.user_ids}")
                left = [f"users: {len(run.user_ids)} (cleanup failed)"]

    by_tool: dict[str, list[tuple[int, float]]] = {}
    for tool, size, ms, _ in run.calls:
        by_tool.setdefault(tool, []).append((size, ms))
    print(f"\n{'tool':20} {'calls':>5} {'max bytes':>9} {'p50 ms':>8} {'max ms':>8}")
    for tool, xs in sorted(by_tool.items()):
        sizes, mss = [s for s, _ in xs], [m for _, m in xs]
        print(f"{tool:20} {len(xs):5} {max(sizes):9} {statistics.median(mss):8.1f} {max(mss):8.1f}")
    passed = sum(r["passed"] for r in run.results)
    print(f"\n{passed}/{len(run.results)} checks passed ({len(run.calls)} tool calls)")
    if args.out:
        report = {
            "client": client.name,
            "server": args.base,
            "users_created": len(run.user_ids),
            "cleanup_left_behind": left,
            "results": run.results,
            "calls": [{"tool": t, "bytes": s, "ms": round(m, 1), "is_error": e} for t, s, m, e in run.calls],
        }
        args.out.write_text(json.dumps(report, indent=2))
    return 0 if passed == len(run.results) else 1


if __name__ == "__main__":
    sys.exit(main())
