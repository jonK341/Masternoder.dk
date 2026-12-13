"""Owner-only balance reads: exchange wallet/multi-wallet/deposit/tax/rewards, /api/mn2/balance, /api/points/all."""
import pytest
from flask import Flask, jsonify


@pytest.fixture
def app(monkeypatch):
    from backend.routes import crypto_exchange_routes as cer
    from backend.services import points_api_auth as paa
    state = {"sid": ""}
    monkeypatch.setattr(paa, "session_uid", lambda: state["sid"])
    monkeypatch.setattr(paa, "ops_authorized", lambda req: req.headers.get("X-Ops-Secret") == "ops")
    monkeypatch.setattr(cer, "_admin_authorized", lambda: False)
    monkeypatch.setattr(cer.ex, "get_wallet", lambda uid: {"success": True, "user_id": uid})
    import backend.services.exchange_multi_wallet_service as mw
    monkeypatch.setattr(mw, "multi_wallet_overview", lambda uid: {"success": True, "user_id": uid})
    a = Flask(__name__)
    a.secret_key = "t"
    a.register_blueprint(cer.crypto_exchange_bp)
    a.state = state
    return a


@pytest.mark.parametrize("path", ["/api/exchange/wallet", "/api/exchange/multi-wallet"])
def test_anonymous_gets_401(app, path):
    r = app.test_client().get(path + "?user_id=victim")
    assert r.status_code == 401
    assert r.get_json()["code"] == "SESSION_REQUIRED"


@pytest.mark.parametrize("path", ["/api/exchange/wallet", "/api/exchange/multi-wallet"])
def test_other_user_gets_403(app, path):
    app.state["sid"] = "alice"
    r = app.test_client().get(path + "?user_id=victim")
    assert r.status_code == 403
    assert r.get_json()["code"] == "USER_MISMATCH"


@pytest.mark.parametrize("path", ["/api/exchange/wallet", "/api/exchange/multi-wallet"])
def test_owner_reads_own(app, path):
    app.state["sid"] = "alice"
    for q in ("", "?user_id=alice"):
        r = app.test_client().get(path + q)
        assert r.status_code == 200
        assert r.get_json()["user_id"] == "alice"


def test_ops_secret_reads_any(app):
    r = app.test_client().get("/api/exchange/wallet?user_id=victim", headers={"X-Ops-Secret": "ops"})
    assert r.status_code == 200 and r.get_json()["user_id"] == "victim"


def test_wrong_ops_secret_is_not_enough(app):
    r = app.test_client().get("/api/exchange/wallet?user_id=victim", headers={"X-Ops-Secret": "nope"})
    assert r.status_code == 401


@pytest.mark.parametrize("path", ["/api/exchange/tax-report", "/api/exchange/rewards", "/api/exchange/deposit?asset=USDT"])
def test_other_history_reads_need_owner(app, path):
    sep = "&" if "?" in path else "?"
    assert app.test_client().get(path + sep + "user_id=victim").status_code == 401
    app.state["sid"] = "alice"
    assert app.test_client().get(path + sep + "user_id=victim").status_code == 403


@pytest.fixture
def mn2_app(monkeypatch):
    from backend.routes import mn2_routes
    from backend.services import points_api_auth as paa
    state = {"sid": ""}
    monkeypatch.setattr(paa, "session_uid", lambda: state["sid"])
    monkeypatch.setattr(paa, "ops_authorized", lambda req: False)
    a = Flask(__name__)
    a.secret_key = "t"
    a.register_blueprint(mn2_routes.mn2_bp)
    a.state = state
    return a


def test_mn2_balance_owner_only(mn2_app):
    c = mn2_app.test_client()
    assert c.get("/api/mn2/balance?user_id=victim&lite=1").status_code == 401
    mn2_app.state["sid"] = "alice"
    assert c.get("/api/mn2/balance?user_id=victim&lite=1").status_code == 403


@pytest.fixture
def pts_app(monkeypatch):
    from backend.routes import points_routes
    from backend.services import points_api_auth as paa
    state = {"sid": ""}
    monkeypatch.setattr(paa, "session_uid", lambda: state["sid"])
    monkeypatch.setattr(paa, "ops_authorized", lambda req: False)
    a = Flask(__name__)
    a.secret_key = "t"
    a.register_blueprint(points_routes.points_bp)
    a.state = state
    return a


def test_points_all_owner_only(pts_app):
    c = pts_app.test_client()
    assert c.get("/api/points/all?user_id=victim").status_code == 401
    pts_app.state["sid"] = "alice"
    assert c.get("/api/points/all?user_id=victim").status_code == 403


def test_points_all_anonymous_gets_empty_defaults(pts_app):
    r = pts_app.test_client().get("/api/points/all")
    assert r.status_code == 200
    body = r.get_json()
    assert body.get("anonymous") is True and body.get("user_id") is None
