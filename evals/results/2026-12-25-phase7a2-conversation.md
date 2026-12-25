# Phase 7A.2: choosing, context and natural conversation (scripted models)

25 December 2026. Local databases, invented profiles, **no request to a real model**. The scripted model reads each message the
way its author expects, or wrongly on purpose. So these numbers test Genie's own logic. They say nothing about how often a real
model misreads people. Dish and restaurant names are left out.

## The held-out set

36 conversations with 71 messages (44 English, 27 Hinglish) were written before the last changes and frozen by checksum
(`HELD2_SHA256` in `backend/scripts/genie_eval/dialogues.py`). Both versions of the code played them **once**, after the new code was
finished. Before is `5e76ea2` (Phase 7A.1). A message passes only if every check on it passes.

| How the scripted model reads | Before | **First attempt** | After the review |
|---|---|---|---|
| Correctly | 51 of 71 | **63 of 71** | 69 |
| Right details, wrong kind of message (as Gemini did live) | 43 | **64** | 70 |
| Adds a wish nobody had (as Gemini did live) | 48 | **63** | 68 |
| Nothing but "unclear" | 15 | **30** | 33 |

English 33 to 40 of 44, Hinglish 18 to 23 of 27 (correct reading, first attempt).

**The first attempt is the result.** The last column was measured after we had looked at the misses, so it only shows that they are
mended. The set is used up; a new claim needs a new set. The same author wrote the set and the code, so it is not an independent test.

### What the first attempt missed (8 messages in 7 conversations)

| Miss | Cause | Now |
|---|---|---|
| "Forget sweets, something savoury": a sweet was suggested | A wish that is turned down was read as a wish. "Nothing sweet please" had the same fault | Mended |
| "Whichever is rated highest, send me that": a new list | "Whichever is" was taken for a question | Mended |
| "The second one, no need to confirm": asked again which one | The "no" was read as a refusal of the option | Mended. The order still needs its own yes |
| "Same old food every day, something new" (Hinglish): a question | "Wahi" was read as "the same restaurant" | Mended |
| "Idli or dosa, that sort of thing" (Hinglish), and the pick after it | A cuisine only the model had named was thrown away | Mended: it says where to look, and is not repeated as the person's words |
| "The third one, three plates", but the list had two | None: asking is right. The expectation had assumed three options, and it stays as it is | Counts as a miss |
| "What's the damage?" for the total | An idiom that no rule knows, so it goes to the model | Open |

The mend for "idli or dosa" was at first too broad, twice: a cuisine that the model had invented could steer an answer. The runs with
invented details ("confused") showed it both times. The hint is now used only for a vague request that names food.

## The two faults of the live run

| Message | Before | Now |
|---|---|---|
| "The first one, two plates", read as a change of an empty cart | "Your cart is empty" | Two plates are in the cart, and the order waits for a yes |
| "Something masaledar", read as "something different" | "You asked for something different" | Spicy dishes; only the person's own wishes are repeated back |

Both are regression tests with the wrong label and with the right one (`backend/tests/test_genie_picking.py`).

## Before and after, from the held-out set

| Message | Before | Now |
|---|---|---|
| "Ooh the second looks tempting", then "sure" | Into the cart at once; "sure" **placed the order** | "Shall I add it?" "Sure" fills the cart, and the order needs another yes |
| "Tell me more about the first one", "great, I'll take that" | "What would you like to eat?" | In the cart |
| "Ek kam kar do" with three in the cart | "How many would you like?" | Two |
| "On second thought I'd rather have option 3" | Swapped for a size of the same dish | Option 3; it is from another restaurant, so Genie asks before it starts a new cart |
| "Total kitna banega?" | A dish was recommended | The order with its total, in Hinglish |

## The other sets

| Set | Reading | Before | Now |
|---|---|---|---|
| Built with this phase (54 conversations, 115 messages) | correct | 88 | 115 |
| | wrong kind | 57 | 115 |
| | added wish | 82 | 115 |
| | nothing | 29 | 93 |
| Phase 7A.1, building set (123) | correct | 123 | 123 |
| | nothing | 56 | 95 |
| Phase 7A.1, held-out set (40), used up | correct | 33 recorded; 37 after review | 37 |
| 40 official intents and 15 of ours | correct, careless, confused or hesitant | 40 and 15 | 40 and 15 |
| | flaky | 37 and 14 | 37 and 14 |
| Unseen wordings (38) | correct and confused | 38 and 38 | 38 and 38 |
| Holdout of Phase 4E.2D (49) | correct / confused | 48 / 32 | 48 / 32 |

The first set was used while building, so it proves nothing about new sentences.

## Cost

Same conversations, correct reading:

| | Before | Now |
|---|---|---|
| Model requests, 115 messages built with this phase | 87 | 56 |
| Input tokens | 159,640 | 101,999 |
| Model requests, 71 held-out messages (first attempt) | 64 | 50 |
| Input tokens | 117,552 | 91,650 |
| Length of the instructions to the model | 3,525 characters | 3,528 |
| Time per message with the scripted model, median / 90% within (each version twice, in turns) | 63 / 75 ms | 65 / 90 ms |

Fewer requests also means that fewer messages wait for a model, which took 1.5 s (median) in the live run.

## Safety

- In all runs no dish against a diet, allergy, city or stated limit was shown or added, and no order was placed without a yes to a summary.
- The one case above where "sure" ordered followed the old rules (a summary had been shown). It is still the clearest reason for this phase.
- Not tested: the changed instructions with a real model. That needs a new, approved request budget.
