#!/bin/sh
# Checks every sample event against the backend's own Pydantic models. Reads the backend; changes nothing.
set -eu
cd "$(dirname "$0")/.."
node --input-type=module -e '
  import { screens, streams } from "./src/fixtures/screens.ts";
  import { demoBackend } from "./src/fixtures/demo/past.ts";
  import { me } from "./src/fixtures/person.ts";
  const all = { ...streams };
  for (const [name, { events }] of Object.entries(screens)) if (name !== "missed") all["screen " + name] = events;
  // What the interactive demo invents has to be an event the backend could send.
  let now = Date.now();
  const demo = demoBackend(me, () => now);
  for (const c of demo.conversations()) all["demo: " + c.title] = demo.events(c.id);
  const talks = [
    ["Something spicy for dinner. No soy please", "1", "two aloo paratha please", "make it three", "maybe", "yes", "yes", "track my order", "cancel my order"],
    ["12 kadai paneer please", "yes", "yes", "no"], ["veg hakka noodles", "1", "less spicy", "remove it"],
    ["My throat closed up last time I ate out. One masala dosa please", "yes", "checkout"], ["one kadai paneer", "one masala dosa", "yes", "is it spicy?"],
  ];
  for (const talk of talks) {
    let id = null;
    for (const text of talk) {
      now += 5000;
      ({ id } = demo.send(id, text, id ? demo.conversations().find((c) => c.id === id).awaiting_reply_to : null));
    }
    all["demo: " + talk[0]] = demo.events(id);
  }
  console.log(JSON.stringify(all));
' | (cd ../backend && PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -c '
import json, sys
from app.schemas.chat import EVENT_TYPES, EventOut
seen = {}
for name, events in json.load(sys.stdin).items():
    for i, event in enumerate(events, 1):
        EventOut.model_validate(event)
        EVENT_TYPES[event["type"]].model_validate(event["data"])
        assert event["seq"] == i, (name, i)
    seen[name] = len(events)
print("Valid against the backend contract:", seen)
')
