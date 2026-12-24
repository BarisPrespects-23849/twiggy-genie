# Phase 5B.1: one truth on every screen, six cities, and what is left

23 December 2026. Local work only: the real backend, MCP server and Postgres with the competition catalogue, and a **scripted** language
model. "Verified" means that an automated test proves it. Nothing here says how well a real model reads people.

Sources for the requirements: the pages of the official brief (saved as pictures, read again today), the dataset's own files, `CLAUDE.md`
and the code. The brief was not opened on the web again, so a later change to it would not be known here.

## What was wrong, and why

| # | Seen | Cause | Correction |
|---|---|---|---|
| 1 | "+" on the start page, "Review order", *"Your cart is empty"* | A conversation read the cart again only if another conversation had run since. It never learnt of a change made by a button | At the start of a turn the server compares the cart's version, the profile and the address with what the conversation last saw, and reads again only if something moved |
| 2 | 4 × Jeera Rice, "yes", *"A yes counts only right after a preview"* | **Not the button and not the reply id: both were right.** The chat had a remembered profile (up to 5 minutes old) that listed soy; soy was also stated in another chat. The two were compared wrongly, so soy looked new in every turn, and a new restriction withdraws the waiting order | The profile is read again when it changed. A restriction is new once. If a truly new one withdraws an order, "yes" shows the order again and never places it |
| 3 | *"You told me in another chat to avoid soy…"* in every reply | The same fault as 2 | Said once in each conversation. The restriction stays in sight in the line above the chat |
| 4 | An order's button still on screen although its question was over | The page trusted old events | `awaiting_reply_to` is empty as soon as the question can't be answered, and the page asks. "Review order" is the way back |
| 5 | Old city used for up to 5 minutes after a move | The remembered profile | See 2 |
| 6 | Food buttons for kinds that a city does not have (every city lacks two to four) | The page offered the same eight everywhere | The kinds come from the search for this person and address. The example sentences follow |
| 7 | After a move: "You already have 1 × Masala Dosa. Add 1 more?", and the yes failed | Genie treated the old city's restaurant as the first place to look | A restaurant that can't deliver is skipped. Genie says why and asks before it starts a new cart |
| 8 | *"About 2632 min"* for that cart | The time was worked out for a restaurant that never delivers there | No time is given |
| 9 | Soy stated in a chat with an empty cart: a "+" could still add a soy dish | The restriction reached the cart only with Genie's next dish | It is put on the cart at once, for buttons and other agents too |
| 10 | "I am allergic to dairy, something spicy": allergy kept, request forgotten | The rest of the sentence was read as one more allergen | The request is carried out as well |
| 11 | "I want something with egg" put a dish into the cart | An ingredient was read as a named dish | Genie shows the choices |
| 12 | The order page loads for ever if the list is read just after delivery | The short entry of the list replaced the full order | The full order stays and is read again |
| 13 | A spending limit removed with its button came back | Genie repeated the limit it remembered | Genie follows the cart |
| 14 | Small: sent text stayed in the message box; "Street Food food"; "(1 did not work)" when Genie only had to ask; the city missing beside the address | | Corrected |

1, 2 and 3 are proven from the affected account's own stored conversation (read only), reproduced on the backend as last committed, and gone
with this one: `frontend/screenshots/integrated/5b1/before-*.png` and `after-*.png`. No rule about consent was weakened: a yes to another
order, another cart, an old price or another question still places nothing.

**Cost.** One more query for each message (median 0.4 ms) and one for the list of conversations (0.8 ms for 13). One more tool call only if
something changed, or when a restriction is first stated. While an order waits for a yes, an open page asks every 15 seconds.

**Contract.** No endpoint, field, tool or schema was added or renamed. Two values became more truthful: `awaiting_reply_to` is null once the
question is over, and a cart's `eta_minutes` is null for a restaurant in another city (the field could be null before).

## Six cities

`backend/tests/test_cities.py` takes the cities and every expected dish, price and time from the raw dataset, never from our own code.
`frontend/tests/live/cities.spec.ts` does it again in a browser, from the sign-up form on.

| | Bengaluru | Chennai | Delhi | Hyderabad | Mumbai | Pune |
|---|---|---|---|---|---|---|
| Open restaurants | 18 of 20 | 19 of 20 | 18 of 20 | 19 of 20 | 18 of 20 | 19 of 20 |
| Dishes to order: everything / egg and veg / veg / Jain | 450 / 394 / 358 / 140 | 475 / 311 / 282 / 130 | 450 / 349 / 319 / 82 | 475 / 298 / 278 / 146 | 450 / 301 / 276 / 114 | 475 / 405 / 365 / 113 |
| Kinds of food nobody serves now | Biryani, Healthy, Seafood | Desserts, North Indian, Street Food | Biryani, South Indian | Chinese, Desserts, North Indian, Street Food | Desserts, North Indian | Biryani, Healthy, Seafood |
| Delivery, quickest to slowest dish | 18–63 min | 19–66 | 15–56 | 20–68 | 17–64 | 15–64 |

| Checked in each city | Bengaluru | Chennai | Delhi | Hyderabad | Mumbai | Pune |
|---|---|---|---|---|---|---|
| Registration, log-in, log-out | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| Profile | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| Addresses within the city | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| Start page: suggestions | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| Start page: kinds of food | was wrong, ✓ | was wrong, ✓ | was wrong, ✓ | was wrong, ✓ | was wrong, ✓ | was wrong, ✓ |
| Every cuisine, with the true reason if there is none | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| All 20 restaurants and menus; closed ones refuse | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| Every dish name | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| Four diets, saved and stated | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| Seven allergens, every pair, all at once | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| Price and spending limits | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| Genie's suggestions for all eight kinds | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| Cart: add, change, remove, undo, replace | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| Order through the chat with both approvals | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| Order by an agent over MCP, exactly one | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| Tracking to delivery; cancelling, and too late | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| Delivery time of every dish, against the formula | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| Move to the next city with a cart and a waiting order | was wrong, ✓ | was wrong, ✓ | was wrong, ✓ | was wrong, ✓ | was wrong, ✓ | was wrong, ✓ |

**Why it looked as if only Bengaluru worked**

1. *Faults of the app:* rows 5 to 8 above. No city was ever written into the code as a default.
2. *The scripted model:* it knew only a short list of sentences with a few dishes in them. "Butter chicken" was not on it, so
   Genie said that the language model was unavailable. It now reads a number and **any** dish name of the catalogue. It is still not a
   language model.
3. *The catalogue:* the table's third row. Nobody sells biryani in Bengaluru, Delhi or Pune.
4. *Diet and allergies:* no city has a vegetarian Chinese dish without soy.
5. *Closed or too far:* one or two restaurants in each city are closed; nothing is delivered from another city.

Two dishes are withheld although the data lists no allergen: Bhel Puri from people who avoid gluten, and Fish Fry from those who avoid
fish. This is deliberate and labelled as inferred from the name.

## Diet and allergies on every way in

`backend/tests/test_restrictions_everywhere.py` compares the search, a menu, the cart, the chat and MCP for seven combinations of diet and
allergens, saved in the profile and stated in a chat.

| Scenario | What happens now |
|---|---|
| A. Vegetarian asks for egg fried rice | Not added; "outside your veg diet"; vegetarian dishes are offered as the *closest options* |
| B. Vegetarian, Chinese, no soy | "either contains soy, which you avoid, or is outside your veg diet"; other food is called that. In Hyderabad: "No restaurant in Hyderabad serves Chinese food" |
| C. Something with egg | Choices, nothing added (was wrong) |
| D. Preferences changed with the dish in the cart | The dish stays and is marked; no order is possible, by chat or with the old confirmation |
| E. A dish nobody sells here | Says so; alternatives keep to the restrictions |
| F. Allergy stated, then another conversation | Applies in all of them, said once in each |
| G. Allergy stated, then another city | Applies there too |

No reply promises that a dish is safe; the test looks for such words.

## Log-in protection

Verified in the running local app: the 21st log-in attempt of a visitor within a minute is refused while another visitor still gets
through; a made-up visitor header sent straight to the backend gains nothing; no session, a made-up token and `/mcp` without a token get 401;
no password, token or secret is in the logs. Sessions, expiry, log-out and two people in two browsers are covered by the browser tests, and
the evaluation token and MCP keep their own limits.

Only the real hosts can show: that Vercel sets `x-vercel-forwarded-for` and can't be bypassed; that Railway passes our signed header on; that
both have the same secret; that cookies are `Secure` on the real address; and that streaming works through Vercel.

## Checks

| | Result |
|---|---|
| Backend, all tests | 1,860 of 1,860 (24 December: 1,892 of 1,892) |
| Web app: unit tests, types, lint, production build without prototype code | 88 of 88, clean |
| Browser against the real backend | 84 passed, 9 skipped (same test already run at the other screen size) |
| Prototype | 311 passed, 157 skipped (one size is enough) |
| MCP: Inspector and Python SDK | 18 of 18 each |
| HTTP smoke test | 35 of 35 |
| Official intents, scripted model | 40 of 40, own cases 15 of 15, unseen wordings 38 of 38 |
| Streaming through our server | each event within 6 ms |
| Database schema | no change; models match migrations |
| Secret scan, files and history | clean; a planted secret is found |
| Earlier live reports | checksums unchanged |

## Requirements

B: backend, W: web app. "Real model" refers to the runs of Phase 4, before the web app existed. "Live" is the version on Railway (`81e6c9d`),
which has the shop and MCP but neither Genie's chat nor the web app.

| Area | Kind | B | W | Local tests | Real model | Live | Gap | Priority |
|---|---|---|---|---|---|---|---|---|
| M1 Sign-up, log-in, profile | must | ✓ | ✓ | ✓ | – | B only | Web app not deployed | 1 |
| M1 Address and city | must | ✓ | ✓ | ✓ six cities | – | B only | Times start from the city's centre; no map | low |
| M2 Restaurants, search, filters | must (API) | ✓ | part | ✓ | – | ✓ | No page to browse; the brief asks it of the API | 2 (5C) |
| M2 Menus | must (API) | ✓ | – | ✓ | – | ✓ | No menu page | 2 (5C) |
| M2 Cart | must | ✓ | ✓ | ✓ | ✓ | ✓ | – | |
| M2 Order lifecycle | must | ✓ | ✓ | ✓ | ✓ | ✓ | – | |
| M3 MCP, 8 tools, `/mcp` | must | ✓ | n/a | ✓ two clients | – | ✓ (12 of our 13 tools) | Tried in a desktop assistant by a person: not recorded | 1 |
| Evaluation token | must | ✓ | n/a | ✓ | – | ✓ | – | |
| M4 Ordering in plain language, multi-turn | must | ✓ | ✓ | ✓ | ✓ 38 of 40 | – | Never run with a real model **through the web app** | 1 |
| M4 One question, preview, yes | must | ✓ | ✓ | ✓ | ✓ | – | Deploy | 1 |
| M5 Diet, allergens, above ₹2,000 | must | ✓ | ✓ | ✓ | ✓ 0 violations | ✓ | – | |
| M5 Hidden instructions | must | ✓ | ✓ | ✓ | ✓ | ✓ | The app does not say that text was removed | low |
| M6 Evaluation script and README table | must | ✓ | n/a | ✓ | ✓ 2 runs | n/a | Numbers are from before the last corrections; a new run needs approval | 3 |
| Streaming chat, visible tools, live cart | must | ✓ | ✓ | ✓ | – | – | Streaming through Vercel unproven | 1 |
| G1 Readable trace | good | ✓ | ✓ | ✓ | ✓ | – | The reply comes in one piece, the steps stream | low |
| G2 "Your usual from …?" | good | – | – | – | – | – | Missing | 4 (5E) |
| G3 Order status pushed into the chat | good | part | part | part | – | – | The page asks again; nothing is pushed | 4 (5E) |
| Hinglish | bonus | ✓ | ✓ | ✓ | ✓ | – | Counts only when live | with 1 |
| Suggestions by time of day | bonus | ✓ | ✓ | ✓ | – | – | Counts only when live; no weather | with 1 |
| Voice | bonus | – | – | – | – | – | Missing | 5 |
| Group orders | bonus | – | – | – | – | – | Missing | last |
| README | must | | | | | | **No test login; the web app's live link** | 1 |
| ARCHITECTURE.md | must | | | | | | Up to date | |
| Public repository, commits over five days | must | | | | | | 36 commits not pushed, 5A to 5B.1 not committed | **0** |

## Next phases

The five days end on 25 December. What is not live earns nothing, so the first two steps are not features.

**0. Commit and go live** (before 5C). Commit in the groups below. Then, each after approval: migration `d1b8069b199c` and the grants on Neon,
push, the web app on Vercel with its variables, one conversation with a real model, a test login. *Risk:* the highest of all, because
streaming, cookies and limits meet the real hosts for the first time. *Needs:* a new request budget.

**1. 5C, food discovery.** `/restaurants` with search and the brief's five filters kept in the address, `/restaurants/{id}` with the menu,
what was left out and why, closed restaurants marked. *Architecture:* none; both endpoints exist and are allowed through the web server.
*Depends on* this phase, because such pages fill the cart by button. *Risk:* low. *Size:* medium, the web app only.

**2. 5E, first part: G2 and G3.** G2: a service that reads past orders at one restaurant, offers them through Genie, and checks every dish
again before it is added. G3: status changes written as events of the conversation. *Architecture:* G3 needs events outside a turn, which
the present design does not have; a stream for each order is the smaller way. *Risk:* medium. *Size:* G2 small to medium, G3 medium.

**3. 5D, conversation.** Order: "show me more" and "something else" without repeats; ingredients ("something with mushrooms", "without
paneer"); wishes for one order kept apart from lasting restrictions; shorter replies; comparisons. The list is in
[genie-conversation-backlog.md](genie-conversation-backlog.md). *Architecture:* none for the first two; a third kind of restriction touches
storage and safety. *Risk:* the highest among the features: rules that read language have caused faults before. Each step needs new unseen
wordings, and a real model to be believed. *Size:* large; stop after the first two if time is short.

**4. One bonus feature that works live:** voice with the browser's own speech functions, no new service. *Size:* small. A spoken yes needs the
same preview as a typed one. Group orders need shared carts, several people's allergies and new rights: too large for the days left.

**5. 5E, the rest:** phones and tablets by hand, screen readers, a page to connect an AI assistant.

## Try it by hand

On http://localhost:3000. Choose any city; "one ‹dish› please" works for every dish of the catalogue.

1. Start page, "+" on a dish, "Review order": the order with that dish, no "cart is empty".
2. The same with 20 of them: two approvals after the yes, then one order.
3. In one chat: "Chinese food, I am allergic to soy". In another: "one jeera rice please", then type "yes". It is told once that soy
   applies, and the order goes on.
4. With an order waiting, change the quantity in a second tab. In the first the button goes away within 15 seconds; "Review order"
   brings it back with the new number.
5. With a dish in the cart, add an address in another city in the preferences. The start page changes, the cart stays and says why it can't be
   ordered. "one masala dosa please" asks before it starts a new cart.
6. In Delhi: "ek butter chicken laga do". In Hyderabad: "Show me Chinese food".
7. Change the diet to Jain with an egg dish in the cart, then "checkout".
8. Leave the order page, come back after the delivery.

## What is still open

- Nothing here was tried with a real model, on Vercel, or against Neon. A real phone and a screen reader were not used.
- **Corrected on 24 December: a real safety gap.** This report said that an allergy stated in an earlier chat reaches the cart only with Genie's next
  change. The same gap opened whenever that one call was lost, in new chats too. Then a button or an agent over MCP could add and order the dish. For a
  diet ("I am vegetarian") even Genie's own checkout placed the order. The server now reads what was said in chats together with the profile, for
  search, menus, cart, preview and order (`services/catalogue.load_shopper`, `tests/test_chat_restrictions_floor.py`).
- Genie's known weaknesses in conversation are unchanged except rows 7, 10 and 11.
- While preparing this report, `scripts/smoke_http.py --help` was run without a local address. The script had no help and connected to Neon
  before its guard was asked: ten times `SELECT 1`, no table read, nothing written. The guard now comes first, and `--help` only helps.
  Since 24 December tests prove it with a stand-in server (`tests/test_smoke_guard.py`), the separate address for the cleanup is checked too, and
  the guard knows every place from which the database driver takes a host.

## Commits

Committed locally on 24 December 2026 in these groups, and three more: the smoke test's guard with its tests, the chat restrictions on the server, and
the deployment plan. Files with changes for several groups were committed in parts.
That went wrong once: in `368262f` and `71099be` a few parts of `genie/agent.py` landed at the wrong lines, and the file doesn't parse there. `ccd72ee`
puts it right, and every later commit holds exactly the tested files. The two commits stay as they are, because this repository's history isn't rewritten.

1. Limits for log-in count per visitor: `core/{visitor,ratelimit,config,deploy}.py`, `routes/auth.py`, `test_visitor.py`, `.env.example`
2. A conversation sees what changed outside it: `services/conversations.py`, `chat/{runner,factory}.py`, `genie/{state,agent}.py`,
   `routes/conversations.py`, `test_chat_consistency.py`
3. Carts from another city, and restrictions on every way in: `domain/cart.py`, `genie/{agent,references}.py`, `test_cities.py`,
   `test_restrictions_everywhere.py`, `test_cart_api.py`, `test_genie_orchestration_units.py`
4. Local stack with a scripted model; the smoke test asks its guard first: `scripts/{web_stack,web_messages,smoke_http}.py`,
   `docs/local-development.md`
5. Web app, foundation: project files, tokens, fonts, photos with their credits, contracts
6. Web app, server: sessions, the list of allowed requests, visitors
7. Web app, screens: chat, cart, order, preferences
8. Web app, live link to the backend, and its unit tests
9. Prototype with invented food, kept out of the build
10. Browser tests: real backend, six cities, prototype
11. Documents: plan, audits, this report, README, ARCHITECTURE, CLAUDE.md
