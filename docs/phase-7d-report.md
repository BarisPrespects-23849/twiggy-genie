# Phase 7D: live tracking, voice, weather

26 December 2026. For the two of us. Built and tested locally on `release/7d`; not pushed, not live. Group orders were assessed, not built.

> **Added on 27 December:** all of this is live since that day, with commit `493c3a2` ([what was checked](deployment-plan.md#the-release-of-phase-7d--15-minutes)). The text below is unchanged and describes the day it was written.

- [7D.1 Live order tracking over SSE](#7d1-live-order-tracking-over-sse)
- [7D.2 Voice](#7d2-voice)
- [7D.3 Weather](#7d3-weather)
- [To try by hand](#to-try-by-hand)
- [7D.4 Group orders: assessment](#7d4-group-orders-assessment)

# 7D.1 Live order tracking over SSE

The brief's G3 asks for order tracking "pushed into the chat (SSE or WebSocket)". Until now the page asked at the moment the server had named. Now the server pushes each step, and asking is the fallback. How it works and why: [ARCHITECTURE.md](../ARCHITECTURE.md#an-order-on-its-way). The events: [chat-api.md](chat-api.md#live-order-tracking).

## What changed

| | |
|---|---|
| New address | `GET /api/orders/events`, for signed-in people only. The required endpoints and the 13 MCP tools are unchanged |
| Backend | `services/tracking.py`, `api/routes/tracking.py`, one query in `services/orders.py`, one line in the log-out |
| Web app | `lib/live/order-link.ts`; `store.ts` uses it; one line in the proxy's list; the proxy's time limit is 300 s instead of 150 |
| Not changed | Screens, wording, database, variables, packages |

## What was asked for, and how it was checked

| Requirement | Evidence |
|---|---|
| Real SSE, into the chat | In the browser, through our own server: steps appear between the messages, and the page sends no request about the order |
| Asking as the fallback | With the stream blocked, all steps still arrive. A backend without the address (404) is never asked for it again by that page |
| Signed-in only | No token or a wrong one: 401. MCP and eval tokens: 403. Another account's page: 409 at the proxy |
| Isolation | Two people with orders and open streams at the same time: each hears only their own |
| Reconnecting | A page without a network for 3 s, an order delivered while away, a stream at its time limit: nothing missing |
| A long order | One order followed in real time for more than eight minutes through our own server: two streams ended after 240 s as agreed, and each time the next went on from the last step. Every step showed within a second or two of its time. The page asked for the order once, when it opened |
| No duplicates | The same event twice tells nothing twice; an answer that is overtaken by a newer one is ignored |
| Log-out | The backend closes the stream at once, also when the log-out happens in another tab. `?all=true` closes those of the other devices |
| Database | One stream asks once at the start and once at each step: 4 statements for one order, after the token check. Waiting: no query, no connection. 20 open streams, and the API answers normally with its 10 connections |

Twelve deliberate faults (another person's orders, no token check, a query at every heartbeat, and so on) were each caught by a test.

One improvement a person can notice: a cancellation made on another device now shows at once. Before, it took up to 30 seconds.

## What stays open

- **Vercel and long streams are not proven.** Look at it right after the release ([steps](deployment-plan.md#the-release-of-phase-7d--15-minutes)). Locally the stream goes through the same Next.js code, but not through Vercel. If Vercel cuts it early, the page connects again and asks meanwhile.
- **An open stream costs Vercel memory time** for as long as an order is on its way and the page is visible. With a handful of testers that is small; we haven't measured it.
- **One process.** A second backend process would tell its streams about a cancellation only at the next step or connection. We run one.

Checked on the final code: 2,915 backend tests, 127 unit tests of the web app, 144 browser tests against the real local app (13 skipped, meant for one of the two screen sizes only).

# 7D.2 Voice

How it works and why: [ARCHITECTURE.md](../ARCHITECTURE.md#voice).

| Asked for | What there is | Checked with |
|---|---|---|
| Microphone in the message box, listening shown | A button beside Send; three orange bars, "Listening", the language and Cancel above the text. Still bars with reduced motion | Browser tests on desktop and phone size, with axe and touch sizes |
| Live text, editing, drafts kept | Speech stands behind the draft. Stop or typing keeps it, Cancel or Escape drops it | Browser tests, also after a reload |
| Never sent by itself | Send is off while listening, Enter only stops. A spoken "yes" places nothing until it is sent | The orders and messages in the database |
| English (India) and Hindi | Choice while listening, remembered until the log-out | Stand-in recogniser |
| Failures | Blocked, no microphone, no service, no such language, silence, interruption: one line each, and typing goes on | Unit tests for all, browser tests for three |
| No recogniser | No button, everything else as before | Browser test |
| Told before the first use | A note in the box; the microphone opens only after "Start listening" | Browser test: nothing is started before |
| Read aloud, stop, again | A small button in Genie's line, never by itself | Browser test |
| Prices and times said naturally; nothing private | "148 rupees", "about 25 minutes", "7:51 pm". No steps, links, ids or street | Unit tests, and all sample replies read by eye |
| Ends with the log-out, another account or page | Both stop at once; late events reach nobody; nothing stays in the browser | Unit and browser tests |

| Browser | Speaking | Reading aloud |
|---|---|---|
| Chrome, Edge (desktop) | should work; the sound goes to the maker's service | yes |
| Chrome on Android | should work | yes |
| Safari on Mac, iPhone and iPad | should work; needs Siri or dictation to be on | yes |
| Firefox | no button | yes |
| Brave and other Chromium browsers | the button may appear without a service; the box then says so | yes |

**This table comes from what browsers document. The tests used a stand-in, so none of it is verified with a real microphone.**

# 7D.3 Weather

How it works, the terms of the service and the limits: [ARCHITECTURE.md](../ARCHITECTURE.md#weather).

- **Tested with made-up answers:** rain, heat, cold, mild; no answer, a slow one, half of one, one that is too old; eight people at the same moment. If the service fails, the reply is word for word the one without weather.
- **What comes first stays first:** a dish, a cuisine, a spice level or a wish asks nobody about the weather. Diet, allergies and a limit of ₹150 hold in the rain. A person's usual kitchen and snack time win.
- **The real service** was asked three times from this Mac, with city centres only: about 0.7 seconds, in the documented shape.
- **Our older conversation sets** (scripted) give the same results as before the change.
- **Not known:** whether a real model passes "what goes with this weather?" on as an open request, and whether the service answers Railway's shared address.

# To try by hand

Needs a person. Ten minutes on the Mac, five on a phone. The phone needs https, so it has to wait for the live page.

1. Mac, Chrome: `cd backend && uv run python -m scripts.web_stack`, and in a second terminal `cd frontend && npm run dev`. Open <http://localhost:3000>.
2. Press the microphone, read the note, "Start listening", allow it. Say "one gulab jamun please". **Expected:** the words appear while you speak, nothing is sent. Correct a word, then Send. (Without a model the local Genie knows only the messages in `scripts/web_messages.py`.)
3. Type "for lunch", then speak. **Expected:** the speech comes behind it. Escape removes only the speech.
4. Choose हिन्दी and say "मुझे मूंगफली से एलर्जी है". **Expected:** "mujhe moongphali se allergy hai", or something close that you can correct. After sending, the preferences show peanut.
5. With an order on screen, say "yes". **Expected:** nothing is ordered until you press Send.
6. Press the loudspeaker beside "Read your profile, …". **Expected:** an Indian voice, prices as words, no street. Press the microphone meanwhile: the voice stops.
7. Block the microphone in the browser's site settings, press again. **Expected:** one line that says so.
8. Say nothing for ten seconds. Then switch the tab while listening. **Expected:** it stops both times.
9. The same in Safari, and on a phone after the release: Android with Chrome, iPhone with Safari. Look at doubled words on Android, and whether the text stays in view above the keyboard.

Please write down what the browser made of Hinglish ("do masala dosa aur ek lassi"). We say nothing about it until then.

# 7D.4 Group orders: assessment

**Recommendation: don't build them.** One more bonus is worth less than what a mistake in the cart would cost on the last day.

| Question | Answer |
|---|---|
| Points | The bonus is up to 30, capped at 100 together with the core. The brief names four: voice, Hinglish, group orders, time of day or weather. With this phase we have three. The split of the 30 is not published. The core has 15 points for hidden guardrail tests on the same cart and checkout that group orders would change |
| Host and guests | New rights: a guest may see the menu and change only their own lines, and never place, cancel or see the address. Today every query knows exactly one owner (`user_id`) |
| Invitation links | A random token, stored as a hash, with an end, a way to withdraw it and a limit on attempts. Guests need an account, because allergies and diet live there |
| One cart, several people | The cart is unique per user, with one version. Two people adding at once would often get a version conflict. It needs lines per person and a live view for everybody |
| Allergies and diet | The hardest part. Each line has to be checked against the person who eats it, and again at the preview and the order. Today cart, preview and order check everything against one shopper (`load_shopper`). A guest who changes an allergy must make the host's confirmation invalid |
| Consent | Each guest agrees to their lines, the host to the whole. The confirmation id has to cover everybody's lines and rules. Another person's allergy is health data: the host may see "one line no longer fits", not why |
| Limits | A limit for each guest beside the host's budget and the ₹2,000 gate: a fourth gate that must not be mixed with the three |
| Agents over MCP | They act as one user and see one cart. A group cart needs its own rule for them, and the 8 tools must not change |
| Database | At least three new tables and a person on cart and order lines: a migration on Neon with grants. Orders are immutable by trigger, and going back after the first group order would lose who ordered what |
| Tests | Isolation for every pair of roles, two people at once, every allergy path again, the whole cart, checkout and MCP suites, and two browsers side by side |
| Time | About 4 to 6 hours of my work, judged by the three parts of this phase, plus your migration and a release. That is the time set aside for the audit, the final evaluation and the hand-in |

**A smaller version**, a link that shows the cart to others without letting them change it, would need no new rights in the cart. It is also not what the brief means by a group order, so I wouldn't claim the bonus for it.

**For the walkthrough** this table is a good answer to "why no group orders": the rule "every cart belongs to one person" is what makes the guardrails simple enough to trust.
