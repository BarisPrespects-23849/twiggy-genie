# Phase 4E.1: safety review of constraint resets, and the deployment plan

Status (2026-12-22): **the hole in section 1 is fixed on the live server** by hotfix `81e6c9d` (section 5).
The decisions in sections 2 and 3 are implemented locally in Phase 4E.2B, awaiting review and not deployed. Phase 4D is not deployed, and Neon's schema is unchanged.

## 1. The live problem: a reset drops a stated allergy

The code deployed until the hotfix (commit `e4c2f85`) treated "reset the limits" as "forget everything stated for this cart".
That includes an allergy or a stricter diet. Any eval or personal MCP token can do it, in three ways:

- `DELETE /api/cart?reset_constraints=true`
- `DELETE /api/cart/constraints`
- the MCP tool `clear_cart(reset_limits=true)`

Reproduced on a local database with the deployed code: state a peanut allergy for the cart, reset, and a
peanut dish is accepted.

What limits the damage: the **profile** is never affected. An allergen or diet given to
`POST /api/eval/token` or set in the web profile is enforced after any reset. The gap covers only what was
stated during the conversation and passed as `limits`.

## 2. Should eval and MCP credentials be able to remove a spending limit?

| Rule (as recorded in CLAUDE.md) | Today |
|---|---|
| No order without a valid `confirmation_id` | Met |
| Ask again above ₹2,000 | Met. A reset does not affect this gate |
| Ask again above the profile's default budget | Met. A reset does not affect this gate |
| A limit the user states is strict | **Partly.** It is strict until the agent resets it |
| MCP may tighten constraints, never loosen them | **Exception.** An agent can drop the spending, time and spice limits |

Reproduced on the deployed code, the hotfix and current `main`: with a stated limit of ₹300 a ₹343 dish is
refused; the agent resets the limit, and the ₹343 order is placed. The server never asks about it, because
₹343 is within the default budget and below ₹2,000.

Two facts shape the answer:

- **The server knows only what it is told.** An agent that never passes the limit gets the same result. No
  server rule can close that.
- **Refusing every release would trap people.** A stated limit outlives a placed order, and eval users have
  no signed-in session, so "actually, ₹600 is fine" would have no way through.

### Decision (team, 2026-12-22)

**An agent must not silently weaken a spending limit the user stated. Loosening one needs approval from the
authenticated user.** Implementation waits until the first live evaluation (run 1) is recorded, so that run
measures the reviewed code.

This is stricter than the review's own proposal, which was to keep the release and add an `ack_` step at
`place_order`. That step only proves that the agent came back, not that a person agreed, so it does not meet
the decision on its own.

What it means for the later implementation:

| Credential | Raise or remove a stated spending limit |
|---|---|
| Session (signed-in app) | Allowed: this is the authenticated approval |
| Personal MCP token | Refused with a clear code that points to the app; nothing changes. The user approves there |
| Per-turn `genie` token | Refused at `/mcp`. A "yes" in Genie's chat comes from a signed-in session, so the chat API can record that approval on the server; the agent's token alone cannot |
| Eval token | Refused. An eval user has no log-in, so there is no one to authenticate |

The competition contract allows this: it names the 8 tools, the eval-token endpoint and the confirmation id, and
none of them mentions resetting a limit. The default-budget and ₹2,000 gates stay as they are.

**Built in Phase 4E.2B** as the table says, for all four credentials (`tests/test_constraint_release.py`, `tests/test_chat.py`). The open points were settled like this:

- **How long a limit lasts.** It ends when an order is placed. Emptying the cart does **not** end it, or an agent
  could empty the cart to get around the limit. An eval user who wants a higher limit before ordering has no way
  to approve it.
- **Delivery-time and spice limits.** Agents may still release these two, and they do not end with the order.
  (Changed in Phase 7B, 26 December: they now end with the order, like the spending limit.)
- **What stays impossible.** The server cannot enforce a limit that an agent never passes on.

## 3. Backward compatibility of `reset_limits`

| Version | `clear_cart(reset_limits=…)` |
|---|---|
| `e4c2f85` (before the hotfix) | boolean; also drops diet and allergens |
| Hotfix `81e6c9d` (live now) | boolean, same schema; drops only the spending, time and spice limits |
| `main` (Phase 4D) | list of `max_total`, `max_eta_minutes`, `max_spice` |

The required tools and parameters are the same in all three. `reset_limits` is our own optional extra. A
client that reads the tool list when it connects sees the list form. A client holding the old schema and
sending `true` gets a schema error from `main`, and nothing changes: it fails safely, but the cart is not
cleared either.

A second difference, found while rehearsing the merge: a bare `DELETE /api/cart/constraints` releases the three
limits on the live server, but on `main` it returns 422 and changes nothing, because the caller must name what
to release. This also fails safely. Decide before the 4D deploy whether a bare call should mean "the three
limits".

### Decision (team, 2026-12-22)

**Keep legacy reset requests working wherever that is safe, and never let one remove a protected restriction.**
**Built in Phase 4E.2B**, as required before Phase 4D is deployed.

- Accept `reset_limits: true`, `reset_limits: false` and a bare `DELETE /api/cart/constraints` again, while
  publishing only the list form.
- They mean "release what this credential may release". They never touch a stated diet or allergen, and once the
  spending decision above is built, an agent's legacy reset also keeps the spending limit.
- The reply must say what was kept, so an agent does not assume that the limit is gone.

## 4. Deployment plan

### A separate hotfix is practical, and should go first

The hotfix (now commit `81e6c9d`) applies cleanly to `e4c2f85`. It changes one service file plus
tests. It needs no migration, no Neon change, no new variable and no tool-schema change.

| Check | Result |
|---|---|
| Full suite, deployed commit plus the patch | 490 passed |
| New MCP regression test on the deployed code | fails: the reset leaves no limits at all |
| The same test with the patch | passes: diet and allergy kept, spending limit dropped |

It does not fix the spending-limit question in section 2.

**Do not push local `main` to fix this.** The README sets Railway to deploy from `main`. Local `main` expects
migration `d1b8069b199c`, which is not on Neon, so `/ready` would report `migration_pending` and the
deployment should not become active. The old version, with the hole, would stay live.

### Step A: hotfix (done, see section 5)

1. In the Railway dashboard, confirm the deployed commit is `e4c2f85`, the branch is `main`, and whether
   pushes deploy automatically. I have not been able to verify these from the repository.
2. Create `hotfix/cart-reset` from `e4c2f85`, apply the patch, run the secret scan and commit.
3. Push the branch and let CI pass.
4. Fast-forward `origin/main` to it. `origin/main` is still at `e4c2f85`, so nothing is rewritten.
5. Railway builds and switches only when `/ready` returns 200.
6. Verify with temporary eval users: the live checks, plus state an allergy, reset by each of the three
   routes, and expect the dish to be refused. Then delete only those users.
7. Merge the hotfix into local `main` (section 6).

**Rollback:** redeploy the previous deployment in Railway. No data changes, so nothing else is undone, but
the hole reopens.

### Step B: Phase 4D (later, separate approval)

1. Review and commit Phase 4E.2B, which implements sections 2 and 3.
2. Review the rendered SQL of `d1b8069b199c`, apply it to Neon as the owner, and re-apply
   `deploy/app_role_grants.sql`.
3. Deploy soon afterwards. In a local check the old code ran correctly on the new schema, but its `/ready`
   reports a schema mismatch once Neon is ahead, so a restart of the old version in that window could fail
   its health check.
4. Run the interoperability and live checks. The tool count goes from 12 to 13.
5. **Rollback:** the code can go back only together with the schema version, for the reason in step 3.
   Prefer fixing forward.

## 5. Hotfix record (2026-12-22)

| Step | Result |
|---|---|
| Commit | `81e6c9d`, one commit on top of `e4c2f85`: `services/cart.py` and two test files |
| Local, on the locked dependencies of `e4c2f85` | 490 tests passed, lint clean, secret scans clean |
| CI before `main` changed (pull request #1) | 4 of 4 jobs passed; the full suite ran (490 passed) |
| `origin/main` | fast-forward `e4c2f85` → `81e6c9d`. The first push failed without a captured reason; the same push succeeded on retry |
| CI on `main` | 4 of 4 jobs passed (490 tests) |
| Railway | started deploying only after CI passed; succeeded for `81e6c9d`; `/ready` answered 200 at every poll |
| Live reset check, all three routes | 6 of 6. The same script failed all three routes on the old code locally |
| Live MCP harness and live checks | 18 of 18 and 18 of 18 |
| Clean-up | 24 temporary eval users created, 24 deleted |
| Neon before and after | identical row counts and content fingerprints for every table; revision still `970279bf7c42` |

Reports: `evals/results/2026-12-22-hotfix-live-*.json`.

## 6. Bringing the hotfix into Phase 4

**Done on 2026-12-22 in merge commit `c835aa8`, not pushed.** All 970 tests pass, no application code changed, and
putting the original bug back makes three tests fail, including the hotfix's own. The steps, for the record:

Before the merge, local `main` had nine Phase 4 commits that were not on GitHub, and `origin/main` had one commit
that local `main` lacked.
Local `main` already contains the stronger fix from Phase 4D, so the merge only joins the histories.

1. Commit the reviewed Phase 4E.1 work first, so nothing is uncommitted during the merge.
2. On `main`: `git fetch origin`, then `git merge --no-ff --no-commit origin/main`. **Merge, never rebase or
   reset.**
3. Exactly three files conflict: `backend/app/services/cart.py`, `backend/tests/test_cart_api.py` and
   `backend/tests/test_mcp.py`. If any other file conflicts, stop and look. Reviewed resolution:
   - `cart.py`: keep Phase 4's version. Its per-item `Release` already refuses to drop a diet or allergen, for each
     credential; the hotfix's `_without_limits` does the same more bluntly and would be dead code.
   - `test_cart_api.py`: keep Phase 4's assertions and add the hotfix's check of
     `DELETE /api/cart?reset_constraints=true`.
   - `test_mcp.py`: keep both tests; the hotfix's test names all three limits as a list, the form Phase 4
     accepts.
4. Before committing the merge, `git diff HEAD -- backend/app` must be empty: no application code changes.
5. Run the full suite.
6. **Do not push `main` yet.** Automatic deployment is on, and this code needs migration `d1b8069b199c`. Push only
   as part of step B. To share the work earlier, push it to another branch.

Rehearsed in a scratch clone: `81e6c9d` is an ancestor of the result (so the later push is a normal
fast-forward), and no reset route dropped a diet or allergy on the merged code.
