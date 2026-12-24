# How fast the web app is, and why

24 December 2026. For the two of us. What was slow on the live site, what we changed, what is measured and what is still a guess.
**Nothing here is live yet**: it counts from the next deployment.

## In short

- Lighthouse gave the old app 99 to 100 already. It did not see what a person felt, because it loads one page once, from a fast server next door.
- The slowness had four causes: pictures converted while somebody waits, a start page that asked for its content only after its
  scripts had run, two to five round trips after every tap, and a web server in Washington that has to ask a backend in Singapore.
- The first three are fixed in the code. The fourth was changed in the Vercel dashboard and needs a deployment.

## How it was measured

- **Before** is commit `851e782`, **after** is the working tree of 24 December. Both are production builds on the same Mac, against the same local
  backend and database, one after the other or in turns. No model was called.
- **Phone**: 390 × 844, 4 Mbit/s, 150 ms, processor slowed down 4 times. **Desktop**: 1440 × 900, 20 Mbit/s, 60 ms.
- Page loads are medians of 3 to 7 runs, with an empty and with a full browser cache. Interactions were run once per build and form, on a warm app.
- The live site was only read: public pages and pictures, no account.

## Targets

| | Target | Before | After |
|---|---|---|---|
| Lighthouse performance, phone: log-in, sign-up, start page | 90+ | 100, 100, 99 | 100, 100, 100 |
| Lighthouse performance, desktop | 90+ | 100, 100, 100 | 100, 100, 100 |
| Largest paint (LCP), slowest page | under 2.5 s | 1.36 s | 1.51 s |
| Layout shift (CLS), worst page | under 0.1 | 0.063 | 0 |
| Slowest reaction to a tap (INP) | under 200 ms | 96 ms | 80 ms |
| Scrolling | smooth | 60 a second | 60 a second |

All of it local. Accessibility and best practices are 100 before and after. The LCP of the start page is 0.15 s **later** in Lighthouse's phone
calculation; in our own throttled browser it is the same (748 ms both).

## Measured, start page

| | Before | After |
|---|---|---|
| Phone, empty cache: dishes on the screen | 1.87 s | 0.50 s |
| Phone, empty cache: buttons work | 1.87 s | 1.32 s |
| Phone, empty cache: first paint | 0.48 s | 0.54 s |
| Desktop, empty cache: dishes on the screen | 0.54 s | 0.18 s |
| Desktop, empty cache: buttons work | 0.54 s | 0.38 s |
| Phone, full cache: page complete | 1.17 s | about 0.4 s |
| Requests to the API from the browser | 6 (82 KB) | 0 (3 KB more in the page) |
| Scripts | 278 KB | 230 KB |
| Pictures, phone / desktop | 377 / 399 KB | 250 / 318 KB |
| Phone, log-in page | 133 KB picture nobody sees | not loaded |

The first paint is 60 ms later, because the server now waits for the content. That is the price of the other lines.

## Measured, interactions

| | Phone before | after | Desktop before | after |
|---|---|---|---|---|
| Open a long conversation | 655 ms | 321 | 264 | 131 |
| Switch to another one | 599 | 255 | 281 | 131 |
| Go back to one seen before | 633 | 64 | 281 | 47 |
| One more, one less: the number changes | 184 | 32 | 97 | 31 |
| Open the cart | 49 | 36 | | |
| Requests for a cart change | 5 | 1 | 5 | 1 |
| Requests for a switch | 7 | 3 | 7 | 3 |
| Work per second while nothing happens | 7.9 ms | 0.3 | 8.0 | 0.5 |

The new number is what was pressed. **Price, total and the order button still wait for the server.** A conversation shown from memory has no
working buttons until the server has confirmed it.

## What changed, and what each part does

| Change | Why |
|---|---|
| 47 photos made ready in 4 sizes (`npm run pictures`), named by what is in the files, kept by browsers for a year | Live, the first request for a size took 0.46 to 0.76 s to convert, and Vercel told browsers to ask again every time. Measured against the original photos, the quality is the same (35 to 38 dB, before and after) |
| The server asks for cart, conversations, orders and both dish rows, and draws them into the page | They began only when the scripts had run |
| Independent requests run together; no re-reading of what an answer just said; a tab no longer reacts to its own message | 5 requests for one tap |
| Conversations are remembered while the page is open | Going back loaded everything again |
| The animation library is replaced by CSS | It was a large part of the 48 KB of scripts saved |
| The clock runs every 30 s, and every second only while a price is held or an order is on its way | The page was redrawn every second for nothing |
| Only the heading's font is loaded early | It came late and the greeting broke into lines anew: the whole layout shift. Loading two fonts early cost 75 ms and brought nothing more |
| API answers are compressed, streams are not | A search answer shrinks to a fraction; a stream must arrive piece by piece |

**Private data is never cached publicly.** Pages and `/bff` answer `no-store`; only `/food/` files whose name holds a hash are public.

**Looked at and left alone:** splitting the account pages into their own scripts (our whole app is 74 KB, React and Next.js are 135 KB, so it
would save a few KB and make those pages wait), virtual lists (scrolling is at 60 a second), a service worker, blurred previews (one quiet
colour does it).

## Estimated, not measured live

Locally, the web server and the backend are next to each other. We put a delay between them, 250 ms for Washington and 5 ms for Singapore (desktop, median of 5):

| | Before, Washington | After, Washington | After, Singapore |
|---|---|---|---|
| First paint | 0.34 s | 0.66 s | 0.11 s |
| Dishes on the screen | 1.12 s | 0.66 s | 0.12 s |
| The number changes after "one more" | 298 ms | 13 | 12 |
| The server has confirmed it | 315 ms | 318 | 53 |

**So the region matters.** If the next deployment still ran in Washington, the first paint would come 0.3 s later than today.
The way from the visitor to the web server is not in this table.

## Only a deployment can show

1. That the function runs in Singapore: `x-vercel-id` of `/login` contains `sin1`.
2. A request behind the log-in: 0.55 s today. Expected well below 0.3 s, a guess from 0.13 s directly to the backend.
3. That pictures come with `immutable` and without the half second of conversion.
4. That log-out removes the cookie in a real browser on the real address.
5. Lighthouse and the times above on the real address, on a real phone.

## Many people in the same moment: a weakness of the backend

Found on 24 December, while testing that two people never get each other's page. **It is in the live backend, and this work did not touch it.**

- About 50 requests to `/api` in the same instant stop the whole backend for 30 seconds, for everybody. `/mcp` is not affected by its own calls: 100 at once are fine.
- Why: a request keeps one of 10 database connections while it waits for one of 40 worker threads. When all threads wait for a connection,
  neither side can go on until the wait of 30 seconds ends.
- Whole visits in the same instant until it stops, measured locally: 16 with the old web app, **11 with the new one**, which asks for more at once.
  People who arrive a few tenths of a second apart don't add up.
- Tried on a copy, not in the repository: at most 8 such requests at a time, the others wait in line. Then 200 requests at once took 0.4 s and
  64 visits 2.1 s, without an error. It needs its own review, because long answers and streams must not hold a place, and a Railway deployment.

## What stays slow

- **The first page after a quiet time.** Asked every nine minutes, live `/login` took 1.5 to 1.8 s in 6 of 7 tries, against 0.3 s when warm: Vercel stops an idle function and has to start it again.
  Nothing here changes that. Before the judging, open the page once.
- **Log-in and sign-up.** The first wrong log-in took 2.5 s live, later ones 0.8 s. Checking a password is slow on purpose; the distance and an idle function come on top.
- **Neon asleep.** After a quarter of an hour without visitors the database sleeps, and the first request wakes it.
- A picture that is not found is also remembered for a year, because the rule goes by the name. That matters only if a browser asks in the moment
  between two deployments, or after a rollback; it would then see the photo's colour instead.

## The 30 seconds

On 24 December the first two page loads right after the first deployment hung for 30 seconds. **The cause is unknown.**

- It never came back: more than 100 loads on that day, and 7 probes over an hour after quiet times.
- It was not our backend: `/login` without a cookie does not ask it anything. Sign-up asks for the list of cities, and waits at most 15 seconds.
- The backend can stop for exactly 30 seconds (above), but one visitor asks for far too little at once to cause it, and the log-in page asks for nothing.
- A start of the function takes under 2 seconds, so an ordinary cold start doesn't explain it either.

If it returns: note the time and the `x-vercel-id` of the answer, and look the request up in Vercel's log.
