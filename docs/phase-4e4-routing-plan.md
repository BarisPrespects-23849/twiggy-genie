# Phase 4E.4 plan: automatic provider routing and a bounded wait

Status: **built on 2026-12-23, off by default, not yet run with real models.** [Offline results](../evals/results/2026-12-23-phase4e-4-routing-offline.md) · [live verification plan](phase-4e4-live-verification-plan.md) · [how it works](../ARCHITECTURE.md#genie-choosing-between-providers-phase-4e4)

The team approved all three decisions at the end. The rest is the plan as approved. What was built differs in these points:

- **An empty `GENIE_FALLBACK_MODEL` is not exactly today's behaviour.** Also without routing, a refusal is final, waiting shows progress, model errors are neutral, and an unread message drops a waiting order.
- The rest after a failed test request doubles, up to 10 minutes. A model also rests after 3 unusable answers or 3 lost races in a row.
- The progress text is "Still working on your message."
- Open questions start with the model that read the message.

## Result for the user

| | Today | After 4E.4 |
|---|---|---|
| Longest wait for one reading | 40 s (two models, 20 s each) | **15 s** |
| Gemini slow (over 8 s) | keeps waiting | Groq is asked too; the first valid answer wins |
| Gemini fails fast | second Gemini model | Groq, at once |
| Both providers known to be down | up to 40 s per message | under 1 s: rules only, and Genie says so |
| Open question (tool loop) | up to 90 s | 25 s |

## Routing

| Step | Rule |
|---|---|
| 1. Order | `gemini-3.5-flash-lite`, then `openai/gpt-oss-120b`. `gemini-3.1-flash-lite` is a last resort, only if both failed fast and at least 4 s remain |
| 2. Skip | A model whose circuit is open is left out (2 capacity failures in a row → 60 s; quota or key failure → 1 h). After that, one request tests it |
| 3. Quota | A model without a free slot right now is left out. The fallback never waits for one |
| 4. Early second request | If the first model has not answered after 8 s, ask the second and keep both. Never more than two at a time |
| 5. Failure | A fast failure or an invalid answer moves on at once |
| 6. Winner | The first answer that passes our own validation. The other is cancelled and discarded |
| 7. End | At 15 s, or with no model left, Genie continues with the rules |

The routing goes in one new module, `app/genie/routing.py`, called by `agent._extract()`. Planning, `ToolGuard`, consent and the MCP server do not change.

## What must change in existing code

| Where | Change | Why |
|---|---|---|
| `agent.py` `NO_FALLBACK = ("auth",)` | A rejected key rules out that provider, not the turn | Otherwise a bad Gemini key also disables Groq |
| `deadline.py`, `client.py` | Tell "cancelled because the other answer won" from "late" | Today both are `late`, so every lost race would count as a failure and open the circuit of a healthy model |
| `health.py` | Release the test slot if its request is cancelled or never sent | Otherwise the model stays out until a restart |
| `pacing.py` | Check and reserve a slot in one step, under a lock; add a "free now?" check | Two threads can pass the check together and exceed the quota |
| `providers/gemini.py` | Use the time left as the request timeout, as the Groq adapter does | An abandoned request holds a worker thread for up to 30 s |
| `chat/factory.py` | Build both providers behind `ByModel`; without a Groq key, behave as today | Safe default |

## No change to the cart can be repeated

- Only the reading is ever sent twice. It has no tools.
- No tool runs until one answer has won.
- **Open questions get no early second request.** A new model starts from the user's message only if nothing has been added.
- A cart or order call that times out is still never sent again; Genie reads the cart or order instead.
- Both requests count towards the limit of four per turn.

## Groq's free limits

100 requests a day and 8,000 tokens a minute, for all users together. The benchmark used 1,451 tokens per request. The 4E.3B prompt is about 365 tokens longer, and we also reserve room for the answer, so expect about 2 to 4 requests a minute.

- That covers occasional slow answers: about 7% of Gemini's answers took over 8 s.
- **It does not cover a long Gemini outage under load.** Beyond the limit, Genie falls back to the rules and says that new requests can't be understood right now.

## What the user sees

After 5 s, one real progress event: `agent.activity`, `kind: progress`, "Still reading your message". It is an addition to the v1 events, and no steps are invented. The provider's name is not shown. The README will say that messages may be processed by Google or Groq.

## Settings

| Setting | Default | |
|---|---|---|
| `GENIE_FALLBACK_MODEL` | empty | Empty keeps today's behaviour. Set it to `openai/gpt-oss-120b` to turn routing on; clear it to turn it off |
| `GENIE_READ_DEADLINE_S` | 15 | Whole reading |
| `GENIE_SECOND_AFTER_S` | 8 | Early second request |
| `GENIE_PROGRESS_AFTER_S` | 5 | Progress event |
| `GENIE_ASSIST_DEADLINE_S` | 25 | Open question |

Also a cap of 4 early second requests at a time in the process. Above it, Genie waits for the first model.

## Order of work

1. Fix cancellation, circuit test slots, the quota lock and the Gemini timeout, each with a test that fails first.
2. Write `routing.py` with a fake clock and scripted providers.
3. Connect `_extract`, then the 25 s limit for open questions, then the progress event.
4. Settings, factory, trace (which model answered, time per attempt, why a model was skipped).
5. Full checks and documentation.

## Tests, all offline

| Scenario | Must hold |
|---|---|
| Slow then valid; slow then 503; both slow; both down | Total wait within the limit, and the expected number of requests |
| Both answer at nearly the same time | One winner, one plan, one cart change |
| The loser answers later | Discarded, tokens counted, circuit unchanged |
| The first answer is invalid JSON | The second one is used |
| Bad Gemini key; Groq quota used up; no Groq key | The other provider or the rules, never a crash |
| The two models disagree on an allergy or a limit | The user's words still decide, whichever answer wins |
| A disconnect or a new message during the wait | No late action |
| Add, checkout and cancel under each failure | Exactly one effect, checked in the database |
| 20 users while Gemini hangs | Threads bounded, and other requests stay fast |

Then the full suite, the 18 dry evaluations with no change, MCP interop, and one new scripted mode in which the first provider is slow.

**Done when** no reading takes longer than 15.5 s in any test, no test shows a repeated change, the official set stays at 40/40 with the scripted model, and an empty `GENIE_FALLBACK_MODEL` behaves exactly as today.

## Risks

- **8 s and 15 s come from 98 answers on one day.** They are settings, so they can be changed without code.
- **The two models read differently.** The rules and the server hold for both, but a reply can differ in detail.
- **Circuit state lives in one process.** That fits our single worker; a second one would need shared state.
- **The changed prompt is unmeasured** on both providers.

## Live check, needs separate approval

6 Gemini and 2 Groq requests remain of the approved allowances, which is too few. After the offline work we would ask for 11 requests to each provider, 22 in total: the 11 frozen extraction cases once, with the new prompt. These cases are now regression tests, so the result checks the prompt and is not a fresh score.

## Decisions for the team

1. **Early second request after 8 s?** Recommended. At 6 s, about 24% of messages would use the fallback, too many for the free limits.
2. **Keep Gemini 3.1 Flash-Lite as a last resort?** Recommended. It costs nothing unless both others fail fast, but it shares Google's outages.
3. **Release routing switched off, and turn it on after the live check?** Recommended.
