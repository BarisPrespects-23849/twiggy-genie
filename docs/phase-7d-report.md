# Phase 7D.1: live order tracking over SSE

26 December 2026. For the two of us. Built and tested locally on `release/7d`; not pushed, not live.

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
