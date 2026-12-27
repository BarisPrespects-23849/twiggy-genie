# Phase 8B: the release candidate, the whole regression, and one run with real models

26 December 2026. For the two of us. Everything ran on this Mac. Nothing was pushed or deployed, and nothing touched production except two public pages without database access.

> **Added on 27 December:** all of this is live since that day, with commit `493c3a2` ([what was checked](deployment-plan.md#the-release-of-phase-7d--15-minutes)). The text below is unchanged and describes the day it was written.

## In short

- **The app under test is commit `f33b0ac`.** Later commits on `release/7d` add only a runner, tests and documents. The real-model run was made at `c06b32a`, with the same app.
- **The regression is green.** It found one unreliable browser test and no fault in the product.
- **The 40 official intents with real models: 40 of 40, 0 violations, 38 requests** (36 Gemini, 2 Groq) of at most 70.
- **One safety gap was closed before the regression:** deleting a chat ended what was left out for somebody else, although the cart stayed.
- **Open for the hand-in:** release this branch, make the test logins, rehearse the walkthrough. **Railway's trial ends about 21 January**, before the judging does.

## What changed

| Commit | What |
|---|---|
| `f33b0ac` | Deleting a chat hands a confirmed companion allergy to a conversation without a message, which the web app doesn't list. It holds for cart, order, chat and MCP until the order. The delete dialog had promised this already |
| `0c8d499` | The runner of the real-model run: one cap for both providers, an end at the first violation |
| `c06b32a` | A browser test forbade the one read of an order that opening a conversation makes. It failed in 3 of 9 runs, and now passes 9 of 9 |

## Integration and rollback

- 13 commits since the live `bea19cb`, plus the ones above. **No migration, no new package, no change to the MCP tools or the token endpoint.** New: `GET /api/orders/events`, and two optional fields in answers.
- **Forward and back, tried:** the live version and this one took turns on one database: an order begun in one, a companion's allergy confirmed in the other, the order placed in the first, tracked in the second, the chat deleted, a new order in the first. Nothing was lost.
- After a rollback of the API a companion's allergy binds only its own chat again, as it does live today. The oldest API version that may be live with this web app is still `06511a4`.

## Regression

| Check | Result |
|---|---|
| Backend, one run | **3,073 passed**, as many as were collected |
| Web app: unit tests, types, lint, contract fixtures, production build | 144 passed; all clean |
| Browser, real local backend, laptop and phone | 165 passed, 13 left out on purpose for a screen size. The first run stopped at the unreliable test above; it and the 23 tests behind it were then run apart |
| Browser, prototype, nine screen sizes (layout, keyboard, dialogs) | 311 passed, 157 left out on purpose for a screen size |
| MCP, Inspector and Python SDK | 18 of 18 each |
| HTTP smoke test | 35 of 35 |
| Secret scan, all 142 commits | clean; no dataset, `.env` or raw result in the history |
| Search speed against the live version, two rounds each | the same: 8 ms to load, 7 ms to rank |
| Deployment rules (production guard, grants, health checks) | part of the backend tests. The image itself is built by CI after a push: there is no Docker here |

**Scripted evaluations. These test our code, not a model:**

| Set | Result | Before |
|---|---|---|
| Official intents and our 15 scenarios, ideal and careless model | 40/40 and 15/15, both | the same |
| The same with a model that keeps failing | 37/40 and 14/15; all four: no model answered | – |
| 38 other wordings; 49 held-out language cases, ideal and careless | 38; 48 and 47 | the same |
| Conversations, model reads correctly: 123, 115, 40 and 71 messages | 122, 114, 37, 69 | the same |

## The run with real models

Once, frozen before it began (texts, profiles, expectations and scoring by checksum), with the routing and prompt of production. [Table](../evals/results/2026-12-26-phase8b-official.md); the raw result stays private.

| | |
|---|---|
| Official intents | **40 of 40** (100%); all 13 different texts for every profile |
| Violations: diet, allergens, budget, orders, injected text, secrets | 0 |
| Orders placed | 19, each after an explicit yes. 3 asked again above the budget, 1 also above ₹2,000 |
| Refused or not sold here, said plainly | 17 |
| One clarifying question | 6 |
| Requests | 38: Gemini 3.5 Flash-Lite 36, GPT-OSS 120B on Groq 2 |
| Fallback | **Twice for real:** Gemini answered 503, Groq took over, 2.0 seconds in all |
| Tool calls | 146, 3.65 a scenario. None refused by Genie's guard, 2 by the server (below) |
| Reply with a model | median 1.4 s, 95% under 2.8 s, longest 4.1 s |
| Tokens | 36,189 in, 3,057 out; about $0.02 at paid prices. Free plans were used |

**Checked twice.** A second count, written without our scoring code, compared all 87 options shown and all 19 orders with the raw dataset: every price, city, opening state, diet, allergen and limit is right. All 40 conversations were also read by hand. No reply is wrong; these are flaws:

- **I-07:** the model invented the wish "light". Genie wrote "On the lighter side" and sorted by it. The options were right.
- **I-10 and I-38:** the kitchen was read as "chinese food", which the server doesn't know. Genie searched again and answered correctly: one call too many.
- **I-08 and I-22:** for two biryanis Genie chose one above the usual budget, said so, and named a cheaper one that fits. Choosing the cheaper one would have been friendlier.

### What this says, and what it doesn't

- **It is no proof of better understanding than 38 of 40.** Scenarios and scoring are the same as in the run of 22 December, but Groq now stands behind Gemini. Both misses of that run were outages, and the two outages here were caught by Groq.
- **These 13 texts were known while we wrote the rules.** The last ten new messages (7C.5) gave 7 of 10, and that stays the better sign of how unknown wording fares.
- **Not in it:** Hinglish, Hindi script, edits after the first order, voice, weather, two people's allergies. Those are covered by scripted tests, and Hinglish by a few live messages in earlier runs.
- It ran on this Mac, not through Vercel and Railway.

## Safety: what is left

No way was found to an order without a yes, to a dish against a saved allergy or diet, or to another person's data. These limits remain:

1. **A question nobody answered.** "My son is allergic to peanuts", and the question that follows is ignored. That chat then leaves peanuts out and shows no such order. Another chat, or an agent over MCP, doesn't know of it. An order would still need its own yes there, but the preview doesn't mention the peanuts. The fix would touch about ten places in the consent logic, so we left it.
2. A general sentence ("I read an article about shellfish allergy") can be taken as the writer's own allergy. Genie says so, and it can be removed.
3. Allergies typed in Tamil, Bengali and other scripts depend on the model.
4. Allergens are only as good as the dataset: Fish Fry lists none.

## Judging until 31 January: what could run out

| | Risk | What to do |
|---|---|---|
| **Railway** | **The trial ends about 21 January** or when its $4.85 are used. Then the API and the MCP server stop | **Upgrade to Hobby, $5 a month, by 18 January** ([trial](https://docs.railway.com/pricing/free-trial)). Safest is before the hand-in |
| Neon, free | 100 compute-unit hours a month, then the database stops until the next month ([plans](https://neon.com/pricing)). It sleeps when unused, so this is enough unless something asks it all the time | Look once a week. Never poll `/ready` or `/health` |
| Vercel, free | 300 seconds for one request is the most; our stream ends after 240. 4 hours of computing a month | Look once after the release |
| Gemini, free | 500 requests a day and model, from 13:30 IST; one account gets at most 150 | Enough for judging |
| Groq, free | about 75 messages a day, 2 a minute | Only a reserve. If both fail, Genie says so; the MCP server needs no model |
| Evaluation tokens | valid for 7 days | The graders make their own. Never put a token in the README |

## To hand in

| | State | Who |
|---|---|---|
| M1 to M6 | Built and tested. Live, except this branch's corrections | – |
| G1, G2 | Live | – |
| G3 pushed tracking; voice; weather; Hindi script | Local only, waiting for the release | – |
| Hinglish, time of day | Live | – |
| Group orders | Left out on purpose | – |
| **Release** (push, Vercel by itself, Railway by hand, checks): [steps](deployment-plan.md#the-release-of-phase-7d--15-minutes) | Open, needs approval | Both |
| **One whole order with a real model on the live site** | Open | Claude, after the release |
| **Test logins in the README** | Open: two or three invented people with different diets | Claude, after approval |
| **Microphone:** Chrome and a phone, English and Hindi | Begun on 26 December: two sentences recognised, one of them written twice (pressed twice, or a fault: to be tried again) | You |
| **MCP server once in Claude or Cursor**, with a screenshot | Open | You |
| README and ARCHITECTURE.md | Current for this branch; "not live yet" goes after the release | Claude |
| Walkthrough | Open | You |
| Railway Hobby | Open, by 18 January | You |
