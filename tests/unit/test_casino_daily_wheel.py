"""Daily wheel: GET status, VIP lounge gate on spin, fail-closed coin credit (R1, R2, R8)."""
from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from tests.unit.test_utils import ensure_project_root

ensure_project_root()

_CONFIG = (
    '{"currency":"coins","min_bet":5,"max_bet":500,"max_bets_per_day":50,'
    '"vip_lounge":{"enabled":true,"min_xp":5000},'
    '"progression":{"daily_wheel_slices":[{"weight":1,"label":"50 coins","coins":50}]}}'
)


@pytest.fixture
def app(tmp_path, monkeypatch):
    from flask import Flask
    import backend.services.casino_service as casino
    from backend.routes.casino_routes import casino_bp

    monkeypatch.setenv("MASTERNODER_LOG_DIR", str(tmp_path / "logs"))
    cfg = tmp_path / "casino_config.json"
    cfg.write_text(_CONFIG, encoding="utf-8")
    monkeypatch.setattr(casino, "_CONFIG_PATH", str(cfg))
    flask_app = Flask(__name__)
    flask_app.config["TESTING"] = True
    flask_app.secret_key = "test"
    flask_app.register_blueprint(casino_bp)
    return flask_app


@pytest.fixture
def points():
    mock_points = MagicMock()
    mock_points.get_all_points.return_value = {"points": {"coins": 100, "mn2_balance": 0}}
    mock_points.add_points.return_value = {"success": True}
    with patch("backend.services.unified_points_database.unified_points_db", mock_points):
        yield mock_points


def _set_xp(uid: str, xp: float) -> None:
    from backend.services import casino_progression

    casino_progression._save_state({uid: {"xp": xp}})


def _sign_in(client, uid: str) -> None:
    with client.session_transaction() as sess:
        sess["user_id"] = uid


def _credits(points, uid: str) -> list:
    return [
        c for c in points.add_points.call_args_list
        if c.kwargs.get("user_id") == uid and (c.kwargs.get("metadata") or {}).get("game") == "daily_wheel"
    ]


def test_status_available_when_unlocked_and_not_spun(app, points):
    _set_xp("vip-1", 6000)
    with app.test_client() as client:
        _sign_in(client, "vip-1")
        resp = client.get("/api/casino/daily-wheel")
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["success"] is True
    assert body["available"] is True
    assert body["unlocked"] is True
    assert body["spun_today"] is False
    assert body["min_xp"] == 5000
    assert body["user_xp"] == 6000
    assert body["slices"] == [{"index": 0, "label": "50 coins", "coins": 50}]


def test_status_locked_below_min_xp(app, points):
    _set_xp("low-1", 100)
    with app.test_client() as client:
        _sign_in(client, "low-1")
        body = client.get("/api/casino/daily-wheel").get_json()
    assert body["available"] is False
    assert body["unlocked"] is False
    assert body["spun_today"] is False
    assert body["xp_to_unlock"] == 4900


def test_status_rejects_session_mismatch(app, points):
    with app.test_client() as client:
        _sign_in(client, "vip-1")
        resp = client.get("/api/casino/daily-wheel?user_id=someone-else")
    assert resp.status_code == 403
    assert resp.get_json()["code"] == "USER_MISMATCH"


def test_spin_credits_coins_returns_fairness_and_marks_day_used(app, points):
    _set_xp("vip-1", 6000)
    with app.test_client() as client:
        _sign_in(client, "vip-1")
        spin = client.post("/api/casino/daily-wheel/spin", json={})
        again = client.post("/api/casino/daily-wheel/spin", json={})
        status = client.get("/api/casino/daily-wheel").get_json()
    assert spin.status_code == 200
    body = spin.get_json()
    assert body["success"] is True
    assert body["coins_awarded"] == 50
    assert set(body["fairness"]) == {"server_seed_hash", "client_seed", "nonce"}
    credits = _credits(points, "vip-1")
    assert len(credits) == 1
    assert credits[0].kwargs["amount"] == 50
    assert again.status_code == 400
    assert again.get_json()["code"] == "DAILY_WHEEL_USED"
    assert len(_credits(points, "vip-1")) == 1
    assert status["spun_today"] is True
    assert status["available"] is False


def test_spin_rejected_when_locked_and_consistent_with_lounge(app, points):
    import backend.services.casino_service as casino

    _set_xp("low-1", 100)
    with app.test_client() as client:
        _sign_in(client, "low-1")
        resp = client.post("/api/casino/daily-wheel/spin", json={})
    assert resp.status_code == 403
    body = resp.get_json()
    assert body["success"] is False
    assert body["code"] == "DAILY_WHEEL_LOCKED"
    assert body["min_xp"] == 5000
    assert _credits(points, "low-1") == []
    lounge = casino.get_vip_lounge("low-1")
    assert lounge["unlocked"] is False
    assert lounge["daily_wheel"]["available"] is False


def test_lounge_and_status_agree_when_unlocked(app, points):
    import backend.services.casino_service as casino

    _set_xp("vip-1", 6000)
    lounge = casino.get_vip_lounge("vip-1")
    with app.test_client() as client:
        _sign_in(client, "vip-1")
        status = client.get("/api/casino/daily-wheel").get_json()
        client.post("/api/casino/daily-wheel/spin", json={})
    after = casino.get_vip_lounge("vip-1")
    assert lounge["daily_wheel"]["available"] is True and status["available"] is True
    assert after["daily_wheel"]["available"] is False
    assert after["daily_wheel"]["spun_today"] is True


def test_credit_failure_does_not_consume_the_day(app, points):
    _set_xp("vip-1", 6000)
    points.add_points.return_value = {"success": False, "error": "ledger down"}
    with app.test_client() as client:
        _sign_in(client, "vip-1")
        failed = client.post("/api/casino/daily-wheel/spin", json={})
        status_after_fail = client.get("/api/casino/daily-wheel").get_json()
        points.add_points.return_value = {"success": True}
        retry = client.post("/api/casino/daily-wheel/spin", json={})
    assert failed.status_code == 500
    failed_body = failed.get_json()
    assert failed_body["success"] is False
    assert failed_body["code"] == "DAILY_WHEEL_CREDIT_FAILED"
    assert "coins_awarded" not in failed_body
    assert status_after_fail["available"] is True
    assert status_after_fail["spun_today"] is False
    assert retry.status_code == 200
    assert retry.get_json()["coins_awarded"] == 50


def test_credit_exception_does_not_consume_the_day(app, points):
    _set_xp("vip-1", 6000)
    points.add_points.side_effect = RuntimeError("db unavailable")
    with app.test_client() as client:
        _sign_in(client, "vip-1")
        failed = client.post("/api/casino/daily-wheel/spin", json={})
        status = client.get("/api/casino/daily-wheel").get_json()
    assert failed.status_code == 500
    assert failed.get_json()["code"] == "DAILY_WHEEL_CREDIT_FAILED"
    assert status["spun_today"] is False
    assert status["available"] is True


def test_draw_exception_does_not_consume_the_day(app, points, monkeypatch):
    """RNG/engine failure after the day mark must still leave the spin retryable."""
    from backend.services import casino_rng

    _set_xp("vip-1", 6000)
    real_draw = casino_rng.draw

    def _boom(_user_id):
        raise RuntimeError("rng unavailable")

    monkeypatch.setattr(casino_rng, "draw", _boom)
    with app.test_client() as client:
        _sign_in(client, "vip-1")
        failed = client.post("/api/casino/daily-wheel/spin", json={})
        status = client.get("/api/casino/daily-wheel").get_json()
        monkeypatch.setattr(casino_rng, "draw", real_draw)
        retry = client.post("/api/casino/daily-wheel/spin", json={})
    assert failed.status_code == 500
    assert status["spun_today"] is False
    assert status["available"] is True
    assert retry.status_code == 200
    assert retry.get_json().get("success") is True


def test_lounge_disabled_removes_the_gate(app, points, tmp_path, monkeypatch):
    import backend.services.casino_service as casino

    cfg = tmp_path / "casino_config_open.json"
    cfg.write_text(
        '{"currency":"coins","vip_lounge":{"enabled":false,"min_xp":5000},'
        '"progression":{"daily_wheel_slices":[{"weight":1,"label":"50 coins","coins":50}]}}',
        encoding="utf-8",
    )
    monkeypatch.setattr(casino, "_CONFIG_PATH", str(cfg))
    _set_xp("low-1", 0)
    lounge = casino.get_vip_lounge("low-1")
    with app.test_client() as client:
        _sign_in(client, "low-1")
        status = client.get("/api/casino/daily-wheel").get_json()
        spin = client.post("/api/casino/daily-wheel/spin", json={})
    assert lounge["enabled"] is False and lounge["unlocked"] is False
    assert lounge["daily_wheel"]["available"] is True
    assert status["unlocked"] is True and status["available"] is True
    assert spin.status_code == 200
