# Database upgrade audit

Date: 2026-12-08 (Europe/Copenhagen)

## Local snapshot (`instance/database.db`)
- Size ~560 KB, **23 tables**
- Notable empty hot tables: `player_levels` (0), `system_point_snapshots` (0), `point_transactions` (0), `user_points` (0)
- Live-ish: `camgirls_performers` (250), `user_accounts` / `user_profiles` (2), `error_logs` (2)
- Indexes are already dense on error/anomaly tables; gameplay point tables are empty locally (production likely fuller)

## Production realities (from code paths)
Profile latency was dominated by **SQLite write locks** when reads called `INSERT OR IGNORE` / `create_app()` / full DB merges — not missing indexes alone.

## Upgrade opportunities (priority)
1. **Keep file-fast reads for Profile** — `get_all_points_fast`, password/security file balances (already shipped).
2. **Never `create_app()` inside request handlers** — agent_db / comm_psych fixed to reuse app context.
3. **Indexes on production hot tables** — applied at boot via `ensure_sqlite_hot_path_tuning()`:
   - `system_point_snapshots(user_id, system_name, id DESC)`
   - `agent_activity(user_id, id DESC)`, `agent_progress(user_id)`
   - `player_levels` / `user_profiles` / `user_accounts` user_id indexes
4. **WAL mode** — `PRAGMA journal_mode=WAL` + `busy_timeout=5000` + `synchronous=NORMAL` on SQLite boot.
5. **Postgres path** when concurrency grows — same SQLAlchemy models; migrate `user_*`, points snapshots, agent_activity first.
6. **Schema cleanup** — many zero-row diagnostic tables (`anomaly_detection`, `predictions`, …) can stay but should not be on profile request path.
7. **Single points source of truth** — file store is durable today; DB merge should be async/best-effort, not blocking paint.

## Do not
- Add more `create_app()` helpers “for convenience”
- Run `inspect(db.engine).get_table_names()` on every profile request (cache it — done for comm_psych)
