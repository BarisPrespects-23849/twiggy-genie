# Going live: readiness and plan

24 December 2026. For the two of us. **Nothing in this plan has been carried out.** Every step marked 🔒 needs its own approval.
Facts about Railway, Vercel and Neon were read in their documentation today. What an account shows (plan, usage, limits) can only be seen in
its dashboard, and is marked "look".

## In short

- The code is ready to be deployed; the accounts may not be. Three things to look at first are under "Decide first".
- **The order in our older notes was wrong.** "Migration first, then push" would make Railway restart the live server again and again,
  because Railway keeps calling `/ready` and the live build answers 503 as soon as the schema is newer than it knows. Phases 1 to 6 avoid that.
- The API and MCP server that the graders use stay available during every step. The web app is new, so it can't break anything that is live.

## Where we are

| | Now |
|---|---|
| Live | Railway, Singapore, revision `81e6c9d` = `origin/main`. 12 tools, no chat API |
| Database | Neon, Singapore, schema `970279bf7c42`, role `twiggy_app` |
| Local `main` | all of Phase 4 and 5, not pushed |
| Waiting for Neon | one migration, `d1b8069b199c`, and its grants |
| Web app | not deployed anywhere |

## Decide first

| # | Question | Why | My recommendation |
|---|---|---|---|
| A | Which Railway plan? (look) | A trial ends 30 days after the account was made, or when its $5 are used, and then **the services stop**. For an account made on 21 December that is 20 January. The free plan after it puts services to sleep | Hobby, $5 a month, for as long as the project may be judged |
| B | Neon: which plan, how many compute hours used? (look) | Free gives 100 compute-unit hours a month. The database sleeps after 5 idle minutes, but the live check reads it all the time, so it never does: at the smallest size 0.25 × 24 = 6 a day, used up after about **17 days**. Then Neon suspends the database until the next month | A small change: once `/ready` has passed completely, it answers from memory. The database then sleeps when nobody is there and wakes in a few hundred milliseconds. If you prefer no change: Neon Launch, no minimum, at most about $20 a month at the smallest size. Needs a decision before Phase 2 |
| C | Vercel Hobby? | Its terms allow personal, non-commercial use only, and let Vercel use the content of Hobby projects to train AI | Fine for a competition entry, if you agree. Otherwise the web app can run on Railway beside the API |
| D | Is the CI secret `DATASET_URL` set? (look) | Without it GitHub runs only the tests that need no database | Set it before the push |

## Phase 1: prepare Railway 🔒 (10 minutes, no new code)

1. Service → Settings → Source: **disable automatic deployments**. A push then only runs the CI. Leave "Wait for CI" on.
2. Settings → Deploy → Healthcheck Path: `/health` instead of `/ready`. Deploy the same revision `81e6c9d` again so that it takes effect.
3. Check: `/health` and `/ready` answer 200, `scripts/live_checks.py` passes.

This deployment is also our **way back**: a Railway rollback restores the image together with its settings, so it comes back with `/health`.

*Tested locally today:* revision `81e6c9d` on a database with the new schema: `/health` 200, `/ready` **503**, MCP checks 18 of 18, HTTP smoke
test 35 of 35. The old build works with the new schema; only its own readiness check objects.

## Phase 2: push and CI 🔒

1. Full secret scan of the history once more: `scripts/secret_scan.sh --history`.
2. `git push origin main`. No force, no rewriting. `origin/main` is an ancestor, so it is a plain fast-forward.
3. Wait for four green jobs: lint, test, image, secrets. In the test job look for the full count, not the "DATASET_URL is not set" warning.

The web app has no CI job yet; its checks ran only on this machine. A job with types, lint, unit tests and `build:check` is a small addition.

## Phase 3: Neon 🔒 (5 minutes)

From a workstation as the owner, with `backend/.env` (direct address). Never paste an address into a command.

1. Neon Console → Branches: make a branch of `production` called `before-chat`. It is the backup: Free restores only the last 6 hours.
2. `uv run alembic current` must say `970279bf7c42`. Write down the number of rows of every table and the catalogue's fingerprint.
3. Read the SQL without connecting: `uv run alembic upgrade 970279bf7c42:d1b8069b199c --sql`.
4. `uv run alembic upgrade head`
5. **At once** the grants: `psql "$OWNER_DIRECT_URL" -v ON_ERROR_STOP=1 -v app_role=twiggy_app -f deploy/app_role_grants.sql`, the address from the
   environment.
6. Check: `alembic current` is `d1b8069b199c`, old rows and fingerprint unchanged, `/health` still 200, and the MCP checks still pass on the live old build.

**What the migration does.** One transaction. Four new empty tables (`conversations`, `conversation_turns`, `conversation_events`,
`chat_restrictions`), and the list of allowed token kinds gains `genie`. It changes and deletes no row. The only lock on a table in use is on
`auth_tokens`, for the moment it takes to check its few rows. Locally: 0.6 s including start-up.

**The grants are not optional.** Since today every search, menu and cart also reads `chat_restrictions`. Without the grant all of them would
fail, not only the chat. `/ready` therefore has a new check, `access`, and a build without its grants never receives traffic.

## Phase 4: deploy the API 🔒

1. Variables: `WEB_PROXY_SECRET` (new, sealed; `openssl rand -base64 48`). `GEMINI_API_KEY` and `GROQ_API_KEY` (sealed), but
   `GENIE_LLM_ENABLED=false` for now.
2. Healthcheck Path back to `/ready`.
3. Command menu → **Deploy Latest Commit**. The old build serves until the new one passes.
4. Check: `/ready` 200 with four `ok`; 13 tools; `scripts/interop.py` 18 of 18 with both clients; `scripts/live_checks.py`; a token from
   `/api/eval/token`. Each run deletes only its own users.

## Phase 5: the web app on Vercel 🔒

| Setting | Value |
|---|---|
| Root Directory | `frontend` |
| Framework, build | Next.js, `npm run build` (never with `TWIGGY_PROTOTYPE`) |
| Node | 24, from `package.json` |
| Function region | **Singapore, `sin1`**. The default is Washington, far from both the users and the API |
| Longest function | 150 s, set in the code; Hobby allows 300 |
| Deployment protection | Standard: previews need a log-in, the production address is public. Check it in a private window |

| Variable (Production only, server-side) | Value |
|---|---|
| `TWIGGY_API_URL` | the Railway address, https, no path |
| `TWIGGY_APP_ORIGIN` | the app's production address, exactly |
| `TWIGGY_CLIENT_IP_HEADER` | `x-forwarded-for`. Vercel writes it itself |
| `TWIGGY_PROXY_SECRET` | the same value as `WEB_PROXY_SECRET`, marked sensitive |

No model key, database address or token belongs on Vercel. A server with a variable missing answers nothing. Preview addresses refuse changes,
because the app accepts requests only from its own address; that is intended. Vercel deploys every push to `main` and doesn't wait for our CI.

Check in a private window and on a phone without Wi-Fi: sign up, add with "+", change the quantity, log out and in. The cookie is `Secure`,
`HttpOnly` and starts with `__Host-`. 21 wrong log-ins from one connection end in 429 while the phone still gets in. The backend's log has
no "X-Twiggy-Visitor ignored".

## Phase 6: the model, live 🔒 (at most 12 Gemini and 3 Groq requests)

1. `GENIE_LLM_ENABLED=true`, `GENIE_FALLBACK_MODEL=openai/gpt-oss-120b`, and the limits below; deploy again.
2. **Streaming through Vercel**, the one thing no local test can show. `node scripts/check-stream.mjs` proves it for our own server only. Live:
   - the first event arrives in under 2 seconds, and events arrive one by one, not all at the end;
   - reload during an answer: nothing missing, nothing twice, no second turn;
   - leave the page open for two minutes without a message: it still works afterwards;
   - a stream that lasts longer than 60 seconds is not cut.
3. One order from the first sentence to "delivered", one refusal for an allergy, one cancelled order, one Hinglish order.
4. If streaming fails, the app still works: it reads the stored events again. Then decide about Railway for the web app.

### Model limits

| | Requests a minute | Requests a day | Notes |
|---|---|---|---|
| Gemini 3.5 Flash-Lite, free | 15 | 500 | Our figures from December; Google shows the current ones only in AI Studio (look). Per project. Resets at midnight Pacific, 13:30 in India |
| Groq GPT-OSS 120B | 10, in practice 3 | 100, in practice 75 | The 8,000 tokens a minute are the real limit. Per organisation |

- All visitors share them. A message that needs a model costs about one request, so about **500 such messages a day** for everybody.
  "yes", "2", "make it two" and "checkout" need none, and the graders' MCP checks need none at all.
- **One person could use up a day's requests:** 20 messages a minute are allowed and there is no limit per day. I recommend a small one (60 model
  readings per user and day) before the address is published. Not built.
- At the limit Genie says that it can't read new requests; buttons, cart, checkout and open orders go on.
- The counters live in memory and start again with every deployment. Google and Groq still refuse, so nothing can be billed on a free plan.
- Google may use what is sent on the free tier to improve its products. The sign-up page should say: use invented details. Not there yet.

## Phase 7: test logins 🔒

- **Three accounts**, made on the live sign-up page: vegetarian without peanuts (Bengaluru), Jain (Mumbai), everything without shellfish (Chennai). Not
  one: a user has one cart and one running answer, so two judges on the same account would disturb each other.
- Invented names, `@example.com` addresses, one random password each, used nowhere else. They are printed in the README on purpose, so treat them as
  public: no real address, nothing personal, no account of ours.
- What a stranger can do with them: change the preferences, order pretend food, make MCP tokens for that account. They can't change the password
  or delete the account (neither exists), and reach no one else's data.
- Before the hand-in and once a week: look whether the preferences are still as described; repair them on the preferences page.
- The README also invites judges to sign up themselves, and shows the call for a test token.
- Add the passwords to `.gitleaks.toml` by exact value if the scan objects.

## If something goes wrong

| What | Then |
|---|---|
| The new build doesn't pass `/ready` | Nothing to do: the old one goes on serving. The answer names the check: `schema` = migration, `access` = grants |
| The new build is live but faulty | Railway → Deployments → the deployment from Phase 1 → Rollback. Image, variables and check path come back, the new schema stays. Hobby keeps an old image for **72 hours**; after that it has to be built again from `81e6c9d` |
| Only the chat misbehaves | `GENIE_LLM_ENABLED=false` and deploy. Everything else goes on |
| The web app is faulty | Vercel → Instant Rollback |
| Migration interrupted | It is one transaction: all or nothing. Run it again |
| Undo the migration | Rarely right: `alembic downgrade 970279bf7c42` **deletes every conversation and chat restriction**. Only after the old build is live again, and after a new branch |
| Data lost | Restore from the branch `before-chat` |

## Watching it until 31 January 2027

Judging may need the site until 31 January. What could end it before then, soonest first:

| Risk | Date | Prevention |
|---|---|---|
| Neon's free hours used up | about the 17th of January, sooner with more use | Decision B |
| Railway trial over | 30 days after the account was made | Decision A |
| A push deploys something by accident | any time | Automatic deployments stay off after the hand-in |
| Model limit reached | any day | Limit per person; Groq as second |
| Keys or models withdrawn | any time | One real message a week; switching a model is one variable |
| Database full (1 GB) | unlikely: 10 MB with the catalogue | Remove evaluation users after the event |
| Neon's 5 GB of transfer a month | about 12,000 searches | Look once a week |

- **Outside monitor:** any free one, every 5 minutes, on the web app's log-in page and on `/ready`, with a mail to both of us. If decision B is "no
  change", `/ready` alone keeps the database awake.
- **Once a day by hand until the hand-in, then weekly:** one test token, one search over MCP, one message in the app; Railway usage, Neon hours,
  AI Studio requests.
- **In Railway's log** look for: `genie turn failed`, `could not revoke`, `X-Twiggy-Visitor ignored`, any 5xx. Vercel Hobby keeps logs for one hour
  only, so look at once.
- `GET /ready` names what is wrong. There is no alarm for wrong answers, only for no answers.
- Tokens for tests last 7 days, sessions 7 days, personal MCP tokens 90 days: a token printed in the README would expire, so it shows the call instead.
- After 31 January: remove evaluation users, delete both keys, close the paid plans.

## Order and time

1. Decisions A to D, and the small changes you want before going live (`/ready` from memory, limit per person and day, the line on the sign-up
   page, a CI job for the web app)
2. Phases 1 to 4 in one sitting, about an hour, most of it waiting for the CI
3. Phases 5 to 7 on the same day
4. README: live address, test logins, hand-in. Then Phase 5C

The five days end on 25 December. If time is short, leave out the small changes except the first, which decides whether the site is still up in late
January.
