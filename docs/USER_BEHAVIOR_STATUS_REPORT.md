# User behavior status report

**Date:** 2026-12-13 (Europe/Copenhagen)  
**Scope:** Live site user flows — identity, login/logout, session, profile, wallet-facing account UX  
**Branch intent:** Report-only PR. Documents problems and a fix plan; does not ship product code.  
**Prod baseline when written:** `origin/main` @ `5452727f` deployed, with open PR #221 API Lab overlay.

---

## Executive summary

Users cannot reliably **log out**. The logout API clears the Flask session cookie binding, but the next request usually **re-identifies the same visitor** from IP / fingerprint and binds them again. Client logout paths also leave identity keys behind and immediately reload profile/shop state under a resolved user id.

Secondary user-behavior problems: fragmented identity storage, confusing “guest vs account” UX, create/bind quirks, incomplete session revoke semantics, and soft-delete-only account removal.

**Primary product goal for follow-up work:** one explicit account lifecycle —

`anonymous guest → optional registered account → authenticated session → real logout to guest`

— where logout is durable until the user deliberately signs in again.

---

## P0 — Logout does not end the visit

### Symptom
- Profile **Logout**, nav toolbar **Logout**, and shop **Log out** all call `POST /api/user/logout`.
- API often returns `{ "success": true }`.
- User still appears logged in (same or equivalent `user_*` id) after reload / next navigation.

### Root cause (code-backed)

1. **Server logout is shallow**  
   `POST /api/user/logout` → `clear_session_user()` only pops `session["user_id"]`  
   (`backend/routes/user_profile_routes.py`, `backend/services/account_resolution_service.py`).

2. **Lifecycle middleware rebinds immediately**  
   On later requests, when resolution falls back to `default_user`,  
   `ai_user_lifecycle_middleware._auto_create_anonymous_user()` calls  
   `user_identification.identify_or_create_user()` and then **`set_session_user(uid)`** again  
   (`backend/middleware/ai_user_lifecycle_middleware.py`).

3. **Fingerprint mapping survives logout**  
   Identification matches IP + UA (and related) fingerprints under `logs/user_identifiers/`.  
   Logout never clears or marks those mappings “signed out”.

4. **Client logout is incomplete / contradictory**
   - Nav: removes `game_user_id`, `user_id`, `user_token` — **not** `mn_user_id` — then redirects home  
     (`static/js/navigation-toolbar.js`).
   - Profile: clears two keys, then calls `profileResolvedUserId()` / `loadProfile()` / hub refresh, which re-resolves an id  
     (`profile/index.html`).
   - Shop: clears two keys then reloads shop, which re-resolves via binders  
     (`static/js/shop-profile-manager.js`).
   - Shared reader still considers `mn_user_id`  
     (`static/js/user-id.js`).

5. **Live probe (2026-12-13)**  
   - `GET /api/user/identity` (no cookie) still returned a fingerprint user  
     (`resolution_source: "identification"`, `user_id: user_e6ab97e9…`).  
   - `POST /api/user/logout` returned `{ "success": true }` without ending that identification path.

### Fix plan (ordered)

| Step | Change | Owner surface |
|------|--------|----------------|
| 1 | Introduce explicit `session["auth_state"]` ∈ `{guest, identified, authenticated}` and `session["logout_until"]` / `signed_out` flag | server session |
| 2 | On logout: clear session user **and** set signed-out; do **not** call `set_session_user` from middleware while signed-out | middleware |
| 3 | While signed-out, identity APIs return guest (`anonymous`, no authenticated id) unless user binds/logs in | `/api/user/identity`, resolve helpers |
| 4 | Client: clear `game_user_id`, `user_id`, `mn_user_id`, tokens; broadcast `mn:logout`; stop profile/shop auto-reload into a resolved id | all logout UIs |
| 5 | Optional “Continue as this device” CTA after logout for users who want fingerprint restore | UX |
| 6 | Tests: logout → next request stays guest; bind/login ends guest; fingerprint alone must not override signed-out | unit + browser smoke |

**Acceptance:** After Logout, hard refresh shows guest / empty account controls until the user explicitly Use ID / password login / OAuth.

---

## P0 — Identity is ambient, not chosen

### Symptom
Visitors get a durable `user_*` account without understanding they “signed up”. Switching accounts feels sticky; logout feels broken because the device keeps owning an id.

### Root cause
- Middleware auto-creates accounts for anonymous traffic.
- Identification priority mixes email / fingerprint / localStorage.
- Many pages call `backendConnector.getUserId()` / `MnUserId.resolve()` and treat any string as “logged in”.

### Fix plan
- Separate **device id** (analytics / anti-abuse) from **account id** (balances, wallet, profile).
- UI copy: “Browsing as guest” vs “Signed in as …”.
- Only promote fingerprint id to session when user opts in **or** when not signed-out (after logout fix).
- Keep PR #217 canonical-user work, but gate auto-session-bind behind auth_state.

---

## P1 — Multiple client identity keys drift

### Symptom
Different widgets show different users; logout appears to work in one panel and not another.

### Evidence
Keys in play: `game_user_id`, `user_id`, `mn_user_id`, plus in-memory `profileManager.userId` / connector caches.  
Logout paths do not clear the same set.

### Fix plan
- Single writer: `MnUserId.set(id | null)` / `MnUserId.clear()`.
- All logout / bind / create paths go through it.
- Deprecate direct `localStorage.setItem('game_user_id', …)` outside that module (lint or codemod later).

---

## P1 — Create / bind UX quirks

### Symptom
- `POST /api/user/create` historically returns confusing bodies (e.g. “User already exists”) even when persistence happened (known AGENTS.md quirk).
- Bind-session may demand password; create/login messaging is inconsistent across `/profile`, `/user/`, shop manager.
- Live create probe can fail with generic 400 depending on client/proxy framing.

### Fix plan
- Make create idempotent and honest: `created: true|false`, `user_id`, no false 400 for “already exists” when the caller’s intent is ensure-account.
- Align Use ID / Sync session / Create account button copy with required password gates.
- Browser smoke for create → bind → logout → guest.

---

## P1 — Session revoke vs cookie session

### Symptom
Profile can list devices / revoke sessions (`data/account_sessions.json`), but logout/cookie clearing and revoke semantics are easy to confuse. Revoking “other devices” does not fix “I cannot leave this device”.

### Fix plan
- Document and implement: **Logout = this browser**. **Revoke = invalidate listed session ids**.
- Ensure revoked registry is checked before trusting `session["user_id"]` on every authenticated resolve (partially present; verify on prod path).
- Prefer DB-backed sessions before high-value wallet reliance.

---

## P1 — Wallet / money routes and user confusion

### Symptom (user-facing)
Balances or withdraw UI appear tied to a user the visitor did not intend; after “logout” money UI may still resolve the fingerprint account.

### Context
Recent merged work (#211 wallet canonical, #218 exchange hardening, #220 session-only withdraw) improves server auth, but client identity still ambient-rebinds (P0). Users experience this as “I logged out but my wallet is still there.”

### Fix plan
- Money widgets must use authenticated session user only; if guest/signed-out, show CTA to sign in — never fingerprint fallback for withdraw/swap.
- After logout fix, re-test profile MN2 wallet, shop pay, exchange, casino cashout.

---

## P2 — Soft delete only

### Symptom
Account delete is soft-delete; user may believe data is gone while progress stores remain.

### Fix plan
- Retention policy for points, ledger, shop, MN2 addresses.
- Hard-delete job + export-before-delete UX (export API already sketched in profile docs).

---

## P2 — Profile density / feedback

### Symptom
After account actions (logout, sync, create), status text is easy to miss; some cards still alert/silent-fail (`docs/PROFILE_USER_PAGE_REPORT.md`).

### Fix plan
- One account toast/banner region for success/error.
- Disable Logout button until request finishes; then force guest shell without refetching identified user.

---

## P2 — OAuth / recovery gaps

### Symptom
Linked-provider unlink may be local-only without stored tokens; password recovery needs real email delivery.

### Fix plan
- As in existing profile report: SMTP/provider for recovery; secret store for OAuth tokens before promising full disconnect.

---

## Cross-cutting inventory (user behavior)

| Area | Problem | Severity | Fix theme |
|------|---------|----------|-----------|
| Logout | Session cleared but fingerprint rebinds | P0 | signed-out gate + client clear-all |
| Identity | Ambient auto-account | P0 | device id ≠ account id |
| localStorage | Incomplete key clear | P1 | `MnUserId.clear()` |
| Create/bind | Misleading API / copy | P1 | idempotent create + UX |
| Sessions | Revoke ≠ logout | P1 | clarify + enforce registry |
| Wallet UX | Money follows ambient id | P1 | auth-only money resolve |
| Delete | Soft-delete only | P2 | retention + hard delete |
| Profile UX | Weak post-action feedback | P2 | banner + guest shell |
| OAuth/recovery | Incomplete | P2 | email + token store |

---

## Suggested implementation PR sequence

1. **`fix/user-logout-signed-out`** — P0 logout durability (server signed-out + client clear + tests).  
2. **`fix/user-identity-guest-shell`** — guest UI + money widgets refuse fingerprint fallback.  
3. **`fix/user-create-bind-honesty`** — create/bind response + copy.  
4. **`chore/user-id-single-writer`** — `MnUserId` as sole client identity API.  
5. Privacy/delete and OAuth/recovery follow-ups as capacity allows.

Do **not** merge this report PR as a substitute for (1). Merge this as the tracking/spec source, then land fix PRs against it (`Related: #NNN`).

---

## Verification checklist (for the logout fix PR)

- [ ] Logout from `/profile` → refresh → guest (no `user_*` in identity as authenticated).  
- [ ] Logout from nav toolbar → land home → still guest.  
- [ ] Logout from shop manager → shop treats guest until Use ID.  
- [ ] `mn_user_id` absent after logout.  
- [ ] Fingerprint still exists server-side for abuse controls but does **not** auto session-bind while signed-out.  
- [ ] Explicit Use ID / password login restores account.  
- [ ] Withdraw / swap / pay routes 401 for guest.  
- [ ] Pytest + one Playwright (or scripted browser) smoke for logout.

---

## References

- `backend/routes/user_profile_routes.py` — `POST /api/user/logout`, bind-session  
- `backend/services/account_resolution_service.py` — resolve / set / clear session  
- `backend/middleware/ai_user_lifecycle_middleware.py` — auto identify + `set_session_user`  
- `backend/services/user_identification.py` — fingerprint create/match  
- `static/js/navigation-toolbar.js` — `window.logout`  
- `static/js/user-id.js` / `static/js/user-identification.js` — client keys  
- `profile/index.html` — account logout handler  
- `static/js/shop-profile-manager.js` — shop logout  
- `docs/PROFILE_USER_PAGE_REPORT.md`, `docs/PROFILE_PAGE_API_CONTRACT.md`  
- Merged identity/wallet PRs: #217, #211, #218, #220  

---

## Out of scope for this document

- Non-user ops (MN2 daemon fleet collateral, hosting UTXOs).  
- Pure content/features (library articles, generator v2 UI) except where they consume user id.  
- API Lab catalog UX (#221) except as current prod overlay note.
