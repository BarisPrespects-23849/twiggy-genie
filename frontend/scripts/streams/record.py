"""Records what the real backend streams, for use as test data. Run through scripts/record-streams.sh.

The app, the MCP server, the services and the event translation are the backend's own. Only three things are
not: the catalogue (invented, see catalogue.py), the language model (a table of scripted readings, no network)
and the clock (moved by hand, so an order can be on its way a moment after it was placed).
"""

import json
import os
import re
import sys
import threading
import time
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

DB = "postgresql://localhost/twiggy_streams_tmp"
assert os.environ["DATABASE_URL"] == os.environ["DATABASE_URL_DIRECT"] == DB, "only the throwaway database"
assert not os.environ.get("GEMINI_API_KEY") and not os.environ.get("GROQ_API_KEY"), "no model keys"

import httpx  # noqa: E402
import uvicorn  # noqa: E402
from app.core.config import get_settings  # noqa: E402
from app.genie.llm import LLMResponse  # noqa: E402
from app.main import create_app  # noqa: E402
from tests.test_genie_agent import Brain, I, genie_with  # noqa: E402

START = datetime(2026, 12, 23, 14, 5, tzinfo=UTC)  # 19:35 in India
PORT = 8124
OUT = Path(sys.argv[1])


class HandClock:
    def __init__(self) -> None:
        self.at = START

    def now(self) -> datetime:
        return self.at


SPICY = "Something spicy for dinner, within 40 minutes. No soy please, my friend is allergic."
PAIR = "Two aloo paratha and one jeera rice"
READINGS = {
    SPICY: I(intent="browse", spice="spicy", max_eta_minutes=40, allergens_mentioned=["soy"]),
    "Something mild to go with it": I(intent="browse", spice="mild"),
    PAIR: I(items=[{"dish": "aloo paratha", "quantity": 2}, {"dish": "jeera rice", "quantity": 1}]),
    "One masala dosa please": I(items=[{"dish": "masala dosa", "quantity": 1}]),
    "Is it spicy?": I(intent="question"),
    "Is it any good?": I(intent="question"),
    "Veg hakka noodles please": I(items=[{"dish": "hakka noodles", "quantity": 1}]),
    "One lemon rice please": I(items=[{"dish": "lemon rice", "quantity": 1}]),
    "Show me South Indian food": I(intent="browse", cuisine="South Indian"),
    "12 kadai paneer please": I(items=[{"dish": "kadai paneer", "quantity": 12}]),
    "Bhai ek rasmalai bhej do": I(items=[{"dish": "rasmalai", "quantity": 1}], language="hinglish"),
}

# name: (profile changes, [(message, answers the open question?, minutes to wait before it)])
ORDER = [("One masala dosa please", False, 0)]
CONVERSATIONS: dict[str, tuple[dict, list[tuple[str, bool, float]]]] = {
    "dinner": ({}, [
        (SPICY, False, 0), ("1", True, 1), ("Something mild to go with it", True, 1), (PAIR, True, 1),
        ("yes", True, 0.5), ("yes", True, 0.3), ("track my order", False, 31), ("track my order", False, 20),
    ]),
    "maybe": ({}, [*ORDER, ("maybe", True, 0.5), ("yes", True, 0.5)]),
    "held": ({}, [*ORDER, ("Is it spicy?", True, 1)]),
    "trouble": ({}, [*ORDER, ("Is it any good?", True, 1)]),
    "declined": ({}, [*ORDER, ("no", True, 1)]),
    "late": ({}, [*ORDER, ("yes", True, 11)]),
    "cancelled": ({}, [*ORDER, ("yes", True, 1), ("cancel my order", False, 0.5)]),
    "noodles": ({"allergens": ["peanut", "soy"]}, [("Veg hakka noodles please", False, 0)]),
    "lemon": ({}, [("One lemon rice please", False, 0)]),
    "south": ({}, [("Show me South Indian food", False, 0)]),
    "feast": ({}, [("12 kadai paneer please", False, 0), ("yes", True, 1), ("yes", True, 1), ("yes", True, 1)]),
    "meetha": ({"allergens": []}, [("Bhai ek rasmalai bhej do", False, 0), ("haan", True, 1)]),
}  # fmt: skip


class Scripted(Brain):
    def __call__(self, request):  # noqa: ANN001, ANN204
        if request.tools:  # an open question: one is answered, the other makes the model fail
            if "spicy" in (request.messages[-1].text or ""):
                return LLMResponse(request.model, text="Masala Dosa is mild.")
            raise RuntimeError("the model broke")
        try:
            return super().__call__(request)
        except KeyError as unscripted:
            raise SystemExit(f"no reading for {unscripted}") from None


def person(changes: dict) -> httpx.Client:
    api = httpx.Client(base_url=f"http://127.0.0.1:{PORT}", timeout=60)
    body = {
        "email": f"sample-{uuid.uuid4().hex[:8]}@example.com", "password": uuid.uuid4().hex,
        "display_name": "Ananya", "diet": "veg", "allergens": ["peanut"], "default_budget": 500,
        "address": {"line1": "14 Sample Street, Indiranagar", "city": "Bengaluru", "lat": 12.9716, "lng": 77.6412},
        **changes,
    }  # fmt: skip
    r = api.post("/api/auth/signup", json=body)
    assert r.status_code < 300, r.text
    api.headers["Authorization"] = "Bearer " + r.json()["token"]
    return api


def talk(api: httpx.Client, lines: list[tuple[str, bool, float]], clock: HandClock) -> list[dict]:
    clock.at = START
    cid = api.post("/api/conversations", json={}).json()["id"]
    events: list[dict] = []
    prompt = None
    for text, answers, wait in lines:
        clock.at += timedelta(minutes=wait)
        began, real = clock.at, None
        body = {"client_message_id": uuid.uuid4().hex, "text": text, "in_reply_to": prompt if answers else None}
        with api.stream("POST", f"/api/conversations/{cid}/messages", json=body) as r:
            assert r.status_code == 200, r.read()
            for row in r.iter_lines():
                if row.startswith("data:") and (event := json.loads(row[5:])).get("seq"):
                    # The event's own time comes from the wall clock: keep the pace, move it to our evening.
                    at = datetime.fromisoformat(event["at"].replace("Z", "+00:00"))
                    real = real or at
                    event["at"] = (began + (at - real)).isoformat().replace("+00:00", "Z")
                    events.append(event)
        prompt = events[-1]["data"].get("prompt_id")
    return events


def neutral(events: list[dict]) -> list[dict]:
    """Random ids become countable ones, so a new recording differs only where behaviour differs."""
    seen: dict[str, str] = {}

    def swap(m: re.Match[str]) -> str:
        found = m.group(0)
        if found not in seen:
            n = len(seen) + 1
            seen[found] = f"q_sample{n:02d}" if found.startswith("q_") else (
                f"{n:032d}" if "-" not in found else f"00000000-0000-4000-8000-{n:012d}")  # fmt: skip
        return seen[found]

    text = json.dumps(events, ensure_ascii=False)
    ids = r"q_[A-Za-z0-9_-]{8}(?=\")|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|(?<=\")[0-9a-f]{32}(?=\")"
    return json.loads(re.sub(ids, swap, text))


def main() -> None:
    clock = HandClock()
    genie = genie_with(Scripted(READINGS), strict_replies=True, clock=lambda: clock.now().timestamp())[0]
    server = uvicorn.Server(uvicorn.Config(create_app(get_settings(), clock=clock, genie=genie),
                                           host="127.0.0.1", port=PORT, log_level="warning"))  # fmt: skip
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        time.sleep(0.05)
    for name, (changes, lines) in CONVERSATIONS.items():
        events = neutral(talk(person(changes), lines, clock))
        rows = ",\n".join(json.dumps(e, ensure_ascii=False) for e in events)
        (OUT / f"{name}.json").write_text(f"[\n{rows}\n]\n", encoding="utf-8")
        print(f"== {name}: {len(events)} events")
        for e in events:
            if e["type"] in ("message.received", "assistant.message"):
                print("  ", "you  " if e["type"] == "message.received" else "genie", e["data"]["text"])
            elif os.environ.get("SHOW"):
                print("       ", e["seq"], e["type"], e["summary"], e["data"].get("prompt_id", ""))
    server.should_exit = True


main()
