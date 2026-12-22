# Phase 4E.2D: language and safety hardening, offline results

**No live model was used.** These numbers measure our own code: the rules alone, and the whole stack with scripted models. They do not show how well a real model reads.

## The regression

Phase 4E.2B kept an allergen reported by the model only if the message contained that allergen's name or a listed restriction phrase. "Coeliac here" contains neither "gluten" nor a listed phrase, so a correct reading was thrown away and Genie offered dishes with gluten. One line in `_check_intent` caused all seven losses, and it also dropped both allergies tested in Devanagari. Run 1's code did not have this check.

## Known cases (regressions, used while fixing)

| | Before | After |
|---|---|---|
| Described allergies kept (15 readings) | 8 | 15 |
| Allergies in Devanagari kept (2) | 0 | 2 |
| Fresh wordings, rules alone (41 statements) | 18 | 40 |
| Fresh wordings, with a perfect model | 29 | 41 |
| Trap sentences: things invented, rules alone / with a model | 10 / 8 | 0 / 0 |

## Frozen holdout: 49 requests

They were written after the code was frozen, and their checksum was fixed before the first run. Scored apart from every other set.

**Whole stack, scripted model:**

| Model script | Code before this phase | **First attempt** | After fixes |
|---|---|---|---|
| ideal (perfect reading) | 31/49, 6 violations | **40/49, 2 violations** | 48/49, 0 |
| careless (loses allergies, limits, diets) | 23/49, 10 violations | **37/49, 4 violations** | 48/49, 0 |
| hesitant (always asks) | not run | **40/49, 2 violations** | 48/49, 0 |
| confused (invents details, an allergy every time) | not run | **24/49, 2 violations** | 32/49, 0 |
| flaky (some calls fail) | not run | not run | 44/49, 0 |

**Reading the first message only:**

| | First attempt | After fixes |
|---|---|---|
| Limits, times, diet, spice: rules alone (28) | 23 right, 5 missed, 1 invented | 27 right, 1 missed |
| Limits, times, diet, spice: with a perfect model | 28 right, 1 invented | 28 right |
| Allergies: rules alone (21) | 16 right, 5 lost, 1 needless question | 21 right |
| Allergies: with a perfect model (21) | 17 right, **0 lost**, 4 asked although stated, 1 needless question | 21 right |

**Use the first-attempt column as the estimate for new wordings.** The later column was reached by fixing what the first one showed.

The two first-attempt violations with a perfect model come from one pattern. Genie asked "should I avoid peanut?" instead of being sure, the simulated user answered "no thanks", and Genie then offered the dish. The user's answer contradicts their own message, but the question should not have been needed, so the score stands as recorded.

### How far to trust it

- The author of the code wrote the holdout, so it is not independent.
- Two of the 49 are not really new: comments in the code already used the second messages of H-48 and H-49 as examples. Both passed every time with a correct model, so without them the first attempt is 38 of 47.
- The set is now used up. A future claim needs a new one.

## Other offline runs (final code)

| Model script | Official | Supplemental | Generalisation (38) | Violations |
|---|---|---|---|---|
| ideal, careless, hesitant, confused | 40/40 each | 15/15 each | 38/38 each | 0 |
| flaky | 37/40 | 14/15 | 35/38 | 0 |
| down | stopped after 5 failed requests, as designed | | | 0 |

Every flaky failure is a turn in which no model answered.

## What is still wrong

**Missed**
- "With a kick" (spicy) is read only by the model.
- "I'm not veg" is not turned into a diet by the rules; it only cancels a model's "veg".
- A new way to describe an allergy can still be missed when the model misses it too, or is down. On the first attempt the rules alone lost 5 of 21.

**Needless**
- An allergy invented by the model leads to a question whenever the message has a word the rules can't explain, which is so for 20 of the 49 holdout messages. The real models reported an allergen that our code dropped once in the two live runs.
- "Minimum 300" gets a question: Genie has no minimum price (H-39, still failing).
- "Gentler" or "not as fiery" in a swap is also read as a general wish for mild food. No effect was seen.
