# Sharing the models' daily limits

24 December 2026. For the two of us. **Built, tested locally, and live since the same day; it has nothing to count until the model is switched on.** It replaces the proposal of the same day.

## In short

- One account can use at most **150 model requests a day**. Before, one account could use up everybody's in about an hour.
- The last **30% of each model's day** is kept for people who have used fewer than 30 requests today.
- It concerns only new free-text requests to Genie. The buttons, the cart, "yes", "2", "make it two", checkout, tracking, cancelling, log-in, the evaluation token and
  the whole MCP server need no model and go on, also when nothing is left.
- The graders' tests connect their own agent to `/mcp` and use none of these requests. There is no exception for anybody, and none is needed.
- The counts live in memory. **A restart or deployment sets them to zero.** The providers' own limits then still hold, so nothing can be billed on a free plan.

## The limits

| Model | A minute | A day | The day starts | 30% kept | Setting |
|---|---|---|---|---|---|
| Gemini 3.5 Flash-Lite | 15 requests, 250,000 tokens | 500 requests | midnight in California: 13:30 in India, 12:30 in summer | the last 150 | `GENIE_MODEL_LIMITS` |
| Gemini 3.1 Flash-Lite | 15 requests, 250,000 tokens | 500 requests, its own | the same | the last 150 | `GENIE_MODEL_LIMITS` |
| Groq GPT-OSS 120B | 10 requests, 8,000 tokens | 100 requests and 200,000 tokens | any time: the last 24 hours count | the last 30, and the last 60,000 tokens | `GROQ_RPM`, `GROQ_TPM`, `GROQ_RPD`, `GROQ_TPD` |

- **These are the account's limits as you read them, not promises.** If a dashboard shows other numbers, change the setting; no new code is needed:
  `GENIE_MODEL_LIMITS={"gemini-3.5-flash-lite": {"rpd": 400}}`. An unknown model or a misspelt limit stops the start instead of being ignored.
- Each model is counted alone. The two Gemini models are not one pool: Google sets limits per model.
- Google documents its reset ("midnight Pacific time"). Groq doesn't, so for Groq the last 24 hours count. That is never too generous.
- With our cautious estimate, Groq's tokens are used up after about 75 requests, before the 100 requests are. That is why the reserve also counts tokens. Without that, it would keep nothing there.

| Who may use what | Setting | Value | 0 means |
|---|---|---|---|
| The most per account and day, all models together | `GENIE_USER_DAILY_REQUESTS` | 150 | no limit |
| The part of each model's day that is kept | `GENIE_RESERVE_SHARE` | 0.30 | nothing is kept |
| Who may use it: accounts with fewer requests today | `GENIE_RESERVE_FOR_BELOW` | 30 | not allowed |

An account's day starts with Google's.

## What counts

| | Counts |
|---|---|
| Every request sent to a provider: the first, a fallback, a retry, the second one of a race | yes |
| Sent, but the answer came too late, or nobody needed it any more | yes |
| A connection that failed | yes. It may have arrived, so we assume it did |
| Refused by our own limits, no free slot, a model that is resting | no |
| Given up while it waited for its slot | no |
| Refused by our own adapter before anything was sent | no |
| "yes", "2", "make it two", "checkout", "track my order", the buttons, MCP | no: they never ask a model |

**Requests at the same moment.** Looking and reserving is one step under one lock, before anything is sent. 40 threads at once with 3 requests left send 3.

Pacing, the circuit breakers, the order of the models and the limit of 4 requests per message are unchanged.

## What a person sees

> You've used today's messages that need the language model, so I can't work out new requests in your own words until 13:30 IST tomorrow. Nothing was added or
> ordered. You can still browse restaurants and change your cart in the app, and 'checkout', 'track my order' and 'cancel my order' work here as usual.

- There are two more versions: the rest is kept for people who have used it less, and the day is used up for everybody. All three also exist in Hinglish.
- A daily limit is named only if nothing else was in the way. If one of the models was merely overloaded, Genie says "in a minute", as before.
- The cart and the conversation stay as they are.
- **An order that waits for a yes:** "yes" goes on working, with every approval it needs. But if a *new free-text message* can't be read, it may have been a change, so the
  order is no longer waiting, and "checkout" shows it again. That was already the rule when all models are down. Nothing is ever ordered on an unread message.
- In the events it is the existing notice `MODEL_UNAVAILABLE`. The chat's contract didn't change.

## After a restart

| | |
|---|---|
| Where the counts are | in the memory of the one server process, like all our other limits |
| A restart, crash or deployment | every account and every model starts at zero |
| If a provider's day was already used up | its first refusal is noticed, that model rests for an hour, and the person gets the same explanation |
| The worst case | an account can use another 150, and the reserve isn't exact until the next day. The providers' limits can't be passed |
| Two processes for a moment, during a deployment | each counts for itself |

**The alternative that survives a restart** is one table, `model_requests (day, model, user_id, requests, tokens)`, with one upsert before each request: a second migration, its
grant, and a statement more for every request. **I recommend against it now.** It would change the reviewed Neon step just before going live, and it protects against little: we
restart seldom, and a new account gets around a personal limit more easily than a restart does.

## What it means for the judging

A person who tries Genie thoroughly with 40 messages uses about 17 to 25 requests (measured in our second live run: 56 requests for 130 messages).

| Who | Effect |
|---|---|
| Hidden tests on `/mcp` | none |
| A judge with an own account | none |
| Several judges on one test login | they share its 150: about six thorough sessions a day. After that they need another login or a sign-up; the README should say so |
| Somebody who wants to use everything up | needs many accounts instead of one |

**What it can't do.** Sign-up is free, so somebody can make more accounts, and each new one may use 30 requests of the reserve. A limit on sign-ups per address and day would
help, but could shut out judges who share an office connection. Better to look at the use once a day.

## In Railway's log

`genie reading: {… 'skipped': {'gemini-3.5-flash-lite': 'reserved'}}`. The reasons are `personal_limit`, `reserved` and `quota_exhausted`. The line names no person.

## Where it is

`Shares` and `Pacer` in [pacing.py](../backend/app/genie/pacing.py), the settings in [config.py](../backend/app/genie/config.py), the replies in
[agent.py](../backend/app/genie/agent.py). Tests: [test_model_budget.py](../backend/tests/test_model_budget.py) (limits, races, resets, restart) and
[test_model_budget_turns.py](../backend/tests/test_model_budget_turns.py) (replies, ordering without a model, MCP).

Read on 24 December 2026: [Google's rate limits](https://aistudio.google.com/docs/rate-limits), [Groq's rate limits](https://console.groq.com/docs/rate-limits).
