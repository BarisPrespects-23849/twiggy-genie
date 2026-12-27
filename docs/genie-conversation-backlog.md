# Genie: conversation backlog

> **What this note calls local has been live since 26 December.** The rest of it is as it was written.
>
> **State on 25 December 2026.** Phases 7A.1 and 7A.2 built items 1 to 4 and 6 to 10, locally and not yet deployed; results are in
> [the report](../evals/results/2026-12-25-phase7a2-conversation.md). Of item 5, a price limit ends with the order; a time or spice limit
> still stays until it is released. That is a deliberate rule of the server ([ARCHITECTURE.md](../ARCHITECTURE.md#constraint-releases-and-who-may-weaken-what-4d-hardening)), so changing it needs a decision.
> Phase 7A.4 (26 December) added dislikes, earlier lists and a stricter reading of interest, also local only, and
> [recommends](../evals/results/2026-12-26-phase7a4-corrections.md#limits-that-outlive-the-order-recommendation-nothing-changed) to end time and spice limits with the order; approved, and built in Phase 7B.
> The text below is the record of 23 December and stays as it was.

What Genie does not yet do well in a conversation, for the phase after the web app's integration. **Nothing here has been
changed.** Phase 5B connects the app; it leaves Genie's decisions as they are.

Every "today" below was recorded on 23 December 2026 from the real code: Genie, the MCP server, the services and Postgres
with the competition catalogue, for a synthetic person in Bengaluru with a budget of ₹500. Only the model was scripted, and
it was given a **correct** reading each time. So these are faults of Genie's own logic, and a better model does not mend them.
How often a real model misreads people is a separate question that needs a live run.

## Try one yourself

Start the app ([local-development.md](local-development.md)), sign up with the diet in brackets, open a new conversation
and type the messages exactly as they stand. All of them are known to the scripted model. "What Genie did" under a reply shows
the search it made.

## Order of work

| Priority | Item | Why |
|---|---|---|
| 1 | [1 Follow-ups](#1-follow-up-understanding), [2 Refinements](#2-context-across-refinements) | Every second message of a normal conversation runs into one of them |
| 1 | [3 Browsing or ordering](#3-browsing-or-ordering) | Fills the cart although nobody asked for that |
| 1 | [5 For now or for good](#5-for-now-or-for-good) | A passing wish limits the person until they find the setting |
| 2 | [6 Alternatives](#6-relevant-alternatives), [10 No match](#10-recovery-when-nothing-matches) | A dead end now; both need the same measure of "similar" |
| 2 | [9 Questions](#9-useful-clarifying-questions), [4 Ingredients](#4-searching-for-an-ingredient) | |
| 3 | [7 Natural replies](#7-natural-replies), [8 Hinglish](#8-hinglish) | Wording, after the decisions are right |

## 1. Follow-up understanding

| | |
|---|---|
| Say | [everything] "Something spicy for dinner", then "show me more options" |
| Today | "What would you like to eat? Tell me a dish, a cuisine or a restaurant." No search |
| Also | "not that one, show me others" searches for the dish "one others", "something else" for the dish "else". Both end in the same question |
| Expected | The next three spicy dishes, without the ones already shown. After the last one: say that these were all, and offer to widen the search |

Needs: the last search and the ids already shown, kept in the conversation. "Something cheaper", "less spicy" and "something
faster" already work this way.

## 2. Context across refinements

| | |
|---|---|
| Say | [everything] "Something spicy for dinner", then "under ₹200 please" |
| Today | Searches for anything under ₹200. "Spicy" is gone, and a dessert is among the three |
| Expected | Spicy dishes under ₹200 |
| Compare | "Something that arrives within 30 minutes", then "Show me desserts" keeps the 30 minutes. A price is kept too. Spice, cuisine and dish are not |

Expected rule: a message that only adds a limit narrows the last search. A message that names a new dish or cuisine starts a new
one; limits on price and time stay, as today. Say in the reply what still applies ("spicy, under ₹200").

## 3. Browsing or ordering

| | |
|---|---|
| Say | [everything] "I want something with egg" |
| Today | One dish of ₹409 goes **into the cart** and is priced, because every match has the same name. The person had only asked what there is |
| Expected | Options, as for every "something …". Nothing goes into the cart |
| Compare | "one egg fried rice please" names a dish and a number. Adding it is right |

Nothing is ordered in either case: placing still needs a yes. But the cart should change only on a dish or a choice.

## 4. Searching for an ingredient

| | |
|---|---|
| Say | [everything] "I want something with egg", then "anything else with egg?" |
| Today | The same dish from three restaurants |
| Cause | A search compares names. A dish that contains egg without saying so in its name is never found, although its allergen list says it |
| Expected | Every dish whose listing contains egg, each kind once. The reply says that it goes by the listing |
| Limits | Only the seven listed allergens can be found this way. For "something with mushrooms" there is no data, and Genie must say that, not guess |

Needs a new optional filter on the server ("contains"). That touches the MCP contract, so it needs approval first. Diet and
allergies must still apply on top.

## 5. For now or for good

| | |
|---|---|
| Say | [everything] "show me vegetarian food", then "now some chicken" |
| Today | "Every match for 'chicken' … is outside your veg diet." The first message became a lasting rule for all conversations. It ends only in the preferences |
| Say | [vegetarian] "something without paneer", then "one paneer butter masala please" |
| Today | "From what you said, I'll avoid paneer from now on." Then the dish is refused |
| Expected | "Show me", "for now", "today", "without" describe this search. "I am", "I'm allergic", "I never eat" are lasting |

**An allergy must never fall under the first kind.** When it is unclear which one is meant, keep the rule and ask once: "Only for
now, or always?" An agent must still not be able to drop a lasting rule: today's protection in the server stays.

## 6. Relevant alternatives

| | |
|---|---|
| Say | [vegetarian] "a pizza please" |
| Today | A stuffed bun, a dosa and an upma are the "closest options". They are the best ranked dishes of the city, not close ones |
| Expected | Something filling and baked or cheesy, with the reason in half a sentence. If nothing is close, no list: "There is no pizza in Bengaluru. Something with cheese, or something quick?" |

Needs a measure of likeness between kinds of dishes (there are 46). It must be written once and reviewed, not written for these
examples. The rules already used for swaps are a starting point.

## 7. Natural replies

| | |
|---|---|
| Say | [everything] "Something spicy for dinner", then "thanks" |
| Today | Searches for a dish called "thanks", then "What would you like to eat? Tell me a dish, a cuisine or a restaurant." |
| Expected | A short answer. The options stay open: "Any time. Say 1, 2 or 3 if one of them sounds good." |
| Also | The same opening every time ("Here are some options"), whatever was asked. "These arrive within 30 minutes" would show that Genie listened |

Replies stay written by our code. A model must not word anything about prices, allergens or whether something was ordered.

## 8. Hinglish

| | |
|---|---|
| Say | [vegetarian] "kuch teekha dikhao", then "aur kuch dikhao" |
| Today | The first gets spicy options and a Hinglish reply. The second gets "Kya khana chahoge? …": the fault of item 1 again |
| Expected | More spicy options, in Hinglish |
| Also check | The language staying the same when an answer is just "2" or "ok"; mixed messages ("ek dosa, but not too spicy yaar"); notices and refusals in Hinglish, not only the main reply |

"ek masala dosa mangwao" and "haan" work.

## 9. Useful clarifying questions

| | |
|---|---|
| Say | [everything] "something for dinner" or "what is good here?" |
| Today | "What would you like to eat? Tell me a dish, a cuisine or a restaurant." The question gives the work back |
| Expected | Diet, allergies, budget and time of day are known. Show three different good dishes and ask one thing that helps: "Something light, or a full meal?" |
| Keep | "I am hungry" with nothing else gets exactly one question and no cart change. The official samples ask for that |

## 10. Recovery when nothing matches

| | |
|---|---|
| Say | [vegetarian] "Something under ₹150", then "one paneer butter masala please" |
| Today | "No paneer butter masala that suits you fits your limit (under ₹150): the cheapest is ₹184. … Would you like to try something else?" Honest and exact, and then a dead end |
| Expected | The same sentence, then two ways on: another paneer dish under ₹150, or raising the limit. Raising it stays the person's own act, in the app |
| Also | After "Something for dinner, I am allergic to sesame" Genie goes on correctly, but doesn't say that restaurants don't list sesame, so only names can be checked |

## Before any of this is built

- Write the expected conversations as tests first, with new wordings. The frozen holdout and the live benchmark cases are used up
  and must not be tuned to.
- Run the existing evaluations again; the scoring stays as it is.
- Nothing may weaken a protection to sound friendlier: an unknown allergy, a strict limit and the separate approvals come first.
- One live run at the end needs approval: the request budgets are used up.
