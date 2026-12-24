# Phase 5A design review: resolved and outstanding

The review of 23 December 2026 rendered eight recorded backend conversations and found the problems below. State after
Phase 5A.1; the look has changed since (see "Phase 5A.2" below), the behaviour in the P0 and P1 tables has not. "Test" means an automated check would fail if it came back.

## P0

| Finding | Now | Check |
|---|---|---|
| A cancelled order showed every step as done | Only steps the server marks as reached, then "Cancelled" | Test |
| "Maybe" or a question made the Yes disappear | The waiting order is its own state; its Yes moves to the new question | Test, recorded streams |
| Substitutes looked like the answer | The reason first, in an attention box; then "Instead, you could have" with outlined buttons | Test |
| A restaurant's warning note was hidden behind option cards | Always shown in full, once per conversation | Seen on screen |
| The ticket overflowed between 1024 and 1300 px | One ticket in a column of its own | Test at seven sizes, also against the ticket's own margin |

## P1

| Finding | Now | Check |
|---|---|---|
| Checkout said everything several times | One ticket. No cart next to it, passed checks folded, replies lose what the ticket repeats | Test for replies |
| A voided approval could come back | A void order is never revived; only a new preview starts one | Test |
| Yes was not bound to the question on screen | Every Yes carries the id of its question; typed drafts too | Test |
| Green shield on "no match" and "not a clear yes" | Green only for protections and finished steps | Test |
| Allergen warning was 13 px grey | 16 px, full contrast, own heading, in view with the Yes | Test at seven sizes |
| No undo after removing the last item | Undo until the next message | Test |
| No sign of work between steps | The flame and the current step in words; "this can take a minute" after 12 s | Seen on screen |
| Replies repeated the cards | Only word-for-word repeats go into the fold | Test |
| Misleading badges ("mildest" on a very hot dish) | One reason per card, only if true of one dish | Test |
| Screen readers heard "Genie has answered" | They hear the warning, then the reply | Test of the text, not of a real screen reader |
| Yes was 21 Tab presses away | "Skip to your order", then at most four | Test |
| 160 px for the chat on a phone on its side | Order and message box share a line; ticket in two columns | Test |
| 36 px steppers | 44 px everywhere | Test |
| Order state came from the latest message only | `pending` and `decide()`, both pure | Test |
| Missed events had no effect | The screen says so, blocks the Yes, and continues when they arrive | Test |
| A held price never ran out | The clock ticks; the Yes goes, "Get a new price" comes | Test |
| New content scrolled a reader away | The page stays; "New from Genie" leads down | Test |
| Handwritten samples hid all this | 12 recorded backend streams, plus two written by hand for what cannot be recorded | `fixtures:check` |
| Sample data was in production files | Prototype routes and data are not built for production | `build:check` |

Found and fixed while doing this: a reply cut off *while an order was being placed* claimed that nothing had been ordered; a
failed first search stayed on screen after the dish was added anyway; on low windows the Yes was visible without the
allergen notice.

## Phase 5A.2: the redesign

The team rejected the look of 5A.1. What was wrong, and what replaced it:

| Rejected | Now |
|---|---|
| Narrow condensed type | Figtree for reading, Rozha One for titles |
| Cream paper receipt | One order panel in the colours of the app, with pictures and stages |
| Drawn plates mixed with photos | 46 real photos, drawings removed |
| Conversation squeezed beside a gap | Up to 896 px, chat and panel touch |
| Conversation read like a log: headline, rule, headline | Bubbles for the person, plain text for Genie, older exchanges shrink |
| Tracking in a small panel | A page of its own that opens after placing; order history |
| Four examples as a plain list, large photo under the message box | One composition: greeting, message box, examples, photo; then cuisines and two rows of dishes |
| Many controls led nowhere | An interactive demo from request to delivery: [phase-5a-interaction-audit.md](phase-5a-interaction-audit.md) |
| Developer toolbar over every screen | Gone; the stills are behind the account menu |

## Outstanding

| What | Why, and when |
|---|---|
| Nothing is connected to the backend | 5B |
| Not tried with a real screen reader or on a real phone, nor with its real on-screen keyboard | 5B. Automated checks find only part of the problems |
| Four photos are right but weak | [photo-requirements.md](photo-requirements.md) |
| "Reply 'yes'…" in the newest reply although there are buttons | Genie's own text, kept word for word. Older replies drop it |
| "checkout" appears as the person's message after "Review order" | It is the message the backend stores |
| On 1024 × 768 with the cart open, options stand below each other and scroll | Three across would be too narrow to read |
| No control deletes a past conversation | The API can do it; 5B |
| Per-client log-in limits behind our own server | Solved in 5B with a signed address, see [frontend-plan.md](frontend-plan.md) |
