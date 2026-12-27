# Going live, step by step

27 December 2026, fifteenth version. For the two of us. **Phases 1 to 6 are done** (24 and 25 December), and all features are live since 27 December ([the release of Phase 7D](#the-release-of-phase-7d--15-minutes)). The test accounts of phase 7 exist; **open: the hand-in and the upgrade of Railway.** Every phase marked 🔒 needs its own approval.
The text of the finished phases stays as the instructions they were; under each stands what really happened.

## In short

- The API, the MCP server and the web app are live, with the language model switched on since 25 December, 06:12 UTC. No purchase was needed.
- **You** do everything in the dashboards of Railway, Neon, Vercel, Google and Groq. **Claude** does the push, the CI check, the migration with its grants, all live checks and
  the test accounts, each after your approval.
- **A push to `main` deploys the web app at once** (Vercel), and nothing on Railway, where automatic deployments are off.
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
| 5B Backend fix, then the web app | Railway: Deploy Latest Commit | Two pushes, with all checks in between |
| 6 The model | Look at the limits in AI Studio and Groq, three variables, Deploy | A few real messages, streaming, one order |
| 7 Test logins and hand-in | A look at the page on your phone | Makes the three accounts, updates the README |
| Rollback | Rollback buttons on Railway and Vercel, restore on Neon | Says which, and checks afterwards |

- Claude has no access to any of the dashboards and needs none. **Never paste a key, password or database address into the chat.**
- To copy a secret without showing it, use these in a terminal and paste in the dashboard:
  - new shared secret: `openssl rand -base64 48 | tr -d '\n' | pbcopy`. It goes to Railway **and** Vercel, so keep it in your password manager;
  - a key from the file: `grep '^GEMINI_API_KEY=' backend/.env | cut -d= -f2- | tr -d '"\n' | pbcopy`, the same with `GROQ_API_KEY`.

## Where we are

| | 27 December 2026, after the release of Phase 9D |
|---|---|
| API and MCP | <https://twiggy-genie-production-163af0d8.up.railway.app>, Railway, Singapore, commit `08ca2a8` since 27 December, 16:20 IST (`493c3a2` before), 13 tools, healthcheck `/startup`, model **on** (Gemini 3.5 Flash-Lite, then GPT-OSS 120B on Groq, then Gemini 3.1 Flash-Lite) |
| Web app | <https://twiggy-genie-ruby-omega.vercel.app>, Vercel, always built from the newest commit of GitHub's `main`. Later commits than `08ca2a8` change documents and one test only |
| Its region | Singapore (`sin1`), since the push of 24 December 17:24 UTC |
| Database | Neon, Singapore, schema `d1b8069b199c`. The server logs in as `twiggy_app` since 10:10 UTC on 24 December; until then it was the owner, `neondb_owner` |
| Backup | Neon branch `before-chat`: do not change it |
| Railway | Trial: $4.85 and 28 days left on 24 December. At most 10 restarts after a failure, old images kept for **24 hours** |
| Newest features | Phase 9D, [a row on the start page for the hour and the weather](../ARCHITECTURE.md#on-the-start-page-before-anybody-asks), with one new address, `GET /api/me/right-now`; no migration, package, variable or MCP change. Before it Phases 7D.1 to 7D.3, [order tracking over SSE](../ARCHITECTURE.md#an-order-on-its-way), [voice](../ARCHITECTURE.md#voice) and [weather](../ARCHITECTURE.md#weather): one address, `GET /api/orders/events`, and one variable, set by the image: `WEATHER_ENABLED=true` |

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

**Done on 24 December.**

## Phase 2: push and CI 🔒 (10 minutes)

**Claude:**

1. `scripts/secret_scan.sh --history`, then `git push origin main`. No force, no rewriting: `origin/main` is an ancestor.
2. Waits for four green jobs: lint, test, image, secrets. The test job must say "Installed and verified: twiggy_genie_v1/" and **1,934 passed, 7 skipped** (they need our
   private evaluation reports, which GitHub doesn't have; here predicted as 1 at first). The image job starts the real container, checks that `/startup` stays closed without a catalogue, and that the container knows
   the time zone of Google's reset.

**You:** look at Railway. Nothing may be deploying.

**Stop if** a job is red or Railway deploys. The web app has no CI job; its checks ran on this machine.

**Done on 24 December:** four green jobs, Railway deployed nothing. One push was refused with HTTP 400; `git -c http.postBuffer=157286400 push origin main:main` went through.

## Phase 3: Neon 🔒 (10 minutes)

**You**, in the Neon Console:

1. Project → Overview: note the compute hours, and under Billing the day on which the month starts again.
2. Branches: make a branch of `production` called `before-chat`, **expiry: never** (the Console suggests one day). It is the backup: Free restores only the last 6 hours. A
   branch that nobody connects to uses no hours.

**Claude**, from this machine as the owner, with the direct address from `backend/.env`:

3. `uv run alembic current` must say `970279bf7c42`. Notes the rows of every table and the catalogue's fingerprint.
4. Reads the SQL without connecting: `uv run alembic upgrade 970279bf7c42:d1b8069b199c --sql`.
5. `uv run alembic upgrade head`
6. **At once** the grants: `psql "$OWNER_DIRECT_URL" -1 -v ON_ERROR_STOP=1 -v app_role=twiggy_app -f deploy/app_role_grants.sql`, the address from the environment.
7. Checks: `alembic current` is `d1b8069b199c`, old rows and fingerprint unchanged, live `/health` still 200, and the MCP checks still pass on the live old build. Its
   `/ready` now says 503 `migration_pending`; that is expected until Phase 4.

**What the migration does.** One transaction. Four new empty tables (`conversations`, `conversation_turns`, `conversation_events`, `chat_restrictions`), and the list of
allowed token kinds gains `genie`. It changes and deletes no row. The only lock on a table in use is on `auth_tokens`, for the moment it takes to check its few rows. Locally: 0.6 s
including start-up.

**The grants are not optional.** Every search, menu and cart now also reads `chat_restrictions`. A build without its grants never receives traffic (`access` in `/ready`).

**Done on 24 December, 09:46 UTC.** 16 tables became 20; columns, constraints and indexes are the same as in a fresh local database; no old row and no dish changed; `twiggy_app` has no
rights to change the schema or the catalogue. On the way we found that the live server was logging in as the owner and not as `twiggy_app`, so Phase 4 also changed `DATABASE_URL`.

## Phase 4: the new API on Railway 🔒 (15 minutes)

**You:**

1. Variables:

| Variable | Value |
|---|---|
| `DATABASE_URL` | the **pooled** address of the role **`twiggy_app`**, with `sslmode=require`, sealed. Never the owner's |
| `APP_ENV` | leave it as it is |
| `WEB_PROXY_SECRET` | the new shared secret, **sealed** |
| `GEMINI_API_KEY`, `GROQ_API_KEY` | from `backend/.env`, **sealed** |
| `GENIE_LLM_ENABLED` | `false` for now |
| `RAILWAY_DEPLOYMENT_DRAINING_SECONDS` | `30`. By default a replaced server gets 0 seconds, which would cut off running replies |

2. Settings → Healthcheck Path: `/startup`.
3. **Alt + Deploy** (saves without deploying), then Command menu (⌘K) → **Deploy Latest Commit**. In the details: the commit Claude pushed, path `/startup`.

The old build serves until the new one passes. If Railway builds the old commit by mistake, that deployment fails at `/startup` (404) and nothing changes.

**Claude:** `/ready` 200 with four `ok`; 13 tools; `scripts/interop.py` 18 of 18 with both clients; `scripts/live_checks.py` 19 of 19; a token from `/api/eval/token`. Each run
deletes only its own users. And who is really logged in: as the owner, `select distinct usename from pg_stat_activity where datname = 'neondb'` must show `twiggy_app` for the server. A
correct variable proves nothing by itself.

**You: does Neon sleep?** Touch nothing for 10 minutes, then look at Neon → Branches: `production` must be "Idle" and "Last active" must stand still. If it is still active, tell Claude: the pool
then needs a setting, a small change of code. Until then 6 hours a day are used: from now on the remaining 83 last about 13 days.

**Done on 24 December, 10:10 UTC.** `/ready` with four `ok`, MCP checks 18 of 18 with both clients, smoke test 35 of 35, live checks 19 of 19, only `twiggy_app` logged in, one message proved that
the model is off. All 60 temporary users are deleted. **Neon does sleep:** still awake after 8 quiet minutes, asleep after 16. Our guess is that its pooler keeps unused connections for about
10 minutes, and only then do Neon's 5 minutes begin.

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

**Claude, about the log-out:** the check belongs in a browser on the https address. After "Log out" the cookie `__Host-twiggy` must be gone.

**You:** meanwhile log in on a phone without Wi-Fi: it must still work. Railway's log has no "X-Twiggy-Visitor ignored".

**Done on 24 December**, with 13 temporary accounts, all deleted. Passed: sign-up, log-in, isolation between people, cart, checkout with both approvals, tracking, cancelling, the log-in
limit per visitor, streaming (13 events in 13 pieces, the first after 0.64 s), a reload in the middle of a reply, layouts from 360 to 1440 pixels. Found:

- **Logging out ended the session on the server but left the cookie in the browser.** Browsers ignore a `Set-Cookie` that deletes a `__Host-` cookie without `Secure`. No data was open: the
  token in it no longer worked. Fixed in the repository with tests over https; live from the next deployment.
- **The region.** From Washington every request behind the log-in takes about 0.55 s, from India to the backend directly 0.13 s. Changed in the dashboard; it counts from the next deployment.
- **Once, the first two page loads after the deployment hung for 30 seconds.** Never seen again in more than 100 loads: [frontend-performance.md](frontend-performance.md).

Not tested: a second network, a real phone, Safari and Firefox.

**After the next deployment**, Claude checks: `x-vercel-id` of `/login` contains `sin1`; log-out in a browser; the pictures come from `/food/…avif` with `immutable`; the times in
[frontend-performance.md](frontend-performance.md) again; a picture that doesn't exist answers 404.

## Phase 5B: the backend fix first, then the web app 🔒 (30 minutes)

**Why in this order.** The live backend stops for 30 seconds when too many requests arrive in one instant ([measured](frontend-performance.md#many-people-in-the-same-moment-found-here-fixed-in-the-backend)).
The new web app asks for more at once and reaches that point earlier: 11 visits in one instant instead of 16. A push to `main` puts the web app live at once, Railway waits for your
click. So the backend goes first, in a push of its own. No migration, no new variable, no change to the database.

The branch `fix/backend-waiting-line` starts at the live commit `851e782` and holds three commits:

| Commit | What |
|---|---|
| `d99cdf3` | The waiting line: many requests in one instant no longer stop the server |
| `605df60` | A shutdown that cancels a request can no longer leave half a transaction ([why](../ARCHITECTURE.md#a-request-that-is-cut-off)) |
| `06511a4` | Two tests of the first commit no longer depend on speed |

They change four files of `backend/app` and two test files, and are merged into the local `main`. The web app that is live today passed its whole browser suite on them.

1. **Claude:** pushes only this branch, `git push origin fix/backend-waiting-line:main`, a plain fast-forward, and waits for the four CI jobs. **Done**, in two pushes. After the first
   (`d99cdf3`, 24 December 17:24 UTC) two tests failed; looking for the cause led to `605df60`. After the second (`06511a4`, 19:33 UTC) all four jobs were green: 1,976 passed, 7 skipped.
2. Vercel builds the *old* web app again, since a push to `main` deploys every connected project. **Done** both times. It now runs in Singapore (`x-vercel-id` of `/login` contains `sin1`),
   and the log-in page opens.
3. **You**, at a quiet moment, because the old build still has the fault while it shuts down: Railway → the service → ⌘K → **Deploy Latest Commit**, not "Redeploy". In the details: commit
   **`06511a4`**, path `/startup`. The old build serves until the new one passes, and running replies get 30 seconds. Tell Claude when it is **Active**.
4. **Claude**, only after that: the deployed commit, `/health`, `/startup` and `/ready` with four `ok`, the database role (`twiggy_app`), `scripts/interop.py` 18 of 18 with both clients,
   `scripts/live_checks.py`, one log-in, search, cart change and simulated order in the live web app. The temporary users of these checks are deleted afterwards, and only those. **No load test
   and no forced cancellation on the live server:** the proof of both is local. **Done on 25 December:** MCP 18 of 18 with both clients, live checks 19 of 19, 42 checks over the API and 15 in a
   browser; every connection to Neon is `twiggy_app`; 45 temporary accounts made and deleted, every table as before.
5. **You:** ten minutes later look for `503` and `500` in Railway's log. There should be none.
6. **Claude**, only if all of that is right and you approve: `git push origin main`, the rest. Vercel puts the new web app live. Then the checks listed at the end of Phase 5. Railway must not
   deploy; it doesn't need to, because the backend is the same.

**If the new backend misbehaves:** Railway → Deployments → the one before → Rollback. Its healthcheck path is the same and the database didn't change, so nothing else is needed. The rest
is then not pushed. **If the web app misbehaves:** Vercel → Instant Rollback; the new backend works with both.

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

**Done on 25 December**, with 3 messages to the model: three conversations, two orders after an explicit yes, both cancelled again, no unsafe dish, no order without a yes; all 63 dishes shown agree with
the dataset. Model messages took 2.9 to 3.5 s, others under 0.8 s, and a reload during an answer repeated nothing. The checks stopped there, because Groq's three requests could no longer be guaranteed.
Not proven: an answer longer than 3.5 s through Vercel, and Groq stepping in on the live server.

If streaming fails, the app still works: it reads the stored events again. Then decide about Railway for the web app.

The limits per person can't be tried live without using up real requests, so they are tested locally only. Google may use what is sent on the free tier to improve its products: use invented
details.

## The release of Phase 9D

**Done on 27 December** with `08ca2a8`: a plain fast-forward of `main` at 15:45 IST after four green CI jobs, Vercel by itself, Railway by hand at 16:20 IST. No migration and no new variable. Any order of the two builds is fine: a page without the address shows no row.

Checked on the live site without a model and with 6 temporary accounts, all deleted afterwards; the other data was identical before and after:

- The dishes of all six cities against the raw dataset, and the weather against Open-Meteo asked directly; diet, allergies and budget; access without a token; the 13 MCP tools; the cart, a change of address and another person in the same browser; phone, laptop and desktop. 43 of 43 in the second run.
- **The first run stopped** because the start page didn't open. Later one of about 230 loads showed "Twiggy can't be reached", which is probably what had happened. The page gives up after one failed request to the API, since 24 December already. Why that request fails is unknown; loading the page again works.

## The release of Phase 7D 🔒 (15 minutes)

Branch `release/7d`, on top of the live `bea19cb`, with 7D.1 (stream), 7D.2 (voice), 7D.3 (weather) and the corrections of [Phase 8A](phase-8a-report.md) and [8B](phase-8b-report.md). No migration and no new variable. The same steps as for 7C.4 below, and six things of its own.

**Done on 27 December** with `493c3a2`: a plain fast-forward of `main` at 01:47 IST after four green CI jobs, Vercel by itself, Railway by hand at 11:51 IST. Checked on the live site with 8 temporary accounts, all deleted afterwards:

| Check | Result |
|---|---|
| `/ready`, database role, schema, 13 tools | As expected: `twiggy_app` without extra rights, `d1b8069b199c`, tools identical to the contract |
| MCP, 3 workflow checks and 15 traps | Python SDK 18 of 18. Inspector 17 of 18 (one connection timed out while this Mac was busy), then 18 of 18; 60 more connections without a fault |
| `live_checks` | 19 of 19 |
| Browser: accounts, isolation, cart, two approvals, consent, invalid ids, cancellation, log-out | 15 of 15 in the second run. **The first stopped at the sign-up:** the page stayed on "Creating your account", and no account was made. 18 later tries worked; the cause is unknown |
| A companion's allergy | An older confirmation became stale, the preview was blocked, button and agent refused the dish, also after the chat was deleted. It ended with the order |
| Tracking over SSE | One order followed for 18 minutes: each step within about half a second, none twice, caught up after 14 seconds offline. While several checks ran at once Vercel cut some streams early (after 10 to 226 s); the page went on within a second and missed nothing. Later streams lasted the full 240 s |
| Weather | "It feels like 27°C in Bengaluru right now", with the link to the source |
| Voice | Buttons and permission present on both screen sizes. The microphone was tried by the developer, not by these checks |
| One conversation with the real model | Seven messages, with a choice, an edit and two approvals, led to one order of ₹682 with its separate budget approval. Between 2 and 8 of 10 approved requests: the exact number can't be seen from outside |

What the plan had asked for:

- **One allergy on three ways in**, without a model: "my son is allergic to peanuts", "yes", then a peanut dish by button and over MCP. Both refuse it, and Preferences shows it under "next order only".
- **Any order of the two builds is fine.** A new page with the old backend gets a 404 for the stream and asks as before. An old page never uses the stream. A rollback of either side is harmless for the same reason.
- **Look at Vercel's build.** `maxDuration` of `/bff` is now 300 s (150 before). The Hobby plan allows that with Fluid compute; without it the build fails, and the old version stays online.
- **Watch one order live to its end**, longer than four minutes. That is what no local test can show: whether Vercel keeps a stream open that long. If it cuts it earlier, the page connects again and asks meanwhile, so the person sees the steps either way.
- **Speak one message on the live page**, in Chrome and on a phone. The microphone needs https, a real person and a permission, so no test of ours covers it ([what to try](phase-7d-report.md#to-try-by-hand)).
- **Ask "what goes with this weather?" once.** This needs the model. A temperature with a link below it: the service answers our host. "I can't see the weather right now": it doesn't, and nothing else is affected. To turn it off: `WEATHER_ENABLED=false` in Railway.

## The release of Phase 7C.4 🔒 (15 minutes)

**Done on 26 December** with `bea19cb`: a plain fast-forward of `main`, Vercel by itself, Railway by hand. Live and without a model: `/ready` with four `ok`, the role `twiggy_app`, the 13 tools as in the contract,
MCP 18 of 18 with both clients, live checks 19 of 19, and 18 browser checks: accounts, isolation, cart, approvals, orders, a cancellation, "my last order", whose allergy it is.
**Point 6 was not done:** no whole order with a real model on the live site yet. The steps below are kept for the next release.

Branch `release/7c4`, on top of the live `2b1bc07`. **Only the backend changes, and there only `app/genie/`.** No migration, no variable, no package, no setting. The REST description and the MCP tools are identical,
byte for byte. The web app's files don't change; Vercel builds the same app again because every push to `main` starts it. So it doesn't matter which of the two is ready first.

Tested on 26 December: one account used both versions in turn on one local database, five changes of version. The log-in, the session, the conversation and the allergy stayed, and a summary shown by one version was
confirmed in the other, each time with exactly one order.

Held back once, for [whose allergy it is](phase-8a-open-issues.md). That correction is on the same branch. It was switched between both versions in the same way: the version before it doesn't know that a food is left out for
somebody else, but still leaves it out.

1. **Claude:** the four CI jobs are green on the last commit of the branch, and `main` still stands at `2b1bc07`.
2. **You:** open Railway → the service, and press ⌘K, so that **Deploy Latest Commit** is one click away.
3. **Claude:** `git push origin release/7c4:main`, a plain fast-forward to the commit CI has tested; the pull request closes by itself. **Not the merge button on GitHub**: it makes a commit that CI hasn't seen.
4. **You:** **Deploy Latest Commit**, not "Redeploy". Compare the commit with the one of step 3. Tell Claude when it is **Active**.
5. **Claude:** `/ready` with four `ok`, the role `twiggy_app`, MCP 18 of 18 with both clients, live checks 19 of 19, one order in the browser. No model needed. Its temporary accounts are deleted afterwards, and only those.
6. **Approved separately, about 5 Gemini requests:** one whole order in a conversation on the live site. No live run so far holds a completed order with the newer versions.
7. **You:** ten minutes later look for `500` and `503` in Railway's log.

**Back:** Railway → the deployment before (`2b1bc07`) → Rollback. Change nothing in the database, leave the web app. The one open question "how many of you are there?" is forgotten; everything else stays. Railway keeps the
old image for 24 hours.

## Before Phase 7: the next push, and the backend 🔒 (30 minutes)

**Done on 26 December** with `2b1bc07`: a plain fast-forward of `main`, both builds together. Live and without a model: `/ready` with four `ok`, the role `twiggy_app`, MCP 18 of 18 with both clients, live checks
19 of 19, accounts, orders with their approvals, "my usual" after three deliveries, two pages following three orders to their end. The 41 temporary accounts were deleted, and only those. Point 6, real models, was done
on a local copy of the same commit, not on the live site: [5 of 10 new messages](../evals/results/2026-12-26-phase7c3-live.md). The steps below are kept for the next release.

Everything since `42e618e` goes out together: one push, then Railway at once. Not in parts, because the parts were only tested together.

**Both at the same time, without changing a setting.** The last builds took about 25 seconds on Vercel and 35 to 40 on Railway. Started together, new and old meet for less than a minute.
Both mixed states were tested without a wrong order, cart change or crash ([both states](phase-7c-report.md#before-a-deployment)); with the old backend the personal parts are missing.

Vercel can hold a build back ("Auto-assign Custom Production Domains" off, then Promote). We don't need it: its documentation speaks of custom domains and doesn't say
whether an address like ours, ending in `vercel.app`, waits too, and it would be one more setting to remember.

1. **Claude:** the four CI jobs are green on the release branch `release/7a-7c` ([pull request 2](https://github.com/BarisPrespects-23849/twiggy-genie/pull/2)). Secret scan, Neon's row counts.
2. **You:** open Railway → the service, and press ⌘K, so that **Deploy Latest Commit** is one click away. No variable, no path, no migration.
3. **Claude:** `git push origin release/7a-7c:main`, a plain fast-forward to the commit CI has tested; the pull request closes by itself. Not the merge button on GitHub: it makes a new
   commit that CI hasn't seen. Claude says when the push is through. Vercel starts by itself.
4. **You**, at once: **Deploy Latest Commit**, not "Redeploy". Look at the commit and the path `/startup`. Tell Claude when it is **Active**.
5. **Claude:** `/ready` with four `ok`, the role `twiggy_app`, MCP 18 of 18 with both clients, live checks 19 of 19, then in the browser: sign up, order by button, follow the order to its end
   without a reload, "Order again", cancel one, log out, log in as somebody else. All that needs no model. Its temporary accounts are deleted afterwards, and only those.
6. **Separately approved:** a few messages to the real model. The conversations of 7A.4 and everything of 7B and 7C have never met one.
7. **You:** ten minutes later look for `500` and `503` in Railway's log.

**If the new backend misbehaves:** Railway → the deployment before (`42e618e`) → Rollback. The database didn't change, saved conversations open in both versions, and the web app may stay. Railway
keeps the old image for 24 hours; later, Redeploy on that deployment builds it again. **If the web app misbehaves:** Vercel → Instant Rollback; afterwards Vercel puts no new push live until somebody
promotes a build. Never go below `06511a4` with the backend.

## Phase 7: test logins and hand-in 🔒

**Claude:**

1. **Three accounts** through the live sign-up page: vegetarian without peanuts (Bengaluru), Jain (Mumbai), everything without shellfish (Chennai). Not one: a user has one cart and one
   running answer, so two judges on one account would disturb each other.
2. Invented names, `@example.com` addresses, one random password each, used nowhere else. They are printed in the README on purpose: treat them as public. A stranger can change the
   preferences, order pretend food and make MCP tokens for that account; not change the password, delete the account or reach anybody else's data.
3. README: live address, the logins, the call for a test token, "or sign up yourself", and that an account has a daily limit of model requests. The push publishes it, and Vercel deploys it again.

**The accounts were made on 27 December** through the public sign-up: Asha, Jinal and Ravi, all `@example.com`. Asha has three delivered orders, so that "my usual" has something to show. Keep them until judging is over. If somebody spoils a profile, log in and set it back; the README lists what it should be.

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
  - **twice a day `/ready`**. Each call keeps Neon awake for up to 16 minutes (seen on 24 December), so once an hour could cost up to 48 of the 100 compute-unit hours a month.
- **Once a day until the hand-in, then weekly:** one test token, one search over MCP, one message in the app; Railway usage, Neon hours, AI Studio requests.
- **In Railway's log** look for: `genie turn failed`, `could not revoke`, `X-Twiggy-Visitor ignored`, `quota_exhausted`, any 5xx. Vercel Hobby keeps logs for one hour only.
- Tokens for tests last 7 days, sessions 7 days, personal MCP tokens 90 days: the README shows the call instead of a token.
- After 31 January: remove evaluation users, delete both keys, close paid plans.

Still small and not built: a line about invented details on the sign-up page, a CI job for the web app.

**Corrected in 7B:** if a session runs out in the very moment a message is sent, the typed words could be missing after the new log-in. They now come back for the same account.

The hand-in closes on 27 December, 23:59 IST.

## Background: the healthcheck

| Path | Asks the database | Says | For |
|---|---|---|---|
| `/startup` (new) | only until this process has passed the complete check once | the server started properly and answers | Railway; an outside monitor every few minutes |
| `/ready` | at every call | whether the server can do its work now, and what is missing | us after each step; an outside monitor twice a day |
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

**The trade-off.** Railway's green light no longer says anything about the database. `/ready` does, so somebody or something must ask it: a monitor twice a day.
The last row is the price for a check that can't be fooled by a restart. On the trial 10 is the most; on Hobby the number can be raised.

*Tried on a real local server and Postgres:* 60 calls in 60 seconds sent not one statement; with the database taken away `/startup` 200 and `/ready` 503; after a restart
during the outage `/startup` 503; with the database back everything 200, without a restart. That Neon really goes to sleep could only be seen live: it does (Phase 4).

**What else keeps Neon awake?** Nothing in the server runs by itself. An open page asks only while a reply is running, or while an order is under way and the page is visible.
Neon's documents don't say in so many words that an open but idle connection lets it sleep; they speak of "active queries". Seen in Phase 4: it sleeps, only later than after 5 minutes.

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
