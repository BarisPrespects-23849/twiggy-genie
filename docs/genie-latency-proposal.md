# Proposal: a bounded wait when the model is slow or down

Status: **approved in principle on 2026-12-22, not built.** Phase 4E.3 prepared the parts it needs (shared deadlines, cancellation, health per model). The routing itself comes in Phase 4E.4; its implementation plan, with Groq as the fallback, is [phase-4e4-routing-plan.md](phase-4e4-routing-plan.md). The numbers below are for Gemini only.

## What happened

In live run 2, one user (I-10) waited 33 seconds to read "the language model is unavailable":

| Step | Time |
|---|---|
| 3.5 Flash-Lite had not answered within our 20 s limit. Its valid answer came 1.4 s later and was thrown away | 20 s |
| 3.1 Flash-Lite returned 503 | 12.8 s |

Today's worst case is 40 s for one reading (two models, 20 s each, one after the other). An open question can make up to four requests, bounded only by the 90 s turn limit.

## What the live runs show (114 requests, runs 1 and 2)

| 3.5 Flash-Lite, 98 answers | |
|---|---|
| Median / 90th / 95th percentile | 3.5 s / 7.8 s / 9.4 s |
| Slower than 6 s | 24 (24%) |
| Slower than 8 s | 7 (7%) |
| Slower than 12 s | 1 |

Of the 10 failed requests, 7 failed within 4 s, where moving on at once already works. The other 3 took 13 to 21 s. Slow failures are the problem. The sample is small and comes from one day; 3.1 Flash-Lite has only 6 answers.

## Proposal

1. **One deadline for the whole reading: 15 s**, shared by both models, instead of 20 s each.
2. **Start the second model early.** If the first has not answered after 8 s, send the same request to the second and keep waiting for both. The first valid answer wins. A fast failure still switches at once.
3. **Skip a model that is down.** After two capacity failures in a row, leave that model out for 60 s, then let one request test it. With both out, answer at once from the rules.
4. **Say so while waiting.** After 5 s, send one real progress event ("Still reading your message"). No invented steps.
5. **Open questions:** 25 s in total for all steps, and no early second request once a tool has been called.

| | Today | Proposed |
|---|---|---|
| Longest wait for a reading | 40 s | 15 s |
| I-10 | 33 s, then an apology | an apology after 15 s at most |
| Both models known to be down | up to 40 s each time | under 1 s, rules only |
| Extra requests | – | about 7% (answers slower than 8 s) |

The I-10 row is arithmetic, not a test: neither model had answered by 15 s, so the user would still have got an apology, only sooner. Starting the second model at 6 s would add about 24% more requests, too many for the free tier.

## Why this cannot repeat a change to the cart

- Only the reading is sent twice. It has no tools and changes nothing.
- No tool runs until one answer has won. The losing answer is dropped before planning, and one that arrives after the deadline is never used.
- The existing rule stays: a cart or order call that times out is never sent again. Genie reads the cart or order instead.
- Both requests count towards the limit of four per turn and towards the quota ledger.

## Risks

- An abandoned request keeps a worker thread until the provider client's own timeout (30 s). That timeout should drop to 15 s, and simultaneous early second requests need a cap.
- The skip list lives in one process, which fits our single worker.
- 15 s and 8 s come from 98 answers on one day. They should be settings, checked against the next live run.

## How to test it without the API

Scripted models with a fake clock: slow then valid, slow then 503, both slow, both down, a late answer after the winner. Each test checks the total wait, the number of requests, and that every cart change happened exactly once.

## Decision needed

Approve points 1 to 4 for the next phase? Point 5 can wait, since open questions are rare.
