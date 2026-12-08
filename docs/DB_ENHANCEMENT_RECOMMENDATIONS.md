# Database enhancement recommendations

Date: 2026-12-08 (Europe/Copenhagen)  
Source: production `/var/www/html/instance/database.db` (~2.8 MB, WAL on)

## What you actually use today

| Table | Rows | Role |
|-------|------|------|
| `error_logs` | 1876 | Heaviest table — debugging noise dominates DB |
| `user_accounts` | 309 | Canonical users |
| `user_profiles` | 294 | Profile prefs / onboarding |
| `camgirls_performers` | 250 | Camgirls catalog |
| `player_levels` | 30 | Partial XP mirror |
| Everything else below | 0–4 | Present but barely/never written |

**~20 tables are empty** including the ones meant for the economy: `point_transactions`, `system_point_snapshots`, `user_points`, `xp_history`, `shop_items`, `shop_purchases`, `user_inventory`, `agent_activity`, `agent_progress`.

## Dual reality: JSON files own the live economy

These run **outside** SQLite today:

- Unified points → `logs/unified_points/*.json` (26 files)
- MN2 addresses / ledger / stakes → `data/mn2_*.json`
- Economy engagement → `data/economy_engagement.json`
- Casino/exchange → `data/crypto_exchange/**` (~92 files)
- Password protection → `data/user_password_protection.json`
- Shop catalog → mostly seed/file, not `shop_items` table

So the “points / shop / agent / MN2” DB schemas exist, but **writers prefer files**. That is why profile was slow when it tried to merge empty/locked DB paths.

## Schema you already wrote but do not use

`migrations/schema_platform_extensions.sql` defines (not loaded in prod SQLite):

- `crypto_assets`, `user_wallet_accounts`
- `user_financial_profiles`, `payment_instruments`
- NFT / staking extension tables

Also modeled in code but unused in practice:

- Comm-psych tables (`comm_psych_*`) — file-first path
- Agent activity/progress — tables empty; file fallback path
- Calculator intelligence suite (`predictions`, `anomaly_detection`, `repair_log`, …) — all empty

Vidgenerator has extra model modules (`models_enhanced`, content categories, agent listeners) that are **not** in the main `src/db` factory.

## Recommended upgrades (practical order)

### P0 — Make the DB match what the product already does
1. **Ledger sync job** — periodically flush unified-points JSON → `system_point_snapshots` + `point_transactions` (async, not on profile paint).
2. **Shop DB path** — seed `shop_items`, write `shop_purchases` / `user_inventory` on buy (today’s empty shop tables are dead weight).
3. **Agent activity writers** — ensure agent actions hit `agent_activity` (tables exist, rows=0).
4. **Error log retention** — archive/trim `error_logs` (1876 and growing); roll into `error_summaries` (currently 0).

### P1 — New systems you do not use yet (high value)
1. **Apply `schema_platform_extensions.sql`** — multi-asset wallets + payment token vault + financial profile (KYC-lite). Replaces more ad-hoc MN2 JSON over time.
2. **Event / audit log table** — single append-only `platform_events(user_id, kind, payload, created_at)` for economy, login, withdraw, shop (queryable ops without scraping JSON).
3. **Session / identity link table** — map `device_fingerprint` / social provider → `user_id` with history (you store fingerprint on accounts but have no history table).
4. **Referral / attribution table** — durable referrals beyond ephemeral onboarding fields.

### P2 — Platform scale
1. **Postgres** for `user_*`, points ledger, agent_activity, error_logs when SQLite write contention returns under load.
2. **Read replicas / separate analytics DB** — keep calculator/prediction tables off the request path (or drop if unused).
3. **Prune unused calculator tables** if product has no UI/API writing them — less schema noise.

## What not to do
- Do not put profile first-paint back on full DB merges.
- Do not add more empty “intelligence” tables without a writer + UI.
- Do not store card PANs — extensions correctly use payment tokens only.

## Bottom line
You do not need many *new* inventions — you need to **turn on the systems already designed**: points ledger, shop tables, agent activity, and the platform-extension wallet/payment schema. The biggest unused opportunity is `schema_platform_extensions.sql` plus making the empty economy tables receive real writes.

## Implementation status (2026-12-08 Europe/Copenhagen)

All P0 + P1 items are wired:

| Item | How |
|------|-----|
| Ledger sync | `backend/services/points_ledger_sync_service.py` + boot deferred job + cron |
| Shop DB path | Ensured + seeded on boot via `platform_db_enhancements` |
| Agent activity | Tables ensured; file → DB backfill when empty; writers emit `platform_events` |
| Error retention | `error_log_retention_service` → `error_summaries` + trim |
| Platform extensions | Applied from `migrations/schema_platform_extensions.sql` |
| Events / identity / referral | `migrations/schema_platform_events_identity.sql` + helpers |
| Manual / cron | `scripts/platform_db_enhance.py`, `cron/platform_db_enhance.sh` |

P2 (Postgres / analytics split) remains a scale decision — not applied.
