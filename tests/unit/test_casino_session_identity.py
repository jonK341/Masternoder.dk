"""Session-bound identity for casino play / reward mutators (KTD4, R4)."""
from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from tests.unit.test_utils import ensure_project_root

ensure_project_root()

_CONFIG = (
    '{"currency":"coins","min_bet":5,"max_bet":500,"max_bets_per_day":50,'
    '"games":{"coin_flip":{"label":"Coin flip","payout_multiplier":1.9,"choices":["heads","tails"]}}}'
)


@pytest.fixture(autouse=True)
def _no_real_money_password_gate(monkeypatch):
    import backend.services.account_security_service as sec

    monkeypatch.setattr(sec, "check_real_money_action", lambda *a, **k: None)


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
    mock_points.get_all_points.return_value = {"points": {"coins": 1000, "mn2_balance": 0}}
    mock_points.add_points.return_value = {"success": True}
    with patch("backend.services.unified_points_database.unified_points_db", mock_points):
        yield mock_points


@pytest.fixture
def identified_as(monkeypatch):
    """Make anonymous identification (fingerprint/IP) resolve to a fixed user."""
    from backend.services.user_identification import user_identification

    def _set(uid: str):
        def _fake(request_obj=None, localstorage_user_id=None):
            # Ignore localStorage seed — tests that need seeding install their own fake.
            return {"success": True, "user_id": uid}

        monkeypatch.setattr(user_identification, "identify_or_create_user", _fake)

    return _set


def _credited_users(points) -> set:
    return {c.kwargs.get("user_id") for c in points.add_points.call_args_list}


def _sign_in(client, uid: str) -> None:
    with client.session_transaction() as sess:
        sess["user_id"] = uid


def _flip(client, **body):
    payload = {"bet": 10, "choice": "heads", "currency": "coins"}
    payload.update(body)
    return client.post("/api/casino/play/coin-flip", json=payload)


def test_session_matching_body_plays_as_session_user(app, points):
    with app.test_client() as client:
        _sign_in(client, "user-a")
        resp = _flip(client, user_id="user-a")
    assert resp.status_code == 200
    assert resp.get_json()["success"] is True
    assert _credited_users(points) == {"user-a"}


def test_session_a_body_b_is_rejected_without_side_effects(app, points):
    with app.test_client() as client:
        _sign_in(client, "user-a")
        resp = _flip(client, user_id="victim-b")
    assert resp.status_code == 403
    body = resp.get_json()
    assert body["success"] is False
    assert body["code"] == "USER_MISMATCH"
    points.add_points.assert_not_called()


def test_session_a_query_b_is_rejected(app, points):
    with app.test_client() as client:
        _sign_in(client, "user-a")
        resp = client.post(
            "/api/casino/play/coin-flip?user_id=victim-b",
            json={"bet": 10, "choice": "heads"},
        )
    assert resp.status_code == 403
    assert resp.get_json()["code"] == "USER_MISMATCH"
    points.add_points.assert_not_called()


def test_session_without_claimed_user_uses_session(app, points):
    with app.test_client() as client:
        _sign_in(client, "user-a")
        resp = _flip(client)
    assert resp.status_code == 200
    assert _credited_users(points) == {"user-a"}


def test_anonymous_without_body_user_uses_identification(app, points, identified_as):
    identified_as("ident-user")
    with app.test_client() as client:
        resp = _flip(client)
    assert resp.status_code == 200
    assert _credited_users(points) == {"ident-user"}


def test_anonymous_mismatched_body_user_id_is_rejected(app, points, identified_as):
    """Claiming A while identification resolves to B must 403 — not play as B under A's label."""
    identified_as("ident-user")
    with app.test_client() as client:
        resp = _flip(client, user_id="victim-b")
    assert resp.status_code == 403
    assert resp.get_json()["code"] == "USER_MISMATCH"
    points.add_points.assert_not_called()


def test_anonymous_matching_claim_plays_as_browser_id(app, points, monkeypatch):
    """Existing non-password MnUserId seeds identification so writes match the UI's user_id."""
    from backend.services.user_identification import user_identification

    def _fake(request_obj=None, localstorage_user_id=None):
        if localstorage_user_id == "guest-a":
            return {"success": True, "user_id": "guest-a"}
        return {"success": True, "user_id": "ident-user"}

    monkeypatch.setattr(user_identification, "identify_or_create_user", _fake)
    with app.test_client() as client:
        resp = _flip(client, user_id="guest-a")
    assert resp.status_code == 200
    assert _credited_users(points) == {"guest-a"}
    assert "ident-user" not in _credited_users(points)


def test_anonymous_password_protected_claim_is_rejected(app, points, monkeypatch):
    """Password-gated claims are ignored by identification; differing fingerprint → 403."""
    from backend.services.user_identification import user_identification

    def _fake(request_obj=None, localstorage_user_id=None):
        # Seed present but rejected (password-protected) → fingerprint identity.
        return {"success": True, "user_id": "ident-user"}

    monkeypatch.setattr(user_identification, "identify_or_create_user", _fake)
    with app.test_client() as client:
        resp = _flip(client, user_id="locked-user")
    assert resp.status_code == 403
    assert resp.get_json()["code"] == "USER_MISMATCH"
    points.add_points.assert_not_called()


def test_default_user_session_is_treated_as_unsigned(app, points, identified_as):
    identified_as("ident-user")
    with app.test_client() as client:
        _sign_in(client, "default_user")
        # No claimed user_id: soft-bind to identification (same as a clean anonymous client).
        resp = _flip(client)
    assert resp.status_code == 200
    assert _credited_users(points) == {"ident-user"}


def test_read_only_balance_still_honors_query_user(app, points):
    """Reads keep the existing session-or-query resolution (KTD4 scopes mutators)."""
    with app.test_client() as client:
        resp = client.get("/api/casino/balance?user_id=user-a")
    assert resp.status_code == 200


@pytest.mark.parametrize(
    "path",
    [
        "/api/casino/daily-wheel/spin",
        "/api/casino/shop/purchase",
        "/api/casino/quests/claim",
        "/api/casino/duels/create",
        "/api/casino/play/dice",
        "/api/casino/mn2/buyin",
        "/api/casino/social/referral/daily-share",
        "/api/casino/social/referral/register",
        "/api/casino/fairness/client-seed",
        "/api/casino/fairness/rotate",
    ],
)
def test_reward_mutators_reject_session_mismatch(app, points, path):
    with app.test_client() as client:
        _sign_in(client, "user-a")
        resp = client.post(path, json={"user_id": "victim-b", "bet": 10, "pack_id": "pack_1"})
    assert resp.status_code == 403
    assert resp.get_json()["code"] == "USER_MISMATCH"
    points.add_points.assert_not_called()
