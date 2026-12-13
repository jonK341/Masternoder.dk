"""Flush unified-points JSON files into SQLite ledger tables (async / cron).

Does not run on profile paint. Idempotent per user+system: writes a snapshot and
user_points balance when file totals differ from the latest DB snapshot.
"""
from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import text
from sqlalchemy.engine import Engine

logger = logging.getLogger(__name__)

_SKIP_KEYS = frozenset({
    "user_id", "updated_at", "created_at", "last_updated", "systems",
    "metadata", "history", "transactions", "version",
})


def _repo_root() -> str:
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _points_dir(base_dir: Optional[str] = None) -> str:
    root = base_dir or _repo_root()
    return os.path.join(root, "logs", "unified_points")


def _iter_point_files(points_dir: str) -> List[Tuple[str, str]]:
    out: List[Tuple[str, str]] = []
    if not os.path.isdir(points_dir):
        return out
    for name in os.listdir(points_dir):
        if not name.endswith(".json") or name.endswith(".tmp"):
            continue
        path = os.path.join(points_dir, name)
        if os.path.isfile(path):
            out.append((name[:-5], path))
    return out


def _extract_balances(store: Dict[str, Any]) -> Dict[str, float]:
    balances: Dict[str, float] = {}
    systems = store.get("systems")
    if isinstance(systems, dict):
        for key, val in systems.items():
            if key in _SKIP_KEYS:
                continue
            try:
                balances[str(key)] = float(val or 0)
            except (TypeError, ValueError):
                continue
    for key, val in store.items():
        if key in _SKIP_KEYS or isinstance(val, (dict, list)):
            continue
        try:
            balances[str(key)] = float(val or 0)
        except (TypeError, ValueError):
            continue
    return balances


def _snapshot_columns(conn) -> set:
    try:
        rows = conn.execute(text("PRAGMA table_info(system_point_snapshots)")).fetchall()
        return {r[1] for r in rows}
    except Exception:
        return set()


def _latest_snapshot(conn, user_id: str, system_name: str, cols: Optional[set] = None) -> Optional[float]:
    cols = cols if cols is not None else _snapshot_columns(conn)
    if "point_value" in cols and "system_name" in cols:
        sql = """
            SELECT point_value FROM system_point_snapshots
            WHERE user_id = :user_id AND system_name = :system_name
            ORDER BY id DESC LIMIT 1
        """
    elif "total" in cols and "point_type" in cols:
        sql = """
            SELECT total FROM system_point_snapshots
            WHERE user_id = :user_id AND point_type = :system_name
            ORDER BY id DESC LIMIT 1
        """
    else:
        return None
    row = conn.execute(
        text(sql),
        {"user_id": user_id, "system_name": system_name},
    ).first()
    if not row:
        return None
    try:
        return float(row[0] or 0)
    except (TypeError, ValueError):
        return 0.0


def _insert_snapshot(conn, *, user_id: str, system_name: str, value: float, previous: float, delta: float, now: str, path: str, cols: set, source: str = "ledger_sync", sync_tag: str = "file_to_ledger") -> None:
    meta = json.dumps({"synced_at": now, "path": os.path.basename(path), "sync": sync_tag})
    if "point_value" in cols and "system_name" in cols:
        if "previous_value" in cols:
            conn.execute(
                text(
                    """
                    INSERT INTO system_point_snapshots
                        (user_id, system_name, point_value, previous_value, delta,
                         snapshot_data, source, metadata, created_at, updated_at)
                    VALUES
                        (:user_id, :system_name, :point_value, :previous_value, :delta,
                         :snapshot_data, :source, :metadata, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
                    """
                ),
                {
                    "user_id": user_id,
                    "system_name": system_name[:100],
                    "point_value": value,
                    "previous_value": previous,
                    "delta": delta,
                    "snapshot_data": meta,
                    "source": source,
                    "metadata": meta,
                },
            )
        else:
            conn.execute(
                text(
                    """
                    INSERT INTO system_point_snapshots
                        (user_id, system_name, point_value, snapshot_data, created_at)
                    VALUES
                        (:user_id, :system_name, :point_value, :snapshot_data, CURRENT_TIMESTAMP)
                    """
                ),
                {
                    "user_id": user_id,
                    "system_name": system_name[:100],
                    "point_value": value,
                    "snapshot_data": meta,
                },
            )
        return
    # ORM / create_all shape used in production today
    conn.execute(
        text(
            """
            INSERT INTO system_point_snapshots
                (user_id, point_type, total, snapshot_data, created_at)
            VALUES
                (:user_id, :point_type, :total, :snapshot_data, CURRENT_TIMESTAMP)
            """
        ),
        {
            "user_id": user_id,
            "point_type": system_name[:64],
            "total": value,
            "snapshot_data": meta,
        },
    )


def _ensure_ledger_tables(conn) -> None:
    conn.execute(
        text(
            """
            CREATE TABLE IF NOT EXISTS system_point_snapshots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id VARCHAR(100) NOT NULL,
                system_name VARCHAR(100),
                point_type VARCHAR(64),
                point_value DECIMAL(15,2) DEFAULT 0,
                total FLOAT DEFAULT 0,
                previous_value DECIMAL(15,2) DEFAULT 0,
                delta DECIMAL(15,2) DEFAULT 0,
                snapshot_data TEXT,
                source VARCHAR(100),
                metadata TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
    )
    conn.execute(
        text(
            """
            CREATE TABLE IF NOT EXISTS point_transactions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id VARCHAR(100) NOT NULL,
                system_name VARCHAR(100) NOT NULL,
                transaction_type VARCHAR(50) NOT NULL,
                amount NUMERIC NOT NULL,
                balance_before NUMERIC DEFAULT 0,
                balance_after NUMERIC DEFAULT 0,
                source VARCHAR(100),
                reference_id VARCHAR(100),
                metadata TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
    )
    conn.execute(
        text(
            """
            CREATE TABLE IF NOT EXISTS user_points (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id VARCHAR(64) NOT NULL,
                point_type VARCHAR(64) NOT NULL,
                amount FLOAT DEFAULT 0,
                source VARCHAR(128),
                metadata_json TEXT DEFAULT '{}',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
    )
    conn.execute(
        text(
            "CREATE INDEX IF NOT EXISTS idx_user_points_user_type ON user_points (user_id, point_type)"
        )
    )


def _upsert_user_points(conn, user_id: str, point_type: str, amount: float) -> None:
    row = conn.execute(
        text(
            "SELECT id FROM user_points WHERE user_id = :u AND point_type = :p ORDER BY id DESC LIMIT 1"
        ),
        {"u": user_id, "p": point_type},
    ).first()
    if row:
        conn.execute(
            text("UPDATE user_points SET amount = :a, source = 'ledger_sync' WHERE id = :id"),
            {"a": amount, "id": row[0]},
        )
    else:
        conn.execute(
            text(
                """
                INSERT INTO user_points (user_id, point_type, amount, source, metadata_json)
                VALUES (:u, :p, :a, 'ledger_sync', '{}')
                """
            ),
            {"u": user_id, "p": point_type, "a": amount},
        )


def sync_user_file_to_ledger(conn, user_id: str, path: str) -> Dict[str, Any]:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            store = json.load(fh) or {}
    except Exception as exc:
        return {"user_id": user_id, "ok": False, "error": str(exc)}
    if not isinstance(store, dict):
        return {"user_id": user_id, "ok": False, "error": "invalid_json"}

    balances = _extract_balances(store)
    written = 0
    skipped = 0
    now = datetime.now(timezone.utc).isoformat()
    cols = _snapshot_columns(conn)
    for system_name, value in balances.items():
        if abs(value) < 1e-12:
            skipped += 1
            continue
        prev = _latest_snapshot(conn, user_id, system_name, cols)
        if prev is not None and abs(prev - value) < 1e-9:
            skipped += 1
            continue
        previous = 0.0 if prev is None else float(prev)
        delta = value - previous
        _insert_snapshot(
            conn,
            user_id=user_id,
            system_name=system_name,
            value=value,
            previous=previous,
            delta=delta,
            now=now,
            path=path,
            cols=cols,
        )
        conn.execute(
            text(
                """
                INSERT INTO point_transactions
                    (user_id, system_name, transaction_type, amount, balance_before,
                     balance_after, source, reference_id, metadata, created_at)
                VALUES
                    (:user_id, :system_name, :txn_type, :amount, :before, :after,
                     'ledger_sync', :ref, :metadata, CURRENT_TIMESTAMP)
                """
            ),
            {
                "user_id": user_id,
                "system_name": system_name[:100],
                "txn_type": "sync",
                "amount": delta,
                "before": previous,
                "after": value,
                "ref": f"file_sync:{user_id}:{system_name}",
                "metadata": json.dumps({"synced_at": now}),
            },
        )
        _upsert_user_points(conn, user_id, system_name[:64], value)
        written += 1
    return {"user_id": user_id, "ok": True, "written": written, "skipped": skipped}


def sync_unified_points_ledger(
    engine: Optional[Engine] = None,
    *,
    base_dir: Optional[str] = None,
    limit: Optional[int] = None,
) -> Dict[str, Any]:
    """Scan logs/unified_points/*.json and flush balances into ledger tables."""
    if engine is None:
        from src.db.models import db
        engine = db.engine

    points_dir = _points_dir(base_dir)
    files = _iter_point_files(points_dir)
    if limit is not None:
        files = files[: max(0, int(limit))]

    summary: Dict[str, Any] = {
        "ok": True,
        "files": len(files),
        "users_ok": 0,
        "users_failed": 0,
        "rows_written": 0,
        "rows_skipped": 0,
        "errors": [],
    }
    try:
        with engine.begin() as conn:
            _ensure_ledger_tables(conn)
            for user_id, path in files:
                result = sync_user_file_to_ledger(conn, user_id, path)
                if result.get("ok"):
                    summary["users_ok"] += 1
                    summary["rows_written"] += int(result.get("written") or 0)
                    summary["rows_skipped"] += int(result.get("skipped") or 0)
                else:
                    summary["users_failed"] += 1
                    summary["errors"].append(result)
        try:
            from backend.services.platform_events_service import emit_platform_event
            emit_platform_event(
                "ledger.sync_completed",
                source="points_ledger_sync_service",
                payload={
                    "files": summary["files"],
                    "users_ok": summary["users_ok"],
                    "rows_written": summary["rows_written"],
                },
            )
        except Exception:
            pass
    except Exception as exc:
        logger.exception("ledger sync failed")
        summary["ok"] = False
        summary["errors"].append({"error": str(exc)})
    return summary
