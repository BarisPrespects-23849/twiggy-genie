# Going live, step by step

24 December 2026, third version: on the existing Railway trial, with the limits per person built. For the two of us.
**Nothing here has been carried out.** Every phase marked 🔒 needs its own approval. The order matters: do not swap phases 1 to 4.

## In short

- The code is ready and committed locally. No purchase is needed to go live.
- **You** do everything in the dashboards of Railway, Neon, Vercel, Google and Groq. **Claude** does the push, the CI check, the migration with its grants, all live checks and
  the test accounts, each after your approval.
- Two dangers, both handled by the order: a push while Railway deploys by itself, and a migration while the live build is still checked at `/ready`. Phase 1 removes both.
- The API and MCP server that the graders use stay up during every step. The web app is new, so it can't break anything that is live.
- **Date to remember: the trial ends about 21 January 2027**, before judging may end (31 January). Then "your services stop". Upgrade by 18 January.

## Who does what

| Phase | You, in a dashboard | Claude, after your approval |
|---|---|---|
| 1 Railway: prepare | Automatic deployments off, healthcheck `/health`, Deploy | Checks that the live build is unchanged and healthy |
| 2 Push and CI | Look: Railway deploys nothing | Secret scan, `git push`, watches the four CI jobs |
| 3 Neon | Make the backup branch; read the hours used | Reads the SQL, migrates, grants, compares before and after |
| 4 Railway: new build | Variables, healthcheck `/startup`, Deploy Latest Commit | `/ready`, MCP checks with two clients, live checks |
| 5 Vercel | Training opt-out, import, variables, region, Deploy | Checks headers, cookies, log-in, the pages |
| 6 The model | Look at the limits in AI Studio and Groq, three variables, Deploy | A few real messages, streaming, one order |
| 7 Test logins and hand-in | A look at the page on your phone | Makes the three accounts, updates the README |
| Rollback | Rollback buttons on Railway and Vercel, restore on Neon | Says which, and checks afterwards |

- Claude has no access to any of the dashboards and needs none. **Never paste a key, password or database address into the chat.**
- To copy a secret without showing it, use these in a terminal and paste in the dashboard:
  - new shared secret: `openssl rand -base64 48 | tr -d '\n' | pbcopy`. It goes to Railway **and** Vercel, so keep it in your password manager;
  - a key from the file: `grep '^GEMINI_API_KEY=' backend/.env | cut -d= -f2- | tr -d '"\n' | pbcopy`, the same with `GROQ_API_KEY`.

## Where we are

| | Now |
|---|---|
| Live | Railway, Singapore, revision `81e6c9d` = `origin/main`. 12 tools, no chat API |
| Railway | Trial: $4.85 and 28 days left. 1 GB of memory, at most 10 restarts after a failure, old images kept for **24 hours** |
| Database | Neon, Singapore, schema `970279bf7c42`, role `twiggy_app`. 16.38 of 100 compute-unit hours used |
| Local `main` | all of Phase 4 and 5 and the limits per person, not pushed |
| Waiting for Neon | **one** migration, `d1b8069b199c`, and its grants. The limits per person add none |
| Web app | not deployed anywhere |

## Phase 1: prepare Railway 🔒 (10 minutes, no new code)

**You**, in Railway → the service → Settings:

1. Open [railway.com/verify](https://railway.com/verify): it should say **Full Trial**. A Limited Trial has "restricted outbound network access"; the live build reaches Neon, but the models
   are new. If it is Limited, tell Claude before Phase 6.
2. Source: **Disable** automatic deployments. Leave "Wait for CI" on; it only counts if they are ever turned on again.
3. Deploy → Healthcheck Path: `/health`. Restart policy: On Failure, 10 retries.
4. Check: Serverless off, region Singapore, 1 replica.
5. Press **Deploy** for the staged changes. In the new deployment's details: commit `81e6c9d`, healthcheck path `/health`.

**Claude:** `/health` and `/ready` answer 200, 12 tools, one evaluation token.

`/health` still keeps Neon awake, 6 compute-unit hours a day. That is right for the hours until Phase 4, which ends it.

**Stop if** the details name another commit or path.

*Tested locally:* revision `81e6c9d` on a database with the new schema: `/health` 200, `/ready` **503**, MCP checks 18 of 18, HTTP smoke test 35 of 35. The old build works
with the new schema; only its own readiness check objects. It doesn't have `/startup` (404).

## Phase 2: push and CI 🔒 (10 minutes)

**Claude:**

1. `scripts/secret_scan.sh --history`, then `git push origin main`. No force, no rewriting: `origin/main` is an ancestor.
2. Waits for four green jobs: lint, test, image, secrets. The test job must say "Installed and verified: twiggy_genie_v1/" and **1,940 passed, 1 skipped** (the one that replays
   our private live answers, which GitHub doesn't have). The image job starts the real container, checks that `/startup` stays closed without a catalogue, and that the container knows
   the time zone of Google's reset.

**You:** look at Railway. Nothing may be deploying.

**Stop if** a job is red or Railway deploys. The web app has no CI job; its checks ran on this machine.

## Phase 3: Neon 🔒 (10 minutes)

**You**, in the Neon Console:

1. Project → Overview: note the compute hours, and under Billing the day on which the month starts again.
2. Branches: make a branch of `production` called `before-chat`, **expiry: never** (the Console suggests one day). It is the backup: Free restores only the last 6 hours. A
   branch that nobody connects to uses no hours.

**Claude**, from this machine as the owner, with the direct address from `backend/.env`:

3. `uv run alembic current` must say `970279bf7c42`. Notes the rows of every table and the catalogue's fingerprint.
4. Reads the SQL without connecting: `uv run alembic upgrade 970279bf7c42:d1b8069b199c --sql`.
5. `uv run alembic upgrade head`
6. **At once** the grants: `psql "$OWNER_DIRECT_URL" -v ON_ERROR_STOP=1 -v app_role=twiggy_app -f deploy/app_role_grants.sql`, the address from the environment.
7. Checks: `alembic current` is `d1b8069b199c`, old rows and fingerprint unchanged, live `/health` still 200, and the MCP checks still pass on the live old build. Its
   `/ready` now says 503 `migration_pending`; that is expected until Phase 4.

**What the migration does.** One transaction. Four new empty tables (`conversations`, `conversation_turns`, `conversation_events`, `chat_restrictions`), and the list of
allowed token kinds gains `genie`. It changes and deletes no row. The only lock on a table in use is on `auth_tokens`, for the moment it takes to check its few rows. Locally: 0.6 s
including start-up.

**The grants are not optional.** Every search, menu and cart now also reads `chat_restrictions`. A build without its grants never receives traffic (`access` in `/ready`).

## Phase 4: the new API on Railway 🔒 (15 minutes)

**You:**

1. Variables:

| Variable | Value |
|---|---|
| `DATABASE_URL`, `APP_ENV` | leave them as they are |
| `WEB_PROXY_SECRET` | the new shared secret, **sealed** |
| `GEMINI_API_KEY`, `GROQ_API_KEY` | from `backend/.env`, **sealed** |
| `GENIE_LLM_ENABLED` | `false` for now |
| `RAILWAY_DEPLOYMENT_DRAINING_SECONDS` | `30`. By default a replaced server gets 0 seconds, which would cut off running replies |

2. Settings → Healthcheck Path: `/startup`.
3. **Alt + Deploy** (saves without deploying), then Command menu (⌘K) → **Deploy Latest Commit**. In the details: the commit Claude pushed, path `/startup`.

The old build serves until the new one passes. If Railway builds the old commit by mistake, that deployment fails at `/startup` (404) and nothing changes.

**Claude:** `/ready` 200 with four `ok`; 13 tools; `scripts/interop.py` 18 of 18 with both clients; `scripts/live_checks.py` 19 of 19; a token from `/api/eval/token`. Each run
deletes only its own users.

**You: does Neon sleep?** Touch nothing for 10 minutes, then look at Neon → Branches: `production` must be "Idle" and "Last active" must stand still. If it is still active, tell Claude: the pool
then needs a setting, a small change of code. Until then 6 hours a day are used: from now on the remaining 83 last about 13 days.

## Phase 5: the web app on Vercel 🔒 (20 minutes)

**You:**

1. Team Settings → **Data Preferences → Opt-Out** of training, before anything else. It counts from that moment on.
2. New project from the GitHub repository. Enter everything below on the import page: it is fixed into each deployment, so a later change needs a redeploy.
3. The address is `<project name>.vercel.app`. If the name is taken, correct `TWIGGY_APP_ORIGIN` and redeploy.
4. Settings → Functions → region **Singapore (`sin1`)**, then redeploy. The default is Washington, far from the users and the API.

| Setting | Value |
|---|---|
| Root Directory | `frontend` |
| Framework, build | Next.js, `npm run build` (never with `TWIGGY_PROTOTYPE`) |
| Node | 24, from `package.json` |
| Deployment protection | Standard: previews need a log-in, the production address is public |

| Variable (Production only, server-side) | Value |
|---|---|
| `TWIGGY_API_URL` | the Railway address, https, no path |
| `TWIGGY_APP_ORIGIN` | the app's production address, exactly as in the browser |
| `TWIGGY_CLIENT_IP_HEADER` | `x-forwarded-for`. Vercel writes it itself |
| `TWIGGY_PROXY_SECRET` | the same value as `WEB_PROXY_SECRET`, marked sensitive |

No model key, database address or token belongs on Vercel. A server with a variable missing answers nothing. Preview addresses refuse changes, because the app accepts requests only
from its own address; that is intended. **Vercel deploys every push to `main`** and doesn't wait for our CI. Hobby is for "personal or non-commercial use"; the terms don't mention competitions,
and that ours is covered is our reading.

**Claude:** the public pages answer, the cookie is `Secure`, `HttpOnly` and starts with `__Host-`; sign up with a throwaway account, add with "+", change the quantity, log out and in;
21 wrong log-ins end in 429.

**You:** meanwhile log in on a phone without Wi-Fi: it must still work. Railway's log has no "X-Twiggy-Visitor ignored".

## Phase 6: the model, live 🔒 (at most 12 Gemini and 3 Groq requests)

**You:**

1. Look at the limits of this project: AI Studio → Rate limits, and Groq → Settings → Limits. If they differ from [the table](model-budget.md#the-limits), set `GENIE_MODEL_LIMITS` or `GROQ_…`.
2. Railway variables: `GENIE_LLM_ENABLED=true` and `GENIE_FALLBACK_MODEL=openai/gpt-oss-120b`. The limits per person are on without a variable; to change them:
   `GENIE_USER_DAILY_REQUESTS` (150), `GENIE_RESERVE_SHARE` (0.30), `GENIE_RESERVE_FOR_BELOW` (30).
3. Deploy. In the details: the same commit, path `/startup`.

**Claude:**

4. **Streaming through Vercel**, the one thing no local test can show:
   - the first event arrives in under 2 seconds, and events arrive one by one, not all at the end;
   - reload during an answer: nothing missing, nothing twice, no second turn;
   - the page left open for two minutes still works; a stream longer than 60 seconds is not cut.
5. One order from the first sentence to "delivered", one refusal for an allergy, one cancelled order, one Hinglish order.

If streaming fails, the app still works: it reads the stored events again. Then decide about Railway for the web app.

The limits per person can't be tried live without using up real requests, so they are tested locally only. Google may use what is sent on the free tier to improve its products: use invented
details.

## Phase 7: test logins and hand-in 🔒

**Claude:**

1. **Three accounts** through the live sign-up page: vegetarian without peanuts (Bengaluru), Jain (Mumbai), everything without shellfish (Chennai). Not one: a user has one cart and one
   running answer, so two judges on one account would disturb each other.
2. Invented names, `@example.com` addresses, one random password each, used nowhere else. They are printed in the README on purpose: treat them as public. A stranger can change the
   preferences, order pretend food and make MCP tokens for that account; not change the password, delete the account or reach anybody else's data.
3. README: live address, the logins, the call for a test token, "or sign up yourself", and that an account has a daily limit of model requests. The push publishes it, and Vercel deploys it again.

**You:** open the page in a private window and on your phone, then hand in. Afterwards Vercel → Settings → Git → **Disconnect**, so that no push changes the page any more. Railway's automatic deployments stay off.

## If something goes wrong

| What | You | Claude |
|---|---|---|
| The new build doesn't pass `/startup` | Nothing: the old one goes on serving | Reads the log you send: it names the check, `schema` = migration, `access` = grants |
| The new build is live but faulty | **First** Healthcheck Path → `/health` with Alt + Deploy, **then** Deployments → the one from Phase 1 → Rollback; look into its details | Checks `/health` and MCP |
| … more than 24 hours later | The trial has deleted the old image: on that deployment choose Redeploy, which builds `81e6c9d` again | the same |
| Only the chat misbehaves | `GENIE_LLM_ENABLED=false`, Deploy. Everything else goes on | Checks MCP and the buttons |
| People reach the daily limit too soon | Raise `GENIE_USER_DAILY_REQUESTS`, Deploy. That also sets all counts to zero | |
| The web app is faulty | Vercel → Instant Rollback | Checks the pages |
| The database is gone | Neon: are the month's hours used up? The server recovers by itself. If Railway has given up restarting: Redeploy | `/ready` names it |
| Migration interrupted | | One transaction, all or nothing: runs it again |
| Undo the migration | Rarely right: it **deletes every conversation and chat restriction**. Only with the old build live and after a new branch | `alembic downgrade 970279bf7c42` |
| Data lost | Neon → `production` → Backup & Restore → **From another branch** → `before-chat` → Next → Restore. It replaces everything since then and keeps the state before as `production_old_…` | The schema is the old one again: the old build must be live, or the migration is applied once more |

- **Why the path comes before a rollback:** the old build has no `/startup`, so checked there it would be restarted again and again. Railway's pages disagree on whether a rollback also brings back the
  settings. The new schema stays; the old build works with it.
- While the old build is live, `/health` keeps Neon awake: 6 hours a day.

## Watching it until 31 January 2027

| Risk | Date | Prevention |
|---|---|---|
| **Railway trial over** | about 21 January, or when the $4.85 are used | **Upgrade to Hobby ($5 a month) by 18 January.** The rest of the credit carries over. Look at the usage once a week: at the pace so far the money lasts longer than the days |
| Neon's free hours used up | not before the month ends, if Neon sleeps | Look once a week; above 70 consider Launch, $0.106 an hour |
| Somebody or something asks `/ready`, `/health` or an API address all the time | any time | The monitor below; look at Neon's hours |
| A push deploys something by accident | any time | Both hosts disconnected after the hand-in |
| Model limit reached | any day | [Built](model-budget.md): 150 a person, 30% kept. Genie explains it, everything else goes on |
| Keys or models withdrawn | any time | One real message a week; switching a model is one variable |
| Database full, or 5 GB of transfer | unlikely | Remove evaluation users after the event |

- **Outside monitor:** any free one, with a mail to both of us, using GET (HEAD is answered with 405):
  - every 5 minutes `/startup` on Railway and `/login` on Vercel. Neither touches the database. Not `/signup`: it reads the cities;
  - **once an hour `/ready`**. Each call wakes Neon for 5 minutes, about 15 compute-unit hours a month.
- **Once a day until the hand-in, then weekly:** one test token, one search over MCP, one message in the app; Railway usage, Neon hours, AI Studio requests.
- **In Railway's log** look for: `genie turn failed`, `could not revoke`, `X-Twiggy-Visitor ignored`, `quota_exhausted`, any 5xx. Vercel Hobby keeps logs for one hour only.
- Tokens for tests last 7 days, sessions 7 days, personal MCP tokens 90 days: the README shows the call instead of a token.
- After 31 January: remove evaluation users, delete both keys, close paid plans.

Still small and not built: a line about invented details on the sign-up page, a CI job for the web app.

**Known and left as it is:** if a session runs out (after 7 days) in the very moment a message is sent, the typed words can be missing after the new log-in. Nothing is sent, ordered or changed.
The browser test for it failed once in a full run and 2 times in 24 under load. The fix is small: keep the draft until the server has taken the message.

The five days end on 25 December.

## Background: the healthcheck

| Path | Asks the database | Says | For |
|---|---|---|---|
| `/startup` (new) | only until this process has passed the complete check once | the server started properly and answers | Railway; an outside monitor every few minutes |
| `/ready` | at every call | whether the server can do its work now, and what is missing | us after each step; an outside monitor once an hour |
| `/health` | at every call, one statement | the database answers | Phase 1, and a rollback: it is the one path both builds have |

`/ready` and `/health` keep their answers. The only difference: a catalogue that can't be read is now 503 with `"catalogue": "unreadable"` where it was a bare 500.

**Why.** Railway goes on calling the path after a deployment is live, and a server that keeps failing is restarted. The interval is not documented; a
user reports 30 seconds. It can't be turned off without also losing the check of new deployments. Neon sleeps after 5 minutes without a query, so `/ready` and also
`/health` keep it awake for good: 0.25 × 24 = 6 compute-unit hours a day, about 186 a month, and Free has 100.

**What happens when**

| Situation | `/startup` | `/ready` | Effect |
|---|---|---|---|
| New build, migration or grants missing | 503, looks again at every call | 503, names the check | Never gets traffic; the old build goes on. After 300 s Railway marks the deployment as failed |
| Running, nobody there | 200, no database | not called | Neon sleeps |
| Running, database gone | 200 | 503 `unreachable` | No restart, which would not help. Requests that need data fail. Works again by itself when the database is back |
| Running, schema changed by hand | 200 | 503 `migration_pending` | No restart |
| Process hangs or crashes | no answer | no answer | Railway restarts it |
| **Restart while the database is gone** | 503 until it is back | 503 | Railway tries again up to the limit of its restart policy (10 by default) and then may give up. Then: Redeploy by hand |

**The trade-off.** Railway's green light no longer says anything about the database. `/ready` does, so somebody or something must ask it: a monitor once an hour.
The last row is the price for a check that can't be fooled by a restart. On the trial 10 is the most; on Hobby the number can be raised.

*Tried on a real local server and Postgres:* 60 calls in 60 seconds sent not one statement; with the database taken away `/startup` 200 and `/ready` 503; after a restart
during the outage `/startup` 503; with the database back everything 200, without a restart. Not provable locally: that Neon really goes to sleep. Phase 4 checks it.

**What else keeps Neon awake?** Nothing in the server runs by itself. An open page asks only while a reply is running, or while an order is under way and the page is visible.
Neon's documents don't say in so many words that an open but idle connection lets it sleep; they speak of "active queries". Also part of the check in Phase 4.

**The first request after a sleep** takes a few hundred milliseconds longer. The graders' tests may notice that once, not at every call.

### Does changing the path start a deployment?

**Saving it doesn't, applying it does.** Railway collects changes to a service ("staged changes") and shows a Deploy button. "Any services that are affected will be
redeployed." With the Alt key held, Deploy saves the changes without a redeploy; they then count from the next deployment.

- The documentation doesn't name the healthcheck path in particular, and doesn't say **which commit** is built. So Phase 1 comes before the push: until then `81e6c9d` is the
  only commit there is. After the push, always Alt + Deploy and then "Deploy Latest Commit".
- One user reported that a new path was not used although it was applied. So look into the new deployment's details for the path, every time.

## Sources

Read on 24 December 2026.

- Railway: [healthchecks](https://docs.railway.com/deployments/healthchecks), [staged changes](https://docs.railway.com/deployments/staged-changes),
  [automatic deployments](https://docs.railway.com/deployments/github-autodeploys), [deployment actions](https://docs.railway.com/deployments/deployment-actions),
  [restart policy](https://docs.railway.com/deployments/restart-policy), [plans](https://docs.railway.com/pricing/plans), [trial](https://docs.railway.com/pricing/free-trial),
  [verification](https://railway.com/verify), [usage limits](https://docs.railway.com/pricing/cost-control), and its staff on [continuous checks](https://station.railway.com/questions/health-checks-now-continuous-with-no-abi-92a4912c).
  One [guide](https://railway.com/guides/roll-back-bad-deploy) still says that the healthcheck runs only at deploy time; the reference pages and the staff say otherwise.
- Neon: [scale to zero](https://neon.com/docs/introduction/scale-to-zero), [compute lifecycle](https://neon.com/docs/introduction/compute-lifecycle),
  [plans](https://neon.com/docs/introduction/plans), [usage](https://neon.com/docs/introduction/monitor-usage), [restore](https://neon.com/docs/introduction/branch-restore),
  [branches](https://neon.com/docs/manage/branches).
- Vercel: [terms](https://vercel.com/legal/terms), [fair use](https://vercel.com/docs/limits/fair-use-guidelines),
  [training opt-out](https://vercel.com/changelog/updates-to-terms-of-service-march-2026), [Git](https://vercel.com/docs/git), [variables](https://vercel.com/docs/environment-variables),
  [regions](https://vercel.com/docs/regions), [request headers](https://vercel.com/docs/headers/request-headers), [duration](https://vercel.com/docs/functions/configuring-functions/duration).
