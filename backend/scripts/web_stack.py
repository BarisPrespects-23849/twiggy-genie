"""The real backend for the web app, on this machine only: FastAPI, the services, the MCP server, Genie and
local Postgres with the competition catalogue. Only the language model is scripted (scripts/web_messages.py).

    uv run python -m scripts.web_stack                          # port 8010, database twiggy_web_dev
    uv run python -m scripts.web_stack --db twiggy_web_test     # a second one, for the browser tests

No model can be reached: `.env` is not read, no provider is built, and this process refuses to open a
connection to any other machine. The database must be local and is created if missing. Nothing in it is
ever deleted here.

A small control page on the next port (127.0.0.1 only) lets a person or a test change what cannot be
changed from the browser:

    curl -X POST 'localhost:8011/model?mode=slow&seconds=6'     # ok | slow | down
    curl -X POST 'localhost:8011/clock?minutes=11'              # moves the server's clock forward
    curl -X POST 'localhost:8011/weather?feels=38&rain=0'       # the same in every city; ?off for none
    curl localhost:8011/                                        # the state now, and every known message
"""

import argparse
import itertools
import json
import re
import socket
import threading
import time
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qsl, urlsplit

import uvicorn
from sqlalchemy import text

from app.chat.weather import Weather
from app.core.config import Settings
from app.genie.agent import Genie
from app.genie.client import LLMClient
from app.genie.llm import LLMRequest, LLMResponse, ProviderError, Usage
from app.genie.models import REGISTRY, Quota
from app.genie.pacing import Ledger, Pacer
from app.genie.providers.mock import ScriptedProvider
from app.genie.telemetry import Telemetry
from app.main import create_app
from scripts.genie_eval.harness import prepare_database
from scripts.genie_eval.mock_model import said
from scripts.web_messages import MESSAGES, reading_for

# The free plan's limits (15 requests a minute for everybody together) would only get in the way here.
NO_QUOTA = Quota(rpm=100_000, tpm=1_000_000_000, rpd=1_000_000)
OPEN_ANSWER = "This is a test answer: no language model is connected, so I can't answer open questions here."


def only_this_machine() -> None:
    """Every Python client in this process, a model SDK included, fails if it leaves this machine."""
    connect = socket.socket.connect

    def guarded(self: socket.socket, address: Any) -> None:
        if self.family != socket.AF_UNIX and address[0] not in ("127.0.0.1", "::1", "localhost"):
            raise ConnectionRefusedError("the local web stack opens no connection to another machine")
        connect(self, address)

    socket.socket.connect = guarded  # type: ignore[method-assign]


class MovableClock:
    """The real time plus whatever the control page added, so a price can expire without a wait."""

    def __init__(self) -> None:
        self.ahead = timedelta()

    def now(self) -> datetime:
        return datetime.now(UTC) + self.ahead


class Model:
    """The scripted model. `mode` is what the provider is like now."""

    def __init__(self, dishes: frozenset[str]) -> None:
        self.dishes = dishes
        self.mode, self.seconds = "ok", 4.0
        self.unknown: list[str] = []

    def __call__(self, request: LLMRequest) -> LLMResponse:
        if self.mode == "slow":
            time.sleep(self.seconds)
        if self.mode == "down":
            raise ProviderError("unavailable", "scripted outage", status=503)
        if request.tools:
            return LLMResponse(request.model, text=OPEN_ANSWER, usage=Usage(1, 1))
        message = said(request)
        reading = reading_for(message, self.dishes)
        if reading is None:
            self.unknown.append(message)
            print(f"  no scripted reading for: {message!r}", flush=True)
            raise ProviderError("unavailable", "no scripted reading", status=503)
        return LLMResponse(request.model, text=json.dumps(reading), usage=Usage(1, 1))


class Sky:
    """A stand-in for the weather service: none until somebody sets it."""

    now: tuple[float, float] | None = None

    async def __call__(self, lat: float, lng: float) -> dict[str, Any]:
        if self.now is None:
            return {}
        feels, rain = self.now
        code = 61 if rain else 1
        now = {
            "time": time.time(),
            "apparent_temperature": feels,
            "precipitation": rain,
            "weather_code": code,
        }
        return {"current": {**now, "precipitation": rain, "weather_code": code}}


def settings_for(db: str, port: int, args: argparse.Namespace) -> Settings:
    if not re.fullmatch(r"twiggy_web_[a-z]+", db):
        raise SystemExit("the web stack only uses databases called twiggy_web_…")
    return Settings(
        _env_file=None,  # type: ignore[call-arg]
        database_url=f"postgresql://localhost/{db}",  # type: ignore[arg-type]
        database_url_direct=None,
        app_env="development",
        allow_remote_database=False,
        genie_llm_enabled=False,
        genie_mcp_url=f"http://127.0.0.1:{port}/mcp",
        cors_origins="",  # the browser talks to the web app's own server only
        auth_rate_limit_per_minute=args.auth_limit,
        chat_messages_per_minute=args.chat_limit,
        sim_speed=args.sim_speed,
        password_hash_profile="fast" if db.endswith("_test") else "default",  # noqa: S106 - a mode name
    )


def control(port: int, model: Model, clock: MovableClock, sky: Sky) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def _state(self) -> None:
            body = {
                "model": {"mode": model.mode, "seconds": model.seconds, "unknown_messages": model.unknown},
                "clock_minutes_ahead": round(clock.ahead.total_seconds() / 60, 2),
                "messages": [shown for shown, _, _ in MESSAGES] + ["two <any dish of the catalogue> please"],
            }
            raw = json.dumps(body, indent=2, ensure_ascii=False).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:  # noqa: N802
            self._state()

        def do_POST(self) -> None:  # noqa: N802
            url = urlsplit(self.path)
            q = dict(parse_qsl(url.query))
            # A page in a browser cannot use this: it would send an Origin.
            if self.headers.get("Origin"):
                self.send_error(403)
                return
            if url.path == "/model" and q.get("mode") in ("ok", "slow", "down"):
                model.mode, model.seconds = q["mode"], min(float(q.get("seconds", 4)), 60.0)
            elif url.path == "/clock" and "minutes" in q:
                clock.ahead += timedelta(minutes=float(q["minutes"]))
            elif url.path == "/weather":
                sky.now = (float(q["feels"]), float(q.get("rain", 0))) if "feels" in q else None
            elif url.path == "/reset":
                sky.now = None
                model.mode, model.seconds, model.unknown = "ok", 4.0, []
                clock.ahead = timedelta()
            else:
                self.send_error(404)
                return
            self._state()

        def log_message(self, *_: Any) -> None:
            pass

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--db", default="twiggy_web_dev")
    p.add_argument("--port", type=int, default=8010)
    p.add_argument("--sim-speed", type=float, default=3.0, help="3: a 30-minute delivery takes 10 minutes")
    p.add_argument("--auth-limit", type=int, default=20, help="sign-ups and log-ins a minute")
    p.add_argument("--chat-limit", type=int, default=20, help="messages a minute, per person")
    args = p.parse_args()

    only_this_machine()
    settings = settings_for(args.db, args.port, args)
    engine = prepare_database(settings)
    with engine.connect() as conn:
        dishes = frozenset(conn.execute(text("SELECT DISTINCT lower(base_name) FROM dishes")).scalars())
    engine.dispose()
    model, clock = Model(dishes), MovableClock()
    llm = LLMClient(
        ScriptedProvider(model),
        Pacer(Ledger(None, budget=None), max_wait_s=0.0, quotas=dict.fromkeys(REGISTRY, NO_QUOTA)),
        Telemetry(keep=200),
        max_retries=0,
    )
    sky = Sky()
    ticks = itertools.count(0, 24 * 3600)  # every look is a new day for it: what is set here holds at once
    weather = Weather(sky, clock=lambda: float(next(ticks)))
    app = create_app(settings, clock=clock, genie=Genie(llm, strict_replies=True), weather=weather)
    page = control(args.port + 1, model, clock, sky)
    threading.Thread(target=page.serve_forever, daemon=True).start()
    print(
        f"Backend  http://127.0.0.1:{args.port}   database {args.db}, scripted model, no outside connection\n"
        f"Control  http://127.0.0.1:{args.port + 1}   known messages, model mode, clock",
        flush=True,
    )
    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning", timeout_graceful_shutdown=3)


if __name__ == "__main__":
    main()
