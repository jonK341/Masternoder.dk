"""Casino USD withdraw rail — affordability, security, idempotency, ops cashflow."""
import json
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

from tests.unit.test_utils import ensure_project_root

ensure_project_root()


def _withdraw_app(tmp_path, monkeypatch, *, withdraw_enabled=True):
    from flask import Flask
    import backend.services.casino_service as casino
    from backend.routes.casino_routes import casino_bp

    monkeypatch.setenv("MASTERNODER_LOG_DIR", str(tmp_path / "logs"))
    (tmp_path / "logs").mkdir(parents=True, exist_ok=True)
    cfg = tmp_path / "casino_config.json"
    enabled = "true" if withdraw_enabled else "false"
    cfg.write_text(
        '{"currency":"coins","min_bet":5,"max_bet":500,"max_bets_per_day":50,'
        '"real_money":{"enabled":true,"rails":["mn2","paypal"],'
        f'"withdraw_enabled":{enabled},'
        '"withdraw_min_usd":5.0,"withdraw_max_usd":500.0,"withdraw_daily_cap_usd":1000.0,'
        '"paypal_deposit_packs":[{"id":"casino_usd_5","label":"$5","amount_usd":5.0}],'
        '"paypal_min_bet":0.5,"paypal_max_bet":25.0,"paypal_currency":"USD"},'
        '"tournaments":{"enabled":false,"templates":[]},"jackpot":{"enabled":false},"games":{}}',
        encoding="utf-8",
    )
    monkeypatch.setattr(casino, "_CONFIG_PATH", str(cfg))

    app = Flask(__name__)
    app.config["TESTING"] = True
    app.secret_key = "test"
    app.register_blueprint(casino_bp)
    return app


def test_withdraw_disabled_fail_closed(tmp_path, monkeypatch):
    app = _withdraw_app(tmp_path, monkeypatch, withdraw_enabled=False)
    with app.test_client() as client:
        resp = client.get("/api/casino/withdraw/config?user_id=wd-u")
        conf = resp.get_json()
        assert conf["enabled"] is False
        resp2 = client.post(
            "/api/casino/withdraw",
            json={"user_id": "wd-u", "amount_usd": 10, "paypal_email": "a@b.com"},
        )
    data = resp2.get_json()
    assert resp2.status_code == 400
    assert data.get("code") == "WITHDRAW_DISABLED"


def test_withdraw_insufficient_funds(tmp_path, monkeypatch):
    app = _withdraw_app(tmp_path, monkeypatch)
    mock_points = MagicMock()
    mock_points.get_all_points.return_value = {"points": {"casino_fiat_balance": 2.0}}
    with app.test_client() as client:
        with patch("backend.services.unified_points_database.unified_points_db", mock_points):
            with patch(
                "backend.services.account_security_service.check_real_money_action",
                return_value=None,
            ):
                resp = client.post(
                    "/api/casino/withdraw",
                    json={
                        "user_id": "wd-poor",
                        "amount_usd": 10,
                        "paypal_email": "player@example.com",
                    },
                )
    data = resp.get_json()
    assert resp.status_code == 400
    assert data.get("code") == "INSUFFICIENT_FUNDS"


def test_withdraw_requires_security(tmp_path, monkeypatch):
    app = _withdraw_app(tmp_path, monkeypatch)
    mock_points = MagicMock()
    mock_points.get_all_points.return_value = {"points": {"casino_fiat_balance": 50.0}}
    with app.test_client() as client:
        with patch("backend.services.unified_points_database.unified_points_db", mock_points):
            with patch(
                "backend.services.account_security_service.check_real_money_action",
                return_value="Password verification required",
            ):
                resp = client.post(
                    "/api/casino/withdraw",
                    json={
                        "user_id": "wd-sec",
                        "amount_usd": 10,
                        "paypal_email": "player@example.com",
                    },
                )
    data = resp.get_json()
    assert resp.status_code == 400
    assert data.get("code") == "SECURITY_VERIFICATION_REQUIRED"


def test_withdraw_happy_path_and_idempotent(tmp_path, monkeypatch):
    app = _withdraw_app(tmp_path, monkeypatch)
    mock_points = MagicMock()
    mock_points.get_all_points.return_value = {"points": {"casino_fiat_balance": 80.0}}
    mock_points.add_points.return_value = {"success": True}
    payout = {
        "success": True,
        "payout_batch_id": "BATCH1",
        "sender_batch_id": "sb1",
        "amount_usd": 12.0,
    }
    with app.test_client() as client:
        with patch("backend.services.unified_points_database.unified_points_db", mock_points):
            with patch(
                "backend.services.account_security_service.check_real_money_action",
                return_value=None,
            ):
                with patch("backend.services.paypal_service.create_payout", return_value=payout):
                    resp = client.post(
                        "/api/casino/withdraw",
                        json={
                            "user_id": "wd-ok",
                            "amount_usd": 12,
                            "paypal_email": "player@example.com",
                            "idempotency_key": "wd-key-1",
                        },
                    )
                    resp2 = client.post(
                        "/api/casino/withdraw",
                        json={
                            "user_id": "wd-ok",
                            "amount_usd": 12,
                            "paypal_email": "player@example.com",
                            "idempotency_key": "wd-key-1",
                        },
                    )
    data = resp.get_json()
    data2 = resp2.get_json()
    assert resp.status_code == 200
    assert data["success"] is True
    assert data["amount_usd"] == 12.0
    assert data2.get("already_processed") is True
    # debit once on first call
    assert mock_points.add_points.call_count == 1


def test_ops_cashflow_includes_withdrawals(tmp_path, monkeypatch):
    monkeypatch.setenv("MASTERNODER_LOG_DIR", str(tmp_path / "logs"))
    log_dir = tmp_path / "logs"
    log_dir.mkdir(parents=True)
    now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    (log_dir / "casino_paypal_withdrawals.json").write_text(
        json.dumps({
            "pending": {},
            "completed": {
                "wd1": {
                    "user_id": "u1",
                    "amount_usd": 15.0,
                    "completed_at": now,
                }
            },
            "failed": {},
        }),
        encoding="utf-8",
    )
    from backend.services.house_income_aggregator import summarize

    with patch(
        "backend.services.house_income_aggregator._exchange_to_casino",
        return_value={"count": 0, "amount_usd": 0.0, "casino_coins": 0},
    ):
        data = summarize(since_hours=24, venue="casino")
    assert data["cashflow"]["paypal_withdrawals"]["amount_usd"] == 15.0
    assert data["financial_usd"]["paypal_withdrawals_usd"] == 15.0
