# Phase 7B: a calmer app, and limits that end with the order

26 December 2026. For the two of us. **Local work only:** nothing is pushed or deployed. The backend, MCP server and Postgres were real, the
language model was scripted. "Before" is commit `a6a0c16`, "now" is this phase; both as production builds on the same Mac.

## Limits end with the order

A delivery time or spice limit said in the chat now ends when an order is placed, as the spending limit already did. All three are cleared in
the same database transaction that creates the order.

| What happens | The three limits |
|---|---|
| The order is placed: by Genie, by button, by another agent over MCP | end |
| The same confirmation id is sent again | the same order is returned; limits set since then stay |
| An approval is still open, the preview is out of date, the order fails | stay |
| The order is cancelled | do not come back |

Diet, allergies and the usual budget are never touched. No migration, and no new field or tool. The **descriptions** of some MCP tools now say
when limits end; their names, inputs and outputs are the same.

## What was wrong, and what it does now

| | Before | Now |
|---|---|---|
| Log-in or sign-up sent before the page was ready | The form came back empty and nothing had been sent | It is sent once, as soon as the page is ready, with everything typed and chosen. The button shows that it works |
| After an order | "Thanks" and "something for dinner" both jumped to the order page | The page opens once. Later messages stay in the chat; the order is one press away |
| A cart that arrives late on the start page | The page moved: 0.527 at 1440 px, 0.928 at 1024 px | 0.000. The cart waits behind its button until somebody opens it |
| The session ends while a message is on its way | The message could be lost | It is back in the box after the next log-in of the same account. 0 of 12 lost |
| "Nothing matches pizza" | A yellow warning box | A normal reply. Yellow is left for diet, allergies, approvals and errors |
| The model doesn't answer | "The language model is unavailable", and the message had to be typed again | Plainer words and a "Send it again" button |
| A question under dishes just shown | The dishes lost their buttons | They keep them |
| "Approve and place order" on a 360 px phone | Pushed "Not now" out of its place | Both fit |
| An unknown address, or a page that fails | The framework's own page | Our own, with a way back |
| An allergy typed under "Something else" but not added | Ignored without a word | Counts when the form is sent |

A draft is kept in the browser tab under the account it belongs to. Logging out deletes it, and another account never sees it.

## Measured

Medians of five loads, before / now.

| | Desktop | Phone (slow network, slow processor) |
|---|---|---|
| First paint, empty cache | 192 / 188 ms | 504 / 504 ms |
| Largest paint, empty cache | 220 / 212 ms | 516 / 516 ms |
| Buttons work, empty cache | 361 / 393 ms | 1,126 / **1,228 ms** |
| Buttons work, full cache | not compared | 430 / 453 ms |
| Slowest reaction to a press (INP) | 64 / 80 ms | 56 / 56 ms |
| Layout shift over a whole order | 0 / 0 | 0.004 / 0.004 |

The scripts grew from 226.7 to 231.6 KB. That is why buttons work 0.1 s later on a slow phone at the first visit; a press on "Log in" in that time
is no longer lost.

Layout shift when the cart's answer takes 2.3 s:

| | 1440 px | 1024 px | 390 px |
|---|---|---|---|
| Start page | 0.527 → 0.000 | 0.928 → 0.000 | 0.014 → 0.014 |
| An open conversation | 0.075 → 0.001 | 0.085 → 0.002 | not measured |

In 30 ordinary loads it was 0.000 each time.

## Checked

| What | Result |
|---|---|
| Whole backend suite, real local Postgres and MCP server | 2,469 of 2,469 passed |
| Web app: unit tests, types, lint, production build without sample data | 107 of 107 passed, all clean |
| Browser tests on the real backend, sizes 360 to 1440 px, with accessibility checks | 115 passed, 0 failed, 10 skipped: cases written for the other screen size |
| Browser tests of the prototype, nine sizes | 311 passed, 0 failed, 157 skipped for the same reason; 21 repeated after the last change to its sample data |
| A reply that takes 100 seconds | every event within 6 ms |
| 35 steps through the app: Chromium at six sizes, Firefox and WebKit at 390 and 1440 px | no sideways scrolling, no unexpected error |
| Scripted evaluations | the 40 intents 40/40, our 15 scenarios 15/15, conversations the same as in 7A.4. **This says nothing about a real model** |
| Secret scan, all commits | clean |

The browser tests read the orders and carts from the database: no second order, no order without a yes, no cart change nobody asked for, nobody
sees another account's data. No assertion was loosened. Some expect the new, plainer sentences.

## Not known, or left as it is

- **Real people and a real model.** Neither has used this version. The model was scripted throughout.
- **Real phones**, their on-screen keyboards and the real Safari. WebKit from Playwright is close to Safari, not the same.
- On a phone the page still moves by 0.014 when the cart comes late: the bar at the bottom appears then.
- In Preferences, "Save" stays grey while the only change is an allergy typed but not added. "Add" is beside it.
- A draft lives in one browser tab. Closing the tab deletes it.
- An approval proves that the approval step was passed, not that a human agreed. That is as before.

## For the deployment

The web app and the backend changed, so both have to go out. A push to `main` deploys the web app at once, and Railway only after a click, so for
a while the new web app talks to the old backend. **That state was tried**, with the backend of `42e618e` on its own local database: 77 browser
tests passed and 2 failed, both only because the old backend still uses the old sentence about the language model. The other way round (old web
app, new backend) was used for the measurements above, not tested in full.
