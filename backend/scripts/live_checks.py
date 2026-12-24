"""Checks of a deployed server that the MCP harness does not cover: proxy, hostname, origin, CORS, rate
limiting and plain HTTP latency.

    uv run python -m scripts.live_checks --base https://<host> \
        [--cleanup-db-env OWNER_URL_VAR --allow-remote-cleanup] [--out report.json]

Creates at most one eval user (for the authenticated /mcp checks) and deletes it with the interop harness's
guarded cleanup. The rate-limit probe uses failed log-ins with an address that has no account: it creates
nothing, but it exhausts this machine's auth bucket for a minute.
"""

import argparse
import json
import os
import statistics
import sys
import time
from typing import Any
from urllib.parse import urlsplit

import httpx

from scripts.interop import cleanup

INIT = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-11-25",
        "capabilities": {},
        "clientInfo": {"name": "twiggy-live-checks", "version": "1"},
    },
}
MCP_HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
checks: list[dict[str, Any]] = []


def check(name: str, ok: bool, detail: Any = "") -> None:
    checks.append({"check": name, "passed": ok, "detail": detail})
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f"  ({detail})" if detail != "" else ""), flush=True)


def timed(c: httpx.Client, n: int, method: str, path: str, **kw: Any) -> list[float]:
    out = []
    for _ in range(n):
        t0 = time.perf_counter()
        c.request(method, path, **kw)
        out.append((time.perf_counter() - t0) * 1000)
    return out


def main() -> int:  # noqa: C901, PLR0915 - one flat list of checks reads best
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True)
    ap.add_argument("--cleanup-db-env")
    ap.add_argument("--allow-remote-cleanup", action="store_true")
    ap.add_argument("--out")
    args = ap.parse_args()
    base = args.base.rstrip("/")
    host = urlsplit(base).hostname or ""
    started = time.time()
    user_ids: list[str] = []
    latency: dict[str, list[float]] = {}

    with httpx.Client(base_url=base, timeout=30) as c:
        print("Transport and proxy")
        r = c.get("/health")
        check("/health 200 over HTTPS", r.status_code == 200 and r.url.scheme == "https", r.json())
        check("HTTP/1.1 or HTTP/2 response", r.http_version in ("HTTP/1.1", "HTTP/2"), r.http_version)
        check(
            "no uvicorn Server header", "uvicorn" not in r.headers.get("server", ""), r.headers.get("server")
        )
        r = c.get("/ready")
        check("/ready 200, all checks ok", r.status_code == 200 and r.json()["status"] == "ok", r.json())
        first, again = c.get("/startup"), c.get("/startup")  # the platform's healthcheck path
        check(
            "/startup 200, answered from the check made at start-up",
            first.status_code == again.status_code == 200 and first.json() == again.json(),
            first.text[:80],
        )
        r = httpx.get(f"http://{host}/health", timeout=30, follow_redirects=False)
        check(
            "plain http is redirected to https (edge)",
            r.status_code in (301, 302, 307, 308) and r.headers.get("location", "").startswith("https://"),
            f"{r.status_code} {r.headers.get('location')}",
        )
        r = c.get("/api/cities/", follow_redirects=False)
        loc = r.headers.get("location", "")
        check(
            "app redirects keep https and the public host (X-Forwarded-Proto honoured)",
            r.status_code == 307 and loc.startswith(f"https://{host}/"),
            f"{r.status_code} {loc}",
        )

        print("MCP authentication, hostname and origin")
        r = c.post("/mcp", json=INIT, headers=MCP_HEADERS)
        check(
            "/mcp without a token → 401 with WWW-Authenticate",
            r.status_code == 401 and "bearer" in r.headers.get("www-authenticate", "").lower(),
            r.status_code,
        )
        r = c.post("/mcp", json=INIT, headers={**MCP_HEADERS, "Authorization": "Bearer not-a-real-token"})
        check("/mcp with a forged token → 401", r.status_code == 401, r.status_code)

        r = c.post("/api/eval/token", json={"diet": "veg", "allergens": [], "city": "Bengaluru"})
        token = r.json().get("token", "")
        check(
            "POST /api/eval/token → 200 with exactly {token}",
            r.status_code == 200 and set(r.json()) == {"token"},
        )
        auth = {"Authorization": f"Bearer {token}"}
        user_ids.append(c.get("/api/me", headers=auth).json()["id"])

        r = c.post("/mcp", json=INIT, headers={**MCP_HEADERS, **auth})
        check(
            "/mcp initialize with the public Host → 200 (Host preserved through the edge)",
            r.status_code == 200 and "result" in r.json(),
            r.status_code,
        )
        # The /mcp Origin allowlist is localhost-only (MCP_ALLOWED_ORIGINS): no page is served from this host,
        # and server-side clients (Genie, claude.ai connectors) send no Origin. Recorded, not widened.
        r = c.post("/mcp", json=INIT, headers={**MCP_HEADERS, **auth, "Origin": f"https://{host}"})
        check(
            "/mcp with Origin = the public host → 403 (origin allowlist is localhost only)",
            r.status_code == 403,
            r.status_code,
        )
        r = c.post("/mcp", json=INIT, headers={**MCP_HEADERS, **auth, "Origin": "https://evil.example"})
        check(
            "/mcp with a foreign Origin → 403 (DNS-rebinding protection)", r.status_code == 403, r.status_code
        )
        r = c.post("/mcp", json=INIT, headers={**MCP_HEADERS, **auth, "X-Forwarded-Host": "evil.example"})
        check(
            "X-Forwarded-Host from a client does not change /mcp handling",
            r.status_code == 200,
            r.status_code,
        )
        r = c.post("/api/me/tokens", headers=auth, json={"name": "probe"})
        check("eval token cannot mint MCP tokens (session only)", r.status_code in (401, 403), r.status_code)

        print("CORS")
        r = c.options(
            "/api/cities",
            headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "GET"},
        )
        check(
            "foreign origin gets no CORS grant",
            r.headers.get("access-control-allow-origin") not in ("*", "https://evil.example"),
            r.headers.get("access-control-allow-origin"),
        )

        print("Rate limiting (failed log-ins, no account exists for the address)")
        creds = {"email": "rate-limit-probe@example.com", "password": "wrong-password-probe"}
        codes = [c.post("/api/auth/login", json=creds).status_code for _ in range(25)]
        first_429 = codes.index(429) + 1 if 429 in codes else None
        check(
            "auth endpoint rate-limits one client (20/min)",
            first_429 is not None,
            f"first 429 at #{first_429}",
        )
        spoof = c.post("/api/auth/login", json=creds, headers={"X-Real-IP": "203.0.113.7"}).status_code
        check(
            "a client-supplied X-Real-IP does not escape the limit",
            spoof == 429,
            f"{spoof} (429 = the edge overwrites X-Real-IP; 401 = spoofable)",
        )
        xff = c.post("/api/auth/login", json=creds, headers={"X-Forwarded-For": "203.0.113.8"}).status_code
        check("a client-supplied X-Forwarded-For does not escape the limit", xff == 429, xff)

        print("Latency (from this machine, one keep-alive connection)")
        latency["GET /health"] = timed(c, 20, "GET", "/health")
        latency["GET /ready (3 DB queries)"] = timed(c, 10, "GET", "/ready")
        latency["GET /api/restaurants/R001/menu"] = timed(
            c, 10, "GET", "/api/restaurants/R001/menu", headers=auth
        )
        t0 = time.perf_counter()
        c.post("/mcp", json=INIT, headers={**MCP_HEADERS, **auth})
        latency["POST /mcp initialize"] = [(time.perf_counter() - t0) * 1000]
        for k, xs in latency.items():
            print(f"    {k:34} n={len(xs):2}  p50 {statistics.median(xs):6.0f} ms  max {max(xs):6.0f} ms")

    left = None
    if args.cleanup_db_env:
        url = os.environ.get(args.cleanup_db_env)
        if not url:
            sys.exit(f"{args.cleanup_db_env} is not set")
        left = cleanup(url, user_ids, started, args.allow_remote_cleanup)
    passed = sum(x["passed"] for x in checks)
    print(f"\n{passed}/{len(checks)} checks passed; users created {len(user_ids)}; left behind {left}")
    if args.out:
        report = {
            "server": base,
            "checks": checks,
            "latency_ms": {
                k: {"n": len(v), "p50": round(statistics.median(v)), "max": round(max(v))}
                for k, v in latency.items()
            },
            "users_created": len(user_ids),
            "cleanup_left_behind": left,
        }
        with open(args.out, "w") as f:
            json.dump(report, f, indent=2)
    return 0 if passed == len(checks) else 1


if __name__ == "__main__":
    sys.exit(main())
