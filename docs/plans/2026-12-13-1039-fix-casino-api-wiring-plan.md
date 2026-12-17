---
title: Casino API Wiring Fixes - Plan
type: fix and deploy
date: 2026-12-13
artifact_contract: ce-unified-plan/v1.0
product_contract_source: ce-plan-bootstrap
execution: code
---

# Casino API Wiring Fixes - Plan

## Goal Capsule

- **Objective:** Casino daily wheel, rivals, shop, fairness proofs, RTP audit, and identity binding work end-to-end for a signed-in player without dead paths or silent reward failures.
- **Means:** One PR closing the ten named API/product wiring gaps; animations deferred (KTD1, KTD2).
- **Authority:** Product Contract requirements override unit approach notes; Key Technical Decisions override mechanism details within those requirements; session-settled annotations are not reopened.
- **Stop conditions:** All ten problems have a ship-or-delete resolution with tests; no generator animation work; launch-blocking identity or credit failures would block ship.
- **Execution profile:** `code` — implement units in dependency order, verify with casino unit tests, open one PR.
- **Finish and ship:** Implementer (human or `ce-work`) lands the PR; caller pipeline decides merge.

---

## Product Contract

### Summary

Close ten concrete casino wiring gaps so existing backends and UI surfaces match: daily wheel status + fail-closed credit + real spin UI, VIP gate alignment, rivals path, session-bound play/reward identity, lootbox ship-or-kill, casino shop wiring, legacy slot aliases, fairness proof display, RTP audit surface, and MnUserId refresh after login. Generator animations are explicitly out of scope for this PR.

### Problem Frame

Several casino features look unfinished or broken from the player's view because UI and API disagree (rivals path, frozen user id, toast-only wheel), credit can fail silently after consuming the daily spin, VIP messaging gates the wheel while spin does not, shop and RTP audit APIs exist without UI, and planned lootbox/legacy slot surfaces are dead weight. Players and ops cannot trust reward loops or fairness/RTP transparency until these are aligned.

### Key Decisions

- **Ship all ten gaps in one PR before generator animations** (session-settled: user-directed — chosen over deferring some problems or animating first: user said solve all problems first then animations). Governs R1–R10.
- **Daily wheel must get GET status + fail-closed coin credit + real wheel UI** (session-settled: user-directed — chosen over leaving toast-only: primary reason the endpoint looks unused). Governs R1, R8.

### Requirements

**Daily wheel & VIP**

- R1. Players can load daily-wheel status (available / already spun / locked) via `GET /api/casino/daily-wheel` (or equivalent status path under `/api/casino/daily-wheel`), spin once per day via the existing POST, and see a real wheel UI result (not toast-only), with coin credit fail-closed: if credit fails after a winning slice, the spin must not stick as consumed success without coins.
- R2. VIP lounge messaging and spin eligibility use the same rule: spin requires lounge unlock (`min_xp`, default 5000) or messaging is rewritten only if the gate is intentionally removed — this plan keeps the gate (see Assumptions).

**Identity & paths**

- R3. Compete tab rivals load from a working path: UI calls match `/api/casino/rivals` (alias or rewrite from `rival-board`).
- R4. Play and reward routes bind identity to the signed-in session (session wins; body/query mismatch → reject), not trusted client `user_id` alone.
- R10. `casino.js` refreshes player identity from `MnUserId` / session after login instead of freezing `userId` at module load.

**Shop, lootbox, slots**

- R5. Casino lootbox is either a real open endpoint + minimal UI backed by existing data, or all planned `/api/casino/lootbox/open` references are removed — no 501 stub.
- R6. Main casino page shop panel (`#casino-shop`) loads catalog/owned and can purchase via existing `/api/casino/shop/catalog|owned|purchase`.
- R7. Legacy `slot-classic` / `slot-diamond` remain reachable as aliases of `/play/slot` with deprecation headers; `slot/race` stays the race-create contract (not aliased to a single spin).

**Fairness & RTP**

- R8. Fairness proofs returned by daily wheel (and similarly available play proofs where already returned) are shown in the casino UI.
- R9. `/api/casino/shop/rtp-audit` summaries are visible in the casino UI for players/ops (read-only compliance summary).

### Success Criteria

- A signed-in user under VIP unlock can open status, spin once, see wheel motion + fairness fields, and receive coins or a clear credit-failure error without a consumed-but-empty day.
- Compete rivals and shop panels leave the "Loading…" / empty-error state when APIs succeed.
- Body `user_id` spoofing on play/reward routes cannot credit another account when a session is present.
- After login, subsequent casino API calls use the new identity without a full page reload requiring manual refresh logic beyond the planned hook.
- One PR covers R1–R10; no animation/generator work in that PR.

### Scope Boundaries

**In scope**

- Backend routes/services for the ten problems; `static/js/casino.js` and `casino/index.html` wiring; doc cleanup for dead lootbox plan lines; unit tests; open PR.

**Out of scope / deferred**

### Deferred to Follow-Up Work

- Casino + camgirls animations via the video generator (explicit later phase).
- Broader casino deposit/withdraw session hardening beyond play & reward routes named in R4 (adjacent; deposit paths still use body-preferring `_resolve_casino_user_id` today).
- Wiring main-shop mystery boxes into the casino tab (separate product surface).

### Outside this product's identity

- Real-money licensing / EU aggregator work (separate `eu_crypto_casino_platform` plan).

### Acceptance Examples

- AE1. Covers R1. Given status says available and user is unlocked, when they spin a 50-coin slice and credit succeeds, then UI shows the slice, balance increases by 50, and a second spin same day returns `DAILY_WHEEL_USED`.
- AE2. Covers R1. Given credit would fail, when spin draws a winning slice, then response is failure (or rolled-back day mark), balance unchanged, and a later successful spin is still possible that day.
- AE3. Covers R2. Given XP below `min_xp`, when POST spin is called, then request is rejected with an unlock-related error consistent with lounge messaging.
- AE4. Covers R4. Given session user A and body `user_id` B, when POST play or daily-wheel spin runs, then 403 `USER_MISMATCH` (or equivalent) and no credit to B.
- AE5. Covers R3, R6. Given APIs healthy, when Compete and shop panels refresh, then rivals and catalog render without calling missing paths.

### Actors

- A1. Signed-in casino player
- A2. Implementer / PR author
- A3. Ops viewer of RTP compliance summary (same UI surface, read-only)

---

## Planning Contract

### Key Technical Decisions

- KTD1. **Single PR for all ten wiring fixes; animations later** (session-settled: user-directed — chosen over deferring some problems or animating first: solve API/product gaps before generator animations). Instantiates Key Decision 1 / R1–R10.
- KTD2. **Daily wheel: GET status + fail-closed `_apply_coin_delta` + real wheel UI** (session-settled: user-directed — chosen over toast-only: endpoint otherwise looks unused). Instantiates Key Decision 2 / R1, R8.
- KTD3. **VIP: fail-closed gate on spin using lounge `min_xp` unlock** (assumption — open area; prefer gate over removing VIP-only messaging). Align lounge `daily_wheel.available` with POST enforcement. Governs R2.
- KTD4. **Session-first identity for play & reward routes**, patterned on `economy_routes._session_user` / `wallet_canonical_routes.resolve_wallet_user`. When a session exists, it is authoritative and body/query mismatch → 403. When no session, **do not honor client-supplied `user_id`** for mutators — fall back only to identification/`default_user` so arbitrary body spoofing cannot select another account. Do not copy casino deposit’s body-preferring `_resolve_casino_user_id` as the target pattern. Governs R4, R10.
- KTD5. **Lootbox: delete planned casino lootbox references** (assumption — open area; no casino lootbox progression/catalog data exists; shop mystery boxes live under `/api/shop/mystery-box/*` and are out of scope). Governs R5.
- KTD6. **Legacy slots: keep classic/diamond as thin aliases of `play_slot` with `Deprecation` / `Sunset` response headers**; keep `/play/slot/race` as race-create (already distinct). Prefer alias over deletion to avoid breaking external callers. Governs R7.
- KTD7. **Rivals: fix UI to `/api/casino/rivals` and optionally add `/rival-board` alias** so either path works. Governs R3.

### Assumptions

- VIP gate remains: spin requires lounge unlock at `min_xp` (~5000 XP); lounge copy stays VIP-framed.
- No casino lootbox product ships in this PR; plan docs lose `/lootbox/open` lines; no 501 stub route.
- “Money path” identity target means economy/wallet session binding, not the current casino PayPal deposit helper.
- Anonymous/coins guests may keep playing without a Flask login session, but only via identification/default resolution — never via a client-picked `user_id` (KTD4 soft-bind). Hard `SESSION_REQUIRED` on every coin spin is rejected as too breaking for current `/casino/` UX.
- `/play/slot/race` is not an unused duplicate of `/play/slot`; it stays race-create with optional deprecation docs only if callers are confirmed absent.
- Fairness UI for this PR prioritizes daily-wheel response `fairness` plus a small reusable display near existing crash fairness patterns; full per-game verify UX beyond that is follow-up if time-boxed.
- RTP audit panel is read-only summary of `audit_rtp_compliance()` (ok / violations / policy), not an ops-auth-gated admin console.

### High-Level Technical Design

```mermaid
flowchart LR
  UI[casino.js / index.html]
  Routes[casino_routes.py]
  Prog[casino_progression.spin_daily_wheel]
  Shop[casino_shop_service]
  Sess[session user_id]
  UI -->|GET daily-wheel status| Routes
  UI -->|POST daily-wheel/spin| Routes
  Routes -->|session bind KTD4| Sess
  Routes --> Prog
  Prog -->|credit fail-closed| Ledger[coin ledger]
  UI -->|GET rivals / shop / rtp-audit| Routes
  Routes --> Shop
```

```mermaid
stateDiagram-v2
  [*] --> Available: GET status unlocked and not spun
  [*] --> Locked: GET status XP below min_xp
  [*] --> Used: GET status spun today
  Available --> Crediting: POST spin draw
  Crediting --> Used: credit ok
  Crediting --> Available: credit fail rollback
  Locked --> Locked: POST spin rejected
  Used --> Used: POST spin DAILY_WHEEL_USED
```

### Sequencing

1. U1 identity helpers (unblocks safe reward work)
2. U2 daily-wheel API + VIP gate
3. U3 path/contract cleanup (rivals, slots, lootbox docs)
4. U4 UI: wheel, fairness, shop, RTP, identity refresh
5. U5 regression tests + PR

### Risks & Dependencies

- Tightening identity may break clients that only send body `user_id` without cookies — mitigate with clear 401/403 codes and ensure casino.js sends credentials (`credentials: 'same-origin'` if not already).
- Fail-closed wheel must not leave orphan ledger credits if day-mark rollback races — keep mark+credit under the same lock or mark-after-credit.
- `#casino-shop` has never been wired; empty catalog is a data issue, not only JS — verify `data/casino_shop_catalog.json` has items during implementation.

### Sources & Research

- `backend/routes/casino_routes.py` — daily-wheel spin, rivals, shop, rtp-audit, legacy slots, `_resolve_casino_user_id` body-first
- `backend/services/casino_progression.py` — `spin_daily_wheel` swallows credit errors
- `backend/services/casino_service.py` — VIP lounge `daily_wheel.available` gated on unlock; wrappers for spin/shop
- `backend/routes/economy_routes.py`, `backend/routes/wallet_canonical_routes.py` — session bind patterns
- `static/js/casino.js` — frozen `userId`, toast-only `spinDailyWheel`, `rival-board`, no shop catalog calls
- `casino/index.html` — `#casino-daily-wheel`, `#casino-shop`, `#casino-rivals`
- `docs/CASINO_EXPANSION_PLAN.md` — planned `/lootbox/open`
- `tests/unit/test_casino_competition_expansion.py`, `test_casino_ideas_slice.py`, `test_casino_routes.py`

External research skipped: local patterns for session binding, shop, and fairness already exist.

---

## Implementation Units

### U1. Session-bound play and reward identity

- **Goal:** Play and reward routes resolve the acting user from session with mismatch rejection; foundation for R4/R10 backend half.
- **Requirements:** R4
- **Dependencies:** None
- **Files:**
  - Modify: `backend/routes/casino_routes.py`
  - Test: `tests/unit/test_casino_session_identity.py` (new) or extend `tests/unit/test_casino_routes.py`
- **Approach:**
  1. Add a session-binding helper for play/reward (and daily-wheel, shop purchase) that mirrors economy/wallet: session uid required for mutating reward paths; optional read paths may allow session-or-query but reject mismatch.
  2. Replace body-first resolution on POST play/*, daily-wheel/spin, shop/purchase, and other reward mutators in scope; leave deposit/withdraw for follow-up unless trivial to share the helper.
  3. Preserve ops/callback auth exceptions where they already exist.
- **Patterns to follow:** `economy_routes._session_user`, `wallet_canonical_routes.resolve_wallet_user`
- **Execution note:** Characterization tests for current body-trust behavior before flipping resolver, then assert mismatch 403.
- **Test scenarios:**
  - Happy path: session A, matching body A → play succeeds as A
  - Error: session A, body B → 403 USER_MISMATCH, no side effects
  - Happy: no session, no body user_id → identification/default path still allows coins play as today
  - Error: no session but body names a concrete foreign user_id → ignored (not credited as that user); identification/default used instead
  - Edge: `default_user` session treated as unsigned
- **Verification:** Mismatch spoof cannot move another user’s coins; signed-in and anonymous coins play both still work under KTD4.

### U2. Daily wheel status, fail-closed credit, VIP gate

- **Goal:** Status GET, reliable credit, and spin gated to lounge unlock.
- **Requirements:** R1, R2 (KTD2, KTD3)
- **Dependencies:** U1
- **Files:**
  - Modify: `backend/routes/casino_routes.py`
  - Modify: `backend/services/casino_progression.py`
  - Modify: `backend/services/casino_service.py` (VIP/status payload consistency)
  - Test: `tests/unit/test_casino_daily_wheel.py` (new) or extend competition/ideas tests
- **Approach:**
  1. Add `GET /api/casino/daily-wheel` returning available, spun_today, unlocked, min_xp, user_xp, slices metadata needed by UI (no secret weights required beyond what config already exposes publicly).
  2. Change `spin_daily_wheel` so credit failure rolls back the day mark (or mark only after credit) and returns `success: false` with a clear code — never `except: pass` after consuming the day.
  3. Enforce lounge unlock inside spin (and reflect on GET); reuse lounge `min_xp` source of truth.
  4. Keep returning `fairness` on successful spins.
- **Patterns to follow:** Existing progression lock/`_today_key`; VIP lounge fields in `get_vip_lounge`
- **Test scenarios:**
  - Happy: unlocked, first spin → coins + fairness + spun_today
  - Edge: second spin same day → DAILY_WHEEL_USED
  - Error: locked XP → rejected consistently with lounge
  - Error: mocked credit failure → day not consumed / retryable; balance unchanged
  - Integration: GET status mirrors POST eligibility
- **Verification:** AE1–AE3 hold under unit tests.

### U3. Rivals alias, legacy slot headers, lootbox cleanup

- **Goal:** Fix rivals path contract; deprecate classic/diamond aliases; remove dead lootbox plan surface.
- **Requirements:** R3, R5, R7 (KTD5, KTD6, KTD7)
- **Dependencies:** None (can parallel U2)
- **Files:**
  - Modify: `backend/routes/casino_routes.py`
  - Modify: `docs/CASINO_EXPANSION_PLAN.md` (remove `/lootbox/open` plan line)
  - Optionally modify: `docs/CASINO_TODO.md` / `docs/CASINO_IDEAS.md` if they mention casino lootbox
  - Test: extend `tests/unit/test_casino_competition_expansion.py`, `tests/unit/test_casino_routes.py`
- **Approach:**
  1. Register `GET /api/casino/rival-board` as alias of `casino_rivals` (and/or fix only the JS in U4 — prefer both).
  2. On `slot-classic` / `slot-diamond`, set deprecation headers; keep delegating to `play_slot` (already true in service).
  3. Do not add `/api/casino/lootbox/open`; delete planned references.
  4. Leave `/play/slot/race` as race-create.
- **Test scenarios:**
  - Happy: `/rivals` and `/rival-board` return same success shape
  - Happy: classic/diamond still return play_slot-shaped success for valid bet
  - Edge: response includes Deprecation header on legacy slot POSTs
  - Test expectation for lootbox: none for a new route — assert docs no longer advertise `/api/casino/lootbox/open` if a doc test exists; otherwise manual verification in PR checklist
- **Verification:** Rival board path works from either URL; no lootbox 501; legacy slots still playable.

### U4. Casino UI: wheel, fairness, shop, RTP, identity refresh

- **Goal:** Player-visible wiring for R1, R3, R6, R8, R9, R10.
- **Requirements:** R1, R3, R6, R8, R9, R10 (KTD2, KTD7)
- **Dependencies:** U1, U2, U3
- **Files:**
  - Modify: `static/js/casino.js`
  - Modify: `casino/index.html` (wheel canvas/result + fairness + RTP summary mounts as needed)
  - Optionally modify: casino CSS if an existing sheet already styles wheel/shop
  - Test: prefer API unit coverage from U2/U5; add a lightweight JS-free contract test where feasible; browser smoke optional in Verification Contract
- **Approach:**
  1. Replace `const userId` with a `getUserId()` (or mutable refresh) reading `MnUserId` / `game_user_id`; hook login/identify events already used elsewhere (`user-identification.js` patterns).
  2. Point rivals fetch at `/api/casino/rivals` (alias makes old path safe during deploy).
  3. Implement `refreshCasinoShop` using catalog/owned/purchase; bind to Compete/shop panel refresh.
  4. Load rtp-audit into a small summary near shop or fairness export row.
  5. Daily wheel: GET status to enable/disable button; on spin, animate/render slice result (reuse wheel canvas patterns from existing `wheel-spin` UI if practical) and show fairness hash/seed/nonce; stop toast-only as the sole feedback.
- **Patterns to follow:** Crash fairness block; existing `api()` helper; Compete tab refresh structure
- **Execution note:** Prefer smoke-first for UI wiring after API tests are green.
- **Test scenarios:**
  - Integration (API): shop purchase + catalog owned flag (existing competition tests)
  - Happy (manual/smoke): after login, wheel status and balance calls use new id without reload
  - Happy (manual/smoke): spin shows on-page result + fairness fields
  - Error (manual/smoke): locked VIP shows unlock messaging on wheel control
- **Verification:** AE5; home wheel and Compete shop no longer stuck on Loading; fairness visible after spin.

### U5. Regression suite and PR packaging

- **Goal:** Prove the ten fixes and open the PR.
- **Requirements:** R1–R10
- **Dependencies:** U1–U4
- **Files:**
  - Modify/create tests under `tests/unit/` as listed in U1–U4
  - No production code beyond fixes found while greening tests
- **Approach:**
  1. Consolidate coverage so each of the ten problems has at least one automated assertion where practical (UI identity refresh may remain smoke).
  2. Run focused casino unit modules; fix regressions without expanding scope.
  3. Open one PR whose description maps commits/units to the ten problems and states animations are follow-up.
- **Test scenarios:**
  - Aggregate: suite covering session mismatch, daily wheel GET/spin/credit fail-closed, VIP lock, rivals alias, rtp-audit JSON, shop catalog route, legacy slot deprecation header
- **Verification:** PR opened; checklist in PR body maps 1–10 to evidence; CI/unit subset green for touched tests.

---

## Verification Contract

| Gate | Command / action | Applies |
|------|------------------|---------|
| Focused casino units | `.venv/bin/python -m pytest tests/unit/test_casino_competition_expansion.py tests/unit/test_casino_ideas_slice.py tests/unit/test_casino_routes.py tests/unit/test_casino_daily_wheel.py tests/unit/test_casino_session_identity.py -q` (adjust to files actually added) | After U1–U3, U5 |
| Lint touched Python | `.venv/bin/python -m flake8 backend/routes/casino_routes.py backend/services/casino_progression.py --select=E9,F63,F7,F82` | Before PR |
| Manual smoke | Signed-in `/casino/`: login refresh, wheel status/spin/UI+fairness, rivals, shop buy, RTP summary visible | After U4 |
| PR | One PR; description lists problems 1–10; no animation commits | U5 |

---

## Definition of Done

- Global: R1–R10 satisfied; Assumptions hold; no generator animation code; abandoned experiments removed from the diff.
- U1: Session mismatch cannot hijack play/reward credits.
- U2: GET status + fail-closed credit + VIP gate tested.
- U3: Rivals alias live; lootbox plan refs gone; legacy slots deprecated but working.
- U4: Wheel UI, fairness, shop, RTP, identity refresh wired on main casino page.
- U5: Focused tests green; PR open with ten-problem mapping.

---

## System-Wide Impact

- **Auth boundary:** Casino mutators move toward session authority; clients must send cookies.
- **Economy:** Daily wheel credits become reliable or visibly failed — ledger integrity improves.
- **Docs:** Expansion plan no longer promises casino lootbox.
- **Follow-up:** Deposit/withdraw and generator animations remain separate.
