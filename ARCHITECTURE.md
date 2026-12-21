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
    domain/     pure logic: vocabularies, input normalisation, geo, injection sanitiser
    models/     SQLAlchemy models (catalogue, users)
    schemas/    Pydantic request/response models
    services/   business operations (auth, profile); every query is scoped by user_id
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
