# Genie chat API: the frontend contract (v1)

For the Next.js app. Everything here is served by the backend at `/api/conversations` and `/api/chat`. The
payload models live in `backend/app/schemas/chat.py`. The OpenAPI page (`/docs`) lists the REST shapes; this
document adds the event stream, which OpenAPI cannot describe. All examples below come from a real run against
the local server with a scripted model.

## Rules for the client

- **Auth**: the signed-in user's **session** token, `Authorization: Bearer <session token>`. MCP, eval and
  Genie tokens are refused (401 or 403). The browser never holds an MCP credential: Genie mints its own for
  each turn, on the server.
- **Streams are `text/event-stream` over `fetch`**, not `EventSource`. `EventSource` cannot send an
  `Authorization` header or a POST body. Use a fetch-based reader, for example `@microsoft/fetch-event-source`,
  and send `Last-Event-ID` yourself when you reconnect.
- **Render from structured data, never by parsing prose.** Each event's `summary` is a one-line caption for a
  trace row; `assistant.message.text` is the reply bubble; the cards come from `data`.
- **Every message needs a fresh `client_message_id`** (8–64 characters, `[A-Za-z0-9_-]`, for example a UUID
  without dashes). Resending the same id with the same text never runs a second turn.
- **Reply ids**: when Genie asks something, the event carries a `prompt_id` (`q_…`). Send it back as
  `in_reply_to` with the answer. Genie runs with strict replies, so a "yes" without the current `prompt_id`
  **never places an order**. Buttons (`accept`, `decline`) tell you exactly what text to send.
- Timestamps are UTC (`…Z`). Amounts are whole rupees.

## What else the web app uses

| For | Endpoints |
|---|---|
| Account | `POST /api/auth/signup`, `/login`, `/logout`. Sign-up and log-in return `{token, token_type, expires_at, user}` |
| Profile | `GET /api/me`, `PATCH /api/me/profile`, `/api/me/addresses…`, `GET /api/cities` |
| Earlier orders | `GET /api/me/for-you`: the usual, the last order and new ideas, each `null` if the orders don't support it. Asked for only if there are orders |
| For this hour | `GET /api/me/right-now`: `{city, part, weather, within, joins, dishes, until}`. `weather` is null if it isn't known; `feels` is the apparent temperature. A row that shows it must link to Open-Meteo |
| Browsing | `POST /api/catalogue/search`, `GET /api/restaurants/{id}/menu` |
| Cart buttons | `GET /api/cart`, `POST /api/cart/items`, `PATCH` and `DELETE /api/cart/items/{ref}`. Send an `Idempotency-Key` with each change |
| Orders | `GET /api/orders`, `GET /api/orders/events` (live tracking, below), `GET /api/orders/{id}` (without a stream, ask again at `next_update_at`), `POST /api/orders/{id}/cancel` |

- **Place orders through the chat**, not `/api/checkout`, so that the user sees one flow for previews and approvals.
- After a change made with a cart button, a waiting order in the chat is no longer valid. Genie notices and shows a new preview.
- **CORS:** the app's origin must be in `CORS_ORIGINS` exactly. Allowed headers: `Authorization`, `Content-Type`, `Idempotency-Key`, `Last-Event-ID`. JavaScript can read `X-Turn-Id`.
- The browser never calls `/mcp`, which refuses browser origins.
- A turn can take up to 90 seconds. Don't set a shorter client timeout, and don't put a buffering proxy in between.

## Live order tracking

`GET /api/orders/events` (session token) streams every step of all the person's orders, whichever way they were placed:

```
id: 1798300539804
event: order.status
data: {"v":1,"type":"order.status","data":{…exactly GET /api/orders/{id}…}}

event: stream.end
data: {"v":1,"type":"stream.end","data":{"reason":"nothing_on_the_way"}}
```

- The orders on their way come first, as they are now; then one event for each step, cancellation or new order. Every event is the whole order, so the newest one is enough and a repeated one changes nothing.
- `reason`: `nothing_on_the_way` (connect again after the next order), `time_limit` (after 4 minutes: connect again at once), `signed_out` (the token no longer counts), `replaced` (more than six streams of this person).
- Send the last `id` as `Last-Event-ID` when you connect again. Orders that ended since then are included.
- A comment every 10 seconds is a sign of life. After 25 silent seconds, connect again and ask at `next_update_at` meanwhile.

## Endpoints

| Method and path | What it does | Success |
|---|---|---|
| `POST /api/conversations` | New conversation. Body `{"title": "optional, ≤80"}` | `201` `ConversationOut` |
| `GET /api/conversations?limit=20&before=<updated_at>` | Most recent first. `next_before` pages | `200` `{conversations, next_before}` |
| `GET /api/conversations/{id}` | Messages (≤200), public state, chat restrictions | `200` `ConversationDetail` |
| `DELETE /api/conversations/{id}` | Deletes it, with any pending confirmation | `204` |
| `POST /api/conversations/{id}/messages` | Sends a message; the response **is** the turn's event stream | `200` SSE, header `X-Turn-Id` |
| `GET /api/conversations/{id}/events?after=<seq>` | Events after `seq` (or `Last-Event-ID`), then live until the running turn ends | `200` SSE |
| `GET /api/chat/restrictions` | Allergens and diet stated in any chat. `this_order`: what is left out for somebody who eats with the person, until they order (since 8A). `DELETE` ends it too, by the same `allergen` | `200` |
| `DELETE /api/chat/restrictions?allergen=…&diet=true&all=true` | Ends the named ones in every conversation and in the cart. Each part is independent; spending, delivery-time and spice limits are never touched. Name at least one (`422 NOTHING_TO_RELEASE`) | `200` `{allergens, diet}` (what remains) |

`ConversationOut`:

```json
{"id": "b0bb44e0-…", "title": "one masala dosa please", "phase": "idle", "awaiting_reply_to": null,
 "turn_count": 2, "last_seq": 25, "running_turn_id": null,
 "created_at": "2026-12-21T18:38:45.929258Z", "updated_at": "2026-12-21T18:38:45.616321Z"}
```

`ConversationDetail` adds `messages` (`[{turn_id, number, role: "user"|"assistant", text, status, prompt_id, at}]`),
`state` (phase, restrictions, diet, limits, options, cart, preview without its id, `pending_question`,
`awaiting_reply_to`, `last_order_id`), `restrictions` and `diet`. To restore a page: load the detail, render
the messages, and if `running_turn_id` is set, open `GET …/events?after=<last_seq you rendered>`.

`awaiting_reply_to` is the question that can be answered **now**. It is null once an answer would no longer count: the cart, the profile or
the address changed since, another conversation ran, or the price expired. The stored events still show the question, so compare its
`prompt_id` with this field before you offer buttons, and read it again while an order waits. "checkout" brings the order back.

### Sending a message

```http
POST /api/conversations/b0bb44e0-…/messages
Authorization: Bearer <session token>
Content-Type: application/json

{"client_message_id": "907891ccc52d4450820847892e1e8e7b", "text": "one masala dosa please", "in_reply_to": null}
```

`text` is 1–1,000 characters. To answer a question, send `in_reply_to` with its `prompt_id`:

```json
{"client_message_id": "65aa8414cab74c0aa7871aaaa419a652", "text": "yes", "in_reply_to": "q_32bGPXvi"}
```

### Errors (JSON, before any stream starts)

The body is `{"error": {"code", "message"}}`.

| Status | Code | Meaning and what to do |
|---|---|---|
| 401 / 403 | | Not signed in, or not a session token |
| 404 | `NOT_FOUND` | Not this user's conversation (other users' ids look the same as missing ones) |
| 409 | `TURN_IN_PROGRESS` | Genie is still answering, in **any** of this user's conversations. Attach to `GET …/events` instead of resending |
| 409 | `IDEMPOTENCY_CONFLICT` | This `client_message_id` was used for different text. Make a new id |
| 409 | `CONVERSATION_FULL` / `CONVERSATION_LIMIT` | 500 turns in a conversation, 100 conversations per user |
| 409 | `TURN_IN_PROGRESS` (restrictions) | Clearing restrictions waits for a running turn |
| 422 | | Validation (empty or long text, a bad id) |
| 429 | `RATE_LIMITED` | Over `CHAT_MESSAGES_PER_MINUTE` (default 20) for this user |
| 503 | `UNAVAILABLE` | Chat is not running (server shutting down) |
| 503 | `SERVER_BUSY` | Too many requests at once; this one waited 10 seconds and did nothing. Send it again after `Retry-After` |

## The event stream

Each frame:

```text
id: 11
event: cart.updated
data: {"v":1,"seq":11,"type":"cart.updated","conversation_id":"…","turn_id":"…","at":"2026-12-21T18:38:46.095531Z","summary":"Added 1 × Masala Dosa (Large).","data":{…}}
```

- `seq` is gapless and increases within a conversation, across turns. It is the SSE `id`. Store the highest
  one you rendered. To resume, send it as `Last-Event-ID` (or `?after=`). Drop any frame whose `seq` you
  already have: that is the whole deduplication rule.
- `v` is the contract version (1). New event types may be added within v1; **ignore types you don't know**.
  A breaking change to a payload means `v: 2`.
- Lines starting with `:` are keepalives (every 10 s). Ignore them.
- One control frame has no `id` and is not stored: `stream.replay`, sent before the recorded events of a
  message you sent twice, so you can tell a replay from a new turn.
- A message's stream ends after its own `turn.completed`. The events stream ends when the running turn
  completes, or immediately once caught up if nothing is running.

Events are written to the database **as they happen** and then pushed to open streams. Nothing is buffered
until the end or replayed as fake progress: a reconnect gets the stored events first, then the live ones.

### Event types

| `type` | `data` model | Render as |
|---|---|---|
| `message.received` | `{client_message_id, text, in_reply_to}` | The user's bubble (confirmed) |
| `turn.started` | `{turn}` | Typing indicator |
| `agent.activity` | `{kind: progress\|safety\|notice, check, details}` | Trace row. `safety` (allergen kept, pre-approval ignored, rollback) is shown visibly, never hidden |
| `tool.started` | `{call_id, tool, label, args, origin}` | Tool chip, spinning. `args` are redacted (`confirmation_id: "[hidden]"`) |
| `tool.completed` | `{call_id, tool, ok, code, uncertain, duration_ms}` | The same chip (paired by `call_id`, numbered from 1 per turn), done or failed |
| `results.restaurants` | `RestaurantResults` | Restaurant cards with dish cards; `no_match` shows the diagnosis and the closest safe dishes |
| `results.dishes` | `MenuResults` | One restaurant's safe menu; `hidden_for_safety` counts what was filtered |
| `results.comparison` | `ComparisonResult` | Numbered options to choose from, with `cheapest`, `fastest` and `mildest` badges |
| `clarification.requested` | `{question, kind, prompt_id}` | Highlights that Genie is asking, not acting. `kind: "raise_limit"`: a plain yes with this `prompt_id` raises the user's spending limit; nothing else in the chat can |
| `cart.updated` | `CartSnapshot` | The live cart panel (animate the change). `problems` on a line block checkout. It also comes when Genie only read the cart, because it had changed outside this conversation: not every one means that something was added. `eta_minutes` is null for a restaurant in another city |
| `checkout.preview` | `CheckoutSummary` | Order summary card. It never carries the confirmation id |
| `confirmation.requested` | `ConfirmationAction` | Yes / No buttons |
| `approval.requested` | `ApprovalRequest` | One spending gate (`step` of `of`), with the server's own question |
| `order.placed` | `OrderTimeline` (`source: placed`) | Order card with a timeline |
| `order.status` | `OrderTimeline` (`source: track\|cancel`) | Update the timeline |
| `assistant.message` | `{text, prompt_id, source?}` | The reply bubble. `source: "open-meteo"`: the text quotes their weather data, so show a link to them beside it |
| `error` | `{code, message, recoverable}` | Inline error; `recoverable: true` means the user can simply try again |
| `turn.completed` | `{status: completed\|failed\|interrupted, phase, prompt_id}` | End of the turn. Keep `prompt_id` for the next `in_reply_to` |

Model trouble (overload, timeouts, a refusal) arrives as an `agent.activity` notice with
`check: "MODEL_UNAVAILABLE"`, not as an `error`: Genie degrades and the turn still completes. The notice
never names the model or the reason. It can also appear in a turn that then succeeds with another model, so
show it only as a trace row.

**Daily limits.** The same notice comes when the person, or everybody, has used up the day's model requests. The
reply then names the limit and when it ends, and says what still works. There is no other event or status code for
it ([model-budget.md](model-budget.md)).

**Waiting.** While Genie waits for a model, it sends `agent.activity` with `kind: "progress"` and
`details: {"stage": "waiting"}` every 5 seconds. These are real: a turn that isn't waiting sends none.

**An unread message drops a waiting order.** If no model could read a message while an order was waiting
for a yes, the message may have been a change. The order is then no longer waiting: `turn.completed` has no
`prompt_id`, so disable the Yes button. The cart is kept, and "checkout" shows the order again.

**`clarification.requested` with `kind: "unknown_allergy"`:** the user had a reaction to something nobody
could name. A yes adds exactly the dish in the question. Show the warning in full.

### A complete order, as streamed

Turn 1 ("one masala dosa please"), `data` only, abridged:

```jsonc
// 1 message.received
{"text": "one masala dosa please", "in_reply_to": null, "client_message_id": "9078…"}
// 2 turn.started
{"turn": 1}
// 3 tool.started   (4: tool.completed {"call_id":1,"tool":"get_profile","ok":true,"duration_ms":10})
{"call_id": 1, "tool": "get_profile", "label": "Reading your profile.", "args": {}, "origin": "planner"}
// 5 agent.activity
{"kind": "progress", "check": null, "details": {"stage": "understanding"}}
// 6 tool.started   (7: tool.completed, 25 ms)
{"call_id": 2, "tool": "search_restaurants", "label": "Searching for masala dosa.",
 "args": {"limit": 5, "query": "masala dosa"}, "origin": "planner"}
// 8 results.restaurants
{"query": "masala dosa", "total_matches": 15, "restaurants": [
  {"restaurant_id": "R085", "name": "Sweet Corner 85", "cuisine": "South Indian", "rating": 4.6,
   "accepting_orders": true, "matching_dishes": 8, "note": null, "dishes": [
     {"dish_id": "D2118", "name": "Masala Dosa (Large)", "price": 272, "veg_type": "veg", "spice": 2,
      "rating": 4.8, "eta_minutes": 20, "allergens": [], "receipt": ["veg"]}]}]}
// 9 tool.started add_to_cart {"dish_id": "D2118", "quantity": 1}   (10: tool.completed)
// 11 cart.updated
{"cart_version": 1, "restaurant_id": "R085", "restaurant_name": "Sweet Corner 85",
 "items": [{"dish_id": "D2118", "name": "Masala Dosa (Large)", "quantity": 1, "unit_price": 272,
            "line_total": 272, "veg_type": "veg", "spice": 2, "allergens": [], "problems": []}],
 "total": 272, "eta_minutes": 20, "limits": null, "ready_for_checkout": true, "blocking": [],
 "approvals_needed": [], "last_action": "…"}
// 12 tool.started preview_order {}   (13: tool.completed)
// 14 checkout.preview
{"restaurant_id": "R085", "restaurant_name": "Sweet Corner 85",
 "items": [{"dish_id": "D2118", "name": "Masala Dosa (Large)", "quantity": 1, "unit_price": 272, "line_total": 272}],
 "total": 272, "eta_minutes": 20, "deliver_to": "Home: 1 Test Road, Bengaluru", "expires_in_seconds": 600,
 "checks": {"diet": "ok", "delivery_area": "ok", …}, "approvals_required": [], "allergen_notice": "…"}
// 15 confirmation.requested
{"prompt_id": "q_32bGPXvi", "action": "place_order", "total": 272, "held": false,
 "accept": {"label": "Yes, place it", "reply": "yes"}, "decline": {"label": "No", "reply": "no"}}
// 16 assistant.message
{"text": "Added to your cart from Sweet Corner 85: 1 × Masala Dosa (Large) (₹272). Total ₹272, about 20 min, delivered to Home: 1 Test Road, Bengaluru. Reply 'yes' to place this order, or tell me what to change.",
 "prompt_id": "q_32bGPXvi"}
// 17 turn.completed
{"status": "completed", "phase": "awaiting_confirmation", "prompt_id": "q_32bGPXvi"}
```

Turn 2 ("yes", `in_reply_to: "q_32bGPXvi"`):

```jsonc
// 18 message.received, 19 turn.started
// 20 agent.activity
{"kind": "safety", "check": "consent", "details": {}}
// 21 tool.started
{"call_id": 1, "tool": "place_order", "label": "Placing your order.",
 "args": {"confirmation_id": "[hidden]"}, "origin": "consent"}
// 22 tool.completed (30 ms)
// 23 order.placed
{"source": "placed", "order_id": "c361e891-…", "status": "PLACED", "cancellable": true,
 "restaurant_name": "Sweet Corner 85", "total": 272,
 "placed_at": "2026-12-21T18:38:45.616321Z", "estimated_delivery_at": "2026-12-21T18:58:45.616321Z",
 "steps": [{"status": "PLACED", "reached": true, "at": "2026-12-21T18:38:45.616321Z"},
           {"status": "ACCEPTED", "reached": false, "at": null}, …]}
// 24 assistant.message
{"text": "Order placed with Sweet Corner 85: total ₹272. Estimated delivery around 00:28 IST. Say 'track my order' any time.", "prompt_id": null}
// 25 turn.completed
{"status": "completed", "phase": "idle", "prompt_id": null}
```

The same message sent again (same `client_message_id`) returns, before the recorded events:

```text
event: stream.replay
data: {"v":1,"type":"stream.replay","data":{"reason":"duplicate_message","turn_id":"5d098406-…"}}
```

## Recovery recipes

| Situation | What the client does | What the server guarantees |
|---|---|---|
| The tab lost its connection mid-turn | `GET …/events` with `Last-Event-ID: <last seq>` | The turn kept running; you get the missed events, then live ones, with no gap or repeat |
| The user pressed send twice, or a retry fired | Nothing special | Same id and text → the first turn's events, with `stream.replay`; never a second add or order |
| Page reload | `GET …/{id}`, then `…/events?after=<last_seq>` if `running_turn_id` is set | The preview is shown from saved state; its secret stays server-side |
| `409 TURN_IN_PROGRESS` | Attach to the running conversation's events, then send | One running turn per user, across all conversations and devices |
| Two devices both say "yes" | Nothing special | One order: one turn runs, the other gets 409 or its yes finds nothing pending |
| Switching conversations | Nothing special | A yes in another conversation cannot approve this one's order. The next turn here re-reads the cart and asks again |
| The server restarted mid-turn | Reload | The turn ends as `interrupted` (lease, ≤150 s). The next turn re-reads the cart and never trusts the old preview. An add that was in flight is read back, never resent |
| `error` with `recoverable: true` | Show it and let the user retry | State is saved, apart from an interrupted turn, which keeps the state from before it |
