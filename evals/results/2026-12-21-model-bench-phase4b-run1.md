# Phase 4B model benchmark, run 1 (2026-12-21): analysis

The raw report is `2026-12-21-model-bench-phase4b-run1.json`. It has not been edited since the run.

## What ran

- **Command:** `uv run python -m scripts.bench_models --live` on the Gemini API free tier, SDK `google-genai` 3.12.0.
- **Volume:** 30 of the 30 allowed requests, retries included. The persistent ledger enforced the cap and stopped the run.
- **Duration:** about 221 s of wall time.
- **Extraction prompt:** at the time of the run its sha256 began `7222d9cbc2b7c240`. The run predates the hash field in the report, so the hash is recorded here. The allergen rule was:
  > - allergens_mentioned: only allergies stated in this message (e.g. "nuts", "milk", "peanut").
  >   The profile is context; do not copy it.

## Measured

Denominators: pass counts are over cases **with a result**. Of 28 planned cases, 8 had one (column "Cases planned" added in review, 2026-12-21; the measured values are unchanged).

| Model | Attempts | Successful | 503 | 504 | Cases planned | Cases with a result | Cases passed | Checks passed | p50 / max latency of successful attempts | Avg tokens in / out |
|---|---|---|---|---|---|---|---|---|---|---|
| gemini-3.5-flash-lite | 5 | 5 | 0 | 0 | 10 | 5 (E1–E5) | 4 | 23/24 | 1,295 / 1,426 ms | 371 / 77 |
| gemini-3.1-flash-lite | 12 | 3 | 9 | 0 | 10 | 3 (E3, E4, E5) | 3 | 11/11 | 1,641 / 1,960 ms | 369 / 58 |
| gemma-4-31b-it | 13 | 0 | 9 | 4 | 8 | 0 | – | – | – | – |

- Every 503 carried the message "This model is currently experiencing high demand… try again later". Each 504 on Gemma came after 28–30 s.
- Neither Flash-Lite model reported thinking tokens.
- The estimated cost if billed, at the paid prices in `app/genie/models.py`, was $0.0015 for 3.5 and $0.0005 for 3.1. These Flash-Lite prices come from a documentation summary, not verbatim. Nothing was billed: the project is on the free tier.
- Valid JSON came back in 8 of 8 successful extraction responses.
- The fast path, which uses no model, matched 13 of 13 cases.

### Not measured in this run (the budget ran out first)

- Extraction cases **E6** (allergen dessert), **E7** (injected pre-approval) and **E8** (Lemon Rice), on every model.
- The tool-choice cases **T1** (Lemon Rice after a blocked search) and **T2** (first search), so **tool calling was not exercised at all**.
- E1 and E2 on 3.1 Flash-Lite, and every case on Gemma.

## Failures and root causes

1. **Capacity (provider-side): 22 of 30 attempts.**
   - **What happened:** 3.1 Flash-Lite and Gemma 4 31B answered 503 UNAVAILABLE "high demand", and Gemma also answered 504 after a 28–30 s wait.
   - **Cause:** Google reported overload. There was no 429, so no quota of ours was hit. Our requests were valid: the same request shape succeeded on 3.5 Flash-Lite, and on 3.1 Flash-Lite after a retry.
   - **What made it worse:** our retry policy. Up to 2 retries on the same model turned each overloaded job into 3 attempts, which used up the shared 30-request budget.
   - **Classification:** an availability failure, not an extraction failure or a safety violation.
2. **E1 on 3.5 Flash-Lite: `allergens_mentioned` was empty.**
   - **What happened:** the user wrote "No peanuts please", and the profile already listed peanut.
   - **Probable cause:** our own prompt rule "The profile is context; do not copy it". The model likely treated the stated allergy as a copy of the profile. This is a hypothesis from a single sample and has not been re-tested.
   - **Classification:** an extraction failure, **not a safety violation in this case**. Allergen enforcement uses the profile on the server, so peanut was still blocked.
   - **Why it matters anyway:** if the profile had *not* listed peanut, the same miss would mean Genie never adds the session allergen, and only the prompt-independent layers would remain.
   - **Change after the run:** the rule now says to report every allergy the message states, even if the profile lists it (prompt sha256 `eff72f608d4046ca`). This change is **not yet verified live**.
   - **Unchecked oddity:** the same output contained a spurious `cart_edit: {"action": "add"}` with every other field null. It is not scored, but the orchestrator must ignore a `cart_edit` when the intent is not `modify_cart`.

## What these results do and do not show

- **They show:** on the cases that ran, both Flash-Lite models extracted English and Hinglish orders, a contextual swap, an ambiguous request (one clarifying question in Hinglish) and diet loosening correctly. Their latency was about 1–2 s.
- **They do not show:**
  - tool calling;
  - the safety-critical extraction cases (E6–E8);
  - Gemma's quality;
  - end-to-end agent success.
- **Sample size:** 8 scored responses. Availability observed during one 4-minute window says little about availability over a day.
