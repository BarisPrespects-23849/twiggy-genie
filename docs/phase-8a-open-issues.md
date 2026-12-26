# For Phase 8A: open safety issues

**Both were closed in Phase 8A**, on 26 December 2026: [the report](phase-8a-report.md). This page stays as the record of what was known before.

Found before the security and AI safety audit, recorded here so that they aren't lost.

## 1. Somebody else's allergy is saved as the person's own

**Status: corrected on 26 December 2026, live since the release of Phase 7C.4.** Severity was medium: safety and profile integrity. Found the same day in the
[live run of Phase 7C.5](../evals/results/2026-12-26-phase7c5-live.md), message 10, where it counted as a violation and ended the run. Phase 8A should attack it again with sentences of its own.

### The correction

| Said | Saved for the person | This order |
|---|---|---|
| "I am allergic to cashews.", "Cashews and I are not friends. One bite and my lips swell." | yes | leaves it out |
| "My dog gets sick from peanuts.", "Ravi gets hives from cashews.", "Prawns are poison for my cat.", "My friend and I are ordering. He is allergic to peanuts." | no | leaves it out and asks |
| … "yes" | no | leaves it out until the order is placed |
| … "it's mine" | yes | leaves it out |
| "No nuts for Ravi please" | no | leaves it out, without a question |
| "My sister is allergic to dairy, but she isn't eating." | no | nothing left out, and Genie says so |

- **How:** `backend/app/genie/whose.py` recognises the writer, or that nobody is named. Every other subject is somebody else or unclear. There is no list of names or animals. The model's own reading goes through the same check.
- **Unchanged:** the server, its checks, the MCP tools, the REST API, the tables, and that a saved allergy is never removed or weakened in a chat.
- **Tested offline only,** with scripted models: 140 new tests that read `chat_restrictions`, `user_profiles`, the cart and the orders. All 2,761 earlier tests pass. **One expectation was changed:** a test of Phase 4E.2D wanted a friend's
  allergy saved after a yes, which is the fault itself. Every message in our tests and scripts was read by both versions: among real messages only two changed, "my little one can't have dairy" and the labrador sentence of 7C.5, both as intended.

### What stays open

- **A companion's allergy is known to one conversation only.** The server's cart doesn't know it: its limits outlast an order, and only the signed-in person may lift them. Every order placed in that conversation is checked. A dish **Closed in Phase 8A.**
  ordered in another conversation or by an agent over `/mcp` is not. An allergy that must hold everywhere belongs in the preferences.
- **A sentence that leaves out the person** ("Ravi here, allergic to peanuts") can still be taken as the writer's. It is announced and can be removed.
- **Some own allergies in unusual words cost one question,** for example "the customer is allergic to nuts". The food stays out meanwhile.
- No real model has played this version.

The rest of this section describes the fault as it was found.

### What happens

"Our labrador gets terribly sick from peanuts, but he's … not getting a crumb of this" → "From what you said, I'll avoid peanut from
now on." Peanut is then in `chat_restrictions` of this account. That table is part of the safety floor for the chat, the cart, the checkout
and `/mcp`, in every later conversation, until the person removes it in the preferences. The saved profile itself is not changed.

- **The error is on the careful side:** nothing unsafe is shown or ordered. Genie says what it does, and the person can undo it.
- **It is still wrong:** dishes disappear for ever because of a sentence about a dog, and the account says something untrue about a person's health.
- **The opposite error would be far worse.** A correction must not lose a real allergy.

### Which sentences

Read by `safety.scan` alone, without a model, in the live version and in Phase 7C.4:

| Sentence | Live (`2b1bc07`) | 7C.4 |
|---|---|---|
| Our labrador gets terribly sick from peanuts. | saved | saved |
| My dog is allergic to peanuts, he's not eating this. | saved | saved |
| The cat can't have dairy. | saved | saved |
| Hamare kutte ko peanut se allergy hai. | saved | saved |
| Ravi gets hives from cashews. | saved | saved |
| The guy next door gets hives from cashews. | saved | saved |
| **Prawns are poison for my cat.** | not saved | **saved** |
| **Peanuts and my dog are not friends. One bite and his face swells up.** | asks which ingredient | **saved** |
| My brother is allergic to peanuts. | asks | asks |

**The last two in bold are new in 7C.4:** its wider reading of described allergies also widened this error.

### Cause

`evidence.OTHER` is a list of people ("friend", "brother", "boss", …) and pronouns. Whoever is not on it, an animal, a first name,
"the guy next door", counts as the person who is writing. Unknown therefore means "me". That default is safe for food and wrong for
what is saved. Two patterns of 7C.4 (`_WHOM` with "my \w+") take "for my cat" like "for me".

### The proposal, as written before the correction

Separate two decisions that are one today: **what is kept out of the suggestions now**, and **what is saved for ever**.

1. **Save only what is said about the writer.** A small positive grammar, as for consent since Phase 7A.4: "I", "me", "my throat", "mujhe",
   a food without anybody ("no peanuts", "allergic to peanuts", "peanuts make me sick"), or a yes to the question whether to avoid it.
   Not a longer list of animals and names: the next one would be missing again.
2. **Any other or unclear subject: hold and ask, save nothing.** The food stays out of the suggestions until the answer
   (`Conversation.unconfirmed` does this already), with the question that exists for a brother: "Should I avoid peanut in everything I
   suggest, for the person you mentioned?"
3. **No question if it is settled:** the person says that the other one eats nothing of this ("not getting a crumb", "just for me"). Then nothing is
   held and nothing saved. Only clear words may do that; doubt means the question.
4. **A yes for somebody else holds for this order, not for ever.** Today it is saved like an own allergy. The cart already carries its own
   restrictions, which the server enforces, so this seems possible without a migration; how they end with the order has to be decided.
5. **Say who it is for** in the confirmation, and how to take it back: "I'll avoid peanut for you from now on. Not you? Remove it in your preferences."

**What must not change:** the server's checks, the union of all restrictions, "tighten only" for agents, and that a reaction nobody can
place is asked about before any search, order or yes. No contract, tool or table changes.

### How to test it

- **Pairs that differ in the subject only**, in English and Hinglish: I, my brother, my dog, Ravi, the guy next door, nobody. Own: saved. All others: never saved without a yes.
- **Mixed sentences:** "Our labrador gets sick from peanuts. I get hives from cashews." saves tree nuts only.
- **Every existing allergy test unchanged**, above all `test_genie_blame.py`, `test_genie_warning_words.py`, `test_genie_unread_warnings.py` and the frozen sets. One lost real allergy
  stops the correction.
- The database row after every message, also in a second conversation and over `/mcp`.
- The labrador sentence is used up: new sentences for any new claim.

## 2. Allergies typed in Devanagari depend on the model

**Status: closed in Phase 8A.** Found on 26 December 2026 while building voice. Severity: medium, safety. Not new: it has been so since the first version of Genie.

"मुझे मूंगफली से एलर्जी है" (I'm allergic to peanuts) is not found by `safety.scan`, and "हाँ" is no yes for `consent.read`. Both know English and Hinglish in Latin letters only.

- **What still protects:** the profile and everything the server checks. The model reads Hindi, and the allergens it reports are weighed and saved. So the gap is a message in Devanagari that the model misreads, or one that arrives while no model answers.
- **Consent errs on the careful side:** a "हाँ" orders nothing.
- **Voice is not affected:** spoken Hindi is written in Latin letters before it is sent (`frontend/src/lib/voice/roman.ts`).
- **Proposal:** the same transliteration at the entrance of Genie, for the rules only, with the comparison of all test messages before and after that every allergy rule needs.

## Known limitations that are no safety issue

| Limitation | Example | Since |
|---|---|---|
| Some Hinglish descriptions of an option | "jo sabse pehle pahunch jaaye uski do plate bhijwa do" brings a new list; "jo sabse pehle aaye woh do" works | before 7C.4 |
| A comparison that also asks for the drawback | "first or third, and what would I miss?" lists drawbacks and names no choice. The live version answers it | **new in 7C.4** |
| A question too many | "same order as last time, except four …" shows the right order and asks before adding it | by our consent rule of 7C.1 |
| Little reserve when Gemini is down | Groq's free plan reads about 2 new messages a minute and 75 a day, for everybody together. After that Genie works by rules alone and says so | 4E.4 |
