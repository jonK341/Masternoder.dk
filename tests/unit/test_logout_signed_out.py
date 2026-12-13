"""Durable logout: signed_out blocks fingerprint rebind until bind/login/create."""
import os

import pytest
from flask import Flask

BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)


@pytest.fixture
def client(tmp_path, monkeypatch):
    from src.db.models import db, UserAccount, UserProfile
    from backend.services.user_onboarding import user_onboarding as onboarding
    from backend.services.user_identification import user_identification
    from backend.routes.user_profile_routes import user_profile_bp
    from backend.routes.user_identification_routes import user_identification_bp
    from backend.routes.user_account_routes import user_account_bp
    import backend.services.unified_points_database as upd
    import backend.services.unified_points_sync as ups
    import backend.services.ai_user_controller as aic

    app = Flask(__name__)
    app.config.update(
        SQLALCHEMY_DATABASE_URI="sqlite:///" + str(tmp_path / "logout.db").replace("\\", "/"),
        SQLALCHEMY_TRACK_MODIFICATIONS=False,
        SECRET_KEY="logout-test",
        TESTING=True,
    )
    db.init_app(app)
    with app.app_context():
        db.metadata.create_all(bind=db.engine, tables=[UserAccount.__table__, UserProfile.__table__])

    monkeypatch.setattr(onboarding, "base_dir", str(tmp_path))
    monkeypatch.setattr(onboarding, "info_scraper", None)
    monkeypatch.setattr(onboarding, "agent_skills", None)
    monkeypatch.setattr(onboarding, "provision_user_features", lambda *a, **k: {"success": True})
    monkeypatch.setattr(user_identification, "base_dir", str(tmp_path))
    monkeypatch.setattr(user_identification, "identifiers_dir", str(tmp_path / "ids"))
    os.makedirs(str(tmp_path / "ids"), exist_ok=True)
    monkeypatch.setattr(
        upd.unified_points_db,
        "add_points",
        lambda uid, kind, amount, source="system", metadata=None: {},
    )
    monkeypatch.setattr("backend.services.mn2_onchain_wallet.ensure_user_address", lambda uid: None, raising=False)
    monkeypatch.setattr(ups.unified_points_sync_device, "record_domain_sync", lambda *a, **k: None, raising=False)
    monkeypatch.setattr(aic, "on_user_created", lambda *a, **k: {"success": True}, raising=False)

    app.register_blueprint(user_profile_bp)
    app.register_blueprint(user_identification_bp)
    app.register_blueprint(user_account_bp)
    return app.test_client()


def _post(client, url, body=None):
    return client.post(
        url,
        json=body or {},
        headers={"User-Agent": BROWSER_UA},
        environ_overrides={"REMOTE_ADDR": "203.0.113.50"},
    )


def _get(client, url):
    return client.get(
        url,
        headers={"User-Agent": BROWSER_UA},
        environ_overrides={"REMOTE_ADDR": "203.0.113.50"},
    )


def test_logout_sets_signed_out_and_clears_session_user(client):
    created = _post(client, "/api/user/create", {"user_id": "logout_alice"})
    assert created.status_code in (200, 201)
    with client.session_transaction() as sess:
        assert sess.get("user_id") == "logout_alice"

    out = _post(client, "/api/user/logout")
    body = out.get_json()
    assert out.status_code == 200
    assert body["success"] is True
    assert body["signed_out"] is True
    assert body["auth_state"] == "guest"
    with client.session_transaction() as sess:
        assert "user_id" not in sess
        assert sess.get("signed_out") is True


def test_identify_stays_guest_after_logout(client):
    _post(client, "/api/user/create", {"user_id": "logout_bob"})
    _post(client, "/api/user/logout")

    simple = _post(client, "/api/user/identify/simple", {})
    data = simple.get_json()
    assert simple.status_code == 200
    assert data["user_id"] == "default_user"
    assert data.get("signed_out") is True
    assert data.get("guest") is True

    with client.session_transaction() as sess:
        assert "user_id" not in sess
        assert sess.get("signed_out") is True

    # Full identify path must also refuse ambient rebind.
    full = _post(client, "/api/user/identify", {})
    assert full.get_json()["user_id"] == "default_user"
    assert full.get_json().get("signed_out") is True


def test_identity_api_reports_guest_while_signed_out(client):
    _post(client, "/api/user/create", {"user_id": "logout_cara"})
    _post(client, "/api/user/logout")

    ident = _get(client, "/api/user/identity")
    data = ident.get_json()
    assert ident.status_code == 200
    assert data["success"] is True
    assert data["signed_out"] is True
    assert data["auth_state"] == "guest"
    assert data["user_id"] == "default_user"
    assert data["resolution_source"] == "signed_out"
    assert data["session_bound"] is False
    assert data["identity_model"]["display_name"] == "Guest"
    assert data["identity_model"]["authenticated_user_id"] is None


def test_bind_session_clears_signed_out(client):
    _post(client, "/api/user/create", {"user_id": "logout_dave"})
    _post(client, "/api/user/logout")
    with client.session_transaction() as sess:
        assert sess.get("signed_out") is True

    bound = _post(client, "/api/user/bind-session", {"user_id": "logout_dave"})
    assert bound.status_code == 200
    assert bound.get_json()["user_id"] == "logout_dave"

    with client.session_transaction() as sess:
        assert sess.get("user_id") == "logout_dave"
        assert "signed_out" not in sess

    ident = _get(client, "/api/user/identity")
    data = ident.get_json()
    assert data["signed_out"] is False
    assert data["auth_state"] == "authenticated"
    assert data["user_id"] == "logout_dave"
    assert data["session_bound"] is True


def test_resolve_user_id_skips_fingerprint_when_signed_out(tmp_path, monkeypatch):
    from backend.services import account_resolution_service as ars
    from backend.services.user_identification import user_identification

    app = Flask(__name__)
    app.config["SECRET_KEY"] = "resolve-test"
    monkeypatch.setattr(user_identification, "base_dir", str(tmp_path))
    monkeypatch.setattr(user_identification, "identifiers_dir", str(tmp_path / "ids"))
    os.makedirs(str(tmp_path / "ids"), exist_ok=True)

    calls = {"n": 0}

    def boom(*_a, **_k):
        calls["n"] += 1
        return {"success": True, "user_id": "should_not_bind"}

    monkeypatch.setattr(user_identification, "identify_or_create_user", boom)

    with app.test_request_context("/", environ_base={"REMOTE_ADDR": "203.0.113.9"}):
        from flask import session

        session["signed_out"] = True
        uid, source = ars.resolve_user_id_with_source(from_body=False, from_query=False)
        assert uid == "default_user"
        assert source == "signed_out"
        assert calls["n"] == 0


def test_money_resolve_requires_session(tmp_path):
    from backend.services import account_resolution_service as ars

    app = Flask(__name__)
    app.config["SECRET_KEY"] = "money-test"

    with app.test_request_context("/api/paypal/create-order", method="POST", json={"user_id": "thief"}):
        from flask import session

        session["signed_out"] = True
        uid, reason = ars.resolve_money_user_id("thief")
        assert uid is None and reason == "signed_out"

    with app.test_request_context("/api/paypal/create-order", method="POST", json={"user_id": "thief"}):
        uid, reason = ars.resolve_money_user_id("thief")
        assert uid is None and reason == "not_authenticated"

    with app.test_request_context("/api/paypal/create-order", method="POST", json={"user_id": "thief"}):
        from flask import session

        session["user_id"] = "owner"
        uid, reason = ars.resolve_money_user_id("thief")
        assert uid is None and reason == "claim_mismatch"

    with app.test_request_context("/api/paypal/create-order", method="POST", json={"user_id": "owner"}):
        from flask import session

        session["user_id"] = "owner"
        uid, reason = ars.resolve_money_user_id("owner")
        assert uid == "owner" and reason == "session"


def test_bind_refuses_default_user(client):
    r = _post(client, "/api/user/bind-session", {"user_id": "default_user"})
    assert r.status_code == 400
    assert r.get_json().get("code") == "guest_bind_forbidden"


def test_money_resolve_blocks_soft_deleted(tmp_path, monkeypatch):
    from backend.services import account_resolution_service as ars

    app = Flask(__name__)
    app.config["SECRET_KEY"] = "deleted-test"

    class FakeOnboarding:
        def get_user_profile(self, user_id):
            return {"user_id": user_id, "preferences": {"account_deleted": True}}

    monkeypatch.setattr(
        "backend.services.user_onboarding.user_onboarding",
        FakeOnboarding(),
        raising=False,
    )

    with app.test_request_context("/api/shop/purchase", method="POST", json={"user_id": "gone"}):
        from flask import session

        session["user_id"] = "gone"
        uid, reason = ars.resolve_money_user_id("gone")
        assert uid is None and reason == "account_deleted"
        body, status = ars.money_auth_error(reason)
        assert status == 403 and body["code"] == "ACCOUNT_DELETED"


def test_protect_treasury_wallet_sets_password(tmp_path, monkeypatch):
    from backend.services import password_protection_service as pps
    from backend.services import account_security_service as ass

    monkeypatch.setattr(pps, "PROTECTION_PATH", str(tmp_path / "pwd.json"))
    monkeypatch.setattr(ass, "_SETTINGS_PATH", str(tmp_path / "sec.json"))
    monkeypatch.setattr(pps, "BASE_DIR", str(tmp_path))

    result = pps.protect_treasury_wallet("TreasuryTestPass1", user_ids=["platform_treasury"])
    assert result["success"] is True
    status = pps.get_password_status("platform_treasury")
    assert status.get("has_password") is True
    assert pps.verify_password("platform_treasury", "TreasuryTestPass1").get("success") is True
    assert pps.verify_password("platform_treasury", "wrong").get("success") is False
    settings = ass.get_security_settings("platform_treasury")
    assert settings.get("require_password_login") is True
    assert settings.get("require_password_bind_session") is True
