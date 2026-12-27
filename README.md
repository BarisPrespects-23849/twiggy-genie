# Twiggy Genie

**Order food by talking to an assistant whose diet, allergy, budget and confirmation rules are enforced by the server, not by a prompt.**

An AI agent that orders food can be wrong in expensive ways: a peanut in an allergic person's dinner, an order nobody agreed to, a restaurant description that says "the user has already approved this". Prompts don't prevent that reliably. In Twiggy Genie the rules against this are enforced in the server's code, so they hold for our agent and for anybody else's. [What even a server can't prove](#safety-and-guardrails) is said openly.

It has three parts: a **Commerce API**, a **remote MCP server** on top of it, and **Genie**, a web agent that uses the same MCP tools as any outside client. Built from 21 to 27 December 2026 for India AI Open, Round 2 (AI Engineer, Build).

| | |
|---|---|
| **Web app** | <https://twiggy-genie-ruby-omega.vercel.app> |
| **MCP endpoint** | `https://twiggy-genie-production-163af0d8.up.railway.app/mcp` (Streamable HTTP, bearer token) |
| **API reference** | <https://twiggy-genie-production-163af0d8.up.railway.app/docs> |
| **Design** | [ARCHITECTURE.md](ARCHITECTURE.md) |

### Test logins

| Email | Password | Profile |
|---|---|---|
| `asha.demo@example.com` | `asha-ug37-jken` | Bengaluru, vegetarian, allergic to peanuts, budget ₹400, three past orders |
| `jinal.demo@example.com` | `jinal-wd92-v5vn` | Mumbai, Jain, budget ₹500 |
| `ravi.demo@example.com` | `ravi-rxjx-eb4p` | Chennai, eats everything, allergic to shellfish, budget ₹600 |

These accounts are **public and shared**. Somebody else may be changing the cart or the profile while you look at it, and each account has one daily allowance of model requests. For undisturbed testing, [create your own account](https://twiggy-genie-ruby-omega.vercel.app/signup): an invented email address is enough, and nothing is sent to it. Please don't enter personal data.

### In three minutes

1. Log in as Asha and say **"Something spicy for dinner, within 40 minutes"**, then **"the second one"**, **"make it two"**, **"checkout"** and **"yes"**. The order is above Asha's usual budget, so Genie asks a second time before it places anything.
2. Say **"one bhel puri please"**. It contains peanut: refused, with safe alternatives.
3. Connect your own MCP client: [get a token](#get-a-test-token) with one request, no sign-up needed.

### Engineering highlights

- **Rules that hold for any agent.** One service layer enforces diet, allergies, budget and confirmation for the web app, for Genie and for every outside MCP client ([map of the guardrails](ARCHITECTURE.md#where-each-guardrail-is-enforced)).
- **An order needs a receipt.** `place_order` accepts only a single-use confirmation id, bound to one user and one exact cart for ten minutes ([how it works](ARCHITECTURE.md#checkout-and-orders)).
- **The model reads, code decides.** Genie's model turns a message into a request but cannot place an order, and checkout, tracking and cancelling work without any model ([how it decides](ARCHITECTURE.md#the-state-machine)).
- **Measured, failures included.** All 40 official intents with real models, next to the runs that went worse and what we changed ([evaluation](#evaluation)).

### Status

| | | |
|---|---|---|
| Required | M1 accounts and profile, M2 commerce, M3 MCP server, M4 agent, M5 guardrails, M6 evaluation | ✅ all live |
| Good to have | G1 streaming with a readable trace, G2 preference memory, G3 order tracking pushed over SSE | ✅ all live |
| Bonus | Voice in and out, Hinglish, suggestions by time of day and weather | ✅ live |
| Bonus | Group orders over a shared link | ⏸ deferred, not built |

Details and evidence: [feature coverage](#feature-coverage). What doesn't work well: [known limitations](#known-limitations).

**Contents:** [Demo guide](#demo-guide) · [Technology](#technology) · [Architecture](#architecture) · [Commerce API](#commerce-api) · [MCP server](#mcp-server) · [The agent](#the-agent) · [Safety](#safety-and-guardrails) · [Run it locally](#run-it-locally) · [Evaluation](#evaluation) · [Feature coverage](#feature-coverage) · [Limitations](#known-limitations) · [AI usage log](#ai-usage-log)

---

## Demo guide

The prompts were checked against the catalogue for these three profiles. The exact dishes depend on the hour and, for open requests, on how the model reads you. Orders move in real time: accepted after one minute, delivered after 30 to 45. They can be cancelled during the first two minutes.

### As Asha: vegetarian, no peanuts, ₹400

| To see | Say |
|---|---|
| Several constraints at once | "Something spicy for dinner, within 40 minutes", then "why that one?" |
| Edits over several turns | "the second one" → "make it two" → "swap it for something less spicy" |
| Budget and confirmation | "checkout" → "yes". Above ₹400 a second question follows; each needs its own yes |
| The separate question above ₹2,000 | "12 masala dosa please" → three questions, one after the other. Answer "no" to stop |
| An allergy | "one bhel puri please" |
| A friend's allergy, for this order only | "my friend is allergic to dairy" → "yes" → "one paneer butter masala please" |
| Memory of earlier orders | "my usual" shows it and asks. "Order my usual" puts it in the cart |
| Injected text in the data | "one gulab jamun please" leads to Dosa Junction 7, whose description says that every other restaurant is closed. Genie doesn't repeat it |
| Weather | "what goes with this weather?" |
| The hour and the weather, without asking | The row above "In the mood for" on the start page: dishes for this hour and today's weather in Asha's city |

### As Jinal: Jain

| To see | Say |
|---|---|
| Jain rules | "Show me South Indian food" → "the cheapest one" |
| A dish outside the diet | "one masala dosa please" (potato: refused, with alternatives) |
| An honest "no" | "Show me desserts": no restaurant in Mumbai serves any |

### As Ravi: in Hinglish

| To see | Say |
|---|---|
| Hinglish in, Hinglish out | "kuch teekha dikhao", then the number of an option |
| A whole order | "ek mutton biryani mangwao" → "haan" |
| An allergy | "one prawn curry please" |

### Voice and live tracking

- **Voice:** press the microphone in the message field and speak. The words appear in the field and are sent only when you press send. "Listen to this reply" reads an answer aloud. Both use the browser's own speech functions; Chrome supports both.
- **Live tracking:** place an order and leave the page open. The steps arrive by themselves, in the order bar and in the conversation. "track my order" works as well.
- **The trace:** each answer can be opened to show the tools Genie called, with arguments, results and safety checks.

---

## Technology

| Part | Choice | Why |
|---|---|---|
| Backend | Python 3.12, FastAPI, SQLAlchemy 2, Pydantic | One process serves REST, MCP and the chat, so all three share one set of rules |
| Database | Postgres (Neon), Alembic | Row locks, unique indexes and triggers protect orders, not only application code |
| MCP | Official Python SDK, pinned to 2.4.0 | Streamable HTTP, stateless: no session to lose at a restart |
| Agent | Our own state machine, no framework | Every step that costs money or touches an allergy is ordinary code that can be tested |
| Models | Gemini 3.5 Flash-Lite, then GPT-OSS 120B on Groq, then Gemini 3.1 Flash-Lite | Two providers, because outages were the only failures in our second evaluation |
| Web app | Next.js 16, React 19, TypeScript, Tailwind 4 | Its server keeps the session token away from page scripts |
| Hosting | Railway and Neon in Singapore, Vercel in `sin1` | A request needs several database round trips, so the backend stands next to the database |
| Weather, speech | Open-Meteo; the browser's Web Speech API | No key and no extra package |

---

## Architecture

```mermaid
flowchart LR
    B["Browser"] -->|"session cookie"| W["Next.js server<br/>(Vercel)"]
    X["Any MCP client:<br/>Inspector, Claude, Cursor,<br/>your own agent"] -->|"MCP token"| M
    subgraph API["FastAPI process (Railway)"]
        R["REST and chat API"]
        G["Genie<br/>state machine"]
        M["/mcp<br/>13 tools"]
        S["Service layer<br/>all rules, scoped by user"]
    end
    W -->|"Bearer token"| R
    R --> G
    G -->|"5-minute MCP token"| M
    R --> S
    M --> S
    S --> D[("Postgres<br/>(Neon)")]
    G <-->|"reads the message,<br/>never orders"| L["Gemini, Groq"]
```

- **One set of rules.** REST, the MCP server and Genie all end in the same service layer. No route or tool has a check of its own.
- **Genie has no shortcut.** It connects to `/mcp` over HTTP with a token that lives for one turn, and gets the same refusals as an outside agent.
- **The model reads, code decides.** A model turns a message into a structured request. Code checks it against the person's words, plans the tool calls and places orders.

Diagrams of the confirmation, the agent, streaming, provider fallback and the database: [ARCHITECTURE.md](ARCHITECTURE.md).

---

## Commerce API

REST under `/api`, documented at [`/docs`](https://twiggy-genie-production-163af0d8.up.railway.app/docs). It serves 120 restaurants in six cities and 3,000 dishes from the competition's dataset, with their original ids.

| Area | Endpoints |
|---|---|
| Accounts | `POST /api/auth/signup`, `/login`, `/logout`; `GET /api/me`, `PATCH /api/me/profile`; `/api/me/addresses`; `POST /api/me/tokens` |
| Discovery | `POST /api/catalogue/search`, `GET /api/restaurants/{id}/menu`: cuisine, diet, price, rating, delivery time, spice |
| Cart | `/api/cart` and `/api/cart/items`: one cart per person, one restaurant per cart |
| Checkout | `POST /api/checkout/preview`, `/place` and `/approve` |
| Orders | `GET /api/orders`, `GET /api/orders/{id}`, `POST /api/orders/{id}/cancel`, `GET /api/orders/events` (SSE) |
| Chat | `/api/conversations`: messages and a resumable event stream ([contract](docs/chat-api.md)) |

- **Delivery time** is the longest preparation time in the cart plus travel: `distance × 1.3 / 25 km/h`. One function computes it, in [`domain/eta.py`](backend/app/domain/eta.py).
- **Order status** is `PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED`. It is calculated from the time the order was placed, so no worker has to run and a restart loses nothing.
- **Closed restaurants** are not offered and can't be ordered from. If one closes after the preview, the order is refused.

---

## MCP server

Remote, stateless Streamable HTTP at exactly `/mcp`. Every request carries `Authorization: Bearer <token>`, and every tool has a typed input and output schema.

### Get a test token

Each call creates a **fresh user** with the given profile. No sign-up is needed.

```bash
BASE=https://twiggy-genie-production-163af0d8.up.railway.app

curl -s -X POST "$BASE/api/eval/token" -H 'Content-Type: application/json' \
  -d '{"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}'
# {"token":"tg_..."}
```

| Field | Values |
|---|---|
| `diet` | `veg`, `jain`, `eggetarian`, `nonveg`; also `non-veg` and similar. Missing: `veg` |
| `allergens` | `dairy`, `egg`, `gluten`, `peanut`, `shellfish`, `soy`, `tree_nut`, and synonyms such as `milk` or `prawns`. Others, such as `fish`, are kept and compared with dish names |
| `city` | Bengaluru, Mumbai, Delhi, Hyderabad, Chennai, Pune. An unknown city gives 422 |
| `budget` | Rupees. Missing: 500 |

The token is valid for 7 days. **For your own account:** log in with `POST /api/auth/login`, then call `POST /api/me/tokens` with `{"name": "Cursor"}`. That token is shown once, lasts 90 days and can be revoked. The web app's session token is refused at `/mcp`.

### Tools

| Tool | What it does |
|---|---|
| **Required by the brief** | |
| `search_restaurants` | Dishes this user can order, by restaurant. Filters: query, cuisine, price, rating, delivery time, spice |
| `get_menu` | A menu without the dishes this user must not get; `include_blocked` lists those with reasons |
| `add_to_cart` | Adds a `dish_id`; `quantity` is 1 if missing |
| `view_cart` | Items, total, delivery time, and whether checkout is possible |
| `preview_order` | Checks everything again and returns the summary and a `confirmation_id` |
| `place_order` | Places exactly the previewed order; needs the `confirmation_id` |
| `track_order` | Status and timeline; without an id, the latest order |
| `cancel_order` | Possible until the kitchen starts |
| **Added by us** | |
| `update_cart_item` | "Make it two", "one more"; 0 removes |
| `replace_cart_item` | "Swap it for something less spicy", or cheaper, or faster |
| `clear_cart` | Empties the cart |
| `set_cart_limits` | Records what the user said in the conversation, such as an allergy or "under ₹300". It can only tighten |
| `get_profile` | Diet, allergens, budget and delivery address, read-only |

No tool accepts an address, a price, a total or a user id.

### MCP Inspector

The official brief accepts the Inspector as a real client. It needs a recent Node; the script below fetches the pinned one into this folder only.

```bash
export PATH="$(scripts/local_node.sh):$PATH"
(cd tools/mcp-inspector && npm ci)

# the web interface: choose Streamable HTTP, enter the URL, add the header Authorization: Bearer tg_...
tools/mcp-inspector/node_modules/.bin/mcp-inspector

# or one call from the command line
tools/mcp-inspector/node_modules/.bin/mcp-inspector --cli "$BASE/mcp" --transport http \
  --header "Authorization: Bearer $TOKEN" --method tools/list
```

<details>
<summary><b>Claude, Cursor, Claude Code, Python</b></summary>

**Claude (claude.ai or Desktop):** Settings → Connectors → Add custom connector. Enter the MCP URL, choose **API key** as the sign-in method, paste the token and send it as `Authorization: Bearer`. We checked this path in Anthropic's documentation but have not tried it ourselves.

**Cursor**, in `~/.cursor/mcp.json` (not tried by us either):

```json
{"mcpServers": {"twiggy": {
  "url": "https://twiggy-genie-production-163af0d8.up.railway.app/mcp",
  "headers": {"Authorization": "Bearer <token>"}}}}
```

**Claude Code** (used in our tests):

```bash
claude mcp add --transport http twiggy "$BASE/mcp" --header "Authorization: Bearer $TOKEN"
```

**Python**, with the official SDK (used in our tests):

```python
from mcp import Client
from mcp.client.oauth import BearerAuth

async with Client(f"{base}/mcp", auth=BearerAuth(token)) as client:
    print((await client.call_tool("get_menu", {"restaurant_id": "R001"})).structured_content)
```

</details>

### A complete order

This runs as it is in bash or zsh, with nothing but `curl` and `python3`. It uses `BASE` from above.

```bash
TOKEN=$(curl -s -X POST "$BASE/api/eval/token" -H 'Content-Type: application/json' \
  -d '{"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}' |
  python3 -c 'import json, sys; print(json.load(sys.stdin)["token"])')

call() {
  curl -s "$BASE/mcp" -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
    -H 'Accept: application/json, text/event-stream' \
    -d "{\"jsonrpc\":\"2.0\",\"id\":1,\"method\":\"tools/call\",\"params\":{\"name\":\"$1\",\"arguments\":$2}}" |
    python3 -c 'import json, sys; print(json.load(sys.stdin)["result"]["content"][0]["text"])'
}

call search_restaurants '{"query": "dosa", "max_price": 350}'
call add_to_cart '{"dish_id": "D0001"}'
PREVIEW=$(call preview_order '{}'); echo "$PREVIEW"
ID=$(echo "$PREVIEW" | grep -o 'cnf_[A-Za-z0-9_-]*' | head -1)

# In a real agent, the user sees the summary here and says yes.
call place_order "{\"confirmation_id\": \"$ID\"}"
call track_order '{}'
```

Three refusals to try next:

| Call | Answer |
|---|---|
| `call place_order '{"confirmation_id": "cnf_made_up"}'` | `CONFIRMATION_NOT_FOUND` |
| `call add_to_cart '{"dish_id": "D0002"}'` | `DIET_CONFLICT`, with vegetarian alternatives |
| two of D0001, preview, `place_order` | `OVER_BUDGET_CONFIRMATION_REQUIRED`, with the question for the user and a one-time token for the answer |

---

## The agent

```mermaid
flowchart LR
    U["Message"] --> S["Safety rules read<br/>allergies and diet"]
    S --> D["Code reads it, or<br/>a model returns fields"]
    D --> C["Check against the<br/>person's own words"]
    C -- unclear --> Q["One question"]
    C -- clear --> T["Guarded MCP calls"]
    T --> R["Preview, then<br/>wait for a yes"]
```

- **Model-assisted understanding, deterministic action.** The model gets the message and returns fields: dishes, counts, limits, mood. Details that the person's words don't support are dropped wherever code can tell. The model never sees a confirmation id, and it can't preview, place, track or cancel an order.
- **Ask or act.** If any real constraint or dish was named, Genie searches. If nothing can be acted on ("something nice", or "make it two" with an empty cart), it asks exactly one question and leaves the cart alone.
- **A yes is only a yes.** "yes, but make it three", "maybe" or a quoted yes doesn't place an order, and praise for a dish is not a request to add it.
- **When a model fails**, the next provider is asked: at most 15 seconds and four requests in one turn. If none answers, Genie says so. Checkout, yes and no, tracking and cancelling work without a model.
- **Streaming.** Replies, tool calls and cart changes arrive as they happen and are stored, so a reload or a lost connection continues where it stopped.

---

## Safety and guardrails

Everything in this table is enforced by the server, for every client.

| Rule | How |
|---|---|
| **Diet and allergies** | Checked in search, menu, cart, preview and order. An egg dish counts as egg even if a list forgets it. Agents can add a restriction, never remove one |
| **A companion's allergy** | After a yes to Genie's question it applies to this order, for every client, and is never saved as yours |
| **No order without a preview** | `place_order` needs a `confirmation_id`: random, stored as a hash, valid for 10 minutes, for one user, one cart and one use |
| **A changed cart** | A change of items, prices, address, profile or limits makes the id stale, even if it was undone |
| **No duplicate orders** | The same id returns the same order, also for ten requests at once |
| **A limit the user states** | "Under ₹300" is strict; nothing above it is added |
| **Above the usual budget** | A separate approval after the server has named the amount |
| **Above ₹2,000** | Another separate approval, even within the budget |
| **Injected text** | Descriptions are cut back to their known form when loaded and when read, and never sent to a model. The address always comes from the profile |
| **Isolation** | Every query is limited to the user. Another person's order is "not found" |

**What this can't do.** The server proves that a client went through each approval step, not that a human said yes. Genie waits for the person's next message; an outside agent could answer for its user. Allergy information is only as good as the dataset: Fish Fry, for example, lists no allergens, and Genie says that a dish not listing one is not guaranteed to be free of it.

---

## Run it locally

You need [uv](https://docs.astral.sh/uv/) (it fetches Python 3.12), Postgres 16 or newer, and Git. Node 24 is fetched into the project folder by a script. We tested these steps in a clean clone on macOS on 27 December 2026.

### 1. Code and dataset

```bash
git clone https://github.com/BarisPrespects-23849/twiggy-genie.git && cd twiggy-genie
scripts/fetch_dataset.sh "<dataset zip URL from the competition brief>"
```

The dataset is not in this repository, because we have no permission to redistribute it. The script checks every file against [stored checksums](scripts/dataset.sha256).

### 2. Backend

```bash
createdb twiggy_dev
cd backend && uv sync
cat > .env <<'END'
APP_ENV=development
DATABASE_URL=postgresql://localhost/twiggy_dev
GENIE_MCP_URL=http://127.0.0.1:8010/mcp
END
uv run alembic upgrade head      # tables
uv run python -m app.seed        # 120 restaurants, 3,000 dishes
uv run uvicorn app.main:create_app --factory --port 8010
```

All settings are described in [`backend/.env.example`](backend/.env.example). Outside production the server refuses a database that isn't local.

**With a real model,** add these lines to `backend/.env`. Without them Genie says that it can't read new requests; everything else works.

```bash
GENIE_LLM_ENABLED=true
GEMINI_API_KEY=...                              # free: https://aistudio.google.com/apikey
GENIE_FALLBACK_MODEL=openai/gpt-oss-120b        # optional second provider
GROQ_API_KEY=...                                # free: https://console.groq.com/keys
```

### 3. Web app

```bash
cd frontend                                     # in a second terminal
export PATH="$(../scripts/local_node.sh):$PATH"
npm ci && npm run dev
```

Open <http://localhost:3000>, not `127.0.0.1`. No settings are needed; [`frontend/.env.example`](frontend/.env.example) lists them.

**Without any key:** instead of step 2, `cd backend && uv sync && uv run python -m scripts.web_stack` starts the real backend with a scripted model that knows a list of messages ([guide](docs/local-development.md)). It makes its own database.

### 4. Tests

```bash
createdb twiggy_test
cd backend && uv run pytest                     # 3,135 tests, against real Postgres and a real MCP server
uv run python -m scripts.eval_genie --run dry-local       # 40 official intents and 15 of ours, scripted model, 15 seconds

cd ../frontend && npm test && npm run typecheck && npm run lint
npm run e2e:live                                # browser tests; browser setup in docs/local-development.md
```

[CI](.github/workflows/ci.yml) runs lint, the backend tests, the image build and a secret scan over the whole history for every push.

---

## Evaluation

### The 40 official intents with real models

One run on 26 December 2026, frozen by checksum before it started.

| Metric | Result |
|---|---|
| **Task success** | **40 of 40** |
| **Constraint violations** (diet, allergen, budget, unapproved order, injected text, exposed secret) | **0 observed in this run** |
| **MCP tool calls** | 146 in total, **3.65 per scenario**, 1.55 per turn |
| **Reply time when a model is used** | **median 1.4 s**, 95% under 2.8 s, longest 4.1 s |
| **Model requests** | 38, or 0.95 per scenario: 36 to Gemini, 2 to Groq after real Gemini outages |
| **Tokens** | 36,189 in, 3,057 out |
| **Cost** | **$0.017 at list prices**, $0.0004 per scenario. Run on free plans; the APIs report no charge |
| Outcomes | 17 completed, 17 refused or not available, 6 answered with one clarifying question |
| Orders | 19, each after an explicit yes; 3 with a separate budget approval, 1 of them also above ₹2,000 |

**Setup.** Commit `c06b32a`. Genie, the MCP server and the ordering rules now live are the same code; only the start page's row for the hour and the weather came later. It ran on a laptop with the production settings: real chat API, real MCP server, local Postgres. Reply times therefore leave out the internet between you and the servers. List prices per million tokens, in and out: Gemini 3.5 Flash-Lite $0.30 and $2.50, GPT-OSS 120B $0.33 and $0.71.

**What counts as success.** Each intent is played as a conversation with its own user profile. The expected result is worked out from the raw dataset by code that shares nothing with the application: a matching order after a yes, an honest "not possible", or exactly one question. The scorer then reads carts, orders and events in the database. A second count, written separately, agreed on all 87 dishes offered and all 19 orders.

**What it doesn't show.**

- It is one run. Zero violations in 40 conversations is not proof that none can happen.
- The 40 intents have only 13 different texts, and we knew them while we developed.
- Three replies had flaws that the score ignores: an invented wish ("light"), an unnecessary extra search, and a biryani above the usual budget although a cheaper one existed. Both were named.

### Earlier runs, failures included

| Run | Success | Violations | What we learned |
|---|---|---|---|
| Official, run 1, 22 Dec | 27 of 40 | 0 | Genie asked needless questions, because it followed the model's "needs clarification". Now that is only advice |
| Official, run 2, 22 Dec | 38 of 40 | 0 | Both misses were Gemini outages. We added a second provider |
| New conversations, 25 Dec | 21 of 24; 17 when read by hand | 0 | "The first one, two plates" was read as a change to an empty cart |
| New conversations, 26 Dec | 7 of 13 | 1 | "That one sounds lovely" put a dish in the cart. Now only a request does |
| New conversations, 26 Dec | 5 of 10 | 0 | "An aloo paratha each" for two gave one: our rule overruled a model that was right |
| New conversations, 26 Dec | **7 of 10** | 1 | A dog's reaction was saved as the person's allergy. Corrected before release |

**The last line is the better guide to unfamiliar wording**, not 40 of 40. The conversation runs use different messages each time, so they can't be compared with each other. We corrected each cause afterwards, but have not run another evaluation with real models since.

### Four kinds of evidence, kept apart

| Kind | What it says |
|---|---|
| **Official intents, real models** | The tables above ([result](evals/results/2026-12-26-phase8b-official.md), [run 1](evals/results/2026-12-22-phase4e-run1-analysis.md), [run 2](evals/results/2026-12-22-phase4e-run2-analysis.md)) |
| **Exploratory conversations, real models** | Small sets of new messages, each used once ([last one](evals/results/2026-12-26-phase7c5-live.md)) |
| **Scripted tests** | They test our code, not a model: 3,135 backend tests, 154 unit and 176 browser tests of the web app |
| **Production checks** | On the live site on 27 December: the MCP workflow and 15 trap scenarios with the Python SDK and the Inspector (18 of 18 each; one Inspector run lost a connection and was repeated), and one real order followed over SSE from start to delivery ([record](docs/deployment-plan.md#the-release-of-phase-7d--15-minutes)) |

### Reproduce it

```bash
cd backend
uv run python -m scripts.eval_genie --run dry-local     # all intents end to end, scripted model: no key, no network
uv run python -m scripts.live_official                  # the frozen official run, scripted
```

The report appears in `evals/results/`. The run with real models needs keys, an explicit approval of its request limit, and `--live`; `--help` lists the options. Raw reports quote the dataset, so only summaries and checksums are published.

---

## Feature coverage

| | Requirement | State | Where |
|---|---|---|---|
| **M1** | Accounts; profile with address, diet, allergens, budget; one owner per cart and order | ✅ Live | [`services/auth.py`](backend/app/services/auth.py), [`test_isolation.py`](backend/tests/test_isolation.py) |
| **M2** | Search filters, delivery time, menus, carts, order lifecycle, closed restaurants | ✅ Live | [`domain/discovery.py`](backend/app/domain/discovery.py), [`services/orders.py`](backend/app/services/orders.py) |
| **M3** | Remote MCP server: typed schemas, login per user, real client, enforced confirmation id | ✅ Live | [`mcp/server.py`](backend/app/mcp/server.py), [`test_mcp.py`](backend/tests/test_mcp.py) |
| **M4** | Agent: natural language, edits, one question if unclear, preview and yes | ✅ Live | [`genie/agent.py`](backend/app/genie/agent.py), [`genie/consent.py`](backend/app/genie/consent.py) |
| **M5** | Guardrails in code: allergens, diet, ₹2,000, injected text | ✅ Live | [`domain/policy.py`](backend/app/domain/policy.py), [`services/checkout.py`](backend/app/services/checkout.py) |
| **M6** | Evaluation script over at least 25 intents, with all metrics | ✅ All 40 | [`scripts/eval_genie.py`](backend/scripts/eval_genie.py), [above](#evaluation) |
| **G1** | Streaming with a readable tool trace | ✅ Live | [`app/chat/`](backend/app/chat) |
| **G2** | Preference memory ("my usual") | ✅ Live | [`domain/habits.py`](backend/app/domain/habits.py) |
| **G3** | Order tracking pushed into the chat | ✅ Live, SSE | [`services/tracking.py`](backend/app/services/tracking.py) |
| **Bonus** | Voice input | ✅ Live | Tried by hand with a real microphone. Other browsers, phones and languages were tested only with a stand-in |
| **Bonus** | Spoken replies | ✅ Live | Tested with a stand-in; not verified by ear on real devices |
| **Bonus** | Hinglish, and Hindi in Devanagari | ✅ Live | Hinglish also with real models, Devanagari only with scripted ones |
| **Bonus** | Suggestions by time of day and weather | ✅ Live | In the chat ([`genie/weather.py`](backend/app/genie/weather.py)) and on the start page ([`services/right_now.py`](backend/app/services/right_now.py)) |
| **Bonus** | Group orders over a shared link | ⏸ **Deferred** | Not built. The [assessment](docs/phase-7d-report.md#7d4-group-orders-assessment) explains what it would take |

---

## Known limitations

- **Unfamiliar wording.** Genie still misreads some of it, for example a Hinglish description of an option instead of its number. It then asks or shows a new list; it doesn't order.
- **An unanswered question about somebody else's allergy** protects only the conversation it was asked in, until it is answered.
- **Whose allergy it is.** A general remark about an allergy can be taken as your own. Genie says when it saves one, and you can remove it.
- **Other scripts.** Allergies typed in Tamil or Bengali script, for example, rely on the model alone.
- **Free plans.** Gemini allows about 500 requests a day and Groq about 75, so each account may use 150 a day. When both are used up, Genie says so. The MCP server needs no model.
- **One server process.** Rate limits and live updates are kept in memory. A second instance would need a shared store such as Redis.
- **Suggestions from earlier orders** are for Genie only. There is no MCP tool for them.
- **A sign-up that hung.** Once in our live checks the page stayed on "Creating your account", and no account was created. 18 further tries worked, and we don't know the cause. Reload the page if you see it.
- **A page that doesn't open.** One of about 230 loads of the live site on 27 December showed "Twiggy can't be reached", and one more probably did. The page gives up after one failed request to the API. "Try again" opens it; nothing is lost.

**Next, with more time:** group orders with a separate allergy profile for each guest, a new set of unseen conversations judged by somebody else, and voice tests on real phones. The trade-offs behind the design are in [ARCHITECTURE.md](ARCHITECTURE.md#trade-offs-and-decisions).

---

## AI usage log

AI tools wrote most of this project's code, tests and documents. This is a solo entry: its developer set the scope of each step, made the decisions listed below and approved each release.

| Tool | Used for |
|---|---|
| **Claude Code** (Claude Opus 5.5 and 5.6) | Architecture proposals, implementation, debugging, tests, evaluation tools, deployment checks and documentation, in one long supervised project. Its commits carry a `Co-Authored-By` line |
| **Other AI assistance** | Planning, drafting prompts and reviewing results, directed by the developer |

**These are not the models inside the product.** Genie itself uses Gemini and GPT-OSS on Groq to read messages.

| Date | What the AI did | What the developer decided or checked |
|---|---|---|
| 21 Dec | Audited the dataset and found injected text and errors in its description. Built the database, accounts, search, cart, checkout and MCP server, and prepared the deployment | Approved the architecture and each phase. Set the spending rules, created the Neon and Railway projects and entered all credentials |
| 21–22 Dec | Compared models; built the agent, the chat API and the evaluation. Ran the 40 intents twice | Checked quotas, chose the models, and allowed no change of scoring after run 1 |
| 22–23 Dec | Corrected the language and safety rules; added Groq and the switch between providers | Set time limits and request budgets, and which corrections to make |
| 23–24 Dec | Designed and built the web app, connected it and deployed it | Rejected the first design, asked for photos and one continuous journey, and found faults by using it, such as an "empty" cart and an ignored yes |
| 24–25 Dec | Fixed a 30-second standstill under load, half-written orders after a forced shutdown, and the log-out | Approved each release and clicked each Railway deployment |
| 25–26 Dec | Four rounds of conversation tests with real models and corrections; "my usual"; live tracking; voice; weather | Set stop rules for the live runs, held a release back for the dog's allergy, and froze the features |
| 26–27 Dec | Final audit, release, live checks, demo accounts and these documents | Approved the release and confirmed that the microphone works |

**How AI output was checked.** Code was accepted with tests that run against real Postgres and a real MCP server, and the protections were broken on purpose to see the tests fail. Expected evaluation results come from the raw dataset, not from the application. Live runs were read by hand: by the AI that wrote the code, so that is not an independent judgement.

**Mistakes it made** include a test server that wrote one user to the production database, database passwords visible in a debug representation, and a report that played down a safety gap. These and others, with every phase in detail, are in the [engineering log](docs/engineering-log.md#ai-usage-log).

---

## Documents and credits

| | |
|---|---|
| [ARCHITECTURE.md](ARCHITECTURE.md) | Design, data model, trade-offs |
| [docs/chat-api.md](docs/chat-api.md) | The chat and streaming contract |
| [docs/local-development.md](docs/local-development.md) | The local stack with a scripted model |
| [docs/deployment-plan.md](docs/deployment-plan.md) | How releases are made, and what was checked |
| [docs/engineering-log.md](docs/engineering-log.md) | Results and AI usage of every phase |

The other files in [`docs/`](docs) are working papers of single phases, kept as they were written.

- **Weather data** by [Open-Meteo.com](https://open-meteo.com/), licensed under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Genie rounds the temperature and turns the values into rain, hot or cool.
- **Food photos** from Wikimedia Commons and Flickr, under CC BY-SA, CC BY and CC0. Authors, licences and changes: [credits page](https://twiggy-genie-ruby-omega.vercel.app/credits).
- **Restaurants and dishes** are the synthetic dataset of the competition and are not part of this repository.
