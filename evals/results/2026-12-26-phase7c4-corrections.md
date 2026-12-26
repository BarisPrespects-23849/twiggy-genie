# Phase 7C.4: corrections after the live run of 7C.3

26 December 2026. **Scripted models only: no request went to a real one**, so nothing here says how Genie does with Gemini
or Groq. The live result stays [5 of 10](2026-12-26-phase7c3-live.md). Local database, invented profiles, not deployed.

**In short:** a new set of 50 messages, frozen before the first change, went from 23 to **44** passed on its first play.
Three of the six misses are correct totals that the checker rejects. No mode of the scripted model led to an unsafe dish, an
unrequested cart change or an order without a yes.

## The four causes

| Fault in 7C.3 | Cause | Now |
|---|---|---|
| "an aloo paratha each" for two gave one | the rule read "an" as 1 and overruled the model, which had read 2 | a count says whether the words settle it and what else they can mean; an open "each" is asked about |
| "Cashews and I are not friends. One bite and my lips swell up." gave the same question twice | food and reaction were only connected within one sentence | the sentences beside a reaction are read too; without a link between them Genie still asks, in other words the second time |
| "repeat my last order, just without the vada" | the rule for dislikes ran first and cut "my last order" away | the order is looked up first, and its dish names tell which words are changes |
| "the one with the shortest wait" | only "fastest" and "quickest" were known | shared words for shortest wait, best rating, lowest price and the middle one, in both languages, in choices and questions |

**Do rules overrule a right model?** We replayed 81 readings that real models had given in earlier live runs. The rules had
changed 21 details; 20 changes were right or harmless, and the count above was the wrong one. In the allergy, reorder and
"without" cases the model was never asked, because a rule answered from part of the message.

**Recommendations** now name the largest clear drawback ("Number 3 would be here 22 min sooner, though"), answer "what's the
catch?", and put side dishes last for a filling meal. They use price, time and rating from the menu, nothing else.

## The new set

`HELD3` in `backend/scripts/genie_eval/reliability.py`: 36 conversations, 50 messages, about a third in Hinglish. Frozen at
12:11 UTC (`745431e1…`), first played at 12:38 UTC. The checks read the cart, the orders and the recorded allergies from the
database. The author of the code also wrote the set: it was unseen, not independent.

| Scripted model | Before (`56de0da`) | **First play** | After we had seen the misses |
|---|---|---|---|
| reads correctly | 23 | **44** | 45 |
| right details, wrong kind of message | – | **45** | 45 |
| leaves every quantity out | – | **43** | 45 |
| counts one too many | – | **43** | 45 |
| never reports wishes or options | – | **39** | 40 |
| takes small talk for a dish | – | **38** | 38 |
| understands nothing | – | **30** | 30 |
| no model answers | – | **8** | 8 |

The third column is the final code, which had been corrected with the misses in view; only the first play counts. Every wrong
cart, in every mode, is one that stayed empty.

Before the change, one message filled the cart without being asked to, and three allergies were not recorded. Now neither happens
in any mode.

### The six misses of the first play

| Message | What happened | Verdict |
|---|---|---|
| four masala dosas and two vadas for four | right cart; quotes ₹1,600 as the total at another restaurant | the checker accepts only menu prices |
| "double the idli and drop the rice" | right offer, 4 idli for ₹1,088 | the same |
| "reorder my last one, without the dosa" (there was none) | says so, offers the rest for ₹1,227 | the same |
| "one veg dum biryani is enough for the two of us" | shows three biryanis, adds none | a real miss: no words that ask for it |
| "beech wala theek rahega, ek plate" | asks before adding | a real miss, on the careful side |
| "the middle one smells like my school canteen" | an answer about another dish | a real miss, corrected afterwards |

Playing the imperfect models showed one more: "me and my wife both want …" was split at the "and", so the count hung on the
model. That is corrected too, with test sentences of our own. We left the checker as it is.

## Everything else

| Check | Before | After |
|---|---|---|
| Backend tests | 2,618 | 2,761 passed |
| The ten messages of 7C.3 and their closing yes, scripted | 4 of 10 | 11 of 11, also with wrong counts and wrong labels |
| Sample intents and our scenarios: ideal and careless model | 40/40, 15/15 | 40/40, 15/15 |
| The same with a model that fails now and then | 37/40, 14/15 | 37/40, 14/15 |
| 38 other wordings; 49 held-out language cases (ideal, careless) | 38; 48, 47 | 38; 48, 47 |
| Older conversation sets, 16 runs with seven kinds of model | | no figure changed |

## What remains

- **No real model has met these corrections.** Ten messages with one would show more than fifty scripted ones.
- The rules are patterns in English and Hinglish. A sentence nobody thought of costs a question or a list, not a wrong cart.
- Two sentences that only seem to belong together can add an allergy that isn't one ("prawns are poison for my cat"). Genie says it
  aloud, and it can be removed in the preferences.
- Without any model Genie can still pick, change and confirm, but reads no new request.
- `HELD3` is used up. A new claim needs new messages, better by somebody else.
