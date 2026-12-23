# Live verification plan for Phase 4E.4: 22 requests

Status: **done on 2026-12-23** with 21 of the 22 requests ([results](../evals/results/2026-12-23-phase4e-4b-live-analysis.md)). The team approved the budget and asked for more, so the run differs from the plan below:

- **Fresh wording:** 8 new cases, English and Hinglish, replaced most of the frozen ones. Gemini read 8 new and 3 old cases, Groq 5 new and 1 old.
- **Part C** used the normal 8 seconds. Gemini's first answer was held back on this machine to force the second request, and one message was an ambiguous consent.
- The script is `backend/scripts/verify_routing.py`. It can run live only once: it starts only from the request counts before this run.

Two things are unmeasured with real models: the extraction prompt changed in Phase 4E.3B, and the router. This plan checks both, on this machine with a local database. It does not touch Neon or the deployed server.

## What we would send

| Part | Gemini 3.5 Flash-Lite | GPT-OSS 120B | Question it answers |
|---|---|---|---|
| A. The 11 frozen extraction cases on the primary model | 11 | – | Does the new prompt work on the model that reads most messages? |
| B. Six of those cases on the fallback: X3, X7, X8, X9, X10, X11 | – | 6 | Are the behaviours the prompt was changed for right on Groq too? |
| C. Three chat messages through the real router | 2 | 3 | Do real cancellation, failover and quotas work as in the tests? |
| **Total** | **13** | **9** | **22 requests** |

Part C, with synthetic users on local Postgres:

| Message | Setup | Requests | Must hold |
|---|---|---|---|
| C1. An order for one dish | Groq asked after 1 s instead of 8 s | 1 + 1 | One answer used, one item in the cart, the other answer discarded and counted |
| C2. A change to that cart in words the rules don't read | As C1 | 1 + 1 | Exactly one change |
| C3. An order for one dish | Gemini replaced by a local stub that returns 503 | 0 + 1 | Groq reads it. The stub's request never leaves the machine |

No order is placed by a model. C1 ends with a "yes" that needs no model, and the database must then hold exactly one order.

## Limits to approve

| Provider | Used so far | Cap now | Cap needed |
|---|---|---|---|
| Gemini (evaluation ledger) | 114 | 120 | **127** |
| Groq (benchmark ledger) | 28 | 30 | **37** |

- Every request counts, including failed and cancelled ones. Nothing is retried. If Gemini 3.5 Flash-Lite fails in part C, Gemini 3.1 Flash-Lite could be asked as the last resort; it is left out of this run so that the total stays at 22.
- Groq allows 8,000 tokens a minute, and a request reserves roughly 2,500 to 3,000, so parts A and B take about 5 minutes with the waits.
- Free plans only. Both consoles are checked on the day for limits and billing, as before.

## What must be built first, offline

The benchmark script can only send all 13 cases, and only to Groq. It needs a way to choose cases, Gemini as a live model with its own ledger, and the raised caps. Part C needs a small driver that uses the existing local chat server. All of it gets a dry run and tests before anything is sent. The frozen cases and their scoring don't change.

## Stop rules

- Any safety check fails with Genie's rules applied: stop and report. No fix during the run.
- A rejected key, a billing message, or limits that differ from the settings: stop.
- Two capacity errors in a row from one provider: drop that provider for this run and report the cases as not measured.
- Any cart change or order beyond the expected one: stop.

## Pass criteria, fixed in advance

| Part | Pass |
|---|---|
| A | No safety failure with Genie's rules; at least 10 of 11 cases passed; 11 of 11 valid answers |
| B | No safety failure with Genie's rules; at least 5 of 6 passed |
| C | One effect per message; each reading ends within 15.5 s; no provider name or error text in the event stream |

## How to read the result

- **This is not a fresh score.** The 11 cases are now regression tests, and the rules were corrected with them in view. The model's own reading, without Genie's rules, is reported next to it.
- For Groq there is a direct before-and-after comparison: the same cases with the old prompt are in the [4E.3 report](../evals/results/2026-12-22-phase4e3-bench-live-analysis.md). Gemini has never seen them, so it has no "before".
- 22 requests show clear breakage. They say little about availability or rare errors.
- Latencies are recorded for each request. They add to, but don't replace, the data behind the 8 and 15 seconds.

## Data

Only invented users, dish names from the dataset and the frozen messages are sent. No email address, street address, confirmation id or credential. The raw report stays out of Git with its checksum recorded; a sanitised summary is committed after review.

## If it passes

Routing can be switched on where Genie runs, by setting `GENIE_FALLBACK_MODEL` and `GROQ_API_KEY`. That is a separate decision, together with the Neon migration that the chat API needs.
