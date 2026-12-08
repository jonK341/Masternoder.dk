"""Archive error_logs into error_summaries and trim old detail rows."""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional

from sqlalchemy import text
from sqlalchemy.engine import Engine

logger = logging.getLogger(__name__)

DEFAULT_KEEP_DAYS = 14
DEFAULT_MAX_ROWS = 2000


def _ensure_summary_table(conn) -> None:
    conn.execute(
        text(
            """
            CREATE TABLE IF NOT EXISTS error_summaries (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                summary_date TIMESTAMP NOT NULL,
                summary_type VARCHAR(20) NOT NULL,
                total_errors INTEGER DEFAULT 0,
                critical_errors INTEGER DEFAULT 0,
                api_errors INTEGER DEFAULT 0,
                javascript_errors INTEGER DEFAULT 0,
                network_errors INTEGER DEFAULT 0,
                error_count INTEGER DEFAULT 0,
                warning_count INTEGER DEFAULT 0,
                info_count INTEGER DEFAULT 0,
                top_errors TEXT,
                top_pages TEXT,
                top_users TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
    )
    conn.execute(
        text(
            "CREATE INDEX IF NOT EXISTS idx_summary_date_type ON error_summaries (summary_date, summary_type)"
        )
    )


def _top_n(conn, column: str, where_sql: str, params: Dict[str, Any], limit: int = 10):
    rows = conn.execute(
        text(
            f"""
            SELECT {column} AS key, COUNT(*) AS cnt
            FROM error_logs
            WHERE {where_sql} AND {column} IS NOT NULL AND TRIM({column}) != ''
            GROUP BY {column}
            ORDER BY cnt DESC
            LIMIT :lim
            """
        ),
        {**params, "lim": limit},
    ).fetchall()
    return [{"key": r[0], "count": int(r[1] or 0)} for r in rows]


def archive_and_trim_error_logs(
    engine: Optional[Engine] = None,
    *,
    keep_days: int = DEFAULT_KEEP_DAYS,
    max_rows: int = DEFAULT_MAX_ROWS,
) -> Dict[str, Any]:
    """
    Build a daily summary for rows older than keep_days (or over max_rows),
    then delete those detail rows. Keeps recent noise queryable; archives rest.
    """
    if engine is None:
        from src.db.models import db
        engine = db.engine

    keep_days = max(1, int(keep_days or DEFAULT_KEEP_DAYS))
    max_rows = max(100, int(max_rows or DEFAULT_MAX_ROWS))
    cutoff = datetime.now(timezone.utc) - timedelta(days=keep_days)
    cutoff_s = cutoff.replace(tzinfo=None).isoformat(sep=" ")

    summary: Dict[str, Any] = {
        "ok": True,
        "cutoff": cutoff_s,
        "summarized": 0,
        "deleted": 0,
        "remaining": None,
    }
    try:
        with engine.begin() as conn:
            tables = {
                r[0]
                for r in conn.execute(
                    text("SELECT name FROM sqlite_master WHERE type='table'")
                ).fetchall()
            } if engine.dialect.name == "sqlite" else set()
            if engine.dialect.name != "sqlite":
                # Generic path: still try; inspector via raw may differ
                pass
            if engine.dialect.name == "sqlite" and "error_logs" not in tables:
                summary["ok"] = True
                summary["note"] = "error_logs missing"
                return summary

            _ensure_summary_table(conn)
            total = conn.execute(text("SELECT COUNT(*) FROM error_logs")).scalar() or 0
            # Prefer time cutoff; also trim excess if table is huge
            where = "created_at < :cutoff"
            params: Dict[str, Any] = {"cutoff": cutoff_s}
            old_count = conn.execute(
                text(f"SELECT COUNT(*) FROM error_logs WHERE {where}"),
                params,
            ).scalar() or 0

            if old_count == 0 and int(total) > max_rows:
                # Delete oldest excess beyond max_rows
                excess = int(total) - max_rows
                ids = conn.execute(
                    text(
                        """
                        SELECT id FROM error_logs
                        ORDER BY created_at ASC, id ASC
                        LIMIT :lim
                        """
                    ),
                    {"lim": excess},
                ).fetchall()
                id_list = [int(r[0]) for r in ids]
                if id_list:
                    # summarize those ids
                    placeholders = ",".join(str(i) for i in id_list)
                    where = f"id IN ({placeholders})"
                    params = {}
                    old_count = len(id_list)
                else:
                    summary["remaining"] = int(total)
                    return summary

            if old_count <= 0:
                summary["remaining"] = int(total)
                return summary

            agg = conn.execute(
                text(
                    f"""
                    SELECT
                        COUNT(*) AS total_errors,
                        SUM(CASE WHEN lower(COALESCE(error_level,'')) = 'critical' THEN 1 ELSE 0 END) AS critical_errors,
                        SUM(CASE WHEN lower(COALESCE(error_type,'')) LIKE '%api%' THEN 1 ELSE 0 END) AS api_errors,
                        SUM(CASE WHEN lower(COALESCE(error_type,'')) LIKE '%javascript%'
                                  OR lower(COALESCE(error_type,'')) LIKE '%js%' THEN 1 ELSE 0 END) AS javascript_errors,
                        SUM(CASE WHEN lower(COALESCE(error_type,'')) LIKE '%network%' THEN 1 ELSE 0 END) AS network_errors,
                        SUM(CASE WHEN lower(COALESCE(error_level,'')) = 'error' THEN 1 ELSE 0 END) AS error_count,
                        SUM(CASE WHEN lower(COALESCE(error_level,'')) = 'warning' THEN 1 ELSE 0 END) AS warning_count,
                        SUM(CASE WHEN lower(COALESCE(error_level,'')) = 'info' THEN 1 ELSE 0 END) AS info_count
                    FROM error_logs
                    WHERE {where}
                    """
                ),
                params,
            ).mappings().first()

            top_errors = _top_n(conn, "error_message", where, params)
            top_pages = _top_n(conn, "page_url", where, params)
            top_users = _top_n(conn, "user_id", where, params)

            now_s = datetime.now(timezone.utc).replace(tzinfo=None).isoformat(sep=" ")
            conn.execute(
                text(
                    """
                    INSERT INTO error_summaries
                        (summary_date, summary_type, total_errors, critical_errors, api_errors,
                         javascript_errors, network_errors, error_count, warning_count, info_count,
                         top_errors, top_pages, top_users, created_at, updated_at)
                    VALUES
                        (:summary_date, 'daily', :total_errors, :critical_errors, :api_errors,
                         :javascript_errors, :network_errors, :error_count, :warning_count, :info_count,
                         :top_errors, :top_pages, :top_users, :created_at, :updated_at)
                    """
                ),
                {
                    "summary_date": cutoff_s,
                    "total_errors": int((agg or {}).get("total_errors") or 0),
                    "critical_errors": int((agg or {}).get("critical_errors") or 0),
                    "api_errors": int((agg or {}).get("api_errors") or 0),
                    "javascript_errors": int((agg or {}).get("javascript_errors") or 0),
                    "network_errors": int((agg or {}).get("network_errors") or 0),
                    "error_count": int((agg or {}).get("error_count") or 0),
                    "warning_count": int((agg or {}).get("warning_count") or 0),
                    "info_count": int((agg or {}).get("info_count") or 0),
                    "top_errors": json.dumps(top_errors),
                    "top_pages": json.dumps(top_pages),
                    "top_users": json.dumps(top_users),
                    "created_at": now_s,
                    "updated_at": now_s,
                },
            )
            deleted = conn.execute(
                text(f"DELETE FROM error_logs WHERE {where}"),
                params,
            ).rowcount
            remaining = conn.execute(text("SELECT COUNT(*) FROM error_logs")).scalar() or 0
            summary["summarized"] = int(old_count)
            summary["deleted"] = int(deleted or 0)
            summary["remaining"] = int(remaining)
        try:
            from backend.services.platform_events_service import emit_platform_event
            emit_platform_event(
                "error_logs.archived",
                source="error_log_retention_service",
                payload=summary,
            )
        except Exception:
            pass
    except Exception as exc:
        logger.exception("error log retention failed")
        summary["ok"] = False
        summary["error"] = str(exc)
    return summary
