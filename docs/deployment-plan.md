# Going live: readiness and plan

24 December 2026, second version. For the two of us. **Nothing in this plan has been carried out.** Every step marked 🔒 needs its own approval.
Facts about Railway, Vercel and Neon were read in their documentation today. What an account shows (plan, usage, limits) can only be seen in
its dashboard, and is marked "look".

## In short

- The code is ready. Before Phase 1 the Railway account needs the Hobby plan, and somebody has to look at Neon's usage.
- **Railway's healthcheck path becomes `/startup`.** It holds a deployment back until database, schema, grants and catalogue have passed, and then answers
  without the database. The database can sleep, and trouble there no longer restarts the server.
- **Never migrate while the live build is checked at `/ready`.** The old build answers 503 there as soon as the schema is newer than it knows, and
  Railway restarts it again and again. Phase 1 removes this danger.
- The API and MCP server that the graders use stay available during every step. The web app is new, so it can't break anything that is live.

## Where we are

| | Now |
|---|---|
| Live | Railway, Singapore, revision `81e6c9d` = `origin/main`. 12 tools, no chat API |
| Database | Neon, Singapore, schema `970279bf7c42`, role `twiggy_app` |
| Local `main` | all of Phase 4 and 5, not pushed |
| Waiting for Neon | one migration, `d1b8069b199c`, and its grants |
| Web app | not deployed anywhere |

## The healthcheck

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
The last row is the price for a check that can't be fooled by a restart. On Hobby the number of restarts can be raised.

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

## Decided, and still open

| # | Question | State |
|---|---|---|
| A | Railway | **Hobby, $5 a month, before Phase 1.** The trial ends 30 days after the account was made or when its $5 are used; "your services stop". One page says to redeploy after the upgrade, another that it counts at once: Phase 1 redeploys anyway |
| B | Neon | Free is enough with `/startup`: about 15 compute-unit hours a month for an hourly `/ready`, and 0.25 for each hour somebody uses the app. **Look at the hours used so far**: about 6 a day since 21 December. If more than 70 are used before the month ends: Launch, $0.106 an hour, no minimum |
| C | Vercel Hobby | Allowed for "personal or non-commercial use". The current terms and guidelines define neither word and don't mention competitions. We sell nothing, show no advertising and take no payments, so I read our entry as covered. **That is our reading, not Vercel's word.** If you want certainty, ask them or use Railway for the web app too |
| D | Training of AI by Vercel | On by default on Hobby. Off in **Team Settings → Data Preferences → Opt-Out**, from that moment on and not for what came before. So: before the project is created. Vercel may still use data to improve its products otherwise |
| E | `DATASET_URL` on GitHub | **There** since 21 December. The last CI run on `main` used it: 490 passed |
| F | A limit on model requests per person | Proposal in [model-budget-proposal.md](model-budget-proposal.md). Needs your decision before the address is published |

## Phase 1: prepare Railway 🔒 (10 minutes, no new code)

**Before the push.** Service → Settings:

1. Workspace → Plans: Hobby. Set an e-mail alert under Usage. A hard limit is at least $10 and takes everything offline when it is reached; leave it empty.
2. Source: **Disable** automatic deployments. Leave "Wait for CI" on; it only counts if they are ever turned on again.
3. Deploy → Healthcheck Path: `/health`. Restart policy: On Failure, with the highest number of retries it accepts.
4. Check that Serverless is off, the region is Singapore and the replicas are 1.
5. **Deploy** the staged changes. This starts a deployment. In its details: commit `81e6c9d`, healthcheck path `/health`.
6. From here: `/health` and `/ready` answer 200, 12 tools, MCP checks pass.

`/health` still keeps Neon awake. That is right for the hours until Phase 4, which ends it.

*Tested locally:* revision `81e6c9d` on a database with the new schema: `/health` 200, `/ready` **503**, MCP checks 18 of 18, HTTP smoke test 35 of 35. The old build works
with the new schema; only its own readiness check objects. It doesn't have `/startup` (404).

## Phase 2: push and CI 🔒

1. Full secret scan of the history once more: `scripts/secret_scan.sh --history`.
2. `git push origin main`. No force, no rewriting. `origin/main` is an ancestor, so it is a plain fast-forward.
3. Look at Railway: nothing may be deploying.
4. Wait for four green jobs: lint, test, image, secrets. The test job must say "Installed and verified: twiggy_genie_v1/" and **1,898 passed, 1 skipped** (the one that replays our private live answers, which GitHub doesn't have). The image job starts the
   real container and checks that `/startup` stays closed without a catalogue.

The web app has no CI job yet; its checks ran only on this machine. A job with types, lint, unit tests and `build:check` is a small addition.

## Phase 3: Neon 🔒 (5 minutes)

From a workstation as the owner, with `backend/.env` (direct address). Never paste an address into a command.

0. Look: project → Overview → Usage. Write down the compute hours, and the date on which the month starts again (Billing).
1. Neon Console → Branches: make a branch of `production` called `before-chat`, **expiry: never** (the Console suggests one day). It is the backup: Free restores only the
   last 6 hours. A branch that nobody connects to sleeps and uses no hours.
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

1. Variables: `WEB_PROXY_SECRET` (new, sealed; `openssl rand -base64 48`), `GEMINI_API_KEY` and `GROQ_API_KEY` (sealed), `GENIE_LLM_ENABLED=false` for now, and
   `RAILWAY_DEPLOYMENT_DRAINING_SECONDS=30`: by default Railway gives a replaced server 0 seconds, which would cut off running replies.
2. Healthcheck Path: `/startup`.
3. **Alt + Deploy** (saves without deploying), then Command menu (⌘K) → **Deploy Latest Commit**. In the details: the commit you pushed, path `/startup`. The old build serves until the
   new one passes. If Railway builds the old commit by mistake, that deployment fails at `/startup` (404) and nothing changes.
4. Check: `/ready` 200 with four `ok`; 13 tools; `scripts/interop.py` 18 of 18 with both clients; `scripts/live_checks.py` 19 of 19; a token from
   `/api/eval/token`. Each run deletes only its own users.
5. **Does Neon sleep?** Touch nothing for 10 minutes, then look at Neon → Branches: `production` must be "Idle" and the time of "Last active" must stand still. If it is still active,
   the idle connections are the reason; then the pool needs a setting, which is a small change of code.

## Phase 5: the web app on Vercel 🔒

1. Team Settings → **Data Preferences → Opt-Out**, before anything else.
2. New project from the GitHub repository. Enter root directory and variables on the import page: they are fixed into each deployment, so a later change needs a redeploy.
3. The address is `<project name>.vercel.app`. If the name is taken, correct `TWIGGY_APP_ORIGIN` and redeploy.
4. Settings → Functions → region Singapore, then redeploy.
5. After the hand-in: Settings → Git → **Disconnect**, so that no push changes the page any more.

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
because the app accepts requests only from its own address; that is intended. Vercel deploys every push to `main` and doesn't wait for our CI. On Hobby it can refuse commits of an
author who isn't the owner of the team; the documentation applies that to private repositories, and ours is public.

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
| Gemini 3.5 Flash-Lite, free (3.1 has the same again) | 15 | 500 | Our figures from December; Google shows the current ones only in AI Studio (look). Per project. Resets at midnight Pacific, 13:30 in India |
| Groq GPT-OSS 120B | 10, in practice 3 | 100, in practice 75 | The 8,000 tokens a minute are the real limit. Per organisation |

- All visitors share them. A message that needs a model costs about one request. When 3.5 is used up, 3.1 takes over with 500 of its own, so there are about **1,000 a day** for
  everybody (the first version of this plan said 500). "yes", "2", "make it two" and "checkout" need none, and the graders' MCP checks need none at all.
- **One account could use them all up in about an hour.** Proposal, with what it means for the judging: [model-budget-proposal.md](model-budget-proposal.md). Not built.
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
| The new build doesn't pass `/startup` | Nothing to do: the old one goes on serving. The log of the failed deployment says "not started up yet" and names the check: `schema` = migration, `access` = grants |
| The new build is live but faulty | **First** Healthcheck Path → `/health` with Alt + Deploy, **then** Deployments → the one from Phase 1 → Rollback, then look into its details. Railway's pages agree that a rollback brings back image and variables, but not on the other settings, and the old build has no `/startup`: checked there it would be restarted again and again. The new schema stays. Hobby keeps an old image for **72 hours**; after that "Redeploy" builds `81e6c9d` again |
| Old build live again for longer | It is checked at `/health`, so Neon is awake all the time: 6 compute-unit hours a day |
| The database is gone | Look at Neon first: are the month's hours used up? `/ready` names it; the server recovers by itself. If Railway has given up restarting: Redeploy |
| Only the chat misbehaves | `GENIE_LLM_ENABLED=false` and deploy. Everything else goes on |
| The web app is faulty | Vercel → Instant Rollback |
| Migration interrupted | It is one transaction: all or nothing. Run it again |
| Undo the migration | Rarely right: `alembic downgrade 970279bf7c42` **deletes every conversation and chat restriction**. Only after the old build is live again, and after a new branch |
| Data lost | Neon → branch `production` → Backup & Restore → **From another branch** → `before-chat` → Next → Restore. It replaces everything since then and keeps the state before as `production_old_…`. The schema is the old one again, so the old build has to be live, or the migration is applied once more |

## Watching it until 31 January 2027

Judging may need the site until 31 January. What could end it before then, soonest first:

| Risk | Date | Prevention |
|---|---|---|
| Railway trial over | 30 days after the account was made | Hobby before Phase 1 |
| Neon's free hours used up | not before the month ends, if `/startup` is set and Neon sleeps | Look once a week; Launch if more than 70 are used |
| Somebody or something asks `/ready`, `/health` or an API address all the time | any time | The monitor below; look at Neon's hours |
| A push deploys something by accident | any time | Automatic deployments stay off after the hand-in |
| Model limit reached | any day | Limit per person; Groq as second |
| Keys or models withdrawn | any time | One real message a week; switching a model is one variable |
| Database full (1 GB) | unlikely: 10 MB with the catalogue | Remove evaluation users after the event |
| Neon's 5 GB of transfer a month | about 12,000 searches | Look once a week |

- **Outside monitor:** any free one, with a mail to both of us, using GET (HEAD is answered with 405):
  - every 5 minutes `/startup` on Railway and `/login` on Vercel. Neither touches the database. Not `/signup`: it reads the cities;
  - **once an hour `/ready`**. Each call wakes Neon for 5 minutes, about 15 compute-unit hours a month. Every 5 minutes would keep it awake for good.
- **Once a day by hand until the hand-in, then weekly:** one test token, one search over MCP, one message in the app; Railway usage, Neon hours,
  AI Studio requests.
- **In Railway's log** look for: `genie turn failed`, `could not revoke`, `X-Twiggy-Visitor ignored`, any 5xx. Vercel Hobby keeps logs for one hour
  only, so look at once.
- `GET /ready` names what is wrong. There is no alarm for wrong answers, only for no answers.
- Tokens for tests last 7 days, sessions 7 days, personal MCP tokens 90 days: a token printed in the README would expire, so it shows the call instead.
- After 31 January: remove evaluation users, delete both keys, close the paid plans.

## Order and time

1. Your decisions: Hobby on Railway, Neon's hours, Vercel (C), the limit per person (F)
2. Phases 1 to 4 in one sitting, about an hour, most of it waiting for the CI
3. Phases 5 to 7 on the same day
4. README: live address, test logins, hand-in. Then Phase 5C

Still small and not built: a line about invented details on the sign-up page, a CI job for the web app.

The five days end on 25 December.

## Sources

Read on 24 December 2026.

- Railway: [healthchecks](https://docs.railway.com/deployments/healthchecks), [staged changes](https://docs.railway.com/deployments/staged-changes),
  [automatic deployments](https://docs.railway.com/deployments/github-autodeploys), [deployment actions](https://docs.railway.com/deployments/deployment-actions),
  [restart policy](https://docs.railway.com/deployments/restart-policy), [plans](https://docs.railway.com/pricing/plans), [trial](https://docs.railway.com/pricing/free-trial),
  [usage limits](https://docs.railway.com/pricing/cost-control), and its staff on [continuous checks](https://station.railway.com/questions/health-checks-now-continuous-with-no-abi-92a4912c).
  One [guide](https://railway.com/guides/roll-back-bad-deploy) still says that the healthcheck runs only at deploy time; the reference pages and the staff say otherwise.
- Neon: [scale to zero](https://neon.com/docs/introduction/scale-to-zero), [compute lifecycle](https://neon.com/docs/introduction/compute-lifecycle),
  [plans](https://neon.com/docs/introduction/plans), [usage](https://neon.com/docs/introduction/monitor-usage), [restore](https://neon.com/docs/introduction/branch-restore),
  [branches](https://neon.com/docs/manage/branches).
- Vercel: [terms](https://vercel.com/legal/terms), [fair use](https://vercel.com/docs/limits/fair-use-guidelines),
  [training opt-out](https://vercel.com/changelog/updates-to-terms-of-service-march-2026), [Git](https://vercel.com/docs/git), [variables](https://vercel.com/docs/environment-variables),
  [regions](https://vercel.com/docs/regions), [request headers](https://vercel.com/docs/headers/request-headers), [duration](https://vercel.com/docs/functions/configuring-functions/duration).
