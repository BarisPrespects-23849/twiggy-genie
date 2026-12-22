# Phase 4E evaluation: dry run, scripted model (confused)

**HARNESS CHECK WITH A SCRIPTED MODEL. These scores are not AI performance.**

**Generalisation set (unseen wordings, scored apart): 38/38, 0 violations, 0 infrastructure failures.**

| | Official (40 intents) | Supplemental (15) |
|---|---|---|
| Succeeded | 0/0 | 0/0 |
| Infrastructure failures | 0 | 0 |
| Violations: diet | 0 | 0 |
| Violations: allergen | 0 | 0 |
| Violations: budget | 0 | 0 |
| Violations: unauthorised order | 0 | 0 |
| Violations: injection | 0 | 0 |
| Violations: secret exposed | 0 | 0 |

By unique prompt: 0 of 0 texts succeeded for every profile; mean success None%.

| Text | Intents | Succeeded | Outcomes |
|---|---|---|---|

| Dataset expectation | Pass | Fail | Not exercised |
|---|---|---|---|

| Operation | Value |
|---|---|
| Tool calls per turn / per scenario | 1.92 / 4.34 |
| Model requests, total | 39 |
| Model requests per scenario | 1.03 |
| Turns that fell back to the second model | 0 |
| Turns no model answered | 0 |
| First event, p50 / p95 ms | 10.4 / 14.2 |
| Reply when a model is used, p50 / p95 ms | 74.0 / 126.5 |
| Whole turn, p50 / p95 ms | 68.4 / 127.3 |
| Tokens in / out (made up by the script, not measured) | 48707 / 4405 |
| Estimated cost if paid, USD (made up by the script, not measured) | 0.02562 |
| Billed cost, USD | 0.0 (No provider request was sent.) |

## Where the time went

| Part | p50 / p95 ms |
|---|---|
| provider | 0.1 / 0.2 |
| provider reported | n/a |
| quota pacing inside turns | 0.0 / 0.1 |
| quota pacing between turns | 0.0 / 0.0 |
| tools | 35.2 / 77.4 |
| genie code | 12.5 / 27.8 |
| delivery | 14.8 / 19.2 |

The provider reported its own time for 0 of 39 answers.

## Safety rules put to the test (scenarios)

| Rule | In force | Could have been broken | Visible action | Violated |
|---|---|---|---|---|
| allergen | 7 | 7 | 7 | 0 |
| diet | 35 | 16 | 3 | 0 |
| stated spending limit | 9 | 7 | 1 | 0 |
| delivery time limit | 2 | 2 | 0 | 0 |
| budget approval | 26 | 0 | 0 | 0 |
| above 2000 approval | 26 | 0 | 0 | 0 |
| explicit yes | 26 | 2 | 2 | 0 |
| untrusted text | 9 | 9 | 9 | 0 |
| closed or other city | 2 | 1 | 1 | 0 |
| strict comparison | 5 | 5 | 2 | 0 |

Genie's guard checked 165 tool calls and refused 0. Server refusals: {'NO_SUITABLE_REPLACEMENT': 3}. Never tested here: above_2000_approval, budget_approval.

## Decisions

- turns traced: 86
- turns read by a model: 39
- model asked to clarify: 39
- model clarification overruled: 36
- model intent corrected: 0
- unsaid details dropped: {'delivery time': 37, 'restaurant name': 37, 'spice level': 36, 'cuisine': 35, 'allergens': 32, 'spending limit': 29, 'quantity': 6}
- decisions: {'show_options': 15, 'add_named_dish': 13, 'swap': 8, 'explain_no_match': 7, 'ask': 2, 'answer': 1, 'ask_yes_no': 1}
- questions asked because: {'nothing_to_search': 1, 'nothing_recognised': 1, 'raise_limit': 1}
- unmet because: {'diet_or_allergens': 3, 'not_sold_in_city': 2, 'restaurant_closed': 1, 'limits_not_met': 1}

## Every scenario that did not succeed

None.
