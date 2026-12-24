# Phase 5B against the official brief

> Fault 1 below was corrected in Phase 5B.1. The current overview of all requirements is in [phase-5b1-report.md](phase-5b1-report.md).

23 December 2026. Checked against the pages of the brief itself, the code and the running local app. "Works" means that a test in
`frontend/tests/live` or `backend/tests` proves it, with the scripted model.

## What the brief asks of the web app

The brief describes it in one line: *"Genie web app: streaming chat, visible tool calls, a live cart panel."* To that come M1
(sign-up, log-in, profile), the parts of M4 and M5 a person sees, and a live link that works in an incognito window.

**Restaurant pages, menus and filters are not named as part of the web app.** They are required of the Commerce API (M2), where they
are complete. A judge who only opens the web app sees little of them, so they come first among the recommendations below.

| Requirement | In the web app | State |
|---|---|---|
| Streaming chat | Every step and card appears as it happens; survives reloads and lost connections | Works |
| Visible tool calls | "Searched restaurants", opens into steps and notes | Works |
| Live cart panel | Beside the chat, a sheet on phones; the same cart as Genie's | Works |
| M1 Sign-up, log-in | Pages, HttpOnly session, log-out, ended sessions, limits per visitor | Works |
| M1 Profile: address, diet, allergens, budget | Asked at sign-up, changed in the preferences | Works |
| M1 One user per cart and order | Proven with two people, and in the database | Works |
| M2 Lifecycle | Order page with all five states, moves on by itself | Works |
| M4 "Make it two", "swap …" | By chat and by button | Works |
| M4 One clarifying question | Shown as a question, with its own answers | Works |
| **M4 Preview, then "yes"** | Works from the chat. **Fails when the cart was filled from the start page** | **Fault 1** |
| M4 Natural language | Only ever run with the scripted model in this app | **Open 3** |
| M5 Diet, allergens, above ₹2,000, injected text | Enforced by the server; the app shows refusals and asks for each approval | Works |
| **Live link, incognito** | Not deployed | **Open 2** |
| **README: test logins** | No live account exists yet | **Open 2** |

## Mandatory and still missing

1. **A cart filled by button can't be checked out in a new chat.** Press + on a dish of the start page, then "Review order": Genie
   says "Your cart is empty" while the panel shows the dish. The same happens with "make it two" as a first message.
   - *Cause:* a conversation reads the cart again only if another conversation ran since, or if its last turn was cut off
     (`resync` in `backend/app/services/conversations.py`). It never learns of a change made by button. `docs/chat-api.md` promises
     that Genie notices.
   - *Nothing unsafe happens:* no order is placed, and the cart stays as it is.
   - *Until it is mended:* ask for any dish in the chat first, or add it there.
   - *Proposed:* at the start of a turn, compare the cart's version in the database with the one the conversation last saw, and read it
     again if they differ. One small query, no change to a contract or to how Genie decides. With tests for a first message, a
     change between two messages, and a waiting order.
2. **Deployment of the web app**, with a test login in the README. Needs, each with approval: migration `d1b8069b199c` and the grants
   on Neon, the backend from `main`, the web app with its four variables, streaming checked on the real host.
3. **One run with a real model through the web app.** The agent itself was measured live (38 of 40 official intents, before the latest
   corrections); the app never was. The request budgets are used up. The free plan's 15 requests a minute are shared by all visitors.
4. **Commits.** The brief wants commits across the five days. There are some for 21, 22 and 23 December. Phases 5A and 5B are not
   committed, and 36 earlier commits are not pushed. A push deploys the backend, so step 2's migration comes first.

## Browsing, menus and filters

Not named by the brief, but the strongest addition: M2 is worth 15 points and its filters are invisible in the app today.

| | Backend | Web app today |
|---|---|---|
| List of restaurants | `POST /api/catalogue/search` | Missing. Two rows of dishes on the start page |
| A restaurant's menu | `GET /api/restaurants/{id}/menu`, already safe for the person | Missing. The proxy already allows it; no screen uses it |
| Cuisine | yes | A round button that asks Genie; no filter |
| Vegetarian, Jain | yes; can only be stricter than the profile | Only the profile |
| Price, rating, delivery time | yes | Only in words, to Genie |
| Spice, sorting | yes | Only in words, to Genie |
| Closed restaurants | shown on request, never orderable | Not visible |
| What was left out for safety, and why | the menu says how many and why | Not visible |

**No backend change is needed.** Proposed: a page `/restaurants` with search, the five filters of the brief and the address kept in the URL,
and `/restaurants/{id}` with the menu, the reason for each dish left out, and closed restaurants marked. Adding a dish uses the cart
that exists. Fault 1 has to be mended first, because these pages fill the cart by button.

## Good to have, and bonus

| | State |
|---|---|
| G1 Streaming with a readable trace | Steps stream. The reply itself comes as one piece, because our code writes it, not the model |
| G2 "Your usual from …?" | Missing. Past orders are there; neither Genie nor the app uses them |
| G3 Order status pushed into the chat | Missing. The card in the chat and the order page ask again by themselves instead |
| Bonus: Hinglish | Genie replies in Hinglish; tested with the scripted model |
| Bonus: time of day | The start page's greeting and examples follow the clock |
| Bonus: voice, group orders, weather | Missing |

## Smaller gaps

- **Connecting an AI assistant.** The brief's headline is ordering "from any AI assistant". The backend can make a personal MCP token for a
  signed-in person, but the app has no page for it. The README explains the graders' token, which is all the brief demands.
- **Removed restaurant text.** Injected text never reaches the browser. The app does not say that something was removed.
- **Not tested:** a real phone, VoiceOver, TalkBack.

## Suggested order

1. Mend fault 1.
2. Restaurant and menu pages with filters.
3. Commit; then the migration, the deployment and one live check, each after approval.
4. G2 and G3, then one bonus feature that works live.
