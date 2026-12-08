"""Exchange money-out endpoints need a session user and the real-money password gate."""
from flask import Flask

from tests.unit.test_utils import ensure_project_root

ensure_project_root()


def _client(monkeypatch, calls):
    import backend.services.exchange_multi_wallet_service as mw
    from backend.routes.crypto_exchange_routes import crypto_exchange_bp

    def fake_withdraw(uid, asset, amount, address, network=None):
        calls.append(uid)
        return {"success": True, "user_id": uid}

    monkeypatch.setattr(mw, "withdraw_user_asset", fake_withdraw)
    monkeypatch.setattr(mw, "run_multi_wallet_tick", lambda force=False: {"success": True})
    app = Flask(__name__)
    app.secret_key = "test"
    app.register_blueprint(crypto_exchange_bp)
    return app.test_client()


def _body(**kw):
    b = {"asset": "USDT", "amount": 5, "address": "TXYZ"}
    b.update(kw)
    return b


def test_withdraw_rejects_body_only_user_id(monkeypatch):
    calls = []
    c = _client(monkeypatch, calls)
    r = c.post("/api/exchange/withdraw", json=_body(user_id="victim"))
    assert r.status_code == 401 and r.get_json()["code"] == "SESSION_REQUIRED"
    assert calls == []


def test_withdraw_rejects_mismatched_user(monkeypatch):
    calls = []
    c = _client(monkeypatch, calls)
    with c.session_transaction() as s:
        s["user_id"] = "alice"
    r = c.post("/api/exchange/withdraw", json=_body(user_id="victim"))
    assert r.status_code == 403 and r.get_json()["code"] == "USER_MISMATCH"
    assert calls == []


def test_withdraw_requires_password_gate(monkeypatch):
    calls = []
    c = _client(monkeypatch, calls)
    monkeypatch.setattr(
        "backend.services.account_security_service.check_real_money_action",
        lambda uid, verification_token=None: "Password verification required.",
    )
    with c.session_transaction() as s:
        s["user_id"] = "alice"
    r = c.post("/api/exchange/withdraw", json=_body())
    assert r.status_code == 403 and r.get_json()["requires_verification"] is True
    assert calls == []


def test_withdraw_gate_error_fails_closed(monkeypatch):
    calls = []
    c = _client(monkeypatch, calls)

    def boom(*a, **k):
        raise RuntimeError("down")

    monkeypatch.setattr("backend.services.account_security_service.check_real_money_action", boom)
    with c.session_transaction() as s:
        s["user_id"] = "alice"
    r = c.post("/api/exchange/withdraw/stable", json=_body())
    assert r.status_code == 403
    assert calls == []


def test_withdraw_passes_with_session_and_gate(monkeypatch):
    calls = []
    c = _client(monkeypatch, calls)
    monkeypatch.setattr(
        "backend.services.account_security_service.check_real_money_action",
        lambda uid, verification_token=None: None,
    )
    with c.session_transaction() as s:
        s["user_id"] = "alice"
    r = c.post("/api/exchange/withdraw", json=_body(user_id="alice"))
    assert r.status_code == 200 and calls == ["alice"]


def test_multi_wallet_tick_needs_ops_secret_in_production(monkeypatch):
    for n in ("EXCHANGE_OPS_SECRET", "MN2_OPS_SECRET", "MN2_SCAN_SECRET", "FLASK_ENV"):
        monkeypatch.delenv(n, raising=False)
    monkeypatch.setenv("PRODUCTION", "true")
    c = _client(monkeypatch, [])
    assert c.post("/api/exchange/multi-wallet/tick", json={}).status_code == 403
    monkeypatch.setenv("MN2_OPS_SECRET", "abc")
    assert c.post("/api/exchange/multi-wallet/tick", json={}, headers={"X-Ops-Token": "x"}).status_code == 403
    assert c.post("/api/exchange/multi-wallet/tick", json={}, headers={"X-Ops-Token": "abc"}).status_code == 200
