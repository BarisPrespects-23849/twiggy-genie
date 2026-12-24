# Sharing the model quota fairly: a proposal

24 December 2026. For the two of us. **Not built.** It needs a decision, because it can refuse a judge something.

## In short

- Today **one account can use up everybody's model requests for the day in about an hour.** Nothing but the providers' own limits stops it.
- I propose a ceiling of 150 model requests per person and day, and a reserve: the last 300 of the day are only for people who have used fewer
  than 30. Normal use never meets either.
- It touches only new free-text requests to Genie. Log-in, the buttons, the cart, checkout, orders, "yes", "2", "make it two" and the whole MCP server need no
  model and go on, also when nothing is left.
- The graders' tests connect their own agent to `/mcp`. They use none of our quota, so this can't cost a point there.

## What there is now

| Limit | Value | Where | Survives a restart |
|---|---|---|---|
| Messages per person | 20 a minute, no limit per day | `CHAT_MESSAGES_PER_MINUTE` | no |
| Model requests per message | at most 4 | `Genie.max_model_calls` | not needed |
| Gemini 3.5 Flash-Lite | 15 a minute, 500 a day | `Pacer`, before sending | no |
| Gemini 3.1 Flash-Lite | 15 a minute, 500 a day | the same | no |
| Groq GPT-OSS 120B | 10 a minute, 100 a day, 8,000 tokens a minute, 200,000 a day | the same | no |
| The providers' own limits | as in their dashboards | their servers | yes |

- The daily figures are ours from December. Google shows the current ones only in AI Studio.
- **Together about 1,000 requests a day, not 500** as our deployment plan said: when 3.5 is used up, 3.1 takes over with a quota of its own. Groq adds about 76.
- Every request is counted before it is sent, retries and lost races included. The count is kept in memory, for a rolling 24 hours. A deployment starts it
  again at zero; then the providers refuse, and Genie leaves that model out for an hour.
- **Nothing is counted per person.** That is the gap.

**Measured with our own pacer and a simulated clock** (`Pacer`, no network, one person sending 20 messages a minute):

| | Requests | Everything used up after |
|---|---|---|
| Gemini only | 500 + 500 | 56 minutes |
| With Groq | 500 + 76 + 500 | 61 minutes |

**What normal use needs.** In our second live run 130 messages needed 56 requests: 60% of the messages needed no model at all. Somebody who tries
Genie thoroughly with 40 messages uses about 17 to 25.

## The proposal

| Setting | Proposed | Meaning | 0 means |
|---|---|---|---|
| `GENIE_USER_DAILY_REQUESTS` | 150 | the most one account may use in 24 hours | no limit |
| `GENIE_DAILY_REQUESTS` | 1,000 | what we plan to spend a day, all models together | no limit |
| `GENIE_RESERVED_REQUESTS` | 300 | the last part of the day's requests, kept for people who have used little | no reserve |
| `GENIE_RESERVED_SHARE` | 30 | how much "little" is | |

How it works, before a message is read by a model:

1. Has this account used its 150? Then no model.
2. Are fewer than 300 left today, and has this account used 30 or more? Then no model.
3. Otherwise the turn may use what is left for it, at most the 4 requests it may use today. What was really sent is counted afterwards.

- **Where:** one small class beside `Pacer`, asked once per turn. The answer lowers the turn's own limit of 4 requests, which `agent.py` already checks before every request. An account runs one turn at a time (the database makes
  sure), so it can't overtake its own count. Different accounts together can exceed the plan by a few requests; the providers' limits still hold.
- **What the person sees:** "You've used today's messages that need the language model; there are more at 14:20. Your cart is saved: the buttons, 'yes', 'checkout' and
  'track my order' still work." Not an error, and no provider's name. In the events it is the existing check `MODEL_UNAVAILABLE`, so the chat contract
  stays as it is.
- **A waiting order:** exactly as today when no model answers. The unread message sets the open question aside, and "checkout" shows it again. Nothing is ever placed on an unread message.
- **Where it is counted:** in memory, like all our other limits, because there is one process. That needs **no migration**. The price: a deployment or a crash
  gives everybody a new allowance. A table would survive that, but means a second migration and new grants just before going live. Not worth it.
- **Log:** one line a day per limit reached, with counts and without names.

## What it means for the judging

| Who | Needs | Effect |
|---|---|---|
| Hidden tests on `/mcp` | 0 of our requests | none |
| A judge with an own account | 17 to 25 for 40 messages | none; about 350 such messages a day |
| Several judges on one of our three test logins | they share 150 | about six thorough sessions a day on each login. After that Genie refuses new free text there; the README should then point to the sign-up |
| The walkthrough | about 50 with rehearsal | none, with an own account |
| Somebody who wants to use it all up | 150 per account, then 30 | about 15 accounts are needed instead of one |

**Where a limit would hurt.** A small one, such as the 60 I suggested before, would stop the third judge on a shared login. That is the case to avoid, and why I
now propose 150 with a reserve instead.

**What it can't do.** Sign-up is free, so somebody can make more accounts. The reserve slows that down: near the end each new account gets 30. A limit on sign-ups
per address and day would help more, but could shut out judges who share an office connection. I would leave it out, look at the use once a day, and act if
it happens.

## Check of "everything else goes on"

Already covered by tests that run with every model failing or used up: `test_every_model_down_degrades_and_keeps_the_cart`,
`test_all_providers_down_keeps_everything_and_simple_steps_work`, `test_both_models_down_degrades_but_deterministic_turns_work`,
`test_the_fallback_is_not_waited_for_when_its_quota_is_used_up`. Log-in, the cart, orders and `/mcp` never call a model: only the chat's own route
imports anything from Genie.

## Work

About 80 lines and a dozen tests (both limits, the reserve, a 24-hour window on a simulated clock, a yes and the MCP tools with nothing left, both languages). No contract,
database or web app change. All four settings can be changed on Railway without new code, and all at 0 is today's behaviour.

**Decision needed:** build it with these numbers, with others, or leave it out and look at the use every day.
