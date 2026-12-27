# Frontend: design system and architecture

`frontend/` holds the Twiggy Genie web app. Since Phase 5B it runs on the real backend, and it has been live since 24 December 2026. The design prototype of Phase
5A.2 is kept beside it for visual comparison, labelled as simulated and never part of a build.

Start it, messages to try, checks: [local-development.md](local-development.md). Every control:
[phase-5a-interaction-audit.md](phase-5a-interaction-audit.md). What Genie should learn next:
[genie-conversation-backlog.md](genie-conversation-backlog.md). Photos: [photo-requirements.md](photo-requirements.md).

## Design

**One idea: the food is the light in the room.** The interface is warm charcoal and stays quiet. Colour comes from
photographs, and from one orange that always means "this is next". Everything a person must decide stands in one place, the
order panel, which goes through its stages without moving: cart, review, approval.

| Token | Value | Use |
|---|---|---|
| ground, panel, raised, lifted | `#141211` `#1b1817` `#25211f` `#332e2b` | depth in four steps; no shadow, blur or gradient |
| ink, soft, faint | `#fbf7f1` `#cfc7bd` `#aca399` | text, supporting text, labels |
| citrus | `#ff8a1f` | the next step, and what is happening now |
| leaf | `#8fd19c` | a protection is on, a step is done; nothing else |
| saffron | `#f6c65b` | needs attention |
| chilli | `#ff8573` | blocked, failed, cancelled |
| edge | `#857c74` | outlines of controls |

- **Type.** Figtree for everything that is read. Rozha One, drawn in India after painted signs, for the name, the greeting,
  page titles and the state of an order; never small. Sizes 56, 36, 26, 20, 17 (conversation), 15 (facts, controls), 14
  (labels). Nothing is smaller than 14.
- **Shape.** Radii grow with the surface: 8 chip, 12 control, 18 card, 28 stage. A border only where it is the outline of a
  control; surfaces are told apart by tone, groups by space.
- **Brand.** A bowl that is also a lamp, with a citrus leaf as its flame. It stands at the newest reply and flickers only
  while Genie works.
- **Motion.** The flame, the panel sliding in, a picture that comes a little closer under the pointer. "Reduce motion"
  switches it off.
- **Food.** Real photographs only: 46 of 46 kinds of dish, one crop (4:3) and one grade. A dish we have no photo of would get
  a deep coloured tile with its name in the display face, never a picture of something else.

Tokens are in `frontend/src/app/globals.css`; every part is shown at `/prototype/design`.

### Layout

| Window | Sidebar | Order |
|---|---|---|
| under 1024 | drawer | bar above the message box, opens a sheet |
| 1024 to 1439 | rail of icons, can be opened | panel beside the chat, 344 px, from 1280 384 px |
| from 1440 | 240 px, can be closed | panel beside the chat, 400 px |
| 800 px high or lower | | tighter spacing, flatter pictures: buttons stay in view |
| 500 px high or lower (phone on its side) | | bar beside the message box, review in two columns |

The conversation is at most 896 px wide, text in it at most 68 characters. Chat, sidebar and panel touch: there is no gap
between them. The panel is there only while there is something in it. Cards follow the width of their column, not of the window.

### Conversation

- What you said is a bubble on the right, what Genie says stands free on the left. A short answer says what it was for:
  "yes, for going above your usual budget", "Kadai Paneer, you replied 1".
- Only the newest exchange is at full strength. Older ones shrink: options become a row of small pictures with the taken
  one marked, tool calls become "3 steps", an old order loses its "reply yes". The full reply is always in the fold.
- What Genie did is one line that opens. Failures and protections stand outside the fold.
- Up to three equal cards: picture, the one reason it is here, name, price, time, rating, restaurant, what it contains. A
  reason is only claimed if it is true of one dish.
- Dishes offered *instead* of what was asked look different: the reason first, then a list with "Choose instead".

### Safety rules of the interface

- The only button that agrees to an order is in the order panel. It carries the `prompt_id` of the question next to it.
- **The button says what it does.** While an approval is still to come it is "Confirm these items", with "Nothing is placed
  yet"; then "Approve and continue"; only the last one says "place order".
- "No peanut **listed**", never "peanut-free". A dish that lists nothing says "No allergens listed".
- The allergen notice, the total and any budget question are fully in view together with that button, down to 844 × 390.
- What stopped something is in the reply, in one attention box. Neither that nor a protection can be closed.
- A reply loses only text that its card repeats word for word; the full reply is in the fold.
- Two server sentences written for programs are put in plain words (`lib/chat/notes.ts`): the note about text removed from a
  restaurant's listing, and the codes of approvals. The original note is in the fold. Unknown wording is shown as sent.
- A reply that was cut off while an order was being placed never says that nothing was ordered.
- Tracking shows only what the backend knows: status, times, estimate. No map, no courier, no position.

## Structure

```text
src/
  proxy.ts                 before every page: content security policy, and the way to the log-in
  app/
    (app)/[[...path]]/     the app for a signed-in person
    login/ signup/ credits/
    session/[action]/      log-in, sign-up, log-out: the only code that sees a token
    bff/[...path]/         forwards a fixed list of requests to the backend, streams included
    prototype/             *.proto.tsx: compiled only with TWIGGY_PROTOTYPE=1
  server/                  config, cookie, allowed requests, origin check; never sent to the browser
  components/
    live/live-app.tsx      connects the live store to the workspace
    workspace/             the whole product from its props and nothing else; conversation, scrolling, connection
    account/ profile/ pages/ order/ cart/ chat/ food/ discovery/ shell/ brand/ ui/
  lib/
    live/chat-link.ts      one conversation: sending, stream, resume
    live/store.ts          everything else: cart, orders, profile, conversations
    contracts/             types mirroring backend/app/schemas
    chat/reducer.ts        events -> ChatState, pure
    chat/decision.ts       may the person say yes now, to which question, and what the button does; pure
  fixtures/                the prototype's sample data and recorded streams
tests/live/                the real app against the real backend; tests/*.spec.ts play the prototype
```

**One interface for both.** `Workspace` takes data and calls actions. The app answers them from the backend, the prototype from
`fixtures/demo`. No component knows which.

**The order is its own state.** `ChatState.pending` is set by `checkout.preview` and nothing else. A "maybe" or a question
moves its button to the new `prompt_id`; a changed cart, a no or a failure voids it, and a void order never comes back.
`decide(chat, now)` is the only place that allows a yes.

**The demo cannot drift from the backend.** `npm run fixtures:check` validates every event it invents against the
backend's own models, and a test plays the recorded dinner through it and compares the story.

**Sample data stays out of the app.** Three locks: ESLint forbids importing fixtures outside the prototype, the app, in
development and in production, does not see `.proto.tsx` files, and `npm run build:check` searches the finished build for sample data.

## How it works live

```text
browser ── same origin, httpOnly cookie ──> Next.js server ── Bearer session token ──> backend (Railway)
```

The browser talks to our own origin only. It never calls the backend, `/mcp` or a model provider.

### Routes

| Route | Content |
|---|---|
| `/`, `/c/[id]` | Welcome, conversation |
| `/orders`, `/orders/[id]` | History, live tracking |
| `/preferences` | Diet, allergens, budget, addresses, restrictions stated in chats |
| `/login`, `/signup`, `/credits` | |

### Session

- `POST /session/login` and `/session/signup` are Next.js route handlers. They call the backend from the server, put the
  token in a cookie and answer `{user}` only. **The token is never in a response body**, so page scripts cannot read it.
- Cookie: `__Host-twiggy`, `HttpOnly`, `Secure`, `SameSite=Lax`, `Path=/`, no `Domain`, lifetime from `expires_at` (7 days).
  Over plain http on localhost the prefix is dropped, because Safari refuses `Secure` there.
- `POST /session/logout` ends the session at the backend, then deletes the cookie, also if the backend cannot be reached.
- A 401 from the backend deletes the cookie. The page goes to `/login` and back to the same conversation; a draft survives.

### Log-in limits per visitor

The backend allows 20 log-ins and sign-ups a minute for one address. Behind our server every visitor has the server's address,
so they would share one limit and one person could lock everybody out. An address in a plain header is no answer: anyone can
call the backend directly and invent one. So our server **signs** it.

```text
visitor ── Vercel writes X-Forwarded-For ──> Next.js ── X-Twiggy-Visitor, signed ──> Railway writes X-Real-IP ──> backend
```

- **Which address.** `TWIGGY_CLIENT_IP_HEADER` names the header the host writes over whatever the visitor sent.
  [Vercel documents this](https://vercel.com/docs/headers/request-headers) for `X-Forwarded-For`. It must hold exactly one address; a list means that somebody
  else wrote in it, and then no address is sent.
- **What is sent.** `X-Twiggy-Visitor: v1;<unix seconds>;<address>;<HMAC-SHA256>`, signed over time, method, path and address with
  a secret that never travels (`src/server/visitor.ts`, `backend/app/core/visitor.py`; both sides test the same example).
- **What the backend does.** With a right signature, at most 60 seconds old, for this very path, the visitor's address counts.
  In every other case the caller's own does (`X-Real-IP` from Railway), as before. The request is never refused for the header, and
  the header never signs anybody in. Refusals are logged with a reason and without the address.
- **Only log-in and sign-up** look at it. `/api/eval/token` keeps its own limit by `X-Real-IP`, `/mcp` ignores the header, and the
  chat limit is per person.
- **One address, one limit,** whether it comes through the app or directly. For these two endpoints an IPv6 /64 counts as one
  address, because one home or phone has the whole of it.

If the secrets or clocks differ, nobody gains anything: all visitors share one limit again until it is mended.

### Proxy

`/bff/[...path]` forwards a fixed list of method and path pairs. Everything else is 404.

| Allowed | |
|---|---|
| `GET` `/api/me`, `/api/me/for-you`, `/api/me/addresses`, `/api/cities`, `/api/cart`, `/api/orders`, `/api/orders/{uuid}` | |
| `PATCH /api/me/profile`; `POST`, `PATCH`, `DELETE` on `/api/me/addresses…` | |
| `POST /api/catalogue/search`, `GET /api/restaurants/{id}/menu` | |
| `POST /api/cart/items`, `PATCH` and `DELETE /api/cart/items/{ref}` | `Idempotency-Key` required |
| `/api/conversations…`, `/api/chat/restrictions`, `POST /api/orders/{uuid}/cancel` | |
| `DELETE /api/cart/constraints?limit=…` | one limit the person said, by its own button; never diet or allergens; `Idempotency-Key` required |

| Never allowed | Why |
|---|---|
| `/api/auth/*` | only through `/session/*`: the answer holds the token |
| `/api/me/tokens*` | mints tokens that page scripts could read |
| `/api/checkout/*` | orders go through the chat, with its questions |
| `/api/eval/*`, `/mcp`, `/docs` | not for the web app |

- **The address is built from the matched parts** (ids checked against their pattern), never pasted from the request.
  Redirects are not followed.
- **Origin.** Every request that is not a `GET` needs an `Origin` equal to our configured one and `Sec-Fetch-Site: same-origin`
  where the browser sends it. A missing `Origin` is refused. This also covers `/session/*`.
- **Headers in:** only `Content-Type`, `Accept`, `Idempotency-Key`, `Last-Event-ID`. A client's `Authorization`, `Cookie`,
  `X-Forwarded-*` and `X-Twiggy-*` are dropped. **Out:** `Content-Type`, `Cache-Control`, `Retry-After`, `X-Turn-Id`.
- Bodies up to 16 KB. Answers are `no-store`. Logs hold method, pattern, status and time: no text, no headers.
- A content security policy with a nonce. `CORS_ORIGINS` can stay empty.

### Streams of up to 90 seconds

- The route handler returns the backend's body as it comes, with `Cache-Control: no-store, no-transform` and
  `X-Accel-Buffering: no`. It neither parses nor collects frames.
- `maxDuration = 150`. Vercel allows [300 seconds on the Hobby plan](https://vercel.com/docs/limits), streaming included.
  Region Singapore, next to the backend.
- If the browser leaves, the forwarded request is aborted. The turn goes on: it belongs to the backend, not to the request.
- Proven locally on the production build with `scripts/check-stream.mjs`: 100 seconds open, every event passed on within 6 ms.
  On Vercel (24 December): every event of a turn arrives in its own piece, the first after 0.64 s from Washington. A stream longer
  than two seconds needs a live model and is not proven there yet. If the host cuts it, the Next.js server moves to Railway; the
  code stays the same.

### Events: resume, deduplicate, recover

`fetch` with a reader, not `EventSource`. A connection object owns the retries; the reducer stays pure.

| Situation | What happens |
|---|---|
| `seq` already seen | Dropped. This is the whole deduplication rule |
| `seq` jumps | The reducer sets `gap` and takes nothing more. The client reopens `/events` with `Last-Event-ID` and calls `resume()` |
| Unknown type | Skipped, `seq` counted. `v` other than 1: ask for a reload |
| Connection lost, or no byte (keepalives count) for 25 s | Reconnect after 0.5, 1, 2, 5, then every 10 s, with jitter; at once when the browser is online again |
| The first POST got no answer | The same message again with the **same** `client_message_id`. The backend replays the first turn |
| `stream.replay` | Not shown as a new turn |
| `409 TURN_IN_PROGRESS` | Attach to the running turn, keep the draft |
| `interrupted` | Re-read cart and orders, then show what is known. Never resend a yes |
| Page opened | Conversation detail, stored events and cart, all three at once; then live if a turn runs |
| Conversation opened again | It is shown as it was left, from the memory of this page, with every button asleep until those three have answered. Only newer events are fetched |

Not covered by the backend: a history of hundreds of turns replays every event. Not measured yet.

### Answers belong to a question

- Buttons send `accept.reply` or `decline.reply` with the `prompt_id` of the question they stand next to.
- A typed message carries the `prompt_id` that was on screen **while it was typed**. If Genie asked something new meanwhile,
  nothing is sent; the person is told, and sends again after reading.
- New buttons sleep for half a second, so a double click cannot answer two questions.
- After a reconnect there is no Yes until the missed events have arrived. An expired price removes it on the second.
- The confirmation id never reaches the browser. The server decides; these rules only prevent mistakes.

### Cart

- Truth is the server's cart. The higher `version` wins, from the stream or from an answer.
- One change at a time. Each has an `Idempotency-Key`, kept through retries, and `expected_version`. On a version conflict:
  re-read, show the new cart, do not repeat the change by itself.
- The number pressed for shows at once, paler, and further presses count from it; the last one is sent when the change before it is
  through. Price and total stay the server's, paler too until it answers, and ordering waits for the final number.
- A change by button voids the order on screen at once (`applyCart`); "Review order" asks Genie for a fresh one.
- While Genie is working, the buttons wait: both write the same cart.
- Undo after removing is a new add with a new key, not a rollback. It can fail, and then says so.

### Data and states

Profile, conversations, orders and addresses live in one store (`lib/live/store.ts`); a query library would have been a second
one. The chat and the cart live in the reducer. Other tabs re-read when something changes, and when they become visible.

Built: loading, working, slow, offline, backend gone, missed events, cut off, failed, expired, session ended, nothing there yet,
page not found.

## What is done, and what is not

| Connected to the backend | Not built or not proven |
|---|---|
| Sign-up, log-in, log-out, restored and ended sessions | Password reset, changing the email address (no backend for either) |
| Chat with streaming, resume, history, deleting a conversation | Behaviour with a live model: tested only with the scripted one |
| Start page rows, cart, limits, checkout, both approvals | **Known fault:** a cart filled from the start page can't be reviewed as the first thing in a new chat ([audit](phase-5b-requirements-audit.md)) |
| Orders, cancelling; each step of an order in the bar, the chat and a message, asked for when the server said it comes (7C) | A stream for orders: [why not](../ARCHITECTURE.md#an-order-on-its-way) |
| "Your usual", "Order again", new dishes in the same direction (7C) | |
| Diet, allergens, budget, addresses, restrictions said in chats | A real phone, VoiceOver, TalkBack |
| | Restaurants, menus and filters as pages: [phase-5b-requirements-audit.md](phase-5b-requirements-audit.md) |
| | Voice, group orders (bonus) |

Live since 24 December ([deployment-plan.md](deployment-plan.md)). Still open: a long stream and the whole journey with a live model.
How fast it is and why: [frontend-performance.md](frontend-performance.md).

## Versions

Next.js 16.5.3, React 19.3.1, TypeScript 6.0.3 (typescript-eslint does not support 7 yet), Tailwind CSS 4.3.5, ESLint 9.39.5,
Radix 1.9.1, Lucide 1.96.0, Playwright 1.66.1, axe 4.14.1. All pinned. Scripts run through
`scripts/with-node.sh`, because npm would otherwise prefer a stray `node` from a parent folder.
