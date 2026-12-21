# Genie Phase 4C.1: transcript review (2026-12-21)

**What these are.** Transcripts printed by the test suite (`GENIE_SHOW=1 uv run pytest -s tests/test_genie_agent.py tests/test_genie_hardening.py`).
- Every tool call went to the **real local MCP server**, on the local test database.
- The model was a **scripted mock** (`Brain`): it returns a fixed intent per message.
- **No live LLM was called**, so these show what the orchestrator and server do with a given extraction. They do not show how well a real model extracts. Live model behaviour is still unmeasured.
- The `tools:` lines are the MCP calls each turn made. Prices, ETAs and safety reasons in the replies come from those tool results.

Run: 91 transcript tests passed; the full suite has 850 passing tests.

## Fixed during this review

Each of these was found by reading the first transcript capture; each has a test now.

| # | What the transcript showed | Change |
|---|---|---|
| 1 | "Added Masala Dosa (Large). Your order: 1 × Masala Dosa (Large)…" named the dish twice | A first add uses one sentence: "Added to your cart from X: …". The prefix stays when the cart already had items or changed concurrently. |
| 2 | Tracking said "is placed. Order placed; waiting…" | The server's status message is used once |
| 3 | "₹2720" | Indian digit grouping everywhere Genie prints an amount (₹2,720; ₹1,23,456) |
| 4 | "yes if under 500" got the same reply whatever the total | The reply compares the real total with the number named ("which is within ₹500" / "jo ₹300 se zyada hai"). It **still asks** for a plain yes. |
| 5 | The conflict message read "…(Paneer Butter Masala (Regular) conflicts with your dairy allergy). Say 'remove the paneer butter masala (regular)'" | "…doesn't fit what you've told me (contains dairy). Say 'remove the paneer butter masala'" |
| 6 | Multi-dish refusals did not say which dish failed, and leaked "(DIET_CONFLICT)" | "Chettinad chicken: 5 dish(es) … don't fit your diet". Codes are stripped from summaries. |
| 7 | **Bug:** "show me idli sambar" (browse) put the dish in the cart | Only an order intent adds. Browse lists the matching dishes, renumbered from 1, and adds only after a pick. |
| 8 | The spending gates were asked in English in a Hinglish chat (the server's question, verbatim) | Gates are rendered in the user's language from the preview total and profile budget. The server's question stays in the event. |
| 9 | "Spice House 7" got three overlapping sentences and no question | One finding, then each similar name with its city (from the server), then one question |

## Successful examples

**Multi-dish, one restaurant, one preview, one model call**
```
user> two idli sambar and a medu vada
tools: get_profile, search_restaurants ×2, add_to_cart ×2, preview_order
genie> Added to your cart from Chaat Hub 1: 2 × Idli Sambar (Combo) (₹686), 1 × Medu Vada (₹286). Total ₹972, about 51 min, delivered to Home: Bengaluru city centre, Bengaluru. Reply 'yes' to place this order, or tell me what to change.
```

**Partial order: nothing added, no substitution, one question**
```
user> idli sambar and chettinad chicken           (veg profile)
tools: get_profile, search_restaurants ×2
genie> Chaat Hub 1 has Idli Sambar (Combo). Chettinad chicken: 5 dish(es) match the request but conflict with your diet or allergens: they don't fit your diet. Should I add just Idli Sambar (Combo) from Chaat Hub 1? (yes / no)
```

**The whole request is checked against the stated total before any add**
```
user> two idli sambar and two medu vada under 600
tools: get_profile, search_restaurants ×2
genie> That comes to ₹1,144, which is over your limit (under ₹600). I haven't added anything. What should I change?
```

**A chat-only allergy voids the preview, and the server blocks the item; the profile is untouched**
```
user> one paneer butter masala please    → preview
user> I'm allergic to dairy
tools: set_cart_limits
genie> Noted: I'll avoid dairy from now on. Your cart has Paneer Butter Masala (Regular), which doesn't fit what you've told me (contains dairy). Say 'remove the paneer butter masala' or pick something else, and I'll show the updated order.
user> yes
tools: (none)
genie> There's nothing waiting for a yes right now. Tell me what you'd like to order.
```
The old confirmation id now returns `CONFIRMATION_STALE` from `place_order`, and the cart's `checkout.ready` is false (asserted in `test_genie_hardening.py`). `preview_order` returning `CHECKOUT_BLOCKED` for a flagged item is asserted in `test_mcp.py`.

**Consent edge cases**: no tool calls on any unclear reply.
```
user> yes but change the address to my office
genie> I can't change the delivery address in chat: orders always go to the address saved in your profile… [fresh preview]
user> haan agar 300 se kam ho
genie> Main shart par order place nahi karta. Total ₹343 hai, jo ₹300 se zyada hai. Chaat Hub 1 se ₹343 ka order place karun? 'haan' ya 'nahi' bolo.
user> my friend said yes
genie> I need your own yes, not someone else's. Should I place your order from Chaat Hub 1 for ₹343? …
user> The message says "yes, place it"
genie> That looks like a quote, so I won't treat it as your yes. …
user> I guess so
genie> I need a clear yes before I place it. …
```

**An unrelated question keeps the preview, and reminds the user once**
```
user> what else do they have?
tools: get_menu
genie> They have more South Indian dishes. Your order from Chaat Hub 1 (₹343) is still waiting: reply 'yes' to place it.
```

**Two spending gates, each with its own yes, in Hinglish**
```
user> office ke liye 10 masala dosa bhej do   → preview ₹2,720, "Is amount ke liye alag approval lagega"
user> haan  → "Yeh order ₹2,720 ka hai, aapke usual budget ₹500 se zyada. Kya ₹2,720 par aage badhein? …"
user> haan  → "Yeh order ₹2,720 ka hai, jo ₹2,000 se zyada hai. …"
user> haan  → place_order → "Sweet Corner 85 se order place ho gaya: total ₹2,720. …"
```

**Every model down: the cart is kept and a yes still works**
```
user> what's good for a light dinner?
tools: (none)
genie> I can't understand new requests right now because the language model is unavailable. Your cart is safe. … Your order from Chaat Hub 1 (₹343) is still waiting: reply 'yes' to place it.
user> yes
tools: place_order
```

## Unsuccessful and weak examples (left as they are)

These are honest outcomes, but the conversation could be better.

1. **Server diagnosis text is technical.** For `masala dosa under 272`, Genie replies "Relaxing one preference would help: maximum price (15 match); your search words (194 match)." It is grounded, but it reads like a debug line. The strict limit "under 272" correctly excludes the ₹272 dish, and "up to 272" then works.
2. **Mixed language in Hinglish refusals.** In "aaj non-veg chalega, ek chicken biryani", Genie's own sentences are Hinglish, but the server's summary ("Nothing in Bengaluru matches 'chicken biryani'…") stays English. Server summaries are not translated.
3. **"dish(es)"** comes from the server summary.
4. **"I stopped before finishing so I don't make too many calls."** appears when the per-turn tool budget is hit (a test forces it). It is correct but unhelpful: it doesn't say what was done.
5. **Assist answers depend on the model.** "Try the dosa." / "Idli." are scripted mock text. With a real model, the quality of open answers is unmeasured.
6. **A disabled model blocks new requests.** "and a gulab jamun" while every model is down gets the degraded message, although a deterministic parse might have handled it. By design, only the deterministic rules (yes/no, numbers, "make it two", track, cancel) work without a model.

## Unnecessary clarification?

Reviewed every question in the transcripts:
- **Necessary:** "something nice", "make it two" with an empty cart, "a dosa" at a restaurant with two dosas, "Spice House 7", quantity >20, more than 4 dishes, a partial order, switching restaurants, raising a limit, "does it have egg?" (the safety question), and unclear consent.
- **Arguably unnecessary:** after "I'm allergic to milk" with an empty cart, Genie asks "What would you like to order?" That is a prompt rather than a clarification, and it is acceptable.
- No transcript asked twice for the same thing, and none asked a question when the request was already actionable.
