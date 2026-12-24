# Interaction audit

Every control a person can see. State of 23 December 2026, after Phase 5B.

**In the app every control marked "Simulated" below is now real**, answered by the backend request in the last column, and
tested in `frontend/tests/live`. "Simulated" describes the prototype (`npm run prototype`), which is kept for visual comparison.
"Before" is the version of Phase 5A.1.

The two controls marked "Later" work in the app: **Log out** ends the session at the backend, and **addresses** can be added,
changed, made the default and deleted in the preferences. New since then:

| Control | What it does | Request |
|---|---|---|
| Sign-up and log-in | Start a session; the token stays in an HttpOnly cookie | `POST /session/signup`, `/session/login` |
| Delete a conversation | Asks first. Restrictions said in it stay | `DELETE /api/conversations/{id}` |
| Remove, next to a limit in the cart | Takes back one limit that was said, only that one | `DELETE /api/cart/constraints?limit=…` |
| Show older orders | Next page of the list | `GET /api/orders?cursor=…` |

## Navigation and account

| Control | What it should do | Before | Prototype | Request in the app |
|---|---|---|---|---|
| New conversation (sidebar, rail, drawer, phone header) | Start page, message box focused; the old conversation stays in the history | Jumped to a prepared screen | Works | |
| Past conversation | Opens it with its messages and the cart as it is now | Dead | Simulated | `GET /api/conversations/{id}` and `…/events` |
| "Waiting for your yes" in the history | Shows that an order was left waiting; opening it shows the question again | Shown, dead | Simulated | same |
| Orders | List of all orders, newest first | Dead | Simulated | `GET /api/orders` |
| Preferences | Diet, allergens, budget | Dead | Simulated | `GET /api/me` |
| Collapse and expand the sidebar | 240 px or a rail of icons | Only from 1280 px | Works | |
| Open the menu (small screens) | Drawer; closes after a choice, gives the focus back | Worked | Works | |
| Account menu | Opens a menu | Dead | Works | |
| Account: Diet, allergies and budget | Opens the preferences | Missing | Works | |
| Account: Log out | Ends the session | Missing | **Later**, disabled: "Comes with sign-in" | `POST /session/logout` |
| Account: Start the demo again; All prototype screens | Prototype only. The only way to the stills | A toolbar over every screen | Works, not in production | removed |
| Order pill in the header ("Cooking, around 8:07 pm") | Opens the order that is on its way | Missing | Simulated | order status |
| Cart pill in the header | Brings back a hidden order, or the cart from another page | Missing | Works | |

## Start page

| Control | What it should do | Before | Prototype | Request in the app |
|---|---|---|---|---|
| Message box | Sends; Enter sends, Shift+Enter starts a line | Went to the next prepared screen, whatever was typed | Simulated | `POST /api/conversations/{id}/messages` |
| Example requests | Send exactly that text. They follow the time of day, diet and budget | Same screen for all four | Simulated | same |
| Delivery address, diet, budget | Open the preferences | A small "Change" link, dead | Works | |
| Cuisine circles | Ask for that cuisine | Missing | Simulated | `POST /api/conversations/{id}/messages` |
| Dish tile | Opens the dish: picture, price, allergens, amount | Dead | Works | |
| Plus on a tile | Puts one in the cart; asks first if that would replace a cart from another restaurant | Dead | Simulated | `POST /api/cart/items` |
| Ask Genie for more | Sends the matching request | Missing | Simulated | `POST /api/conversations/{id}/messages` |
| Photo credits | List with authors, licences, sources and the way back | Not linked | Works | |

## Conversation

| Control | What it should do | Before | Prototype | Request in the app |
|---|---|---|---|---|
| Message box | As above. Waits while Genie works or offline; writing goes on. A text written under an older question is held back once | Prepared answers | Simulated; the holding back works | `POST /api/conversations/{id}/messages` with `in_reply_to` |
| Add to cart, Switch to this | Chooses this option; another restaurant is asked about first | Next prepared screen | Simulated | same |
| Name of a dish on a card | Opens its details | Missing | Works | |
| Choose instead | Takes a substitute, never by itself | Prepared | Simulated | same |
| Something cheaper, Less spicy, Something faster | New search with that change | Same screen for all | Simulated | same |
| "Searched restaurants" (what Genie did) | Opens steps, notes and the full reply | Worked | Works | |
| Yes-or-no questions ("Leave it out", "Add it anyway"; "Keep my cart", "Replace my cart") | Answer that question only; the button says what happens | "No", "Yes" | Simulated | same |
| Send it again; Track my order | After a failed or cut-off reply | Prepared | Simulated | same |
| New from Genie | Leads down to what came while reading further up | Worked | Works | |
| Follow order, View order | Opens the order | Missing | Works | |

## Cart, checkout, approvals

| Control | What it should do | Before | Prototype | Request in the app |
|---|---|---|---|---|
| One more, one less, remove | Changes the cart; the order that was shown stops counting, and the panel says so | Worked, local sums | Simulated | `PATCH`, `DELETE /api/cart/items/{ref}` |
| Undo | Adds the removed dish again | Worked | Simulated | `POST /api/cart/items` |
| Review order | Asks for a new price and summary | Prepared | Simulated | "checkout" in the chat |
| Edit items, Back to the order | To the cart and back; without a change the question still stands | Worked | Works | |
| Confirm these items | First yes when an approval is still to come. Places nothing, and says so | Said **"Yes, place it"** | Simulated | reply with `prompt_id` |
| Approve and continue | A yes to one amount when another approval follows | Said "Yes, approve" | Simulated | same |
| Place order; Approve and place order | The last yes. Only this one places the order | Prepared | Simulated | same |
| Not now | Keeps the cart, orders nothing | "No", prepared | Simulated | same |
| Get a new price | After ten minutes | Worked | Simulated | "checkout" in the chat |
| "5 checks passed" | Lists the checks | Worked | Works | |
| Hide the order (×) | Hides the panel until something in it changes | Missing | Works | |
| Order bar on small screens | Opens the sheet; names the step it opens | Worked | Works | |

## Orders and tracking

| Control | What it should do | Before | Prototype | Request in the app |
|---|---|---|---|---|
| An order in the list | Opens it | Missing | Simulated | `GET /api/orders/{id}` |
| Order page after placing | Opens by itself: state, estimate, steps, items, address | A small panel | Simulated; time runs faster in the demo, and the page says so | order status, asked again at `next_update_at` |
| Cancel order, Keep it, Cancel order | Two steps. Offered only while the kitchen has not started | Prepared | Simulated | `POST /api/orders/{id}/cancel` |
| Back to the conversation, All orders | Back to where the order came from | Missing | Works | |
| Order something else | New conversation | Missing | Works | |

## Preferences

| Control | What it should do | Before | Prototype | Request in the app |
|---|---|---|---|---|
| Diet, allergens, budget (field and shortcuts) | Change the form | Page missing | Works | |
| Save preferences | Saves; later searches keep to them, the cart is checked again | Page missing | Simulated | `PATCH /api/me/profile` |
| Stop avoiding … | Releases one thing that was said in a chat. Only here, never in the chat | Page missing | Simulated | `DELETE /api/chat/restrictions` |
| Address | Shown; "Changing the address comes with sign-in" | Page missing | **Later**, plain text, no button | `/api/me/addresses` |

## Found and fixed in this audit

1. The first yes said "place it" although the order still needed an approval.
2. The status line said "Placing your order" after that first yes. It now says "Checking your yes".
3. A message sent in the moment a reply ended was lost (demo only).
4. On a tablet, the start page did not show a cart that already held something.
5. A closed dish window did not give the focus back to the dish.
6. A sheet that was open when an order was placed could open again by itself with the next cart.
7. Choosing "Add to cart" was cut off at 13-inch size when Genie also reported a new allergy.

## The stills

On the stills (`/prototype/checkout` and the others listed at `/prototype/screens`) the same components show one recorded moment. Hiding, editing, opening and changing amounts work there;
anything that would need the next event answers "This screen is a still. The interactive demo can do this."
