# Phase 8A: the final audit

26 December 2026. For the two of us. Everything here is on the local branch `release/7d`: not pushed, not live. Live is `bea19cb` (Phases 1 to 7C.4).

> **Added on 27 December:** all of this is live since that day, with commit `493c3a2` ([what was checked](deployment-plan.md#the-release-of-phase-7d--15-minutes)). The text below is unchanged and describes the day it was written.

- [What was found and corrected](#what-was-found-and-corrected)
- [What was checked and found in order](#what-was-checked-and-found-in-order)
- [What stays open](#what-stays-open)
- [Requirements, one by one](#requirements-one-by-one)
- [Before Phase 8B, and by hand](#before-phase-8b-and-by-hand)

## What was found and corrected

| # | Severity | Found | Correction |
|---|---|---|---|
| 1 | High, safety | **A companion's allergy was known to one conversation only.** After "my son is allergic to peanuts" and a yes, a cart button, another chat or an agent over MCP could still add and order the dish | The server's safety floor (`load_shopper`) reads it from the conversations. Search, menus, cart, preview and order all refuse the dish on every way in. It ends with the order, wherever that is placed, or when the person takes it back in the chat or in Preferences. Never saved as their own |
| 2 | High, safety | **An allergy typed in Hindi script depended on the model.** "मुझे मूंगफली से एलर्जी है" was missed if the model misread it or none answered | A message in Devanagari is read to Genie's rules in Latin letters (`backend/app/genie/hindi.py`), with the tables the web app uses for speech. The model still gets the original. A "हाँ" now counts, under the same strict rules as "haan" |
| 3 | High, safety | **"kaju", "moongphali" or "cashew nuts" as an allergy protected against almost nothing** in a profile, an eval token or an MCP call: unknown words are only compared with the names of dishes | 70 more names for the seven allergens. Every word the chat knows now means the same everywhere (a test compares the two lists) |
| 4 | Medium, safety | Of about 70 new sentences, five own allergies were missed ("I'm not supposed to have …", "doctor ne … mana kiya hai"), and "meri beti moongphali nahi kha sakti" would have been saved as the writer's own | Six patterns. All 4,294 texts in our tests, scripts and message sets are read exactly as before |
| 5 | Medium, privacy | **A failing database statement wrote its values into the server log:** messages, allergies, password hashes | The values are hidden (`hide_parameters`) |

No migration, no new table, no change to the MCP tools or the required endpoints. One optional field is new: `this_order` in `GET /api/chat/restrictions`.

**Why no migration for the first one.** A column on the cart would be the textbook place. It needs a change to the production database on the last day, and an older version would not know it. The terms were already stored in the conversations, so the server only had to read them there. The price is one more condition in a query that runs anyway: 0.2 ms, or 8 ms for somebody with 100 long conversations.

## What was checked and found in order

| Area | How | Result |
|---|---|---|
| Yes and no before an order | About 50 new sentences in English and Hinglish: praise, doubt, conditions, quotes, "yes, cancel it" | No sentence was wrongly taken as a yes. One clear yes is not understood ("chalo order karo"): Genie asks again |
| Unrequested cart changes | About 20 new sentences: interest, questions, stories about a dish | None would fill the cart |
| Duplicate orders, stale confirmations, approvals above ₹2,000 and above the budget, races | Read again; existing tests for each case, among them simultaneous orders and a cancelled request at every statement | Nothing to correct |
| Isolation, sessions, log-out in all tabs, MCP credentials, streams | Read again; existing tests with two people, expired and revoked tokens | Nothing to correct |
| Restaurant text | Cleaned before it leaves the server; the model never gets a raw description | Nothing to correct |
| Git history and working files | Secret scan over every commit; list of every file that was ever committed | Clean. No dataset and no environment file |
| Tracking, voice, weather together | Read again: log-out ends the stream, the microphone and the reading; nothing spoken is sent by itself; weather never comes before a rule | Nothing to correct |

## What stays open

1. **No real model has played this version.** All results of 7D and 8A come from scripted models.
2. **A real microphone, a real phone and Hindi speech** are tried by hand only. The tests use a stand-in.
3. **Three things can only be seen in production:** a stream longer than two seconds through Vercel, the weather service from Railway's shared address, and the microphone over https.
4. **A companion's allergy that was asked about and never answered** binds only its own conversation. Deleting the only conversation that knew a confirmed one also ended it; Phase 8B corrected that.
5. **Scripts other than Latin and Devanagari** (Tamil, Bengali, …) are read by the model alone.
6. **A sentence about an allergy in general** ("I read an article about shellfish allergy") can be taken as the writer's. Genie says so, and it can be removed. The error is on the careful side.
7. **Little reserve when Gemini is busy:** Groq's free plan reads about two messages a minute for everybody together. After that Genie works by its rules alone and says so.
8. **The conversation sets show no change** (six sets, 439 scripted messages, same results as before this audit). That says nothing new about a real model.
9. The known [limits of the conversation](engineering-log.md#known-limitations-of-genie) are unchanged.

## Requirements, one by one

**Live** means checked in production at `bea19cb` or earlier. **Local** means tests on this branch against a real database, with a scripted model.

### Mandatory

| | Built | Local | Live | What is missing |
|---|---|---|---|---|
| M1 Sign-up, log-in, profile, one owner per cart and order | ✅ | ✅ | ✅ | – |
| M2 Search with filters, menus, cart, delivery time, closed restaurants | ✅ | ✅ | ✅ | The web app has no pages to browse menus; the brief asks this of the API |
| M2 Order lifecycle with a simulator | ✅ | ✅ | ✅ | – |
| M3 MCP: eight tools, typed input and output, per person | ✅ | ✅ | ✅ 18 of 18 with the Inspector and the Python SDK | No record of a person using it in Claude or Cursor |
| M3 No order without a valid confirmation id | ✅ | ✅ | ✅ | – |
| M4 Ordering in plain language, edits, one question, preview and yes | ✅ | ✅ | **Partly.** Orders and approvals without a model ✅. With real models only a few messages | **No whole order with a real model on the live site yet.** The last real-model run (local, 26 December) passed 7 of 10 new messages |
| M5 Allergens, diet, above ₹2,000, injected text | ✅ | ✅ | ✅ | Corrections 1 to 4 are not live yet |
| M6 Script for 25 or more intents, table in the README | ✅ | ✅ | Real models: 38 of 40, no violation | **That run is from 22 December.** The code has changed since. A new run needs approval |
| Token endpoint for the graders | ✅ | ✅ | ✅ | – |

### Good to have

| | Built | Local | Live | What is missing |
|---|---|---|---|---|
| G1 Streaming with a readable trace | ✅ | ✅ | ✅ | The steps stream; the reply comes in one piece |
| G2 "Your usual from …?" | ✅ | ✅ | ✅ | – |
| G3 Order status pushed into the chat (SSE) | ✅ | ✅ | ❌ | Live, the page asks at the due moment instead |

### Bonus

| | Built | Local | Live | What is missing |
|---|---|---|---|---|
| Hinglish | ✅ | ✅ | ✅ | Hindi script: local only |
| Voice in and out | ✅ | Stand-in only | ❌ | A real microphone |
| Time of day | ✅ | ✅ | ✅ | – |
| Weather | ✅ | ✅ made-up weather; the real service answered three times from this Mac | ❌ | The real service from Railway |
| Group orders | ❌ | – | – | [Assessed and left out](phase-7d-report.md#7d4-group-orders-assessment) |

### Hand-in

| | State |
|---|---|
| Public repository, commits on every day | 21 to 26 December ✅. This branch is not pushed |
| No secrets in the repository or its history | ✅ scanned today |
| Live link in a private window, backend always on | ✅ for `bea19cb` |
| README: setup, environment template, token, MCP clients, features, AI log, results | ✅ |
| **README: test logins** | **Missing.** Phase 9 |
| ARCHITECTURE.md: diagram, data model, trade-offs | ✅ |
| Walkthrough rehearsed | Open. Phase 10 |

## Before Phase 8B, and by hand

- **Voice:** the ten points of the checklist, in Chrome and on a phone. Above all one allergy and one order in spoken Hindi.
- **8B:** the whole regression suite once on the final commit, then one run with a real model. Useful size: the 40 official intents once, because that is the number the README shows. It needs approval and a request budget.
- **8C:** push, deploy, then the three things that only production can show.
