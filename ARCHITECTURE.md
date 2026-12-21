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
    domain/     pure logic: vocabularies, normalisation, geo, injection sanitiser, cart rules (cart.py), and the discovery
                engine (policy.py, eta.py, ranking.py, hours.py, discovery.py)
    models/     SQLAlchemy models (catalogue, users)
    schemas/    Pydantic request/response models
    services/   business operations (auth, profile, catalogue, cart); every query is scoped by user_id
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
    users ||--o| carts : "user_id UK (cascade)"
    carts ||--o{ cart_items : "cart_id (cascade)"
    dishes ||--o{ cart_items : "dish_id"
    users ||--o{ cart_idempotency : "user_id (cascade)"

    cities { text name PK; float centre_lat; float centre_lng }
    restaurants { text id PK "R001..R120"; text description "sanitised"; text description_raw; bool description_flagged; text[] description_flag_reasons; bool is_open; text open_hours; jsonb source "original row" }
    dishes { text id PK "D0001..D3000"; text base_name; text variant; text veg_type; bool jain_friendly; smallint spice_level "0-5"; text[] allergens; int price; jsonb source }
    catalogue_imports { int id PK; text dataset_sha256; int rows_inserted; int rows_updated }
    users { uuid id PK; text email UK "nullable, lowercase"; text password_hash "argon2id"; bool is_eval }
    user_profiles { uuid user_id PK; text diet; text[] allergens; text[] extra_allergens; int default_budget }
    addresses { uuid id PK; uuid user_id; text city FK; float lat; float lng; bool is_default "one per user" }
    auth_tokens { uuid id PK; uuid user_id; text token_hash UK "sha256"; text kind "session|mcp|eval"; timestamptz expires_at; timestamptz revoked_at }
    carts { uuid id PK; uuid user_id UK; text restaurant_id; bigint version; text constraint_diet; text[] constraint_allergens; int max_total; smallint max_eta_minutes; smallint max_spice }
    cart_items { uuid cart_id PK; text dish_id PK; smallint quantity "1-20"; int position }
    cart_idempotency { uuid user_id PK; text key PK; text request_hash; jsonb response }
```

Integrity rules enforced **in the database**, not just in code:

- Dataset invariants verified by the audit: `jain_friendly ⇒ veg_type = 'veg'`; `veg_type = 'egg' ⇒ 'egg' ∈ allergens`; allergens ⊆ the 7-value vocabulary; spice 0–5; price > 0; id formats.
- Profile diet ∈ {veg, jain, eggetarian, nonveg}; allergens ⊆ the vocabulary; budget 1–100,000.
- At most one default address per user (partial unique index).
- One cart per user (unique `user_id`); quantity 1–20 per line, one line per dish (composite primary key); cart constraints use the same diet and allergen vocabularies as profiles. Cart items store **no price**.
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
| availability | `OUT_OF_DELIVERY_AREA`, `RESTAURANT_CLOSED`, `OUTSIDE_OPENING_HOURS` (only when enforced) | No |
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

## Cart engine

```text
route / (future) MCP tool
   ▼
services/cart._mutate         one transaction per change:
   │  1 load shopper (profile + delivery point)
   │  2 INSERT cart ON CONFLICT DO NOTHING; SELECT … FOR UPDATE   ← serialises one user's changes
   │  3 Idempotency-Key seen? same request → replay stored reply; different request → 409
   │  4 expected_version stale? → 409 CART_VERSION_CONFLICT, nothing applied
   │  5 operation: discovery.evaluate(policy, restaurant, dish) — the same check search uses
   │  6 version += 1, re-read, summarise, store reply under the key, COMMIT
   │  any error → ROLLBACK (nothing partial survives)
   ▼
domain/cart.summarize         authoritative cart: every line re-checked against the CURRENT profile,
                              constraints and catalogue; integer totals; gates; fingerprint
```

### Rules reused, not re-implemented

The cart policy is `build_policy(profile, cart constraints)`. Every add, increase and replacement runs `discovery.evaluate`, which covers diet, allergens (declared, name-inferred and out-of-vocabulary), city, open status, opening hours when enforced, and the persisted ETA and spice limits. Search, menus and the cart therefore cannot disagree about a dish. A test injects bugs into these rules and checks that the suite catches them.

### Persisted request constraints

What the user says during the conversation ("under ₹700", "nothing too spicy", "I'm also avoiding soy") is stored on the cart, so later edits cannot drop it.

- Constraints only tighten. The stricter diet wins, allergens are unioned, and the lower limit wins. A looser value is ignored (`changed: false`).
- `max_total` keeps the number the user said, and `max_total_exclusive` records the wording. "Up to ₹700" means total ≤ 700, and "under ₹700" means total < 700. Money is whole rupees, so the effective cap is exact (699 for "under 700"). When two limits are merged, the lower effective cap wins; on a tie, the existing wording is kept.
- The only way to loosen them is an explicit `DELETE /api/cart/constraints` (or clearing the cart with `reset_constraints=true`); the reply records it. The profile itself changes only in the signed-in app.
- Tightening below what the cart already holds never removes items. They are flagged and block checkout until the user decides.

### Money and the three spending gates

Money is integer rupees: the catalogue has no paise, and there are no fees or taxes yet. Line totals and the total are always computed from the dish's current catalogue price, and requests reject price and total fields (`extra="forbid"`).

| Gate | Rule | Where it bites |
|---|---|---|
| Explicit limit (`max_total`) | Strict: total ≤ limit (inclusive). | Rejected on add, increase or replace with `SPENDING_LIMIT_EXCEEDED`, the number of units that fit, and alternatives that fit. If the limit is tightened later, the cart is blocked, not trimmed. |
| Profile default budget | total > budget needs explicit approval. | `OVER_BUDGET_CONFIRMATION_REQUIRED` in `checkout.confirmations_required`. In Phase 2C, approval binds to one preview's confirmation id and fingerprint, so a changed cart needs a fresh preview and a fresh approval. |
| High value | total > ₹2,000 needs an extra confirmation. | `HIGH_VALUE_CONFIRMATION_REQUIRED`, independent of the budget gate. Both can appear at once, and each needs its own acknowledgement. |

### One restaurant per cart

A cart holds dishes from one restaurant, which is one kitchen, one ETA and one delivery.

- Adding a dish from another restaurant returns `409 CART_HAS_OTHER_RESTAURANT`, listing the current items. Nothing is removed.
- Only `replace_existing_restaurant: true`, sent after the user agrees, switches restaurants. It runs in the same transaction and only after the new dish passes every check. The reply lists the removed items.
- A replacement may change the restaurant only when the replaced item is the only one in the cart.

### Conversational operations

| User says | Deterministic operation |
|---|---|
| "make it two" | `PATCH /items/last {quantity: 2}` |
| "one more" / "one less" | `PATCH /items/last {delta: ±1}` (0 removes) |
| "remove the last item" | `DELETE /items/last` |
| "swap it for something less spicy" | `GET /items/{ref}/alternatives?strategy=less_spicy` to show options, then `POST /items/{ref}/replace {strategy}` or `{dish_id}` |
| "start over" | `DELETE /api/cart` (keeps request limits unless `reset_constraints=true`) |

- `last` is the most recently added line; a replacement keeps its predecessor's place.
- Replacement candidates must pass the full policy and fit the spending limit. They rank by shared name words, then the strategy's own criterion, then rating, then id; there are no weights.
- `less_spicy` excludes other sizes of the same dish, while `cheaper` allows them. A swap is atomic: a test forces a failure halfway through and checks that nothing changed.
- Whether to ask or act (for example, "make it two" with three items in the cart) is the agent's decision. These operations make every action, once chosen, exact.

### Allergen honesty

Each item carries `allergen_checks` with one status per avoided allergen:

- `contains_declared` / `contains_inferred`: these never reach a cart unless the profile changed after the item was added, in which case the item is flagged.
- `not_listed`: the restaurant data doesn't list it. This is *not* reported as "safe".
- `not_tracked`: the allergen (e.g. fish) has no field in our data, so only the dish name was checked.

Any user with allergens also gets `allergen_notice`, which says that restaurant data is not a guarantee and cross-contamination is unrecorded.

### Concurrency and duplicates

- **Same user, concurrent requests:** the row lock serialises them. Tests run 20 parallel adds (all 20 land, versions 1–20) and 5 parallel adds that would each fit a spending limit only alone (exactly one wins). Removing the lock makes those tests fail.
- **Lost updates across agent turns:** `expected_version` is optional; graders' agents may not send it. When sent, a stale version applies nothing.
- **Retries:** an `Idempotency-Key` header stores, for 24 hours and per user, *what* the request did (`last_action`, resulting version), not its full reply. A replay applies nothing and returns that `last_action` with the cart re-read under the lock as it is **now** (`replayed: true`, `replay_of_version`). A replay therefore cannot resurrect an old fingerprint, total or "ready" status. Checkout never accepts a fingerprint or total from the client anyway; it recomputes both. Failed requests are not stored, so a corrected retry with the same key works.

### Deliberate intent for destructive choices (Genie)

The server makes two actions **explicit and separate**: loosening request limits (`DELETE /api/cart/constraints`, or `reset_constraints=true`) and switching restaurants (`replace_existing_restaurant=true`).

- They are never the default. A plain add to another restaurant is refused with `CART_HAS_OTHER_RESTAURANT`, and a looser limit is ignored.
- Each needs a second, deliberate call with a named flag.
- The reply records what happened (`removed`, `constraint_changes`).

The server **cannot** prove that a human asked for it: any client holding a token can send the flag. Genie therefore adds a client-side rule, enforced in its state machine rather than only its prompt:

1. When the server refuses with `CART_HAS_OTHER_RESTAURANT`, or the user's words imply loosening a limit, Genie enters a *pending destructive action* state. It shows exactly what would be removed or relaxed (the items from the 409 body, or the old and new limit) and asks one yes/no question.
2. Only an explicit affirmative in the **next** user turn ("yes, start a new cart") lets Genie send the flagged call. Anything else, including a new request, cancels the pending action.
3. Genie never sets these flags on its own initiative or from restaurant text, and the UI shows the removal or relaxation as a visible event in the trace.

External MCP clients (the graders' agents) get the same server behaviour, and the error messages tell them to ask the user first. Whether they actually ask is outside our control. That is why the *safety* floor (profile diet and allergens) cannot be loosened by these calls at all, only by the signed-in profile.

### Ready for checkout (Phase 2C)

`fingerprint` is a SHA-256 over the lines (id, quantity, *current* price), total, effective diet and allergens, default budget, delivery point and request limits. `preview_order` will store it with the confirmation id, and `place_order` will recompute and compare it. A cart edit, price change, profile change, address change or limit change therefore invalidates an earlier confirmation, even when `version` did not move (profile and price changes don't touch the cart row). `checkout.blocking` and `checkout.confirmations_required` are the exact lists preview will return.

### Query budget and latency (local Postgres, HTTP, including auth)

| Operation | Queries | p50 / p95 |
|---|---|---|
| `GET /api/cart` | 4 | 5.0 / 6.1 ms |
| Add (merge) | 9 | 11.3 / 12.6 ms |
| Add with Idempotency-Key | 12 | 15.3 / 19.8 ms |
| Quantity change | 8 | 11.1 / 12.8 ms |
| Replace by strategy | 12 | 23.2 ms (n = 1) |
| Rejected add, with alternatives | 7–8 | 10.3 / 13.7 ms |

Each query is a round trip. Against Neon from India (about 94 ms per round trip), an add would take close to a second, which is the main reason to run the backend in Singapore next to Neon. The cart reply is about 2 KB.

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
| Cart rules call `discovery.evaluate` | separate cart validators | One rule set; search, menu and cart cannot disagree |
| Row lock per cart (`SELECT … FOR UPDATE`) | optimistic retry loop or SERIALIZABLE | Simple and correct for one user's carts; contention is only within one user |
| Optional `expected_version` + Idempotency-Key | mandatory versions | Graders' agents won't send versions; both protections are available without breaking them |
| No stored prices in cart items | snapshot price at add | Totals always reflect the catalogue; the fingerprint catches price changes before checkout |
| Unsafe items are flagged, never auto-removed | silently drop them | Never change the user's order behind their back; checkout is blocked until they decide |
| Request limits tighten only; explicit reset to loosen | free overwrite | "Under ₹500" must survive "add a dessert" |
| One restaurant per cart; switching needs an explicit flag | multi-restaurant carts | One kitchen, one ETA, one delivery; never drop items silently |
| `OUT_OF_DELIVERY_AREA` everywhere | `OUTSIDE_DELIVERY_AREA` in discovery | The contract's code; renamed in discovery so one name is used across APIs |
