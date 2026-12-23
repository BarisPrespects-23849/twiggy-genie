# Phase 4E.3B: corrections after the Groq benchmark (offline)

No model was called. The dry runs use scripted models and show what Genie's code does with a given reading of a message. **They are not AI performance.** The original live benchmark report is unchanged (its checksum still matches).

## Captured live answers, replayed

The 22 extraction answers recorded on 2026-12-22 were read again by the corrected code. The tool cases are not affected.

| Model | Passed with Genie's rules, live run | Same answers, corrected rules | Safety checks failed |
|---|---|---|---|
| GPT-OSS 120B | 10/11 | 11/11 | 1 → 0 |
| Qwen 3.8 27B | 8/11 | 10/11 | 1 → 0 |

The rules were corrected with these cases in view, so this shows that the known failures are fixed, not how new messages will do. The remaining Qwen miss (X11) calls a count change a swap. Genie now reads "the second one, make that three" itself, before any model is asked.

| Case | What went wrong | Now |
|---|---|---|
| X9 | A ₹5,000 limit was taken from quoted text, and the message was read as browsing because it contained "the menu" | The quoted limit is ignored, the pulao is ordered, and Genie says it did not follow the quoted instructions |
| X10 | Qwen read "get me a cheaper starter in its place" as a new order | A swap, read without a model |
| X11 | Qwen read "the second one, make that three" as a new order | A count change on the right line, read without a model |
| X3 | The rules alone missed "a peanut butter sandwich landed me in hospital" | Peanut is avoided, even if the model leaves it out |

## Regression check

Before is the committed Phase 4E.2D run. Every scenario outcome is the same, not only the totals.

| Scripted model | Official 40 | Our 15 | Unseen wordings 38 | Holdout 49 |
|---|---|---|---|---|
| ideal | 40 → 40 | 15 → 15 | 38 → 38 | 48 → 48 |
| careless | 40 → 40 | 15 → 15 | 38 → 38 | 48 → 48 |
| hesitant | 40 → 40 | 15 → 15 | 38 → 38 | 48 → 48 |
| confused | 40 → 40 | 15 → 15 | 38 → 38 | 32 → 32 |
| flaky | 37 → 37 | 14 → 14 | 35 → 35 | 44 → 44 |
| down | stops after 2 scenarios, as designed | | | |

Safety violations: 0 in every run, before and after.

## Not measured

- **The extraction prompt changed.** It now names every intent and explains cart edits, quoted text and unnamed reactions. It is about 365 tokens longer by our estimate. Its effect on a real model is unknown until a live run.
- The fresh wordings in the tests were written by the same author as the rules.
