"""User create/login timestamps and 1-hour inactivity auto-logoff."""
import os
import time

import pytest
from flask import Flask

BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)
ONE_HOUR = 3600


@pytest.fixture
def app_client(tmp_path, monkeypatch):
    from src.db.models import db, UserAccount, UserProfile
    from backend.services.user_onboarding import user_onboarding as onboarding
    from backend.services.user_identification import user_identification
    from backend.routes.user_profile_routes import user_profile_bp
    from backend.routes.user_identification_routes import user_identification_bp
    from backend.routes.user_account_routes import user_account_bp
    import backend.services.unified_points_database as upd
    import backend.services.unified_points_sync as ups
    import backend.services.ai_user_controller as aic

    monkeypatch.setenv("SESSION_INACTIVITY_TIMEOUT_SEC", str(ONE_HOUR))

    app = Flask(__name__)
    app.config.update(
        SQLALCHEMY_DATABASE_URI="sqlite:///" + str(tmp_path / "idle.db").replace("\\", "/"),
        SQLALCHEMY_TRACK_MODIFICATIONS=False,
        SECRET_KEY="idle-test",
        TESTING=True,
    )
    db.init_app(app)
    with app.app_context():
        db.metadata.create_all(
            bind=db.engine,
            tables=[UserAccount.__table__, UserProfile.__table__],
        )

    monkeypatch.setattr(onboarding, "base_dir", str(tmp_path))
    monkeypatch.setattr(onboarding, "info_scraper", None)
    monkeypatch.setattr(onboarding, "agent_skills", None)
    monkeypatch.setattr(
        onboarding, "provision_user_features", lambda *a, **k: {"success": True}
    )
    monkeypatch.setattr(user_identification, "base_dir", str(tmp_path))
    monkeypatch.setattr(user_identification, "identifiers_dir", str(tmp_path / "ids"))
    os.makedirs(str(tmp_path / "ids"), exist_ok=True)
    monkeypatch.setattr(
        upd.unified_points_db,
        "add_points",
        lambda uid, kind, amount, source="system", metadata=None: {},
    )
    monkeypatch.setattr(
        "backend.services.mn2_onchain_wallet.ensure_user_address",
        lambda uid: {"deposit_address": f"MN2ADDR_{uid}"},
        raising=False,
    )
    monkeypatch.setattr(
        ups.unified_points_sync_device,
        "record_domain_sync",
        lambda *a, **k: None,
        raising=False,
    )
    monkeypatch.setattr(
        aic, "on_user_created", lambda *a, **k: {"success": True}, raising=False
    )
    monkeypatch.setattr(aic, "on_user_activity", lambda *a, **k: None, raising=False)

    app.register_blueprint(user_profile_bp)
    app.register_blueprint(user_identification_bp)
    app.register_blueprint(user_account_bp)
    return app, app.test_client()


def _post(client, url, body=None):
    return client.post(
        url,
        json=body or {},
        headers={"User-Agent": BROWSER_UA},
        environ_overrides={"REMOTE_ADDR": "203.0.113.77"},
    )


def _get(client, url):
    return client.get(
        url,
        headers={"User-Agent": BROWSER_UA},
        environ_overrides={"REMOTE_ADDR": "203.0.113.77"},
    )


def test_inactivity_timeout_defaults_to_one_hour(monkeypatch):
    from backend.services import account_resolution_service as ars

    monkeypatch.delenv("SESSION_INACTIVITY_TIMEOUT_SEC", raising=False)
    assert ars.inactivity_timeout_sec() == 3600
    monkeypatch.setenv("SESSION_INACTIVITY_TIMEOUT_SEC", "7200")
    assert ars.inactivity_timeout_sec() == 7200
    monkeypatch.setenv("SESSION_INACTIVITY_TIMEOUT_SEC", "30")
    assert ars.inactivity_timeout_sec() == 60  # floor


def test_create_records_login_and_activity_timestamps(app_client):
    from backend.services.account_resolution_service import (
        SESSION_LAST_ACTIVITY_KEY,
        SESSION_LOGIN_AT_KEY,
    )

    _app, client = app_client
    before = time.time()
    created = _post(client, "/api/user/create", {"user_id": "idle_alice"})
    after = time.time()
    assert created.status_code in (200, 201)
    with client.session_transaction() as sess:
        assert sess.get("user_id") == "idle_alice"
        assert SESSION_LOGIN_AT_KEY in sess
        assert SESSION_LAST_ACTIVITY_KEY in sess
        assert before - 1 <= float(sess[SESSION_LOGIN_AT_KEY]) <= after + 1
        assert before - 1 <= float(sess[SESSION_LAST_ACTIVITY_KEY]) <= after + 1
        assert abs(float(sess[SESSION_LOGIN_AT_KEY]) - float(sess[SESSION_LAST_ACTIVITY_KEY])) < 2


def test_login_records_fresh_login_time(app_client):
    from backend.services.account_resolution_service import (
        SESSION_LAST_ACTIVITY_KEY,
        SESSION_LOGIN_AT_KEY,
    )

    _app, client = app_client
    _post(client, "/api/user/create", {"user_id": "idle_bob"})
    _post(client, "/api/user/logout")
    time.sleep(0.05)
    before = time.time()
    logged = _post(client, "/api/user/login", {"user_id": "idle_bob"})
    after = time.time()
    assert logged.status_code == 200
    with client.session_transaction() as sess:
        assert sess.get("user_id") == "idle_bob"
        assert before - 1 <= float(sess[SESSION_LOGIN_AT_KEY]) <= after + 1
        assert before - 1 <= float(sess[SESSION_LAST_ACTIVITY_KEY]) <= after + 1
        assert "signed_out" not in sess


def test_activity_within_one_hour_keeps_session(app_client):
    from backend.services import account_resolution_service as ars

    _app, client = app_client
    _post(client, "/api/user/create", {"user_id": "idle_cara"})

    with client.session_transaction() as sess:
        # 59 minutes idle — still under the hour.
        sess[ars.SESSION_LAST_ACTIVITY_KEY] = time.time() - (ONE_HOUR - 60)

    with _app.test_request_context(
        "/api/user/identity",
        environ_base={"REMOTE_ADDR": "203.0.113.77", "HTTP_USER_AGENT": BROWSER_UA},
    ):
        from flask import session as flask_session

        # Copy cookie session into request context via client is cleaner — use resolve via GET.
        pass

    ident = _get(client, "/api/user/identity")
    data = ident.get_json()
    assert ident.status_code == 200
    assert data.get("signed_out") is not True
    assert data.get("user_id") == "idle_cara" or data.get("auth_state") == "authenticated"
    with client.session_transaction() as sess:
        assert sess.get("user_id") == "idle_cara"
        assert not sess.get("signed_out")


def test_idle_over_one_hour_auto_logoff(app_client):
    from backend.services import account_resolution_service as ars

    _app, client = app_client
    _post(client, "/api/user/create", {"user_id": "idle_dave"})

    with client.session_transaction() as sess:
        sess[ars.SESSION_LAST_ACTIVITY_KEY] = time.time() - (ONE_HOUR + 5)
        sess[ars.SESSION_LOGIN_AT_KEY] = time.time() - (ONE_HOUR + 120)

    # Any resolution path must idle-logoff.
    with _app.test_request_context("/", environ_base={"REMOTE_ADDR": "203.0.113.77"}):
        # Seed the same session values into this context by going through the client:
        pass

    ident = _get(client, "/api/user/identity")
    data = ident.get_json() or {}
    assert ident.status_code == 200
    with client.session_transaction() as sess:
        assert "user_id" not in sess
        assert sess.get("signed_out") is True
        assert sess.get("auth_state") == "guest"
        assert sess.get(ars.SESSION_IDLE_LOGOFF_KEY) is True

    # Identity API should report guest after idle logoff.
    assert data.get("signed_out") is True or data.get("auth_state") == "guest" or data.get(
        "user_id"
    ) in (None, "default_user")


def test_resolve_reports_idle_logoff_source(tmp_path):
    from backend.services import account_resolution_service as ars

    app = Flask(__name__)
    app.config["SECRET_KEY"] = "idle-resolve"

    with app.test_request_context("/", environ_base={"REMOTE_ADDR": "203.0.113.9"}):
        from flask import session

        session["user_id"] = "idle_erin"
        session[ars.SESSION_LOGIN_AT_KEY] = time.time() - 10_000
        session[ars.SESSION_LAST_ACTIVITY_KEY] = time.time() - (ONE_HOUR + 1)
        session["auth_state"] = "authenticated"

        uid, source = ars.resolve_user_id_with_source(
            from_body=False, from_query=False, use_identification=False
        )
        assert uid == "default_user"
        assert source == "idle_logoff"
        assert session.get("signed_out") is True
        assert "user_id" not in session


def test_touch_resets_idle_clock(tmp_path):
    from backend.services import account_resolution_service as ars

    app = Flask(__name__)
    app.config["SECRET_KEY"] = "idle-touch"

    with app.test_request_context("/", environ_base={"REMOTE_ADDR": "203.0.113.9"}):
        from flask import session

        now = time.time()
        session["user_id"] = "idle_frank"
        session[ars.SESSION_LOGIN_AT_KEY] = now - 5000
        session[ars.SESSION_LAST_ACTIVITY_KEY] = now - (ONE_HOUR - 10)
        session["auth_state"] = "authenticated"

        # Still under timeout — resolve touches activity.
        uid, source = ars.resolve_user_id_with_source(
            from_body=False, from_query=False, use_identification=False
        )
        assert uid == "idle_frank"
        assert source == "session"
        assert float(session[ars.SESSION_LAST_ACTIVITY_KEY]) >= now - 2

        # Jump last activity past the hour without a touch → logoff.
        session[ars.SESSION_LAST_ACTIVITY_KEY] = now - (ONE_HOUR + 30)
        timed_out = ars.enforce_inactivity_timeout(now=now)
        assert timed_out is True
        assert session.get("signed_out") is True


def test_money_resolve_blocks_after_idle_logoff(tmp_path):
    from backend.services import account_resolution_service as ars

    app = Flask(__name__)
    app.config["SECRET_KEY"] = "idle-money"

    with app.test_request_context(
        "/api/paypal/create-order",
        method="POST",
        json={"user_id": "idle_gina"},
    ):
        from flask import session

        session["user_id"] = "idle_gina"
        session[ars.SESSION_LAST_ACTIVITY_KEY] = time.time() - (ONE_HOUR + 60)
        session["auth_state"] = "authenticated"

        # enforce happens inside resolve_money via resolve_user_id_with_source,
        # but money path checks signed_out first — call enforce then resolve.
        assert ars.enforce_inactivity_timeout() is True
        uid, reason = ars.resolve_money_user_id("idle_gina")
        assert uid is None
        assert reason == "signed_out"


def test_identify_stays_guest_after_idle_logoff(app_client):
    from backend.services import account_resolution_service as ars

    _app, client = app_client
    _post(client, "/api/user/create", {"user_id": "idle_hank"})
    with client.session_transaction() as sess:
        sess[ars.SESSION_LAST_ACTIVITY_KEY] = time.time() - (ONE_HOUR + 10)

    # Trigger idle logoff via identity, then identify must stay guest.
    _get(client, "/api/user/identity")
    simple = _post(client, "/api/user/identify/simple", {})
    data = simple.get_json()
    assert simple.status_code == 200
    assert data.get("user_id") == "default_user"
    assert data.get("signed_out") is True or data.get("guest") is True


def test_create_logout_login_then_idle_logoff_cycle(app_client):
    from backend.services import account_resolution_service as ars

    _app, client = app_client
    created = _post(
        client,
        "/api/user/create",
        {"user_id": "idle_ivy", "preferences": {"username": "IvyStable"}},
    )
    assert created.status_code in (200, 201)

    _post(client, "/api/user/logout")
    logged = _post(client, "/api/user/login", {"user_id": "idle_ivy"})
    assert logged.status_code == 200
    with client.session_transaction() as sess:
        assert sess.get("user_id") == "idle_ivy"
        login_at = float(sess[ars.SESSION_LOGIN_AT_KEY])
        # Simulate 1h+ without activity after this login.
        sess[ars.SESSION_LAST_ACTIVITY_KEY] = login_at - (ONE_HOUR + 1)

    _get(client, "/api/user/identity")
    with client.session_transaction() as sess:
        assert "user_id" not in sess
        assert sess.get("signed_out") is True

    # Same user can log back in; profile still coherent (no second mint).
    again = _post(client, "/api/user/login", {"user_id": "idle_ivy"})
    assert again.status_code == 200
    assert again.get_json().get("user_id") == "idle_ivy"
    profile = _get(client, "/api/user/profile/idle_ivy").get_json()
    username = (profile.get("profile") or profile).get("username")
    assert username
    assert username != "default_user"
