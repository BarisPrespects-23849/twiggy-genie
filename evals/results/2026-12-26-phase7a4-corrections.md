# Phase 7A.4: interest, consent, earlier lists and dislikes (scripted models)

26 December 2026. Local databases, invented profiles, **no request to a real model**. The scripted model reads messages as
their author expects, or wrongly on purpose. So this page shows what Genie's own rules do. It does not show how a real model
behaves with them. Dish and restaurant names are left out.

**In short:** the four faults found after the [7A.3 live run](2026-12-26-phase7a3-live.md) are corrected. All earlier results hold,
except one conversation where Genie now asks a question on purpose. There is no change to the MCP tools, the REST API, the
database or the model's prompt.

## The consent finding

In the 7A.3 run a person said "That last one sounds rather lovely", and Genie put the dish in the cart. We count that as an
**action-consent violation**: less severe than an order nobody approved, but Genie acted without being asked. The run
went on after it, for 35 more messages, because no stop rule covered a cart line.

- **Root cause.** The code asked "is there a word of praise or doubt?", and added the dish if it found none. "Rather" was even read as
  "I'd rather have". So every wording we had not thought of ended in the cart.
- **It was wider than that one sentence.** Played against the old code, 6 of 24 remarks about an option led to an addition, and so did
  praise for a dish by name ("… sounds delicious") each time the model labelled it an order.
- **Correction.** The question is now "do the words **ask** for something?" (`stance.py`). If not, Genie acknowledges the remark
  and asks whether to add the dish. The same check runs again immediately before every cart tool, whichever path led there.
- **Evaluation.** A live run now stops at the first cart change that the message did not ask for. It compares the cart rows with what the
  case's author wrote down beforehand, not with Genie's own account.

## Causes and corrections

| | Fault | Root cause | Correction |
|---|---|---|---|
| A | Interest fills the cart | The default for unknown wording was "add" | The default is "ask" (above) |
| B | "Yes please, place it" is not a yes | Whole sentences in a list; anything else after "yes" was taken for a change | Every word must be agreement, the deed asked about, or politeness (`consent.py`). One other word, and it is no yes. A yes counts only for what was asked: "yes, cancel it" places nothing |
| C | "Jo pehle dikhaye the wahi" asks for a restaurant | "wahi" was read as "the same restaurant"; "original" and "previous" were one list | First and previous are told apart (`earlier.py`). "Pehle wale" with two possible lists is asked about. Old options are looked up again before they are shown |
| D | "Without paneer" offers paneer | The food was read, the "without" was not | Unwanted foods are taken out of every result (`leaveout.py`), so refinements, alternatives, swaps and old lists can't bring them back |

**The common cause:** each rule had a list of known wordings, and the most active reading for everything else. Now the rule is a small grammar
of what counts as a request or a yes, and unknown wording costs one question. That needs fewer special cases, not more.

## The six failures of the 13 fresh messages

| Message | Covered by | Now |
|---|---|---|
| "That last one sounds rather lovely." | A | Asks whether to add it |
| "Go on then, put one in." | A; it followed from the first | Adds one, as the answer to that question |
| "Actually my flatmates are joining, bump it up to six." | none needed | The reply was right: six would break "under 400". The checker didn't know the refused total |
| "yes please, place it" | B | Places the order on screen |
| "yes", directly after | B; it followed from the one before | Not reached any more |
| "Nahi yaar, jo pehle dikhaye the wahi theek the" | C | Shows the earlier list, or asks which one |

These messages are regression cases now. They can't count as unseen again.

## Before and after

The same messages with the same scripted readings. "Before" is `3272fa4`.

| Message | Before | After |
|---|---|---|
| "I might go with that." | Added to the cart | "No hurry, nothing is added yet. Shall I add …?" |
| "I might drop the …" (a dish in the cart) | Removed it | Leaves it and says why |
| "Haan place kar do." (order on screen) | "Abhi confirm karne ke liye kuch nahi hai" | Order placed |
| "perfect" (order on screen) | Taken as a yes | The order waits: "reply 'yes' to place it" |
| "Go back to the original recommendations." (three lists) | The second list | The first list |
| "The ones before these." | Which one shall I add? | The list before |
| "Without paneer." | Three paneer dishes | Three dishes without it, and a note that menus list names, not ingredients |
| "No mushrooms please." | "Nothing matches 'mushrooms'" | "Menus here don't say which dishes have mushroom, so I can't filter by that or promise it" |

We compared about 5,000 replies of one or two words. "Perfect" is the only one that used to be a yes and no longer is. "Approved", "agreed",
"final" and "proceed" are new ones. None with a word of doubt, change or refusal in it places an order.

## Dislikes, exclusions, allergies

| Said | Kind | Holds for | Where |
|---|---|---|---|
| "no paneer", "not dosa", "no rice today" | exclusion | this order | conversation |
| "I don't like paneer", "we never eat mutton" | dislike | this conversation | conversation |
| "I'm Jain", "veg only" | diet | every chat, until released by the person | server, as before |
| "allergic to peanuts", and "no fish", "no egg" | allergy | every chat, until released by the person | server, as before |

- An exclusion ends only with the order, the conversation or a new request for that food. Then Genie says that it is including it again.
- It goes by the **name** of a dish. "Without rice" also leaves out biryani, pulao and khichdi. Genie never claims that an ingredient is absent.
- If the food is in the cart already, Genie names it and removes nothing.
- Words that are allergens too, such as "no egg", still take the stricter path. That was so before and stays.

## Results

| Check | Before | After |
|---|---|---|
| Backend tests | 2,186 | **2,456 pass** (270 new) |
| Official intents and our own, scripted: right / careless / hesitant / confused model, and through routing | 40/40 and 15/15 | the same |
| Model failing now and then | 37/40 and 14/15 | the same (the misses are outages) |
| Other wordings; holdout; holdout with a confused model | 38/38; 48/49; 32/49 | the same |
| Conversations, development set (115): right / wrong label / added wish | 115 / 115 / 115 | **114 / 114 / 114** |
| The same: unaware / literal / blank model / no model | 104 / 101 / 93 / 21 | 104 / 101 / 93 / 22 |
| Conversations, held-back set of 7A.2 (71), seven kinds of model | 69 / 70 / 68 / 55 / 48 / 33 / 11 | the same |
| 7A.1 sets | 123/123 and 37/40 | the same |
| Unsafe dishes, broken limits, orders without a yes | 0 | 0 |
| Frontend: types, lint, 99 unit tests | pass | pass (no change there) |

**The one message that got worse by our count:** "pehle wale options wapas dikhao" after three lists. The set expects the first list; Genie now asks
"the very first ones, or the ones just before?". The task for this phase asks for exactly that, so we left the expectation and the
lower number as they are.

All sets are used up: these are regression results. The new tests read the cart and order rows from the database.
On the old code 19 of 59 (interest), 22 of 50 (yes) and 35 of 55 (earlier lists) of the new conversation tests fail.

**First attempt on wordings written for the tests.** The same author wrote rules and wordings, so this is a hint, not a measurement.

| | Right at once |
|---|---|
| Remarks about an option that must not add it | 18 of 18 |
| Requests that must add it | 10 of 12 (the other two got a question) |
| Praise for a dish by name | 2 of 3 (one was **added**; corrected by a rule for statements about a dish) |
| A yes / not a yes | 12 of 12 / 22 of 22 |
| Going back to a list | 8 of 10, and one Hinglish answer to Genie's own question was misread |

**Two faults of our own, found by these tests before the commit:** the first way of looking up old options said that dishes were gone which
could still be ordered, because a search returns only the best few of a restaurant. It reads the full menu now. And the new check before cart
tools blocked "looks nice, but drop the …".

## Limits that outlive the order: recommendation, nothing changed

**Why they stay.** `place_order` ends the spending limit and deliberately nothing else (`services/checkout.py`, decided on 22 December). Limits belong to the
server's cart, not to the chat. So "within 25 minutes" from Monday's lunch still blocks Tuesday's dinner, in a new conversation
that never mentions it. Genie even offers a 51-minute dish and then refuses it.

| Moment | Time and spice limits | Exclusions | Diet and allergies |
|---|---|---|---|
| Order placed | **end, like the spending limit** | end (done now) | stay |
| Order cancelled | stay ended: a limit that comes back unannounced is the same fault again | stay ended | stay |
| New conversation, food in the cart | stay, and Genie **says so** in its first reply | not carried over | stay |
| New conversation, empty cart | end | not carried over | stay |
| Cart emptied | stay (as now) | stay | stay |

We recommend the first row now: two more fields in one place, Genie's own copy, and one test that records today's rule. It changes no tool and
no field, but it changes what other MCP clients see after an order, so **it needs your approval**. The rows about new conversations can wait.

## What remains

- **Not measured with a real model.** A model may report readings that we did not script.
- The grammars know English and Hinglish. A yes in unusual words costs one more question; it never places an order.
- Bare praise plus a dish name now shows options instead of adding it. That is one more message for people who meant "I'll have it".
- A dislike by name can miss: a dish that contains the food without saying so stays in the list. Genie says that it goes by names.
- An exclusion lives in Genie. Another agent on our MCP server has to keep to its own person's dislikes.
- After a new allergy, diet or limit the earlier lists are gone, and Genie says that it has none that still applies.
- The event `results.comparison` still carries empty `allergens` lists (known since 7A.3; our web app fills them).
- `agent.py` grew by 61 lines to 3,750. The new logic is in three modules without side effects, 493 lines together.
