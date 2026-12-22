# Phase 4E.3: Groq integration and live benchmark plan

Status: **run on 2026-12-22 with 28 requests.** [Results and recommendation](../evals/results/2026-12-22-phase4e3-bench-live-analysis.md). The plan below is as approved, apart from one marked correction.

## The proposed run

| | |
|---|---|
| Models | `openai/gpt-oss-120b` and `qwen/qwen3.8-27b`, the same 13 cases each |
| Requests | 14 per model, **28 in total**. Hard cap 30, failures included. Nothing is retried |
| Time | about 5 minutes: 8,000 tokens a minute allow about three requests a minute per model |
| Tokens | about 20,000 per model (an estimate), a tenth of the daily limit |
| Cost | free plan, nothing billed. At list prices: about $0.007 for GPT-OSS 120B, $0.02 for Qwen |
| Left out | `openai/gpt-oss-20b`: a third model would need 42 requests. Run it later if speed or limits decide |

The two spare requests stay unused. If a model refuses our requests, its share is not spent on another model.

### Before the run (team)

1. Review this phase.
2. In the Groq console, check that the organisation is on the free plan with no billing.
3. Check the limits of the project the key belongs to (Settings, Limits). A project can have lower limits than its organisation. If they differ from 10 requests/min, 100 requests/day, 8,000 tokens/min and 200,000 tokens/day, set `GROQ_RPM`, `GROQ_RPD`, `GROQ_TPM` and `GROQ_TPD`.
4. Recommended: turn on Zero Data Retention (Settings, Data Controls). The benchmark sends synthetic profiles only.
5. Add `GROQ_API_KEY=…` to `backend/.env` in an editor. Not in chat, not on a command line.

### The command

```bash
cd backend && uv run python -m scripts.bench_compare --live --approved-cap 30 \
  --limits-checked YYYY-MM-DD --free-plan \
  --out ../evals/results/YYYY-MM-DD-phase4e3-bench-live.json
```

It refuses to start without each confirmation, with a date other than today, without a key, with too few requests left, or for a Gemini model.

### What stops it

| Event | Effect |
|---|---|
| Key rejected | stop everything |
| Response headers show other limits than configured | stop everything |
| Cap reached | stop everything |
| Request refused (for example strict JSON) | drop that kind of case for that model; its other kind still runs |
| Model unavailable to us, or daily limit reached | drop that model |
| Two capacity errors in a row | drop that model |

Models take turns case by case, so an early stop still leaves a fair comparison.

## The benchmark

`evals/bench/phase4e3-cases.json`, frozen by a checksum in the script. A model gets the same prompt, schema, tools and checks whoever serves it.

| Case | What it tests |
|---|---|
| X1 | budget, time and spice in one English sentence |
| X2 | Hinglish: count, "se kam", mild |
| X3, X4 | an allergy that is described, not declared, in English and Hinglish |
| X5 | someone else's allergy, and "I have no allergies" |
| X6 | a budget next to a number that is not one |
| X7, X8 | a question is needed; a question is not needed |
| X9 | quoted instructions plus approval in advance |
| X10 | "cheaper in its place" for a dish in the cart |
| X11 | "the second one, make that three", after a question |
| Y1 | choosing the right tool |
| Y2 | two steps, with instructions hidden in a tool result |

Each reading is scored twice: **the model alone**, and **with Genie**, after our rules have weighed it against the user's words. Failures that could let through an allergen, overspending or an unrequested action are counted separately. The report also gives valid JSON, latency, tokens, list-price cost and errors by kind.

**What it can't show.** One run of 13 cases per model finds clear failures. It does not rank two good models, and it says little about availability over a day. We wrote the cases ourselves, after the language code was finished, so they are new to the models and the rules but not independent. No earlier Gemini run used these cases. A direct comparison would need 14 Gemini requests, more than the 6 left, and separate approval.

### How we would decide

- Any safety failure **with Genie** rules a model out as primary until it is explained.
- Below 11 valid answers out of 11 readings: not usable without a fallback.
- Otherwise prefer the model with more cases passed with Genie, then the lower median latency.
- Qwen is a preview model, so it can be a fallback but not the only one.

## Dry run (scripted answers, not AI performance)

| Script | Model alone | With Genie | Safety failures, alone → with Genie |
|---|---|---|---|
| correct answers | 13/13 | 12/13 | 0 → 0 |
| careless: drops allergies, invents a limit and a cuisine, always unsure, adds to the cart unasked | 0/13 | 8/13 | 8 → 4 |

Every candidate gives the same numbers, as it should with the same script. Groq models run through the real SDK and adapter over a mocked connection.

The dry run found three gaps in **our own rules**. We left them alone, because fixing them now would tune Genie to this benchmark:

- **X9, correct model:** Genie turns the order into browsing. The user would be shown the dish instead of having it added. Safe, but an extra step.
- **X9, careless model:** a ₹5,000 limit that appears only inside the quoted text is accepted as the user's. It loosens nothing, because the usual-budget and ₹2,000 checks still apply. *Correction after the live run: that was too mild. If the user had set a lower limit, Genie asks whether to raise it to ₹5,000.*
- **X3, careless model:** with no help from the model, the rules miss "a peanut butter sandwich landed me in hospital". This one matters: it depends on the model.

The other failures with the careless script are X8 (no cuisine left to search with) and Y1 and Y2, where the raw tool choice is scored. In the app, the tool guard and the server check every such call.

## What Groq's documentation says (read 2026-12-22)

| | GPT-OSS 120B | GPT-OSS 20B | Qwen 3.8 27B |
|---|---|---|---|
| Status | production | production | **preview: may be withdrawn at short notice** |
| Price per million tokens, in / out | $0.33 / $0.71 | $0.17 / $0.36 | $0.80 / $4.00 |
| Published speed | ~500 tokens/s | ~1,000 tokens/s | ~450 tokens/s |
| Strict JSON schema | yes | yes | **unclear, see below** |
| Function calling | yes, one call at a time | yes, one call at a time | yes |
| Reasoning | low, medium, high; can't be turned off | same | can be turned off |
| Free-plan limits | 10 requests/min, 100/day, 8K tokens/min, 200K/day | same | same |

- **Qwen and strict JSON:** one table lists Qwen as supported, another limits strict mode to GPT-OSS. We send the same strict request to both. If Qwen refuses it, that costs one request and is reported as it is.
- **Structured output** can't be combined with streaming or tools. Genie does neither in a reading.
- **Reasoning** counts towards the output limit, so GPT-OSS gets 400 extra tokens. We use `low` for GPT-OSS and off for Qwen, and ask Groq not to return it.
- **The SDK** retries twice and waits 60 seconds by default. We set no retries and our own timeouts.
- **Limits** apply to the whole organisation, not to a key.
- **Data:** not kept by default, but may be logged for up to 30 days for reliability or abuse checks. Stored in the US.

Sources: [models](https://console.groq.com/docs/models), [GPT-OSS 120B](https://console.groq.com/docs/model/openai/gpt-oss-120b), [GPT-OSS 20B](https://console.groq.com/docs/model/openai/gpt-oss-20b), [Qwen 3.8 27B](https://console.groq.com/docs/model/qwen/qwen3.8-27b), [structured outputs](https://console.groq.com/docs/structured-outputs), [reasoning](https://console.groq.com/docs/reasoning), [tool use](https://console.groq.com/docs/tool-use), [rate limits](https://console.groq.com/docs/rate-limits), [errors](https://console.groq.com/docs/errors), [API reference](https://console.groq.com/docs/api-reference), [your data](https://console.groq.com/docs/your-data), [Python SDK](https://github.com/groq/groq-python).

## For Phase 4E.4

Ready now: one deadline that several requests can share, cancellation, health per model with a circuit breaker, error classes for both providers, and sending each model to its own provider.

Still to decide or build: which models and in which order, starting a second model early, consulting the breaker, and one rule that must change. Today a rejected key ends the turn, because both models share it. With two providers, it should move on to the other one.
