"""Platform DB enhancement: schema apply, ledger sync, events, retention."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text


@pytest.fixture()
def sqlite_engine(tmp_path: Path, monkeypatch):
    import backend.services.platform_db_enhancements as enh
    monkeypatch.setattr(enh, "_DONE", False)
    db_path = tmp_path / "enhance.db"
    engine = create_engine(f"sqlite:///{db_path}")
    return engine


def test_apply_platform_extensions_and_events(sqlite_engine):
    from backend.services.platform_db_enhancements import apply_platform_db_enhancements

    result = apply_platform_db_enhancements(sqlite_engine, run_deferred_jobs=False)
    assert result.get("ok") is True

    with sqlite_engine.connect() as conn:
        tables = {
            r[0]
            for r in conn.execute(
                text("SELECT name FROM sqlite_master WHERE type='table'")
            ).fetchall()
        }
    for required in (
        "crypto_assets",
        "user_wallet_accounts",
        "payment_instruments",
        "platform_events",
        "user_identity_links",
        "user_referrals",
        "shop_items",
        "shop_purchases",
        "user_inventory",
        "agent_activity",
        "agent_progress",
        "error_summaries",
    ):
        assert required in tables, required

    with sqlite_engine.connect() as conn:
        mn2 = conn.execute(
            text("SELECT 1 FROM crypto_assets WHERE asset_code='mn2'")
        ).first()
        shop_count = conn.execute(text("SELECT COUNT(*) FROM shop_items")).scalar()
    assert mn2 is not None
    assert int(shop_count or 0) > 0


def test_ledger_sync_from_json(tmp_path: Path, sqlite_engine):
    from backend.services.points_ledger_sync_service import sync_unified_points_ledger

    points_dir = tmp_path / "logs" / "unified_points"
    points_dir.mkdir(parents=True)
    (points_dir / "user-a.json").write_text(
        json.dumps({"coins": 42, "systems": {"mn2_balance": 10.5}}),
        encoding="utf-8",
    )

    # Pretend repo root is tmp_path
    summary = sync_unified_points_ledger(sqlite_engine, base_dir=str(tmp_path))
    assert summary["ok"] is True
    assert summary["users_ok"] == 1
    assert summary["rows_written"] >= 2

    with sqlite_engine.connect() as conn:
        snap = conn.execute(
            text(
                "SELECT point_value FROM system_point_snapshots "
                "WHERE user_id='user-a' AND system_name='coins' ORDER BY id DESC LIMIT 1"
            )
        ).scalar()
        tx = conn.execute(text("SELECT COUNT(*) FROM point_transactions")).scalar()
        up = conn.execute(
            text(
                "SELECT amount FROM user_points WHERE user_id='user-a' AND point_type='coins'"
            )
        ).scalar()
    assert float(snap) == 42.0
    assert int(tx or 0) >= 2
    assert float(up) == 42.0


def test_error_retention_archives(sqlite_engine):
    from backend.services.error_log_retention_service import archive_and_trim_error_logs

    with sqlite_engine.begin() as conn:
        conn.execute(
            text(
                """
                CREATE TABLE error_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    error_type TEXT,
                    error_level TEXT,
                    error_message TEXT,
                    page_url TEXT,
                    user_id TEXT,
                    created_at TIMESTAMP
                )
                """
            )
        )
        for i in range(5):
            conn.execute(
                text(
                    """
                    INSERT INTO error_logs
                        (error_type, error_level, error_message, page_url, user_id, created_at)
                    VALUES ('api', 'error', :msg, '/x', 'u1', '2020-01-01 00:00:00')
                    """
                ),
                {"msg": f"boom-{i}"},
            )

    result = archive_and_trim_error_logs(sqlite_engine, keep_days=14, max_rows=2000)
    assert result["ok"] is True
    assert result["deleted"] == 5

    with sqlite_engine.connect() as conn:
        remaining = conn.execute(text("SELECT COUNT(*) FROM error_logs")).scalar()
        summaries = conn.execute(text("SELECT COUNT(*) FROM error_summaries")).scalar()
    assert int(remaining or 0) == 0
    assert int(summaries or 0) == 1


def test_identity_referral_and_events_sql(sqlite_engine):
    """Validate writer SQL against the enhancement schema (no Flask app required)."""
    from backend.services.platform_db_enhancements import apply_platform_db_enhancements

    apply_platform_db_enhancements(sqlite_engine, run_deferred_jobs=False)
    with sqlite_engine.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO user_identity_links
                    (user_id, link_type, link_value, is_current, metadata_json)
                VALUES ('u-test', 'device_fingerprint', 'fp-1', 1, '{}')
                """
            )
        )
        conn.execute(
            text(
                """
                INSERT INTO user_referrals
                    (referred_user_id, referral_code, referral_source, metadata_json)
                VALUES ('u-test', 'ABC', 'unit', '{}')
                """
            )
        )
        conn.execute(
            text(
                """
                INSERT INTO platform_events (user_id, kind, source, payload_json)
                VALUES ('u-test', 'unit.test', 'test', '{"ok": true}')
                """
            )
        )
    with sqlite_engine.connect() as conn:
        links = conn.execute(
            text("SELECT COUNT(*) FROM user_identity_links WHERE user_id='u-test'")
        ).scalar()
        refs = conn.execute(
            text("SELECT COUNT(*) FROM user_referrals WHERE referred_user_id='u-test'")
        ).scalar()
        events = conn.execute(
            text("SELECT COUNT(*) FROM platform_events WHERE user_id='u-test'")
        ).scalar()
    assert int(links or 0) == 1
    assert int(refs or 0) == 1
    assert int(events or 0) == 1
