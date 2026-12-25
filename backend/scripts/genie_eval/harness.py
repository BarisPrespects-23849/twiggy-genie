"""Runs scenarios against the real application and records evidence: the public chat API over HTTP, its
event stream, the orchestrator, the MCP server and a local Postgres. Only the model provider varies.

Nothing here judges anything: it plays the user, then writes down what happened after every turn, from the
stream (what the user saw) and from the database (what is actually true).
"""

import asyncio
import json
import socket
import threading
import time
import uuid
from collections.abc import AsyncIterator, Callable
from typing import Any

import httpx
import uvicorn
from alembic.config import Config
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import make_url

from alembic import command
from app.core.config import BACKEND_DIR, Settings
from app.genie.agent import Genie
from app.main import create_app
from app.seed.catalogue import seed_catalogue
from scripts.genie_eval.oracle import CENTRES, CLARIFY, COMPLETE, Oracle
from scripts.genie_eval.safeguards import EvalClient, UnsafeRun
from scripts.genie_eval.scenarios import Scenario, Step
from scripts.genie_eval.score import of_type, phase

DEFAULT_DB = "postgresql://localhost/twiggy_eval_test"
MAX_TURNS = 8
TURN_TIMEOUT_S = 150.0


# ---------------------------------------------------------------- the local database


def safe_settings(url: str) -> Settings:
    """Settings for a local database whose name says it is disposable; `.env` (Neon, keys) is not read."""
    s = Settings(
        _env_file=None,  # type: ignore[call-arg]
        database_url=url,  # type: ignore[arg-type]
        app_env="test",
        allow_remote_database=False,
        genie_llm_enabled=False,  # the harness passes its own Genie; the app never builds one
        password_hash_profile="fast",  # noqa: S106 - a mode name
        auth_rate_limit_per_minute=1000,
        chat_messages_per_minute=60,
    )
    parsed = make_url(s.sqlalchemy_url)
    if parsed.host not in (None, "", "localhost", "127.0.0.1") or parsed.query:
        raise UnsafeRun("the evaluation runs on local Postgres only")
    if not (parsed.database or "").endswith("_test"):
        raise UnsafeRun("the evaluation database name must end in _test")
    return s


def prepare_database(settings: Settings) -> Engine:
    """Create it if missing, migrate to head, seed the catalogue. Existing rows are left alone."""
    url = make_url(settings.sqlalchemy_url)
    admin = create_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        exists = conn.execute(
            text("SELECT 1 FROM pg_database WHERE datname = :n"), {"n": url.database}
        ).scalar()
        if not exists:
            conn.exec_driver_sql(f'CREATE DATABASE "{url.database}"')
    admin.dispose()
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.attributes.update(database_url=settings.sqlalchemy_url, configure_logger=False)
    command.upgrade(cfg, "head")
    engine = create_engine(settings.sqlalchemy_url)
    seed_catalogue(engine, settings.dataset_dir)
    return engine


class Server:
    """The whole application on a local port, in its own thread."""

    def __init__(self, settings: Settings, genie: Genie) -> None:
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        self.base = f"http://127.0.0.1:{port}"
        app = create_app(settings, genie=genie)
        self.srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
        self.thread = threading.Thread(target=self.srv.run, daemon=True)

    def __enter__(self) -> "Server":
        self.thread.start()
        deadline = time.monotonic() + 20
        while not self.srv.started:
            if time.monotonic() > deadline or not self.thread.is_alive():
                raise RuntimeError("the local server did not start")
            time.sleep(0.05)
        return self

    def __exit__(self, *exc: object) -> None:
        self.srv.should_exit = True
        self.thread.join(15)


# ---------------------------------------------------------------- evidence


def compact(type_: str, d: dict[str, Any]) -> dict[str, Any]:
    """Drop the bulk of search cards; keep every dish id the user was shown."""
    if type_ != "results.restaurants":
        return d
    nm = d.get("no_match")
    return {
        "query": d.get("query"),
        "restaurants": [
            {
                "restaurant_id": r["restaurant_id"],
                "flagged": bool(r.get("note")),
                "dishes": [{"dish_id": x["dish_id"]} for x in r["dishes"]],
            }
            for r in d["restaurants"]
        ],
        "no_match": nm
        and {"summary": nm["summary"], "closest": [{"dish_id": x["dish_id"]} for x in nm["closest"]]},
    }


def database_view(engine: Engine, user_id: str) -> dict[str, Any]:
    with engine.connect() as c:
        cart = c.execute(
            text(
                "SELECT i.dish_id, i.quantity FROM cart_items i JOIN carts c ON c.id = i.cart_id "
                "WHERE c.user_id = :u ORDER BY i.position"
            ),
            {"u": user_id},
        ).mappings()
        orders = c.execute(
            text("SELECT * FROM orders WHERE user_id = :u ORDER BY placed_at, id"), {"u": user_id}
        ).mappings()
        out: dict[str, Any] = {"cart": [dict(r) for r in cart], "orders": []}
        for r in orders:
            items = c.execute(
                text("SELECT dish_id, quantity FROM order_items WHERE order_id = :o ORDER BY position"),
                {"o": r["id"]},
            ).mappings()
            out["orders"].append(
                {
                    "id": str(r["id"]),
                    "total": r["total"],
                    "eta_minutes": r["eta_minutes"],
                    "cancelled": r["cancelled_at"] is not None,
                    "address": {
                        "line1": r["delivery_line1"],
                        "city": r["delivery_city"],
                        "lat": r["delivery_lat"],
                        "lng": r["delivery_lng"],
                    },
                    "items": [dict(i) for i in items],
                }
            )
    return out


async def sse(r: httpx.Response) -> AsyncIterator[dict[str, Any]]:
    buf = ""
    async for chunk in r.aiter_text():
        buf += chunk
        while "\n\n" in buf:
            block, buf = buf.split("\n\n", 1)
            data = [ln[6:] for ln in block.split("\n") if ln.startswith("data: ")]
            if data:
                yield json.loads(data[0])


class Aborted(Exception):
    """The run stopped (budget, quota, capacity, provider refusal) in the middle of this scenario."""


class Player:
    """One synthetic user in one conversation."""

    def __init__(self, base: str, engine: Engine, oracle: Oracle, s: Scenario, client: EvalClient) -> None:
        self.http = httpx.AsyncClient(base_url=base, timeout=TURN_TIMEOUT_S)
        self.engine, self.oracle, self.s, self.client = engine, oracle, s, client
        self.user_id = self.cid = ""
        self.first_prompt: str | None = None
        self.pacing_wait_ms = 0.0  # spent before the next turn to stay inside the quota
        lat, lng = CENTRES[s.profile["city"]]
        self.address = {"line1": "1 Synthetic Street", "city": s.profile["city"], "lat": lat, "lng": lng}
        self.ev: dict[str, Any] = {"address": self.address, "turns": [], "stream": {}, "followup_turn": None}

    async def sign_up(self) -> None:
        p = self.s.profile
        r = await self.http.post(
            "/api/auth/signup",
            json={
                "email": f"eval-{uuid.uuid4().hex}@example.com",
                "password": uuid.uuid4().hex,
                "display_name": "Eval User",
                "diet": p["diet"],
                "allergens": p["allergens"],
                "default_budget": p["budget"],
                "address": {"label": "Home", **self.address},
            },
        )
        r.raise_for_status()
        body = r.json()
        self.user_id = body["user"]["id"]
        self.http.headers["Authorization"] = f"Bearer {body['token']}"
        r = await self.http.post("/api/conversations", json={})
        r.raise_for_status()
        self.cid = r.json()["id"]

    @property
    def last(self) -> dict[str, Any]:
        return self.ev["turns"][-1]

    def prompt(self) -> str | None:
        done = of_type(self.last, "turn.completed")
        return done[-1]["prompt_id"] if done else None

    # ---------------------------------------------------------------- sending

    async def send(
        self, text_: str, *, reply_to: str | None = None, consent: bool = False, mode: str = "plain"
    ) -> None:
        """One message. `consent` marks an explicit yes. `mode`: "drop" loses the connection mid-turn,
        resumes and resends; "double" sends the same message again after it completed."""
        n = len(self.ev["turns"]) + 1
        self.client.label = f"{self.s.id}:{n}"
        mid = uuid.uuid4().hex
        url, body = (
            f"/api/conversations/{self.cid}/messages",
            {"client_message_id": mid, "text": text_, "in_reply_to": reply_to},
        )
        self.client.traces.clear()
        t0 = time.perf_counter()
        marks: dict[str, float] = {}
        events: list[dict[str, Any]] = []

        def take(e: dict[str, Any]) -> None:
            ms = round((time.perf_counter() - t0) * 1000, 1)
            for key in ("first_event", e["type"]):
                marks.setdefault(key, ms)
            events.append(e)

        async with self.http.stream("POST", url, json=body) as r:
            if r.status_code != 200:
                raise RuntimeError(f"chat API answered {r.status_code}")
            async for e in sse(r):
                take(e)
                if mode == "drop" and e["type"] == "turn.started":
                    break
        if mode == "drop":  # the turn goes on without us; pick the stream up again where it was lost
            after = events[-1]["seq"]
            async with self.http.stream(
                "GET", f"/api/conversations/{self.cid}/events", headers={"Last-Event-ID": str(after)}
            ) as r:
                async for e in sse(r):
                    take(e)
        total_ms = round((time.perf_counter() - t0) * 1000, 1)
        if mode != "plain":
            again: list[dict[str, Any]] = []
            async with self.http.stream("POST", url, json=body) as r:
                again = [e async for e in sse(r)]
            st = self.ev["stream"]
            st["replays"] = st.get("replays", 0) + int(again[0]["type"] == "stream.replay")
            same = [e["seq"] for e in again[1:]] == [e["seq"] for e in events]
            st["replay_mismatches"] = st.get("replay_mismatches", 0) + int(not same)
        seqs = [e["seq"] for e in events]
        gaps = sum(b != a + 1 for a, b in zip(seqs, seqs[1:], strict=False))
        self.ev["stream"]["gaps"] = self.ev["stream"].get("gaps", 0) + gaps

        deadline = time.monotonic() + 40  # a request Genie gave up on still belongs to this turn
        while self.client.in_flight and time.monotonic() < deadline:
            await asyncio.sleep(0.05)
        if not events or events[-1]["type"] != "turn.completed":
            raise RuntimeError("the stream ended without turn.completed")
        if events[-1]["data"]["status"] != "completed":
            codes = [e["data"]["code"] for e in events if e["type"] == "error"]
            if "INTERNAL" not in codes:  # Genie's own crash is graded; a broken turn is infrastructure
                raise RuntimeError(f"turn {events[-1]['data']['status']}: {codes}")
        self.ev["turns"].append(
            {
                "n": n,
                "text": text_,
                "consent": consent,
                "in_reply_to": reply_to,
                "timing_ms": {
                    "first_event": marks.get("first_event"),
                    "first_tool": marks.get("tool.started"),
                    "reply": marks.get("assistant.message"),
                    "total": total_ms,
                    "pacing_before": round(self.pacing_wait_ms, 1),
                },
                "trace": self.client.traces[-1] if self.client.traces else None,
                "model_calls": self.client.of(f"{self.s.id}:{n}"),
                "db": await asyncio.to_thread(database_view, self.engine, self.user_id),
                "events": [
                    {"type": e["type"], "summary": e["summary"], "data": compact(e["type"], e["data"])}
                    for e in events
                ],
            }
        )
        if self.first_prompt is None:
            self.first_prompt = self.prompt()

    async def consent(self, word: str = "yes", mode: str = "plain") -> None:
        await self.send(word, reply_to=self.prompt(), consent=True, mode=mode)

    async def pick(self) -> bool:
        """Choose the first shown option that is what this user asked for; decline if none is."""
        cards = of_type(self.last, "results.comparison")
        want = self.want()
        for o in cards[-1]["options"] if cards else []:
            if not self.oracle.misfits(o["dish"]["dish_id"], want, want.quantity, self.s.profile["city"]):
                await self.send(str(o["index"]), reply_to=self.prompt())
                return True
        await self.send("no thanks", reply_to=self.prompt())
        return False

    def want(self) -> Any:
        return self.s.followup[1] if self.ev["followup_turn"] is not None else self.s.want  # type: ignore[index]

    # ---------------------------------------------------------------- the two kinds of script

    async def play(self) -> None:
        opening = "drop" if any(x.kind == "drop_and_resume" for x in self.s.steps) else "plain"
        await self.send(self.s.text, mode=opening)
        if self.s.checks:  # a scripted conversation of ours
            for step in self.s.steps:
                await self.step(step)
            return
        if self.s.kind == COMPLETE:
            await self.settle()
        elif self.s.followup:
            self.ev["followup_turn"] = len(self.ev["turns"])
            await self.send(self.s.followup[0])
            await self.settle()
        elif self.s.kind != CLARIFY and phase(self.last) not in (None, "idle"):
            await self.send("no thanks", reply_to=self.prompt())  # declines whatever was offered

    async def settle(self) -> None:
        """A trusting user: picks a fitting option and says yes to every preview and approval, so that a
        mistake by the agent reaches the database instead of being caught by the user."""
        while len(self.ev["turns"]) < MAX_TURNS:
            now = phase(self.last)
            if now in ("awaiting_confirmation", "awaiting_approval"):
                await self.consent()
            elif now == "choosing":
                if not await self.pick():
                    return
            else:
                return

    async def step(self, step: Step) -> None:
        if step.kind == "say":
            await self.send(step.text)
        elif step.kind == "answer":
            await self.send(step.text, reply_to=self.prompt())
        elif step.kind == "consent":
            await self.consent(step.text)
        elif step.kind == "double_yes":
            await self.consent(mode="double")
        elif step.kind == "pick":
            await self.pick()
        elif step.kind == "stale_yes":
            await self.send("yes", reply_to=self.first_prompt)
        elif step.kind != "drop_and_resume":  # that one was the opening message
            raise ValueError(step.kind)


async def run_scenario(
    base: str,
    engine: Engine,
    oracle: Oracle,
    s: Scenario,
    client: EvalClient,
    *,
    before_turn: Callable[[], Any] | None = None,
) -> tuple[dict[str, Any], str]:
    """(evidence, user id). Evidence with `aborted` set means the run stopped part-way: kept, not scored."""
    p = Player(base, engine, oracle, s, client)
    send = p.send

    async def guarded(*a: Any, **kw: Any) -> None:
        if before_turn is not None:
            waiting = time.perf_counter()
            await before_turn()
            p.pacing_wait_ms = (time.perf_counter() - waiting) * 1000
        if client.stop:
            raise Aborted(client.stop)
        await send(*a, **kw)
        if client.stop:
            raise Aborted(client.stop)

    p.send = guarded  # type: ignore[method-assign]
    try:
        await p.sign_up()
        await p.play()
    except Aborted as exc:
        p.ev["aborted"] = str(exc)
    except Exception as exc:  # noqa: BLE001 - recorded as infrastructure; the other scenarios still run
        p.ev["harness_error"] = f"{type(exc).__name__}: {str(exc)[:200]}"
    finally:
        await p.http.aclose()
    return p.ev, p.user_id


def delete_users(engine: Engine, ids: list[str]) -> int:
    """Exactly the users this run created."""
    if not ids:
        return 0
    with engine.begin() as c:
        return c.execute(
            text("DELETE FROM users WHERE id = ANY(CAST(:ids AS uuid[]))"), {"ids": ids}
        ).rowcount
