---
title: Main Shop API Wiring Fixes - Plan
type: fix
date: 2026-12-13
artifact_contract: ce-unified-plan/v1
product_contract_source: ce-plan-bootstrap
execution: code
---

# Main Shop API Wiring Fixes - Plan

## Goal Capsule

- **Objective:** A shopper on the main shop can find deals, buy, and review what they own through paths that exist, and nobody can read or spend another account's coins or goods through the shop API.
- **Means:** One PR closing ten named wiring, auth, and path gaps in the main `/api/shop/*` surface (KTD1). Casino shop and casino animations stay out.
- **Authority:** Product Contract requirements override unit approach notes. Key Technical Decisions override mechanism details within those requirements. Session-settled annotations are not reopened.
- **Stop conditions:** All ten problems have a ship, repoint, or delete resolution with tests. No casino shop work. A launch-blocking identity or double-charge defect found during implementation stops the PR.
- **Execution profile:** `code`. Implement units in dependency order, verify with the shop unit tests, open one PR.
- **Finish and ship:** The implementer (human or `ce-work`) lands the PR. The caller pipeline decides merge.

---

## Product Contract

### Summary

Close ten concrete gaps in the main shop API so UI, docs, and backends agree. Shop v2 regains its Deals tab and a working Stall tab. The API-sell offer feed and the batch endpoint match the paths and rails the UI uses. Battle pass and promo spends bind to the signed-in session, and private reads stop trusting a client-chosen `user_id`. Dead paths and shadowed duplicate purchase stacks are removed, and a shop RTP summary makes mystery-box and spin odds auditable. Casino shop (`/api/casino/shop/*`) belongs to the casino wiring plan and is excluded.

### Problem Frame

The V9.2 monetization doc says a Deals & VIP tab shipped, but the Shop v2 redesign dropped it, so spin, mystery boxes, VIP, loyalty, flash sales, Top 25, and battle pass have routes with no storefront. The machine-buyer offer feed advertises one buy path while the manifest and UI use another. Several shop callers hit routes that do not exist. Two older route modules duplicate live shop URLs, and one of them grants items without charging coins. Private reads put the query `user_id` ahead of the session, so any visitor can read another user's inventory, purchase history, balance, and owned digital-good downloads. Battle pass purchase and promo apply trust the request body for who pays or who is credited. Shop owners and auditors have no summary of box and wheel payout rates.

### Key Decisions

- **Plan covers the main `/api/shop/*` surface plus the shop-adjacent monetization and agent-shop routes only** (session-settled: user-directed — chosen over merging casino and shop into one plan: the casino plan already owns the casino shop and the two surfaces overlap only at the edges). Governs R1–R10.
- **The ten problems are the requirements R1–R10 of a durable plan** (session-settled: user-directed — chosen over a chat-only brief: the user asked for the same plan treatment the casino got). Governs R1–R10.

### Requirements

**Deals, odds, and fairness**

- R1. Shop v2 has a Deals tab that drives the existing V9.2 monetization routes — VIP, loyalty, daily spin, mystery boxes with published odds, flash sales, Top 25, battle pass, and coin gifting — with every spend gated on a signed-in session. A paid spin or box open needs explicit user confirmation, and the server charges a paid spin only when the request says so.
- R9. A read-only shop RTP summary reports payout rate, per-outcome odds, and policy violations for the mystery boxes and spin wheel, separate from the casino RTP audit, and the Deals tab links to it.

**API commerce**

- R2. The API-offer feed, the commerce manifest, and the Shop v2 UI all name `/api/shop/api-purchase` for coin and MN2 buys. `/api/shop-v3/purchase` remains only as a deprecated alias.
- R3. Batch buy (`POST /api/shop/api-purchase/batch`) is usable from the Shop v2 API tab and covered by an automated contract test. The payment rail is fixed per request, so a batch line cannot switch rails.
- R11. Every sell-API call (`api-offers`, `api-commerce`, `api-purchase`, batch, and agent offers/execute/batch/tick) increments a hit counter and appends a line to `logs/shop_api_sells/hits.jsonl`, with rolled-up totals in `counters.json`. Ops can read `GET /api/shop/api-commerce/hits`.

**Identity and auth**

- R4. `POST /api/shop/battle-pass/purchase` and the sibling coin spend `POST /api/mn2/copy-trading/premium/purchase` resolve the buyer from the signed-in session. A mismatched body `user_id` is rejected and a guest is refused.
- R10. Private shop reads resolve identity session-first, and `POST /api/shop/promo/apply` credits and charges the session user only.

**Route surface**

- R5. No shop JS caller references a path no route serves. Callers of `/api/shop/items`, `/api/shop/daily-deal/ui`, `/api/shop/order-pdf`, and `/api/shop/stall-orders` are repointed or removed, and a contract test keeps it that way.
- R7. Each shop URL has exactly one live handler, in `shop_bp`. The shadowed duplicates in `game.py` and `shop_v3_routes.py` are removed, including the coin path that grants items without charging.

**Stall and auction**

- R6. The Shop v2 Stall tab shows the signed-in user's inventory and purchase history, with download links for owned digital goods.
- R8. Auction ownership is explicit. Shop v2 hosts no auction mutators, and docs and Stall copy state where listing creation lives and which auction routes are API-only.

### Success Criteria

- A signed-in user opens Deals, sees VIP, spin, boxes with odds, flash sales, Top 25, and battle pass state, and completes a free spin and a box open without a spoofable `user_id`.
- The offer feed's `buy.coins.path` equals the path the UI posts to, and a batch of several offers completes from the API tab with per-line results.
- With session A, reading `/api/shop/inventory?user_id=B` or downloading B's owned digital good fails. A battle pass purchase naming B debits no one.
- No shop script requests a path missing from the Flask URL map. Every `/api/shop-v3/*` and `/api/game/shop/*` rule belongs to `shop_bp`.
- The RTP summary returns payout rates for every configured box and the wheel, and the shipped config reports `ok`.
- One PR covers R1–R10 with no casino changes.

### Scope Boundaries

**In scope**

- `backend/routes/shop_routes.py`, `shop_monetization_routes.py`, `monetization_expansion_routes.py`, `agent_shop_crypto_routes.py`, the commerce and monetization services, `shop/index.html`, `static/js/shop-v2.js`, removal of shadowed duplicates, docs, and unit tests.

### Deferred to Follow-Up Work

- Casino shop and casino animations (owned by `docs/plans/2026-12-13-1039-fix-casino-api-wiring-plan.md` and the animations phase).
- Auction browse, buy, bid, accept, and cancel UI. After this PR those routes stay API-only (R8).
- Server-side enforcement of the password verification token on coin shop purchases. The Shop v2 UI already sends the token, but `shop_purchase` and `api-purchase` never check it.
- The same body-trust fix on the other `monetization_expansion_routes.py` writers: camgirls PayPal create-order and capture, mobile IAP fulfill, SCR deposit, premium render order.
- Deals cards for copy-trading premium and the on-ramp hosting bundle.
- Removing or reviving orphan legacy scripts that Shop v2 does not load: `static/js/shop-subnav.js`, `shop-taxonomy.js`, `shop-profile-manager.js`.
- Commit-reveal fairness proofs for boxes and spins; the RTP summary here is a config audit, not a proof.
- Collapsing `execute_api_purchase_line` and `shop_purchase` into one purchase core.
- Retiring `backend/services/shop_v3_ultimate.py` (kept only because `v3_monetization_integration.py` imports it).

### Acceptance Examples

- AE1. Covers R1. Given a signed-in user with a free spin available, when they confirm a spin on Deals, then the wheel result shows, the spin status flips to used, and a second tap offers only a paid spin.
- AE2. Covers R1. Given free spins are used up, when `POST /api/shop/spin-wheel/spin` arrives without `paid: true`, then it fails with a paid-spin-required code and no coins move; with `paid: true` it debits `spin_cost_coins`.
- AE3. Covers R2. Given `GET /api/shop/api-offers`, when the first offer's `buy.coins.path` is read, then it equals `/api/shop/api-purchase` and posting that body buys the item.
- AE4. Covers R3. Given a session batch of three lines where one names an unknown item, then that line fails on its own and the others succeed on the request rail, ignoring any per-line `payment_method`. Given the same batch with request-level `payment_method: agent_mn2`, then the session route rejects it.
- AE5. Covers R4. Given session user A and body `user_id` B, when `POST /api/shop/battle-pass/purchase` runs, then the response is 403 `USER_MISMATCH` and neither account is debited.
- AE6. Covers R10. Given session user A, when `GET /api/shop/inventory?user_id=B` runs, then it is 403 `USER_MISMATCH`; with no session it returns a guest-empty payload and no data for B.
- AE7. Covers R10. Given a discord-source promo code and session user A with body `user_id` B, when `POST /api/shop/promo/apply` runs, then it fails with `USER_MISMATCH` and B receives nothing.
- AE8. Covers R7. Given the shop and game blueprints registered in any order, when the URL map is read, then every `/api/shop-v3/*` and `/api/game/shop/*` rule resolves to a `shop_bp` endpoint.
- AE9. Covers R9. Given a synthetic box priced 100 with coin outcomes 50 (weight 50) and 150 (weight 50), when the RTP summary runs, then coin expected value is 100 and RTP is 100.0 percent.

### Actors

- A1. Signed-in shopper
- A2. Machine buyer or agent using API sells
- A3. Implementer / PR author
- A4. Ops or auditor reading the RTP summary

---

## Planning Contract

### Key Technical Decisions

- KTD1. **Single PR for all ten gaps** (per caller direction; same pattern as the casino plan). Instantiates the scope decision and R1–R10.
- KTD2. **Restore a thin Deals tab on Shop v2 over the existing monetization routes** (assumption — open area; chosen over declaring the monetization APIs ops-only because the V9.2 doc already claims the tab shipped). The pre-Shop-v2 Deals panel in version history (removed by the Shop v2 merge, PR #226) is the markup and flow reference, adapted to shop2 classes, `readJson`, the confirm modal, and `withVerification`. No new monetization backend. Governs R1.
- KTD3. **`shop_bp` is the single winner for catalog and purchase URLs** (assumption — open area; chosen over keeping three stacks). Today `game_bp` and `shop_v3_bp` are registered only by the end-of-run blueprint auto-discovery in `backend/register_blueprints.py`, after `shop_bp`, so their `/api/game/shop/{items,currency,purchase}` and `/api/shop-v3/{items,purchase}` rules are shadowed by registration order. Remove those handlers (plus `/api/game/shop/inventory` and `/api/shop-v3/recommendations`, which have no callers) instead of relying on that order, because the shadowed `shop_v3_ultimate.purchase_item` grants inventory with no coin deduction and would go live if `shop_bp` import ever failed. Keep `/api/game/shop/*` (UI and smoke checks use them) and `/api/shop-v3/*` (external callers, tests) as `shop_bp` aliases; mark the `/api/shop-v3/*` ones with `Deprecation` headers. Governs R7, R2.
- KTD4. **Auction mutators stay off Shop v2; document ownership** (assumption — open area; chosen over wiring auction into Shop v2). Evidence adjusts the assumption: the only loaded UI caller of the core auction routes is `profile/index.html` (`/api/shop/auction/list`). `listings`, `my-listings`, `buy`, `bid`, `accept-bid`, `cancel` have no UI caller, and `market/index.html` calls none. So R8 documents them as API-only rather than "on market". Governs R8.
- KTD5. **Two identity rules, both session-authoritative.** Mutators use the existing `resolve_money_user_id` and `money_auth_error` pair (mismatch 403 `USER_MISMATCH`, guest 401). Private reads use one new read helper beside `resolve_money_user_id` in `backend/services/account_resolution_service.py`: a session user wins and a conflicting claimed `user_id` returns 403 `USER_MISMATCH`; with no session the claim is ignored and the caller gets the guest-empty payload, not an error, so signed-out Shop v2 and legacy pages keep rendering. Mirrors casino plan KTD4. Governs R4, R10.
- KTD6. **`/api/shop/api-purchase` is the canonical machine buy path.** The offer feed `buy` entries and manifest point there, with the rail in `payment_method`. `/api/game/shop/purchase` stays the canonical full-featured UI purchase (unified-points pricing, loyalty). The batch rail is fixed per request: the session route rejects `agent_mn2` and the agent route forces it, so a line cannot override the rail. The coin line also accrues loyalty so it matches the V9.2 doc's "whole catalog earns loyalty". Governs R2, R3.
- KTD7. **Repoint a phantom caller when an equivalent route exists; delete it when the feature never existed.** `/api/shop/items?category=battle` → `/api/game/shop/items?category=battle`. `/api/shop/daily-deal/ui` → `/api/shop/daily-deal` (the response's `deal` object already carries the fields the renderer reads). `shop-order-list.js` (order PDF and stall orders, loaded by no page) is deleted, because PDF export is a new feature and the Stall tab replaces its list. A URL-map contract test guards the named callers. Governs R5.
- KTD8. **RTP summary is a config audit exposed at `GET /api/shop/monetization/rtp-summary`.** It reports per outcome probability, expected coin value, and RTP, shaped like the casino audit (`ok`, `violations`, `policy`) but computed from `shop_monetization` config. Valuation: coin outcomes at face value; booster and item outcomes at the catalog coin price when one exists, otherwise unvalued and counted in `unvalued_weight_pct`; loyalty points at the best coin-redeem rate in `loyalty.redeem`. It reports a coin-only RTP and a valued RTP, and flags a valued RTP above 100 percent. Governs R9.
- KTD9. **Harden spin and box randomness and consent in the same service.** `_weighted_pick` uses a `secrets`-backed generator instead of the global `random`. `spin_wheel` charges only when `paid` is true and otherwise returns a free-spin-used failure. The free-spin check and consume happen under one lock hold. Governs R1, R9.
- KTD10. **The stale storefront test is rewritten to Shop v2.** `tests/unit/test_shop_storefront_ui.py` asserts `shop-storefront`, `shop-panel-profile`, and ten `shop-idea` blocks that the current `shop/index.html` does not contain. Replace those assertions with Shop v2 contracts instead of restoring dead markup. Governs R1, R6.

### Assumptions

- Gifting ships in the Deals tab because the V9.2 doc lists it and the route exists. Copy-trading premium and on-ramp hosting stay out because the doc never listed them.
- Signed-out visitors keep browsing the catalog. Private payloads for them are empty, not errors (KTD5).
- `/api/shop/analytics` aggregates stay public as today. Only the per-user spending block requires a matching session.
- The `shop_monetization` config values quoted in tests are synthetic. Tests do not pin the shipped box prices or weights.
- Existing `/api/game/shop/*` URLs have external smoke consumers, so they are kept.
- Verify during U4 that nothing imports `backend.routes.shop_v3_routes` or calls the removed `game.py` shop handlers. The repository search found only deploy manifests and the tests listed in Sources.
- The coin purchase paths still do not enforce the password verification token (Deferred), so this PR does not claim to harden purchase verification.

### High-Level Technical Design

```mermaid
flowchart LR
  Tabs[Shop v2 tabs: Deals / API / Stall]
  Shop[shop_bp: catalog, purchase, api-purchase, inventory, purchases]
  Mon[shop_monetization_bp: vip, spin, boxes, flash, loyalty, top25, rtp-summary]
  Exp[monetization_expansion_bp: battle-pass, promo, copy-trading]
  Agent[agent_shop_crypto_bp: batch, tick, execute]
  Ident[account_resolution_service: money resolver + read helper]
  Commerce[shop_api_commerce_service]
  MonSvc[shop_monetization_service]
  Tabs --> Shop
  Tabs --> Mon
  Tabs --> Exp
  Shop --> Ident
  Mon --> Ident
  Exp --> Ident
  Shop --> Commerce
  Agent --> Commerce
  Mon --> MonSvc
```

```mermaid
flowchart TD
  Req[Shop request carrying user_id] --> Kind{Mutator or private read?}
  Kind -->|mutator| Money[resolve_money_user_id]
  Money -->|no session| R401[401 ACCOUNT_REQUIRED or SIGNED_OUT]
  Money -->|claim differs| R403[403 USER_MISMATCH]
  Money -->|session matches| Act[Act as session user]
  Kind -->|private read| Read[read helper]
  Read -->|session, claim differs| R403
  Read -->|session, no or same claim| Act
  Read -->|no session| Guest[Ignore claim, guest-empty payload]
```

### Sequencing

1. U1 and U2 identity (unblocks safe UI wiring)
2. U3 API commerce rails and U4 route-surface cleanup (independent of each other)
3. U5 monetization hardening and RTP summary
4. U6 Deals tab, U7 API tab, U8 Stall tab (all edit `static/js/shop-v2.js` and `shop/index.html`; land in order)
5. U9 regression suite, docs, PR

### Risks & Dependencies

- Tightening private reads can break pages that pass `?user_id=` without a session. Mitigation: the no-session path returns the same payload shape for the guest, and U1 greps `static/` and `profile/` for callers before flipping each handler.
- Removing `shop_v3_routes.py` breaks any deploy step that copies it. `deploy.py` lists it, and some one-off scripts under `scripts/` do too. Update `deploy.py` and note the historical scripts in the PR.
- The casino plan edits the identity layer for its own routes. U1 adds an append-only function to `backend/services/account_resolution_service.py`, so rebase conflicts should be small; land whichever PR is ready first.
- The Deals tab is the largest UI change. Reusing the pre-Shop-v2 panel markup bounds the work. Ship the tab behind the existing confirm modal so spends stay on one code path.
- Data in `data/monetization_config.json` is tunable. The RTP summary must treat missing prices or unknown booster refs as `unvalued`, not as errors, so a config edit cannot take the endpoint down.

### Sources & Research

- `backend/routes/shop_routes.py` — `shop_purchase` (served at `/api/game/shop/purchase` and `/api/shop-v3/purchase`), `api-purchase` and `api-purchase/batch`, private GETs that read `request.args.get('user_id') or _resolve_user_id()` (`currency`, `digital-goods`, download, `purchases`, `inventory`, `auction/my-listings`, `recommendations`), auction routes, `daily-deal`, `config`.
- `backend/routes/shop_monetization_routes.py` — V9.2 routes; spends already use `_money_uid`, status GETs trust the query `user_id`.
- `backend/routes/monetization_expansion_routes.py` — `battle_pass_purchase` and `copy_trading_premium_purchase` take `data.get("user_id") or _resolve_user_id()`; `shop_promo_apply` redeems discord codes for the body user.
- `backend/services/account_resolution_service.py` — `resolve_user_id` (session > body > query), `resolve_money_user_id`, `money_auth_error`.
- `backend/services/shop_api_commerce_service.py` — offer `buy` paths use `/api/shop-v3/purchase`; manifest uses `/api/shop/api-purchase`; batch honors a per-line `payment_method`; the coin line skips loyalty accrual.
- `backend/routes/agent_shop_crypto_routes.py` — agent batch forces `agent_mn2` through the shared batch helper.
- `backend/routes/game.py` and `backend/routes/shop_v3_routes.py` — duplicate shop handlers; `backend/services/shop_v3_ultimate.py` coin path adds inventory with no deduction; `backend/register_blueprints.py` registers `shop_bp` at the main path and the others only through discovery.
- `backend/services/shop_monetization_service.py` — `_weighted_pick` uses global `random`; `spin_wheel` charges when `paid` is false and free spins are gone; free-spin check and consume are separate lock scopes; `list_mystery_boxes` already publishes odds.
- `data/monetization_config.json` — `shop_monetization` boxes, wheel, loyalty redeem rates, `shop_booster_skus` (some SKUs carry a coin price, others none).
- `static/js/shop-v2.js`, `shop/index.html`, `static/css/shop-v2.css` — five tabs today, deep-link allowlist, `#shop2-orders` placeholder, confirm modal and verification helpers.
- `docs/SHOP_MONETIZATION_V92.md` — claims a shipped Deals & VIP tab and the route table.
- Phantom callers: `static/js/battle-shop-integration.js`, `static/js/platform-upgrades-batch2.js`, `static/js/shop-order-list.js`.
- Tests to extend or replace: `tests/unit/test_shop_api_commerce.py` (pins the old offer path), `test_shop_monetization.py`, `test_11_shop_routes.py`, `test_shop_payment_safety.py`, `test_shop_purchase_profile_flow.py`, `test_shop_v2_and_camgirls_feeds.py`, `test_shop_storefront_ui.py` (stale). Session-binding test pattern: `tests/unit/casino_session_helpers.py`, `test_balance_owner_only.py`, `test_misc_backend_auth_gates.py`.
- `docs/plans/2026-12-13-1039-fix-casino-api-wiring-plan.md` — sibling plan this one mirrors.

External research skipped: local session-binding, shop, and config-audit patterns already exist.

---

## Implementation Units

### U1. Session-first private shop reads

- **Goal:** Private reads stop trusting the query `user_id` and cannot leak another account's balance, inventory, history, or owned downloads.
- **Requirements:** R10
- **Dependencies:** None
- **Files:**
  - Modify: `backend/services/account_resolution_service.py`
  - Modify: `backend/routes/shop_routes.py`
  - Modify: `backend/routes/shop_monetization_routes.py`
  - Modify: `backend/routes/monetization_expansion_routes.py`
  - Test: `tests/unit/test_shop_session_identity.py` (new)
- **Approach:**
  1. Add the read helper beside `resolve_money_user_id` per KTD5: session user wins, conflicting claim returns the shared mismatch body, no session returns the guest identity and ignores the claim.
  2. Replace the query-first pattern in the private reads: shop `currency`, `digital-goods`, digital-good download, `purchases`, `inventory`, `auction/my-listings`, `recommendations`, and the per-user block of `analytics`; monetization `overview`, `vip/status`, `mystery-boxes`, `spin-wheel`, `gifts`, `loyalty`, `top25/status`; expansion `battle-pass`, `battle-pass/quests`, `marketplace/escrow`, copy-trading premium status.
  3. Download: a non-free good needs a session user who owns it; no session returns 401, a non-owner 403.
  4. Leave catalog, offers, packs, flash-sales, `auction/listings` (its `seller_id` filter is public), `auction/price-history`, and `auction/featured` unchanged.
  5. Before flipping each handler, search `static/`, `profile/`, and `shop/` for callers that rely on `?user_id=` without a session, and record any in the PR.
- **Patterns to follow:** `resolve_money_user_id` and `money_auth_error`; `backend/routes/economy_routes.py` session handling.
- **Execution note:** Add characterization tests for today's query-first behavior, then flip the resolver and assert mismatch.
- **Test scenarios:**
  - Covers AE6. Error: session A, `GET /api/shop/inventory?user_id=B` → 403 `USER_MISMATCH`, no B rows.
  - Happy: session A, no `user_id` → A's inventory.
  - Happy: session A, `?user_id=A` → A's inventory.
  - Edge: no session, `?user_id=B` → guest-empty payload, `user_id` is the guest identity, no B data.
  - Error: no session, download of a paid good → 401.
  - Error: session A, download of a good only B owns → 403.
  - Happy: free digital good downloads for any caller.
  - Edge: `default_user` session counts as unsigned.
  - Integration: `vip/status`, `loyalty`, `gifts`, `top25/status`, `battle-pass`, and `marketplace/escrow` each return 403 for a mismatched claim and A's data for a matching one.
- **Verification:** No private read returns data for a `user_id` other than the session user, and signed-out pages still receive 200 with guest-empty shapes.

### U2. Money-bound battle pass, promo apply, and copy-trading purchase

- **Goal:** The three coin-spend or credit writers in the expansion module act as the session user.
- **Requirements:** R4, R10
- **Dependencies:** U1
- **Files:**
  - Modify: `backend/routes/monetization_expansion_routes.py`
  - Test: `tests/unit/test_shop_money_binding.py` (new)
- **Approach:**
  1. Resolve the buyer in `battle_pass_purchase` and `copy_trading_premium_purchase` with `resolve_money_user_id` and `money_auth_error`, as `shop_monetization_routes` does. Keep the existing `check_purchase_action` call, now using the session user.
  2. `shop_promo_apply` is money-bound for both modes (discord redeem credits coins or MN2; checkout mode reserves a per-user redemption). `shop_promo_validate` stays read-only and uses the U1 read helper, allowing an anonymous check that skips the per-user-once test.
  3. Do not add a third private copy of the money helper; call the shared functions.
- **Patterns to follow:** `shop_monetization_routes._money_uid`; `shop_routes._resolve_money_user_id`.
- **Execution note:** Characterization tests of today's body-trust first, then flip.
- **Test scenarios:**
  - Covers AE5. Error: session A, body B on battle-pass purchase → 403 `USER_MISMATCH`, no debit for either.
  - Error: no session → 401 `ACCOUNT_REQUIRED`.
  - Happy: session A matching body → purchase proceeds as A and still hits the password-verification gate.
  - Covers AE7. Error: session A, discord promo, body B → `USER_MISMATCH`, B not credited.
  - Happy: session A applies a valid discord code → A credited, mode `redeem`.
  - Happy: session A applies a checkout-discount code → mode `checkout_discount`.
  - Edge: promo validate with no session → discount preview, no per-user check.
  - Error: copy-trading premium purchase with mismatched body → 403.
- **Verification:** None of the three writers can charge or credit an account other than the signed-in one.

### U3. API commerce rail alignment and batch hardening

- **Goal:** One canonical machine buy path and a batch endpoint whose rail cannot be switched per line.
- **Requirements:** R2, R3
- **Dependencies:** None
- **Files:**
  - Modify: `backend/services/shop_api_commerce_service.py`
  - Modify: `backend/routes/shop_routes.py`
  - Test: `tests/unit/test_shop_api_commerce.py`
- **Approach:**
  1. Point offer `buy.coins` and `buy.mn2` at `/api/shop/api-purchase` with `payment_method` in the body. Add a `buy.batch` hint with the lines shape. Leave `paypal` and `agent_mn2` entries as they are.
  2. In `execute_api_purchase_batch`, drop the per-line `payment_method` override. Lines inherit the request rail.
  3. The session batch route rejects `payment_method: agent_mn2` with 400 (as the single route does). The agent batch route keeps forcing `agent_mn2`.
  4. The coin line calls `accrue_purchase_loyalty` after fulfillment and returns `loyalty_earned`. The unified-points hint names `/api/game/shop/purchase`.
  5. Manifest notes `/api/shop-v3/purchase` is a deprecated alias.
- **Patterns to follow:** `shop_routes.shop_purchase` loyalty block; `shop_mn2_purchase_core` loyalty call.
- **Execution note:** Update the pinned offer-path assertion in `test_rank_api_sell_offers_prefers_impulse_skus` first so the test describes the intended contract.
- **Test scenarios:**
  - Covers AE3. Happy: first offer `buy.coins.path` and `buy.mn2.path` equal `/api/shop/api-purchase`; mn2 body carries `payment_method: mn2`.
  - Covers AE4. Edge: batch of 3 with one unknown item → per-line failure, others succeed, `purchased` and `failed` counts correct.
  - Covers AE4. Error: session batch with `payment_method: agent_mn2` → 400.
  - Edge: a line carrying its own `payment_method: coins` inside an `agent_mn2` batch is charged on `agent_mn2`.
  - Edge: more than 25 lines are capped at 25.
  - Happy: coin line purchase returns `loyalty_earned`.
  - Error: unified-points item returns `use_legacy_purchase` naming `/api/game/shop/purchase`.
- **Verification:** The feed, manifest, and UI agree on one path, and no request can choose a different rail than the route authorizes.

### U4. Route-surface cleanup: duplicate stacks and phantom callers

- **Goal:** One live handler per shop URL and no shop caller pointing at a missing route.
- **Requirements:** R5, R7 (KTD3, KTD7)
- **Dependencies:** None
- **Files:**
  - Delete: `backend/routes/shop_v3_routes.py`
  - Modify: `backend/routes/game.py` (remove the four `/api/game/shop/*` handlers; keep the `/shop` page route)
  - Modify: `backend/routes/shop_routes.py` (`Deprecation` header on `/api/shop-v3/*` aliases)
  - Modify: `static/js/battle-shop-integration.js`
  - Modify: `static/js/platform-upgrades-batch2.js`
  - Delete: `static/js/shop-order-list.js`
  - Modify: `deploy.py` (drop deleted-file entries; keep `shop_v3_ultimate.py`)
  - Test: `tests/unit/test_shop_route_surface.py` (new)
- **Approach:**
  1. Remove the shadowed routes per KTD3. Keep `shop_v3_ultimate.py` unrouted and note in the PR that its coin path charges nothing.
  2. Repoint the two callers per KTD7. For the daily deal, pass the response's `deal` object to the renderer.
  3. Delete `shop-order-list.js` and any manifest entry listing it.
  4. Add `Deprecation` headers for `/api/shop-v3/items` and `/api/shop-v3/purchase` when served by `shop_bp`, and keep `/api/shop-v3/categories` as is.
  5. Write the contract test: register `shop_bp` and `game_bp`, assert every `/api/shop-v3/*` and `/api/game/shop/*` rule maps to the `shop` blueprint; assert no route reaches `shop_v3_ultimate.purchase_item`; scan the named JS callers for `/api/shop/...` literals (skipping template placeholders) and assert each matches a registered rule.
- **Patterns to follow:** Legacy-alias `Deprecation` header treatment in the casino plan (KTD6).
- **Test scenarios:**
  - Covers AE8. Happy: URL-map ownership holds with `game_bp` registered before and after `shop_bp`.
  - Error: a deliberately re-added duplicate rule makes the ownership test fail (assert on a fixture app, not production code).
  - Happy: `/api/shop-v3/purchase` still purchases and returns a `Deprecation` header; `/api/game/shop/purchase` returns none.
  - Happy: `GET /api/game/shop/items?category=battle` returns only battle items.
  - Happy: the named JS callers resolve to registered routes.
  - Edge: `/api/shop/items`, `/api/shop/daily-deal/ui`, `/api/shop/order-pdf`, `/api/shop/stall-orders` appear in no scanned script.
  - Integration: existing `test_11_shop_routes.py` and `test_shop_payment_safety.py` pass unchanged.
- **Verification:** The URL map has no shop duplicates, no scanned script requests a missing path, and nothing imports a deleted module.

### U5. Monetization hardening and shop RTP summary

- **Goal:** Honest spin and box mechanics plus an auditable payout summary.
- **Requirements:** R9, R1 (KTD8, KTD9)
- **Dependencies:** None
- **Files:**
  - Modify: `backend/services/shop_monetization_service.py`
  - Modify: `backend/routes/shop_monetization_routes.py`
  - Test: `tests/unit/test_shop_monetization.py`
  - Test: `tests/unit/test_shop_rtp_summary.py` (new)
- **Approach:**
  1. `spin_wheel`: charge only when `paid` is true; otherwise return a free-spin-used failure that includes `spin_cost_coins`. Move the free-spin availability check and the consume into one lock hold.
  2. Switch `_weighted_pick` to a `secrets`-backed generator.
  3. Add `get_rtp_summary()` per KTD8: per box and for the wheel, price, per-outcome probability and value, `rtp_coin_only_pct`, `rtp_valued_pct`, `unvalued_weight_pct`, plus `violations` and `policy`. The wheel's per-spin cost is `spin_cost_coins`; a free spin is reported separately.
  4. Add the public read-only route `GET /api/shop/monetization/rtp-summary`; it returns no user data.
- **Patterns to follow:** `backend/services/casino_shop_service.audit_rtp_compliance` response shape.
- **Test scenarios:**
  - Covers AE2. Error: free spins used, no `paid` → failure, balance unchanged.
  - Covers AE2. Happy: `paid: true` → debits `spin_cost_coins` and grants a prize.
  - Edge: two concurrent first-of-day spins consume at most the allowed free spins (lock covers check and consume).
  - Covers AE9. Happy: synthetic box priced 100 with coin outcomes 50 and 150 at equal weight → RTP 100.0 percent.
  - Edge: a booster outcome with no coin price → counted in `unvalued_weight_pct`, not valued.
  - Edge: loyalty outcome valued at the best coin-redeem rate.
  - Error: a box whose valued RTP exceeds 100 percent → listed in `violations`, `ok` false.
  - Edge: empty loot or zero price → reported as a violation without raising.
  - Happy: shipped config returns `ok` true and a row for every configured box and the wheel (shape only; no pinned numbers).
  - Happy: weighted pick returns only positive-weight entries over many draws with a seeded generator substituted.
- **Verification:** Free spins cannot silently become paid spins, and every configured box and the wheel has a published payout rate.

### U6. Shop v2 Deals tab

- **Goal:** Players reach every V9.2 mechanic from the storefront.
- **Requirements:** R1, R9 (KTD2, KTD10)
- **Dependencies:** U1, U2, U5
- **Files:**
  - Modify: `shop/index.html`
  - Modify: `static/js/shop-v2.js`
  - Modify: `static/css/shop-v2.css`
  - Test: `tests/unit/test_shop_v2_and_camgirls_feeds.py`
- **Approach:**
  1. Add the `deals` tab button, panel, mount ids, and the deep-link allowlist entry (`?tab=deals`).
  2. Hydrate from one `/api/shop/monetization/overview` call (it already returns VIP, loyalty, spin, boxes with odds, flash sales, gifting config, Top 25, and coin balance), plus `/api/shop/battle-pass`, which the overview omits. Refresh the overview after each spend.
  3. Run every spend through the existing confirm modal and `withVerification`. A paid spin or box open shows the price and sends `paid: true` only after confirmation. VIP purchase reuses the coin purchase flow for `vip-pass-monthly`.
  4. Guests see disabled actions and the existing sign-in prompt; no spend request fires for a guest.
  5. An "Odds and payout" disclosure reads `/api/shop/monetization/rtp-summary` and shows RTP and unvalued share.
  6. Use the pre-Shop-v2 panel in version history as the markup reference (KTD2).
- **Patterns to follow:** The API tab loader and `executePending` branches in `static/js/shop-v2.js`.
- **Execution note:** Prefer smoke-first for the UI once the API tests are green.
- **Test scenarios:**
  - Happy: `shop/index.html` contains the `deals` tab, panel, and mounts; `shop-v2.js` references each monetization route named in R1.
  - Happy: the allowlist accepts `deals`.
  - Covers AE1. Happy (smoke): signed-in free spin shows a result and flips status.
  - Error (smoke): guest taps spin → sign-in prompt, no network spend call.
  - Edge (smoke): free spins used → UI offers only the confirmed paid spin.
  - Happy (smoke): box odds and RTP disclosure render.
- **Verification:** The Deals tab loads without console errors and each action reaches its route.

### U7. Shop v2 API tab: canonical path and batch buy

- **Goal:** The UI uses the canonical path and exposes batch buy.
- **Requirements:** R2, R3
- **Dependencies:** U3
- **Files:**
  - Modify: `shop/index.html`
  - Modify: `static/js/shop-v2.js`
  - Test: `tests/unit/test_shop_api_commerce.py`
- **Approach:**
  1. `curlForOffer` uses the offer's `buy.coins.path` (now `/api/shop/api-purchase`) and includes `payment_method`.
  2. Offer cards get a select control and a "Batch buy selected (max 25)" action posting `lines` to `/api/shop/api-purchase/batch` through the confirm modal as a new pending kind. Results render per line.
  3. Guests are disabled, matching the quick-buy button.
- **Test scenarios:**
  - Happy: the UI contract asserts the batch control id and the `/api/shop/api-purchase/batch` string.
  - Happy: the copied curl path equals the offer feed path.
  - Edge: more than 25 selected → the UI trims or blocks with a message.
  - Error (smoke): one failing line shows its error and the rest show success.
- **Verification:** A signed-in user buys several offers in one action and sees each line's outcome.

### U8. Shop v2 Stall tab

- **Goal:** The Stall tab shows what the user owns and bought, and states honestly where auctions live.
- **Requirements:** R6, R8 (KTD4)
- **Dependencies:** U1
- **Files:**
  - Modify: `shop/index.html`
  - Modify: `static/js/shop-v2.js`
  - Test: `tests/unit/test_shop_v2_and_camgirls_feeds.py`
- **Approach:**
  1. On opening Stall, and after a successful purchase, load `/api/shop/inventory` and `/api/shop/purchases?limit=25` and render them into the stall panel, replacing the `#shop2-orders` placeholder.
  2. Rows with `download_url` render a download link.
  3. Guests see a sign-in prompt and no request is sent.
  4. Rewrite the panel copy: listing creation is on Profile, and auction browse, buy, bid, accept, and cancel are API-only for now (R8). Remove the claim that the market page hosts auction.
- **Test scenarios:**
  - Happy: markup has inventory and purchase mounts; script requests both routes.
  - Happy (smoke): signed-in user with a purchase sees it listed, and an owned digital good shows a download link.
  - Edge (smoke): empty inventory shows an empty state, not an error.
  - Error (smoke): guest sees a prompt and no network call.
  - Happy: stall copy no longer references market-hosted auction.
- **Verification:** The Stall tab renders real data for a signed-in user and a clear guest state.

### U9. Regression suite, docs, and PR packaging

- **Goal:** Prove the ten fixes and open the PR.
- **Requirements:** R1–R10
- **Dependencies:** U1–U8
- **Files:**
  - Modify: `tests/unit/test_shop_storefront_ui.py` (rewrite to Shop v2 contracts per KTD10)
  - Modify: `docs/SHOP_MONETIZATION_V92.md`
  - Modify/create tests listed in U1–U8
- **Approach:**
  1. Rewrite the stale storefront assertions to Shop v2: tabs, confirm modal, Deals, batch, stall mounts.
  2. Update the V9.2 doc: the frontend section matches the shipped Deals tab, the route table adds `rtp-summary`, and a short route-ownership section covers canonical paths, deprecated aliases, API-only auction routes, and the removed duplicates.
  3. Make sure each of R1–R10 has at least one automated assertion where practical; Deals, API batch, and Stall UI behavior may stay smoke.
  4. Open one PR whose description maps units to the ten problems and states casino shop and animations are untouched.
- **Test scenarios:**
  - Aggregate: identity, money binding, rail alignment, URL-map ownership, phantom-path scan, RTP summary, monetization hardening, and Shop v2 UI contracts all pass together.
- **Verification:** PR opened; checklist maps 1–10 to evidence; the shop unit subset is green.

---

## Verification Contract

| Gate | Command / action | Applies |
|------|------------------|---------|
| Focused shop units | `.venv/bin/python -m pytest tests/unit/test_shop_api_commerce.py tests/unit/test_shop_monetization.py tests/unit/test_11_shop_routes.py tests/unit/test_shop_payment_safety.py tests/unit/test_shop_purchase_profile_flow.py tests/unit/test_shop_v2_and_camgirls_feeds.py tests/unit/test_shop_storefront_ui.py tests/unit/test_shop_session_identity.py tests/unit/test_shop_money_binding.py tests/unit/test_shop_route_surface.py tests/unit/test_shop_rtp_summary.py -q` (on Windows use `.venv\Scripts\python`; adjust to files actually added) | After each unit, U9 |
| Lint touched Python | `.venv/bin/python -m flake8 backend/routes/shop_routes.py backend/routes/shop_monetization_routes.py backend/routes/monetization_expansion_routes.py backend/routes/game.py backend/services/shop_api_commerce_service.py backend/services/shop_monetization_service.py backend/services/account_resolution_service.py --select=E9,F63,F7,F82` | Before PR |
| JS syntax | `node --check static/js/shop-v2.js` when Node is available | After U6–U8 |
| Manual smoke | Signed-in `/shop`: Deals spin, box, odds disclosure; API tab batch buy; Stall inventory and history and download. Signed-out: Deals disabled, Stall prompt, catalog still loads | After U8 |
| PR | One PR; description lists problems 1–10; no casino files changed | U9 |

---

## Definition of Done

- Global: R1–R10 satisfied; Assumptions hold or the PR states the deviation; no casino shop or animation changes; abandoned experiments removed from the diff.
- U1: Private reads are session-first with mismatch 403 and guest-empty fallback, tested.
- U2: Battle pass, copy-trading purchase, and promo apply are money-bound, tested.
- U3: Offer feed, manifest, and UI share one path; batch rail is fixed per request.
- U4: URL map has one owner per shop URL; no phantom callers; deleted modules unreferenced.
- U5: Paid spins need `paid: true`; free-spin check and consume are atomic; RTP summary route live.
- U6: Deals tab live with confirmed spends and odds disclosure.
- U7: API tab batch buy usable with per-line results.
- U8: Stall shows inventory and history; auction copy is accurate.
- U9: Focused tests green; V9.2 doc matches shipped behavior; PR open with the ten-problem mapping.

---

## System-Wide Impact

- **Auth boundary:** Shop mutators and private reads move to session authority. Clients must send cookies (`credentials: 'same-origin'`, already set in `shop-v2.js`). Pages that sent only `?user_id=` now get guest-empty payloads until signed in.
- **Economy:** Paid spins become explicit, the free-spin race closes, and the coin-free `shop_v3_ultimate` purchase path loses its route.
- **External contracts:** The offer feed `buy` path changes for machine buyers; `/api/shop-v3/purchase` keeps working with a `Deprecation` header. The manifest and offer feed are consumed by agents through `/api/agent/shop/offers`, so the new path reaches them too.
- **Agent parity:** Every new Deals action already has an API route, so agents keep parity without new agent endpoints.
- **Docs:** `docs/SHOP_MONETIZATION_V92.md` stops claiming a tab that did not exist and documents route ownership.
- **Follow-up:** Auction UI, token enforcement on coin purchases, remaining body-trust writers, and animations stay separate.
