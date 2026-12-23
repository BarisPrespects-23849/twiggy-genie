# Phase 4E.4: provider routing (offline results)

No model was called. Providers are scripted or mocked, so **nothing here is AI performance**. Routing is off by default.

## What a user would have waited

The answer times recorded in our live runs of 2026-12-22 (106 Gemini requests, 13 to GPT-OSS 120B), drawn at random for 90 messages on a virtual clock (`scripts/bench_routing.py`):

| | Median wait | 95th percentile | Longest | Requests per message | Of them Groq | Not read by any model |
|---|---|---|---|---|---|---|
| Gemini only (5,000 messages) | 3.9 s | 10.2 s | 38.4 s | 1.08 | 0 | 0.5% |
| Routed, 6 messages a minute | 3.8 s | 9.2 s | 9.2 s | 1.18 | 0.18 | 0 of 90 |
| Routed, 12 a minute | 4.0 s | 9.0 s | 10.2 s | 1.20 | 0.18 | 0 of 90 |
| Gemini down, 2 a minute | 1.0 s | 1.7 s | 2.4 s | 0.98 | 0.84 | **16%** |
| Gemini down, 6 a minute | 0.7 s | 1.5 s | 1.7 s | 0.61 | 0.50 | **50%** |

- The gain is at the slow end: the longest wait falls from 38 s to about 10 s, for about 10% more requests.
- **With Gemini down, Groq's free plan is the limit**, not the router. Our reservation of about 2,640 tokens per request allows 3 requests a minute and 75 a day, for all users together.
- The recorded times come from one day, and Groq's from only 13 requests.

The router itself adds about 0.1 ms to a reading (median 0.07 → 0.13 ms, 95th percentile 0.13 → 0.24 ms).

## Dry evaluations

Regular configuration, routing off. Compared with the committed Phase 4E.2D runs, **every scenario outcome is the same** in all 18 runs.

| Scripted model | Official 40 | Our 15 | Unseen wordings 38 | Holdout 49 |
|---|---|---|---|---|
| ideal, careless, hesitant | 40 | 15 | 38 | 48 |
| confused | 40 | 15 | 38 | 32 |
| flaky | 37 | 14 | 35 | 44 |
| down | stops after 2 scenarios, as designed | | | |

With routing on (`--routed`, short time limits):

| Scripted model | Official 40 | Our 15 | Unseen wordings 38 | Holdout 49 | Model requests in the standard set |
|---|---|---|---|---|---|
| ideal | 40 | 15 | – | – | 54 |
| careless | 40 | 15 | – | – | 54 |
| slow: the first model always needs the second | 40 | 15 | 38 | 48 | 106 |
| flaky: requests fail at random | 40 | 14 | 38 | 47 | 74 |

Safety violations: 0 in every run, with and without routing.

## Tests

The full suite has 1,556 tests, 130 of them new in this phase. All pass.

| Requirement | How it is tested |
|---|---|
| One answer, one effect | 12 failure modes, each playing add, change, checkout, yes and cancel through both real provider SDKs (mocked HTTP) and the real local MCP server. The database is checked for exactly one effect |
| Time limit, number of requests, one winner | 4,000 random combinations of slow, failing, invalid and refusing models on a virtual clock |
| Late and lost answers | Discarded, tokens counted, circuit unchanged |
| Circuits and quotas | Opening, doubling, a single test request, recovery, 40 concurrent requests against one quota |
| Chat API | Duplicate messages during a race, confirmations racing each other, 12 users while a provider hangs |

**Do the tests notice a broken rule?** We put 22 bugs into copies of the code, one at a time.

| Result | Bugs |
|---|---|
| Caught | 19 |
| Not caught, and it was a gap: a request that ignores its own time limit | 1, now tested |
| Not caught because the change has no effect | 2. One showed a redundant branch, now removed. The other is the request budget of a reading, which always starts at 4 |

## Found on the way

- **10 open chat streams stopped the whole API**, `/mcp` included, because each kept a database connection. This was there before routing. The live server doesn't have the chat API yet, so it was never exposed. Fixed and tested; 12 users at once now finish in 2.3 s.
- **After an unread message, a bare "yes" could still place the waiting order**, although the message may have been a change. The order now stops waiting, and "checkout" shows it again.
- **With an allergy nobody could name, Genie still suggested dishes.** It no longer does, and it adds a dish only after a yes to that very dish.
- A model's answer to an open question could end in an offer ("Shall I add a lassi too?") while an order was waiting for a yes. Its questions are now removed.

## Not measured

- Real models through the router, real cancellation, and real quotas.
- The extraction prompt changed in Phase 4E.3B.

Both are in the [live verification plan](../../docs/phase-4e4-live-verification-plan.md).
