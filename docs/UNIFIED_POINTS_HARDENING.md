# Unified points hardening

What changed and how to use it.

- **File store is canonical.** `logs/unified_points/<user>.json` is written first; SQL is a mirror.
  `get_all_points` merges file and SQL, but a key present in the file always takes the file value
  (so a spend is never hidden by an older snapshot). SQL only fills keys the file lacks. `xp_total` and `level` keep `max()`.
- **Schema-aware mirror.** `add_points` / `spend_points` write `system_point_snapshots` in either shape
  (`system_name, point_value, ...` or the ORM shape `point_type, total`) and a real `credit` / `debit` row in
  `point_transactions`. The column logic is shared with `points_ledger_sync_service`.
- **Durable idempotency.** For money types, `metadata["reference"]` (or `idempotency_key`) is stored in the user's
  file (`refs`, last 500) and checked under the file lock, so it holds across restarts and workers.
- **Locks.** Every read-modify-write of a points file, and every `mn2_ledger.append_entry`, takes a thread lock plus an
  `fcntl.flock` on a `.lock` file. Writes go through `atomic_write_json` (unique tmp name, fsync, `os.replace`).
- **`spend_points(user, type, amount, source, metadata)`** checks the balance and subtracts under one lock and returns
  `{"success": False, "error": "insufficient_funds", "balance", "need"}` instead of overdrawing.
  `economy_engagement_service.debit_mn2` uses it.
- **Routes.** `POST /api/points/add` needs the session user (or the ops secret in `X-Ops-Secret` / `X-Ops-Token`),
  refuses non-positive amounts, and refuses every cash, balance and crypto type for everyone.
  `GET /api/stats/activity` needs the session user and reads only that user's record.
- **`is_txid_processed`** also counts `chain_reward_payout`, so the deposit scanner does not credit a reward twice.
- **Reconcile (read-only):** `python scripts/points_ledger_reconcile.py --json` compares `mn2_ledger.json`, the points
  files and `user_points`. It has no write mode and opens the database read-only.
