# How Genie decides what a message means

Genie has two readers for every message: rules in code (`app/genie/reading.py`, `safety.py`, `evidence.py`) and one model call. This page says which one wins, and why. It applies to Genie only. The MCP server enforces diet, allergens, limits and confirmation for every client, whatever Genie understood.

## The rule

| What is read | Rules found clear evidence | Rules found a denial | Rules found nothing |
|---|---|---|---|
| Allergen or intolerance | Avoided from now on. The model cannot undo it | The model's allergen is dropped | The model's allergen is **weighed** (below) |
| Spending limit | The user's number and "under" / "up to" win | The model's limit is dropped | The model's limit counts only if its number is in the message |
| Delivery time | The user's number wins | – | The model's time counts only if the message speaks of time |
| Diet | The user's words win | The model's diet is dropped | The model's diet stands |
| Spice | The user's words win | The model's wish is dropped | The model's wish stands if the message mentions spice or holds a word the rules can't explain |
| Dish, cuisine, restaurant | – | – | Kept only if the user's words contain it |

"Nothing found" means *no opinion*, not *the user didn't say it*. Phase 4E.2B treated the two as the same for allergens, and that lost real allergies.

## What counts as evidence

A pattern match proves only that the words are there. Before a rule may use a sentence, Genie removes:

| Kind | Example | Effect |
|---|---|---|
| Quoted speech | `the menu says "no nuts"` | Asks whether it applies to the user |
| Another person | "my friend is vegetarian" | Not the user's diet |
| The past | "last time I paid under 300" | Not a limit |
| A supposition | "if I were vegan" | Nothing |
| Something taken back | "under 300, no wait, under 400" | 400 |
| A denial | "not under 300", "I'm not vegetarian" | No limit; no diet |

A negation must be about the thing itself: in "no dairy under 350", "no" is about dairy and ₹350 is still the limit.

## Allergies: stated, inferred, uncertain

| Class | Example | What Genie does |
|---|---|---|
| **Stated** | "allergic to peanuts", "moongfali se allergy hai", "gluten free" | Avoids it: "Noted: I'll avoid peanut from now on" |
| **Inferred** (a reaction or a condition is described) | "coeliac here", "prawns give me hives", "doodh hazam nahi hota" | Avoids it, and says it was understood: "From what you said, I'll avoid gluten from now on" |
| **Uncertain** | "prawns might be a problem", "my flatmate has a peanut allergy and we're sharing", "I was allergic to egg as a kid" | Asks one question. Until it is answered the ingredient is left out of every search |
| **Mentioned only** | "peanut chikki please", "extra cheese" | Not an allergy |
| **Denied** | "no nut allergy", "peanuts don't bother me" | Not an allergy. A restriction already in force stays |

When only the **model** reports an allergen, `weigh()` decides:

1. **Accept** if the message describes a reaction or an allergy, or excludes that food.
2. **Ask** if the food is only mentioned, the sign is about someone else or the past, or a word is left that no rule explains.
3. **Drop** if every word is explained (a dish, a limit, ordinary talk), or the user denies the allergy or asks for the food.

The user's answer to the question settles it, and the interrupted request then continues without a second model call. An answer that is neither yes nor no leaves the ingredient out.

Someone else's allergy is ignored only when the user says the food is for them alone *and* nothing suggests sharing. "A thali for my son and a dosa just for me" still asks.

## Limits of these promises

- Genie never names a medical condition as the user's. "Coeliac" only leads to "I'll avoid gluten".
- It never promises that a dish is safe. The preview says that allergen data comes from the restaurant.
- A chat restriction is not written to the profile. It holds for the user's chats until they remove it in the signed-in app.
- Only the user's own message is read here. Restaurant text never reaches these functions.

## Costs of this choice

- **Needless questions.** If a model invents an allergy, Genie may ask about it. That is deliberate: an unneeded question costs less than a missed allergy.
- **Word lists.** The rules cover English and Hinglish patterns that people wrote down. New wordings rely on the model, and with no model on the rules alone.
- **Devanagari** is read only by the model. A reported allergen is accepted if the text has an allergy word or an exclusion, and asked about otherwise.
