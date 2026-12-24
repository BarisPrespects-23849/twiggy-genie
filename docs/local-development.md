# The web app on your machine

The real app, backend, MCP server and database, with the competition catalogue. Only the language model is scripted: it knows
the messages listed below, and Genie says honestly that it can't understand any other. No request leaves the machine.

## Once

You need [uv](https://docs.astral.sh/uv/), local Postgres, and the dataset in `twiggy_genie_v1/` (`scripts/fetch_dataset.sh <url>`).

```bash
cd backend && uv sync
cd ../frontend
export PATH="$(../scripts/local_node.sh):$PATH"     # Node 24, only for this project
npm ci
```

## Start

Two terminals, from the repository's folder.

```bash
# 1: backend, MCP server and database (made and filled at the first start)
cd backend
uv run python -m scripts.web_stack
```

```bash
# 2: the app
cd frontend
export PATH="$(../scripts/local_node.sh):$PATH"
npm run dev
```

Open **http://localhost:3000** (not 127.0.0.1: the app accepts requests from exactly this address) and create an account.
Use an invented email address; nothing is sent to it.

`backend/.env` is **not read** by this script, so it can touch neither Neon nor a model provider. The database is
`twiggy_web_dev`. Stopping and starting again keeps it, with your account.

## What you can say

In every city: a number and any dish of the catalogue, such as "two dabeli please", "butter chicken" or "ek vada pav laga do". Genie then finds
out whether it is sold where you are. The other sentences are below; what they lead to depends on the city, because no city has every
kind of food. Capitals and a full stop at the end don't matter. The numbers for minutes and rupees can be changed.

| To see | Say |
|---|---|
| Options | Something spicy for dinner, within 40 minutes. The best rated dish under ₹250. Paneer, but not too spicy. Dessert that arrives fast. Something that arrives within 30 minutes. Show me desserts. Show me South Indian food (or another cuisine) |
| Ordering | A masala dosa, please. two idli sambar please. one paneer butter masala please. one gulab jamun please |
| Both amounts to approve (above your budget **and** above ₹2,000) | 20 masala dosa please |
| Changing | make it two. swap it for something less spicy. something cheaper. less spicy. something faster |
| Answering | 1, 2 or 3. yes. no. maybe (which is no yes). haan |
| Checkout and after | checkout. track my order. cancel my order |
| Egg | one egg fried rice please, once as a vegetarian and once with "Everything". I want something with egg |
| Allergies and diet | Chinese food, I am allergic to soy. Something for dinner, I am allergic to sesame. I am Jain, show me something for lunch |
| Limits | Something under ₹150, then: one paneer butter masala please |
| Nothing found | a pizza please. one chicken biryani please |
| Hinglish | ek masala dosa mangwao. kuch teekha dikhao |
| A question back | I am hungry |
| Known weaknesses | the messages in [genie-conversation-backlog.md](genie-conversation-backlog.md) |

Numbers, yes, no, "make it two", "something cheaper", "less spicy", "something faster", "checkout" and the messages about an order
are read by Genie's own code, without a model.

## Making trouble on purpose

A small control page, on this machine only:

```bash
curl -X POST 'localhost:8011/model?mode=slow&seconds=8'   # a slow model: reload the page while Genie works
curl -X POST 'localhost:8011/model?mode=down'             # no model: Genie says so and keeps the cart
curl -X POST 'localhost:8011/clock?minutes=11'            # with an order waiting for a yes: its price has expired
curl -X POST 'localhost:8011/reset'                       # model and clock back to normal
curl localhost:8011/                                      # the state, and every known message
```

Orders move three times faster than life (`--sim-speed`). Cancel within the first minute, before the kitchen starts.

## Checks

```bash
cd frontend
export PLAYWRIGHT_BROWSERS_PATH="$PWD/../.tools/ms-playwright"   # once: npm run e2e needs `playwright install chromium-headless-shell`
npm run typecheck && npm run lint && npm test && npm run fixtures:check
npm run build:check      # production build; fails if it holds sample data or a prototype route
npm run e2e:live         # the real app and backend, on ports 3200 and 8020 with the database twiggy_web_test
npm run e2e              # the prototype
node scripts/check-stream.mjs 100   # after a build: a stream of 100 seconds passes the app's server without buffering
```

## The simulated prototype

`npm run prototype` opens the design prototype on **http://127.0.0.1:3100**: invented food, scripted replies, no backend. A strip
at the top of every page says so. It exists for visual comparison only. The app itself answers 404 at `/prototype`, and
its build doesn't contain it.
