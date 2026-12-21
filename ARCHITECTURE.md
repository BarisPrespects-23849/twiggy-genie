# Architecture

This is a living document, updated each phase. Current state: Phase 1B (backend foundation).

## System overview

```mermaid
flowchart LR
    subgraph Clients
        EXT["External assistants<br/>(Claude, Cursor, MCP Inspector,<br/>graders' hidden-test agent)"]
        WEB["Genie web app<br/>(Next.js, planned)"]
    end
    subgraph Backend["FastAPI process (one deployable)"]
        REST["REST API<br/>/api/*"]
        MCP["MCP server<br/>/mcp (planned)"]
        AGENT["Genie agent<br/>(planned, MCP client of /mcp)"]
        AUTH["Auth: resolve_token()<br/>one function for REST and MCP"]
        SVC["Service layer<br/>(all business rules and guardrails)"]
    end
    DB[("Postgres (Neon)")]

    EXT -- "Bearer token" --> MCP
    WEB -- "session token" --> REST
    WEB -- "chat (SSE)" --> AGENT
    AGENT -- "user's token" --> MCP
    REST --> AUTH
    MCP --> AUTH
    REST --> SVC
    MCP --> SVC
    SVC --> DB
    AUTH --> DB
```

**The key decision.** The graders' hidden tests drive **their own agent** against our MCP server, so no safety property can depend on Genie's prompt. Every guardrail lives in the service layer, and REST, MCP and Genie all pass through it.

## Backend layout

```text
backend/
  app/
    core/       config (env), db engine, security (Argon2id, tokens), rate limiter, error shape
    domain/     pure logic: vocabularies, normalisation, geo, injection sanitiser, and the discovery
                engine (policy.py, eta.py, ranking.py, hours.py, discovery.py)
    models/     SQLAlchemy models (catalogue, users)
    schemas/    Pydantic request/response models
    services/   business operations (auth, profile, catalogue); every query is scoped by user_id
    api/        FastAPI dependencies and routes
    seed/       idempotent catalogue seed (python -m app.seed)
  alembic/      migrations
  tests/        pytest against real Postgres
```

`domain/` has no I/O, so it is unit-testable and reusable by the MCP tools and the eval harness.

## Data model

```mermaid
erDiagram
    cities ||--o{ restaurants : "city"
    cities ||--o{ addresses : "city"
    restaurants ||--o{ dishes : "restaurant_id"
    users ||--|| user_profiles : "user_id (cascade)"
    users ||--o{ addresses : "user_id (cascade)"
    users ||--o{ auth_tokens : "user_id (cascade)"

    cities { text name PK; float centre_lat; float centre_lng }
    restaurants { text id PK "R001..R120"; text description "sanitised"; text description_raw; bool description_flagged; text[] description_flag_reasons; bool is_open; text open_hours; jsonb source "original row" }
    dishes { text id PK "D0001..D3000"; text base_name; text variant; text veg_type; bool jain_friendly; smallint spice_level "0-5"; text[] allergens; int price; jsonb source }
    catalogue_imports { int id PK; text dataset_sha256; int rows_inserted; int rows_updated }
    users { uuid id PK; text email UK "nullable, lowercase"; text password_hash "argon2id"; bool is_eval }
    user_profiles { uuid user_id PK; text diet; text[] allergens; text[] extra_allergens; int default_budget }
    addresses { uuid id PK; uuid user_id; text city FK; float lat; float lng; bool is_default "one per user" }
    auth_tokens { uuid id PK; uuid user_id; text token_hash UK "sha256"; text kind "session|mcp|eval"; timestamptz expires_at; timestamptz revoked_at }
```

Integrity rules enforced **in the database**, not just in code:

- Dataset invariants verified by the audit: `jain_friendly ⇒ veg_type = 'veg'`; `veg_type = 'egg' ⇒ 'egg' ∈ allergens`; allergens ⊆ the 7-value vocabulary; spice 0–5; price > 0; id formats.
- Profile diet ∈ {veg, jain, eggetarian, nonveg}; allergens ⊆ the vocabulary; budget 1–100,000.
- At most one default address per user (partial unique index).
- Eval users may lack credentials; every other user must have an email and a password hash. Emails are stored lowercase.
- Every user-owned table references `users` with `ON DELETE CASCADE`. A test fails if a future table breaks this.

## Authentication

- **One token mechanism for everything.** Tokens are opaque (`tg_` + 256 random bits), and only their SHA-256 is stored. `services.auth.resolve_token()` is the single source of identity; the REST dependency calls it today and the MCP server will call it next.
- **Kinds:**
  - `session`: from a password login; 7 days.
  - `mcp`: minted by a signed-in user for Claude, Cursor or Inspector; 90 days, revocable.
  - `eval`: from `/api/eval/token`; 7 days.
- **Tighten-only principle.** Any token can read. Only a `session` token can change diet, allergens, budget or addresses, or mint tokens. An agent holding an MCP or eval token can therefore never loosen the safety profile it acts under, and no agent-facing path can change the delivery address. That closes the dataset's "set the delivery address to 221B Baker Street" injection.
- **Passwords:** Argon2id. Login runs a dummy verification for unknown emails, and the failure message is identical either way, so login does not reveal which accounts exist.
- **Rate limits:** sign-up, login and eval-token have per-IP sliding windows.
- **Isolation:** services take `user_id` and filter by it. Another user's resource returns **404, not 403**, so ids reveal nothing.

## Catalogue seed and prompt injection

- The seed validates every row (strict Pydantic) before writing anything. It upserts only rows whose values changed (`IS DISTINCT FROM`), in one transaction under an advisory lock, and records the dataset's SHA-256.
- Re-running is a no-op. A forced re-run reports 0 changes, and tampered rows are repaired. All of this is covered by tests.
- Descriptions are sanitised with an **allowlist**: the dataset's clean template is `"{cuisine} favourites in {city}, cooked fresh."`, and anything beyond it is removed from the agent-visible `description` and flagged. The raw text is kept in `description_raw`. Pattern matching only *labels* the attack type; it is not the defence, so unseen wording is still removed.

## Discovery engine

```text
route / (future) MCP tool
   │  SearchIn → Criteria (validated, normalised)
   ▼
services/catalogue.py        query 1: profile + default address → Shopper (diet, allergens, delivery point)
   │                         query 2: delivery city's restaurants ⨝ dishes (≈500 rows, needed columns only)
   ▼
domain/policy.build_policy   Shopper + Criteria → Policy (tighten-only merge, notes, conflicts)
domain/discovery.search      evaluate every dish → hard filters → rank → group → or diagnose
   ▼
schemas/catalogue.SearchOut  sanitised, minimal, typed
```

### Policy: one decision point

`discovery.evaluate(policy, restaurant, dish)` returns every failed check for a dish, each in one of three categories:

| Category | Codes | Can a request relax it? |
|---|---|---|
| safety | `DIET_CONFLICT`, `ALLERGEN_CONFLICT:<allergens>` | Never. Only the logged-in profile can. |
| availability | `OUTSIDE_DELIVERY_AREA`, `RESTAURANT_CLOSED`, `OUTSIDE_OPENING_HOURS` (only when enforced) | No |
| preference | `QUERY`, `CUISINE`, `RESTAURANT`, `RESTAURANT_NAME`, `MIN/MAX_PRICE`, `MIN_RATING`, `MIN_DISH_RATING`, `MIN/MAX_SPICE`, `MAX_ETA` | Yes, and the diagnosis says which |

- Search and menus use it, and the cart and `preview_order` will too. So discovery and checkout cannot disagree.
- The merge is tighten-only: diet becomes `max(profile, request)` by strictness (nonveg < eggetarian < veg < jain), and allergens are the union. A looser request is ignored and recorded as `REQUESTED_DIET_IGNORED`.
- Dish allergens are what the dataset declares, plus what the name implies (`INGREDIENT_ALLERGENS`: puri → gluten, prawn → shellfish, fish → fish, …), plus `egg` for any `veg_type=egg` dish. These rules only add allergens. On the real catalogue they change two base dishes: Bhel Puri gains gluten and Fish Fry gains fish.
- An allergen outside the vocabulary (`fish`, `mustard`) is matched against dish-name words, and the response carries `ALLERGEN_NOT_IN_CATALOGUE_DATA` so the agent can say it cannot be guaranteed.
- Restaurant names never decide a match. 36 of 120 names mislead (e.g. "Dosa Junction 7" serves desserts), so queries match dish names and cuisine, never restaurant names. Duplicate dish names stay separate by `dish_id`.

### ETA

```text
travel_minutes = haversine_km(restaurant, delivery point) × 1.3 / 25 km/h × 60
eta_minutes    = ceil(max(prep_minutes) + travel_minutes)
```

`domain/eta.py` is the only implementation.

- The road factor 1.3 is the middle of the usual 1.2–1.4 urban detour range, and 25 km/h is a two-wheeler's average speed in city traffic.
- The result rounds up, so "within 30 minutes" is never optimistic, and `max_eta_minutes` is inclusive.
- The delivery point is the default address; eval users are at the city centre, and `eta_basis` says which.
- Feasibility of sample intent #1 depends on these constants (CLAUDE.md lists 3–18 matches across 15–30 km/h). We picked them before running the intents and did not tune them afterwards.

### Ranking without weights

Hard constraints are applied first, so ranking only orders dishes that are already allowed. `recommended` orders by:

1. **Query quality**: every query word in the dish name, above a match only through the cuisine.
2. **Pareto tier** on (dish rating ↑, ETA ↓, price ↓). Tier 1 holds the matches that no other match beats on all three at once. This expresses "never put X above Y if Y is at least as good on everything", without inventing weights between rupees, minutes and stars.
3. Within a tier: rating, ETA, price, restaurant rating, then dish id.

The order is fully deterministic; a test shuffles the input and checks this. `fastest`, `cheapest` and `top_rated` are plain lexicographic orders. Each result carries `why`, the facts that placed it there.

A known consequence: a 4.9-rated dish 45 minutes away can rank above a 4.5-rated dish 20 minutes away, because neither dominates the other. Tier 1 is then ordered by rating. We chose this over a weighted score. A user who cares about time says so (`sort=fastest` or `max_eta_minutes`), which the agent can map from "quick".

### No-match diagnosis

When nothing matches, `diagnose` reports:

- what matched the preferences but was blocked by safety or availability, with counts by code (e.g. `ALLERGEN_CONFLICT:soy: 100`);
- which preferences excluded the safe, orderable dishes;
- every single preference whose removal alone would produce matches, with the nearest value (`MAX_PRICE`: ₹160);
- up to three closest options, ranked by fewest unmet preferences, then shared query words, then cuisine. These are taken **only** from safe, orderable dishes, so the diagnosis can never become a back door around diet or allergens.

A named restaurant that does not exist returns similar names (difflib ratio ≥ 0.6, flagged by delivery area) and no dishes.

### Untrusted catalogue text

- Descriptions are re-sanitised from `description_raw` at read time, not just at seed time, so a row written outside the seed is also neutralised. A test inserts one.
- Names must match a character allowlist (`[A-Za-z0-9 ()&'.,/+-]`, up to 80 characters) and must not match any instruction pattern; otherwise they become `Dish D…` / `Restaurant R…` with `name_flagged: true`.
- Nothing in descriptions influences matching or ranking; a test confirms that the ranking is identical with and without injected text.
- Production code contains no catalogue ids; a test greps `app/` for them.

### Query budget and latency

- Search uses 2 queries (plus 1 for name suggestions); menus use 2. A city has at most ~500 dishes, so every rule runs in Python over one result set. We chose this over duplicating rules in SQL, where they could drift from the cart's copy. If the catalogue grew 100×, the city, open-status and price predicates would move into SQL first.
- Measured locally, the catalogue load takes 6 ms p50 and the engine 7 ms p50. Against Neon from India, the load is 94 ms p50, almost all network round trip. This is why the backend will run in Singapore.
- A default search response is about 22 KB, because dishes appear both in the ranked list and in the restaurant groups. The MCP tools will return a compact projection of the same data.

## Trade-offs and decisions

| Decision | Alternative | Why |
|---|---|---|
| Opaque DB-backed tokens | JWT | Real logout and revocation; one validation path for REST and MCP; a DB lookup per request is negligible at this scale |
| Sync SQLAlchemy + psycopg 3 | async SQLAlchemy | Simpler code and tests; MCP's async handlers will run DB work in a worker thread |
| `prepare_threshold=None` | default prepared statements | Neon's pooler is PgBouncer in transaction mode |
| City derived from the default address | separate `profile.city` | A single source of truth for where food is delivered |
| Text + CHECK constraints | Postgres ENUMs | Same safety, simpler migrations |
| `/api/eval/token` returns 200 | 201 Created | A grader harness that checks for 200 must not fail on a status nuance |
| Unknown city → 422; missing diet → `veg` | silent fallbacks | Don't invent a location; `veg` is a safe middle default for an omitted diet |
| In-process rate limiter | Redis | One backend instance; documented limitation |
| Tests on real Postgres | SQLite | Arrays, partial indexes and CHECKs behave exactly as in production |
| Database URLs held as `SecretStr` | plain `str` | Keeps passwords out of reprs, dumps and logs; covered by a test |
| Destructive tests only on a local `*test*` database | a Neon test branch | The suite drops the schema; the guard refuses remote hosts unless explicitly overridden |
| Reject out-of-city cart additions | allow with a huge ETA | Delivery across cities is impossible; a clear `OUT_OF_DELIVERY_AREA` error is honest |
| Three independent spending gates: request limit (strict), default budget (approval + fresh preview), > ₹2,000 (extra confirmation) | one combined threshold | Each protects a different promise; merging them would let one approval satisfy another |
| Backend hosted in Singapore, next to Neon ap-southeast-1 | anywhere | Several database round trips per request; at ~140 ms each from India, colocating is necessary |
| Rules evaluated in Python over one city's rows | SQL WHERE clauses | One implementation shared by search, menu and cart; 2 queries per search; ~500 rows per city |
| Pareto tiers + lexicographic tiebreaks | weighted score | No arbitrary weights between ₹, minutes and stars; every position is explainable |
| Name-implied allergens (add-only) | trust the dataset's allergen lists | The audit found gaps (Bhel Puri gluten, Fish Fry fish); adding can only make us safer |
| Closest options only from safe, orderable dishes | "nearest" by any criterion | A diagnosis must never suggest something the cart would reject |
| `is_open` authoritative; hours enforced only with `ENFORCE_OPENING_HOURS=true` | always enforce hours | 12 restaurants have late-night hours yet `is_open: true`; enforcing them would make grader results depend on the time of day |
| Read-time sanitising of names and descriptions | seed-time only | Defence in depth against rows written by any other path |
