"""Apply P0/P1 database enhancements idempotently on startup.

Covers:
- schema_platform_extensions.sql (wallets / payments / NFT / staking)
- schema_platform_events_identity.sql (events / identity / referrals)
- shop tables + catalog seed
- agent_activity / agent_progress tables
- error_summaries table
- optional deferred ledger sync + error retention
"""
from __future__ import annotations

import json
import logging
import os
import threading
from typing import Any, Dict, List, Optional

from sqlalchemy import inspect, text
from sqlalchemy.engine import Engine

logger = logging.getLogger(__name__)

MIGRATION_VERSION = "20261208_platform_db_enhancements"
MIGRATION_SCRIPT = "backend/services/platform_db_enhancements.py"

_DONE = False
_LOCK = threading.Lock()


def _repo_root() -> str:
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _sql_path(*parts: str) -> str:
    return os.path.join(_repo_root(), *parts)


def _record_migration(engine: Engine, version: str, notes: str = "") -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                CREATE TABLE IF NOT EXISTS schema_migrations (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    version VARCHAR(64) UNIQUE NOT NULL,
                    script_name VARCHAR(255) NOT NULL,
                    checksum VARCHAR(128),
                    status VARCHAR(32) NOT NULL DEFAULT 'applied',
                    applied_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    notes TEXT
                )
                """
            )
        )
        existing = conn.execute(
            text("SELECT 1 FROM schema_migrations WHERE version = :v LIMIT 1"),
            {"v": version},
        ).first()
        if existing:
            return
        conn.execute(
            text(
                """
                INSERT INTO schema_migrations (version, script_name, checksum, status, notes)
                VALUES (:version, :script_name, '', 'applied', :notes)
                """
            ),
            {
                "version": version,
                "script_name": MIGRATION_SCRIPT,
                "notes": notes or "auto-applied on startup",
            },
        )


def _migration_done(engine: Engine, version: str) -> bool:
    try:
        inspector = inspect(engine)
        if "schema_migrations" not in inspector.get_table_names():
            return False
        with engine.connect() as conn:
            row = conn.execute(
                text("SELECT 1 FROM schema_migrations WHERE version = :v LIMIT 1"),
                {"v": version},
            ).first()
        return row is not None
    except Exception:
        return False


def _split_sql(sql_text: str) -> List[str]:
    statements: List[str] = []
    buf: List[str] = []
    for line in sql_text.splitlines():
        stripped = line.strip()
        if stripped.startswith("--"):
            continue
        buf.append(line)
        if stripped.endswith(";"):
            stmt = "\n".join(buf).strip().rstrip(";").strip()
            if stmt:
                statements.append(stmt)
            buf = []
    tail = "\n".join(buf).strip()
    if tail:
        statements.append(tail)
    return statements


def _apply_sql_file(engine: Engine, path: str) -> Dict[str, Any]:
    result = {"path": path, "ok": False, "statements": 0, "error": None}
    if not os.path.isfile(path):
        result["error"] = "missing"
        return result
    try:
        with open(path, "r", encoding="utf-8") as fh:
            sql_text = fh.read()
        stmts = _split_sql(sql_text)
        with engine.begin() as conn:
            for stmt in stmts:
                conn.execute(text(stmt))
                result["statements"] += 1
        result["ok"] = True
    except Exception as exc:
        logger.exception("failed applying sql %s", path)
        result["error"] = str(exc)
    return result


def _ensure_shop_tables(engine: Engine) -> Dict[str, Any]:
    out: Dict[str, Any] = {"ok": True, "seeded": 0}
    ddl = [
        """
        CREATE TABLE IF NOT EXISTS shop_items (
            id VARCHAR(100) PRIMARY KEY,
            name VARCHAR(200) NOT NULL,
            description TEXT,
            category VARCHAR(50) NOT NULL,
            price_type VARCHAR(20) NOT NULL,
            price_coins INTEGER DEFAULT 0,
            price_points TEXT,
            icon VARCHAR(10) DEFAULT '🛍️',
            rarity VARCHAR(20) DEFAULT 'common',
            is_active BOOLEAN DEFAULT 1,
            stock_limit INTEGER,
            purchase_limit INTEGER,
            metadata TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS shop_purchases (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id VARCHAR(100) NOT NULL,
            item_id VARCHAR(100) NOT NULL,
            item_name VARCHAR(200) NOT NULL,
            quantity INTEGER DEFAULT 1,
            price_type VARCHAR(20) NOT NULL,
            price_paid_coins INTEGER DEFAULT 0,
            price_paid_points TEXT,
            balance_before TEXT,
            balance_after TEXT,
            purchase_status VARCHAR(20) DEFAULT 'completed',
            refunded_at TIMESTAMP,
            refund_reason TEXT,
            metadata TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS user_inventory (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id VARCHAR(100) NOT NULL,
            item_id VARCHAR(100) NOT NULL,
            item_name VARCHAR(200) NOT NULL,
            quantity INTEGER DEFAULT 1,
            purchase_id INTEGER,
            is_active BOOLEAN DEFAULT 1,
            expires_at TIMESTAMP,
            used_at TIMESTAMP,
            metadata TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(user_id, item_id)
        )
        """,
    ]
    indexes = [
        "CREATE INDEX IF NOT EXISTS idx_shop_items_category ON shop_items(category)",
        "CREATE INDEX IF NOT EXISTS idx_shop_items_active ON shop_items(is_active)",
        "CREATE INDEX IF NOT EXISTS idx_shop_purchases_user_id ON shop_purchases(user_id)",
        "CREATE INDEX IF NOT EXISTS idx_shop_purchases_created_at ON shop_purchases(created_at)",
        "CREATE INDEX IF NOT EXISTS idx_user_inventory_user_id ON user_inventory(user_id)",
        "CREATE INDEX IF NOT EXISTS idx_user_inventory_item_id ON user_inventory(item_id)",
    ]
    try:
        with engine.begin() as conn:
            for stmt in ddl + indexes:
                conn.execute(text(stmt))
            count = conn.execute(text("SELECT COUNT(*) FROM shop_items")).scalar() or 0
            if int(count) == 0:
                from backend.services.shop_catalog_seed import build_seed_shop_items

                items = build_seed_shop_items(include_dynamic_offers=False)
                for item in items:
                    price_type = "unified_points" if isinstance(item.get("price"), dict) else "coins"
                    price_coins = int(item.get("price")) if isinstance(item.get("price"), (int, float)) else 0
                    price_points = (
                        json.dumps(item.get("price")) if isinstance(item.get("price"), dict) else None
                    )
                    conn.execute(
                        text(
                            """
                            INSERT OR IGNORE INTO shop_items
                                (id, name, description, category, price_type, price_coins,
                                 price_points, icon, rarity)
                            VALUES
                                (:id, :name, :description, :category, :price_type, :price_coins,
                                 :price_points, :icon, :rarity)
                            """
                        ),
                        {
                            "id": item.get("id"),
                            "name": item.get("name"),
                            "description": item.get("description") or "",
                            "category": item.get("category"),
                            "price_type": price_type,
                            "price_coins": price_coins,
                            "price_points": price_points,
                            "icon": (item.get("icon") or "🛍️")[:10],
                            "rarity": item.get("rarity") or "common",
                        },
                    )
                    out["seeded"] += 1
    except Exception as exc:
        logger.exception("shop table ensure failed")
        out["ok"] = False
        out["error"] = str(exc)
    return out


def _ensure_agent_tables(engine: Engine) -> Dict[str, Any]:
    out: Dict[str, Any] = {"ok": True}
    try:
        with engine.begin() as conn:
            conn.execute(
                text(
                    """
                    CREATE TABLE IF NOT EXISTS agent_progress (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        user_id TEXT NOT NULL,
                        agent_id TEXT NOT NULL,
                        level INTEGER DEFAULT 1,
                        xp INTEGER DEFAULT 0,
                        total_actions INTEGER DEFAULT 0,
                        skill_count INTEGER DEFAULT 0,
                        last_action TEXT,
                        last_action_at TEXT,
                        created_at TEXT DEFAULT (datetime('now')),
                        updated_at TEXT DEFAULT (datetime('now')),
                        UNIQUE(user_id, agent_id)
                    )
                    """
                )
            )
            conn.execute(
                text(
                    """
                    CREATE TABLE IF NOT EXISTS agent_activity (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        user_id TEXT NOT NULL,
                        agent_id TEXT NOT NULL,
                        action TEXT NOT NULL,
                        skill TEXT,
                        xp_gained INTEGER DEFAULT 0,
                        points_gained REAL DEFAULT 0,
                        metadata TEXT,
                        created_at TEXT DEFAULT (datetime('now'))
                    )
                    """
                )
            )
            conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS idx_agent_activity_user ON agent_activity(user_id, created_at DESC)"
                )
            )
            conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS idx_agent_progress_user ON agent_progress(user_id)"
                )
            )
    except Exception as exc:
        logger.exception("agent table ensure failed")
        out["ok"] = False
        out["error"] = str(exc)
    return out


def _ensure_error_summaries(engine: Engine) -> Dict[str, Any]:
    out: Dict[str, Any] = {"ok": True}
    try:
        with engine.begin() as conn:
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
    except Exception as exc:
        out["ok"] = False
        out["error"] = str(exc)
    return out


def _seed_crypto_assets(engine: Engine) -> Dict[str, Any]:
    out: Dict[str, Any] = {"ok": True, "seeded": False}
    try:
        with engine.begin() as conn:
            tables = {
                r[0]
                for r in conn.execute(
                    text("SELECT name FROM sqlite_master WHERE type='table'")
                ).fetchall()
            } if engine.dialect.name == "sqlite" else {"crypto_assets"}
            if "crypto_assets" not in tables:
                out["ok"] = False
                out["error"] = "crypto_assets missing"
                return out
            row = conn.execute(
                text("SELECT 1 FROM crypto_assets WHERE asset_code = 'mn2' LIMIT 1")
            ).first()
            if row:
                return out
            conn.execute(
                text(
                    """
                    INSERT INTO crypto_assets
                        (asset_code, display_name, symbol, decimals, chain, is_native,
                         staking_enabled, hosting_enabled, min_stake, sort_order, is_active)
                    VALUES
                        ('mn2', 'MasterNoder 2', 'MN2', 8, 'mn2', 1, 1, 1, 1000, 0, 1)
                    """
                )
            )
            conn.execute(
                text(
                    """
                    INSERT OR IGNORE INTO hosting_capacity
                        (asset_code, network, total_slots, reserved_slots, active_slots, notes)
                    VALUES ('mn2', 'main', 500, 0, 0, 'default MN2 hosting capacity')
                    """
                )
            )
            out["seeded"] = True
    except Exception as exc:
        logger.exception("crypto_assets seed failed")
        out["ok"] = False
        out["error"] = str(exc)
    return out


def _backfill_agent_activity_from_files(engine: Engine, *, limit_users: int = 50) -> Dict[str, Any]:
    """One-shot import of logs/agent_progress/*.json into agent_activity when DB empty."""
    out: Dict[str, Any] = {"ok": True, "imported": 0, "users": 0}
    fallback_dir = os.path.join(_repo_root(), "logs", "agent_progress")
    if not os.path.isdir(fallback_dir):
        return out
    try:
        with engine.begin() as conn:
            existing = conn.execute(text("SELECT COUNT(*) FROM agent_activity")).scalar() or 0
            if int(existing) > 0:
                out["note"] = "agent_activity already has rows"
                return out
            files = [f for f in os.listdir(fallback_dir) if f.endswith(".json")][:limit_users]
            for name in files:
                path = os.path.join(fallback_dir, name)
                user_id = name[:-5]
                try:
                    with open(path, "r", encoding="utf-8") as fh:
                        data = json.load(fh) or {}
                except Exception:
                    continue
                activity = data.get("activity") if isinstance(data, dict) else None
                if not isinstance(activity, list):
                    continue
                out["users"] += 1
                for entry in activity[:100]:
                    if not isinstance(entry, dict):
                        continue
                    conn.execute(
                        text(
                            """
                            INSERT INTO agent_activity
                                (user_id, agent_id, action, skill, xp_gained, points_gained, metadata, created_at)
                            VALUES
                                (:u, :a, :act, :sk, :xp, :pts, :meta, :now)
                            """
                        ),
                        {
                            "u": user_id,
                            "a": entry.get("agent_id") or "unknown",
                            "act": entry.get("action") or "activity",
                            "sk": entry.get("skill"),
                            "xp": int(entry.get("xp_gained") or 0),
                            "pts": float(entry.get("points_gained") or 0),
                            "meta": json.dumps({"backfill": True}),
                            "now": entry.get("created_at") or None,
                        },
                    )
                    out["imported"] += 1
                agents = data.get("agents") if isinstance(data, dict) else None
                if isinstance(agents, dict):
                    for agent_id, prog in agents.items():
                        if not isinstance(prog, dict):
                            continue
                        conn.execute(
                            text(
                                """
                                INSERT OR IGNORE INTO agent_progress
                                    (user_id, agent_id, xp, level, total_actions, last_action, last_action_at)
                                VALUES
                                    (:u, :a, :xp, :lv, :ta, :la, :lat)
                                """
                            ),
                            {
                                "u": user_id,
                                "a": agent_id,
                                "xp": int(prog.get("xp") or 0),
                                "lv": int(prog.get("level") or 1),
                                "ta": int(prog.get("total_actions") or 0),
                                "la": prog.get("last_action"),
                                "lat": prog.get("last_action_at"),
                            },
                        )
    except Exception as exc:
        logger.exception("agent activity backfill failed")
        out["ok"] = False
        out["error"] = str(exc)
    return out


def _deferred_maintenance(app) -> None:
    """Background: ledger sync + error retention (never blocks request path)."""
    try:
        with app.app_context():
            from backend.services.points_ledger_sync_service import sync_unified_points_ledger
            from backend.services.error_log_retention_service import archive_and_trim_error_logs

            sync_unified_points_ledger()
            archive_and_trim_error_logs()
    except Exception:
        logger.exception("deferred DB maintenance failed")


def apply_platform_db_enhancements(
    engine: Optional[Engine] = None,
    *,
    run_deferred_jobs: bool = True,
) -> Dict[str, Any]:
    """Idempotent full enhance pass. Safe on every worker boot."""
    global _DONE
    summary: Dict[str, Any] = {"ok": True, "steps": {}}
    with _LOCK:
        if _DONE:
            summary["skipped"] = True
            return summary
        try:
            if engine is None:
                from src.db.models import db
                engine = db.engine

            # Always ensure shop/agent/error tables even if migration already recorded
            summary["steps"]["shop"] = _ensure_shop_tables(engine)
            summary["steps"]["agents"] = _ensure_agent_tables(engine)
            summary["steps"]["error_summaries"] = _ensure_error_summaries(engine)

            if not _migration_done(engine, MIGRATION_VERSION):
                summary["steps"]["platform_extensions"] = _apply_sql_file(
                    engine, _sql_path("migrations", "schema_platform_extensions.sql")
                )
                summary["steps"]["events_identity"] = _apply_sql_file(
                    engine, _sql_path("migrations", "schema_platform_events_identity.sql")
                )
                summary["steps"]["crypto_seed"] = _seed_crypto_assets(engine)
                summary["steps"]["agent_backfill"] = _backfill_agent_activity_from_files(engine)
                _record_migration(
                    engine,
                    MIGRATION_VERSION,
                    notes="platform extensions + events/identity + shop/agent ensure",
                )
            else:
                # Still ensure events/identity exist (CREATE IF NOT EXISTS)
                summary["steps"]["platform_extensions"] = _apply_sql_file(
                    engine, _sql_path("migrations", "schema_platform_extensions.sql")
                )
                summary["steps"]["events_identity"] = _apply_sql_file(
                    engine, _sql_path("migrations", "schema_platform_events_identity.sql")
                )
                summary["steps"]["crypto_seed"] = _seed_crypto_assets(engine)

            _DONE = True
        except Exception as exc:
            logger.exception("platform db enhancements failed")
            summary["ok"] = False
            summary["error"] = str(exc)

    if run_deferred_jobs:
        try:
            from flask import current_app
            app = current_app._get_current_object()
            thread = threading.Thread(
                target=_deferred_maintenance,
                args=(app,),
                name="platform-db-maintenance",
                daemon=True,
            )
            thread.start()
            summary["deferred"] = True
        except Exception:
            summary["deferred"] = False

    return summary
