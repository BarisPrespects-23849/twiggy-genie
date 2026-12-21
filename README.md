# Twiggy Genie

Order food from any AI assistant over MCP. Built for India AI Open, Round 2 (AI Engineer, Build).

Three pieces:

1. **Twiggy Commerce API**: restaurants, menus, carts, orders and an order-status simulator, built with FastAPI and Postgres.
2. **Twiggy MCP server**: remote (Streamable HTTP) at `/mcp`, authenticated per user with a bearer token.
3. **Genie**: our web agent, which uses the same MCP tools.

See [ARCHITECTURE.md](ARCHITECTURE.md) for the design, data model and trade-offs.

## Feature status

| Area | Status |
|---|---|
| Dataset audit (`scripts/audit_dataset.py`) | ✅ Done |
| Postgres schema, migrations, idempotent seed (original ids and raw data kept) | ✅ Done |
| Sign-up, log-in, log-out, profile (diet, allergens, budget), addresses | ✅ Done |
| `POST /api/eval/token` (graders' contract) | ✅ Done |
| Shared bearer-token auth for REST and MCP; per-user isolation | ✅ Done (MCP side wires in Phase 2) |
| Prompt-injection neutralisation of restaurant descriptions and names | ✅ Done at seed time and again at read time |
| Discovery: search with composable filters, ETA, explainable ranking, no-match diagnosis; safety-filtered menus | ✅ Done (Phase 2A) |
| Cart guardrails | ⏳ Next |
| Orders: preview → confirmation id → place, lifecycle simulator, cancel | ⏳ Planned |
| MCP server (8 tools, typed schemas) | ⏳ Planned |
| Genie agent and web app | ⏳ Planned |
| Evals (M6) | ⏳ Planned; no results yet |
| Neon Postgres (Singapore): migrated, seeded, smoke-tested | ✅ Done (see below) |
| Deployment of the API | ⏳ Planned; no live link yet |

## Get a test token (for graders and MCP clients)

`POST /api/eval/token` creates a **fresh user** with the given profile on every call. It returns `{"token": "..."}`. Use that value as `Authorization: Bearer <token>` on `/mcp` and on the REST API.

```bash
curl -s -X POST "$BASE_URL/api/eval/token" \
  -H 'Content-Type: application/json' \
  -d '{"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}'
# {"token":"tg_..."}

curl -s "$BASE_URL/api/me" -H "Authorization: Bearer tg_..."
```

How the endpoint treats its input:

- `diet`: `veg` | `jain` | `eggetarian` | `nonveg`. Spellings such as `non-veg` are accepted. If omitted, it defaults to `veg`.
- `allergens`: the dataset's vocabulary is `dairy, egg, gluten, peanut, shellfish, soy, tree_nut`.
  - Synonyms are mapped: `peanuts`, `milk`, `wheat`, `prawns`, `soya` and similar.
  - `nuts` blocks both peanut and tree nut.
  - Allergens outside the vocabulary, such as `fish`, are kept and matched against dish names.
- `city`: one of the six served cities. Aliases such as `Bangalore` and `Bombay` work. Unknown cities return 422.
- `budget`: rupees. If omitted, it defaults to 500.
- The user's delivery address is the city centre.
- Eval tokens expire after 7 days.
- Eval users have no password, so they can never loosen their own profile.

## Local setup

Requirements: Python 3.12, [uv](https://docs.astral.sh/uv/), and Postgres 16 or newer (local Postgres.app, Homebrew or Neon). Neon runs Postgres 18.

### 1. Get the dataset (not included in this repository)

The official `twiggy_genie_v1` dataset is **not committed**: we have no permission to redistribute it.

- Take the dataset URL from the competition brief ("Dataset" section) and run:

  ```bash
  scripts/fetch_dataset.sh "<dataset zip URL from the brief>"
  ```

- The script downloads into a temporary directory and checks every file against [`scripts/dataset.sha256`](scripts/dataset.sha256). Only then does it install `twiggy_genie_v1/` at the repo root; a changed or tampered dataset is refused.
- Re-running is a no-op once a verified copy exists.
- If you already have the zip, unzip it at the repo root and check it with `shasum -a 256 -c scripts/dataset.sha256`.

### 2. Run the backend

```bash
cd backend
uv sync
cp .env.example .env            # then set DATABASE_URL (Neon, or postgresql://localhost/twiggy_dev)
uv run alembic upgrade head     # create the schema
uv run python -m app.seed       # load twiggy_genie_v1/ into Postgres; safe to re-run (no-op if unchanged)
uv run uvicorn app.main:create_app --factory --reload
# http://127.0.0.1:8000/docs
```

### Tests

```bash
createdb twiggy_test            # once; tests rebuild its schema on every run
cd backend && uv run pytest
```

The tests:

- need the dataset (step 1);
- refuse to run unless the database name contains `test` and the host is local, so they cannot wipe Neon.

235 tests pass (2026-12-21). The discovery tests include a seeded fuzz sweep over random profiles and requests on the real catalogue, checked by a separately written safety oracle, and synthetic injection cases the dataset does not contain. A mutation check also passed: six bugs injected by hand into the safety code (veg allowing egg, a lost egg inference, a leak through `include_closed`, unsafe closest options, no name sanitising, ETA truncation) were each caught by at least one test.

### Secret scanning

The default gitleaks rules miss Postgres connection strings, so `.gitleaks.toml` adds rules for them and for Neon passwords:

```bash
gitleaks git --config .gitleaks.toml --redact -v                        # whole history
gitleaks git --pre-commit --staged --config .gitleaks.toml --redact -v  # before a commit
```

### Dataset audit

```bash
python3 -I scripts/audit_dataset.py twiggy_genie_v1
```

## API (so far)

| Method & path | Auth | Purpose |
|---|---|---|
| `GET /health` | none | Liveness and database check |
| `GET /api/cities` | none | Served cities |
| `POST /api/eval/token` | none (rate-limited) | Graders' contract: fresh user, returns `{"token"}` |
| `POST /api/auth/signup` | none (rate-limited) | Create an account and get a session token |
| `POST /api/auth/login` | none (rate-limited) | Get a session token |
| `POST /api/auth/logout[?all=true]` | any token | Revoke this token, or all sessions |
| `GET /api/me` | any token | Profile, addresses |
| `PATCH /api/me/profile` | session | Diet, allergens, budget, name |
| `GET/POST /api/me/addresses`, `PATCH/DELETE /api/me/addresses/{id}`, `POST …/{id}/default` | read: any; write: session | Addresses; the default one is the delivery address |
| `GET/POST /api/me/tokens`, `DELETE /api/me/tokens/{id}` | session | Personal MCP tokens for Claude, Cursor or Inspector |
| `POST /api/catalogue/search` | any token | Dish and restaurant search in your delivery city; see [Discovery](#discovery) |
| `GET /api/restaurants/{id}/menu[?include_blocked=true]` | any token | Menu with only the dishes safe for you; blocked dishes are counted by reason, and listed with `include_blocked` |

Errors always look like `{"error": {"code": "...", "message": "..."}}`.

### Discovery

```bash
curl -s -X POST localhost:8000/api/catalogue/search -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"query": "dosa", "min_spice": 3, "max_price": 300, "max_eta_minutes": 30}'
```

Every filter is optional and only narrows the results: `query`, `cuisines`, `restaurant_id`, `restaurant_name`, `city`, `diet`, `jain_only`, `exclude_allergens`, `min_price`/`max_price` (₹, inclusive), `min_rating` (restaurant), `min_dish_rating`, `min_spice`/`max_spice` (0–5), `max_eta_minutes` (inclusive), `include_closed`, `sort` (`recommended`, `fastest`, `cheapest`, `top_rated`) and `limit`.

- **Your profile always applies.** A request can make the diet stricter or add allergens, never the reverse. A looser request is ignored and the response says so (`REQUESTED_DIET_IGNORED`). `applied` shows the diet and allergens actually used.
- **Only your delivery city is searched.** Another city returns an explanation, not results.
- **ETA** = slowest prep time + road travel from the restaurant to your default address (eval users: the city centre; `delivery.eta_basis` says which). See [ARCHITECTURE.md](ARCHITECTURE.md#eta).
- **Every result explains itself:** `why` (rating, minutes, price, and why it ranks where it does) and `badges` (`highest_rated`, `fastest`, `cheapest` among the matches).
- **No match is never just an empty list.** `no_match` holds a summary; counts of what was blocked by safety (`ALLERGEN_CONFLICT:egg`, `DIET_CONFLICT`) or availability (closed, other city); which single preference to relax, with the nearest value (e.g. "₹160 is over your ₹150 limit"); up to three closest options, which are always safe and orderable; and similar restaurant names when a named restaurant does not exist.
- **Restaurant text is untrusted.** Descriptions are reduced to the clean template and names must pass a character allowlist, both at read time; anything removed is flagged (`description_flagged`, `name_flagged`).

Measured on 2026-12-21. A search runs 2 queries, plus 1 only when a named restaurant is missing; a menu runs 2. Tests enforce both budgets.

| Where | Catalogue load (1 query) p50 / p95 | Engine p50 / p95 | Full HTTP search p50 / p95 |
|---|---|---|---|
| Local Postgres 17 | 6.2 / 12.6 ms | 6.7 / 12.9 ms | 17.3 / 24.6 ms |
| Neon Singapore, from India | 93.5 / 177.5 ms | 9.1 / 16.0 ms | not measured (would add auth round trips) |

Reproduce with `cd backend && uv run python -m scripts.bench_discovery`. The benchmark is read-only and uses a synthetic shopper, so it is safe against Neon.

### Neon verification (2026-12-21)

Run from a laptop in India against Neon ap-southeast-1, Postgres 18.7:

- **Connection:** TLS is in use on both the pooled and direct endpoints, and Neon refuses plaintext (`sslmode=disable`).
- **Migration:** applied over the direct connection. The drift check between models and database reports none.
- **Seed:**
  - First run inserted 3,126 rows (6 cities, 120 restaurants, 3,000 dishes) in about 22 s.
  - The second run was a checksum no-op (2.3 s), and a forced run changed 0 rows.
  - The catalogue's content fingerprint is identical to the locally verified seed.
- **HTTP smoke test:** 19 of 19 checks passed (health, eval-token contract, sign-up/log-in/log-out, the tighten-only rule, cross-user 404). The script deleted the users it created, and the user tables returned to 0 rows.
- **Latency:** dominated by the ~130–150 ms round trip from India to Singapore. This is why the backend will be deployed in Singapore.

## Test logins

None yet: they will be listed here once the app is deployed.

## Eval results

Not run yet. The eval harness arrives with the agent, and real numbers will be recorded here.

## AI usage log

We use Claude Code (Claude Opus 5.5) as a pair-programmer. We record what it did and what we checked.

| Date | Phase | What the AI did | Human review / verification |
|---|---|---|---|
| 2026-12-21 | 1A: audit | Read the brief; wrote and ran `scripts/audit_dataset.py`. It found 8 injected descriptions (3 attack templates), README errors (spice 0–5, price bands 1–3), name/cuisine mismatches, gaps in city coverage and infeasible sample intents. It proposed the architecture and roadmap. | Findings cross-checked by the team before approval |
| 2026-12-21 | 1B: foundation | Scaffolded the FastAPI backend, the schema and Alembic migration, the idempotent seed, auth/profile/eval-token, and 86 tests (95 after the Neon-verification fixes). | Tests run locally against Postgres 17. AI-made mistakes that were caught and fixed are listed below. |
| 2026-12-21 | 1B: Neon verification | Checked connectivity, TLS and compatibility read-only. Migrated and seeded Neon, verified idempotency and data parity, and ran an HTTP smoke test that cleaned up after itself. It found database credentials exposed in `repr(settings)` and fixed this with `SecretStr`, plus regression tests. | The team created the Neon project and entered the credentials; the AI never printed them. An attempt to aim the test suite at Neon to prove the guard refuses was blocked by the permission classifier, so it was replaced by a unit test using fake URLs. |
| 2026-12-21 | Day 1 commits | Audited every file before the first commit and ran gitleaks over the working tree and history. Excluded the dataset from git, and wrote and tested `scripts/fetch_dataset.sh` with checksum verification (verified against the official zip). | The team decided to exclude the dataset until redistribution is confirmed; the committed file list and scan results were reported back to the team. |
| 2026-12-21 | 2A: discovery | Wrote the pure discovery engine (policy, ETA, ranking, diagnosis), the service with a fixed query budget, two endpoints and 140 tests. It ran a read-only latency benchmark on local Postgres and Neon, and a mutation check of the tests. | Reviewed and approved by the team before commit. |

Mistakes the AI made and corrected during Phase 1B (kept for honesty):

- Database URLs (with their passwords) appeared in `repr(settings)` and `model_dump()`. Nothing logged them yet, but any future debug log or error tracker would have leaked them. They are now `SecretStr`, and `tests/test_config.py` guards against regressions.

- The Phase 1A report said there were "50 base dishes". The seed's variant parsing showed there are **46**: the earlier count mis-split "Veg Thali (Coastal)". The seed tests now assert 46.
- The first version of the seed joined the caller's database transaction, and one test failed. It now owns its own session and transaction.
- Pydantic validators did not run on default values, and validators written as lambdas received the wrong argument. Both were found in review before the first test run.
- `uv init` silently created a nested `.git` in `backend/`; it was removed.

Mistakes the AI made and corrected during Phase 2A:

- Rows in the AI-usage table above were separated by blank lines, which broke the Markdown table. Fixed.
- `include_closed` was accepted by the API but at first had no effect. It now lists closed matches after the orderable ones, and they are marked as not accepting orders.
- When nothing matched, the first "closest options" were ranked without regard to the query, so "egg fried rice" offered unrelated dishes. They are now ordered by how many query words they share and whether they come from the same cuisine.
- Searching for a restaurant that does not exist ("Spice House 7") offered arbitrary dishes from other restaurants as "closest options". It now offers similar names (marked by delivery area) and no dishes.
- A menu test meant for a shellfish allergy pointed at a Street Food restaurant in another city, so it proved nothing. Replaced with a test over every open Seafood restaurant.
