"""Full user create → logout → login cycle must keep one coherent profile.

Catches mis-generated Player_/hash usernames and duplicate accounts when the
visitor signs out and returns with the same user_id.
"""
import os

import pytest
from flask import Flask

BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)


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

    app = Flask(__name__)
    app.config.update(
        SQLALCHEMY_DATABASE_URI="sqlite:///" + str(tmp_path / "cycle.db").replace("\\", "/"),
        SQLALCHEMY_TRACK_MODIFICATIONS=False,
        SECRET_KEY="cycle-test",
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
        environ_overrides={"REMOTE_ADDR": "198.51.100.20"},
    )


def _get(client, url):
    return client.get(
        url,
        headers={"User-Agent": BROWSER_UA},
        environ_overrides={"REMOTE_ADDR": "198.51.100.20"},
    )


def _profile_username(client, user_id):
    r = _get(client, f"/api/user/profile/{user_id}")
    data = r.get_json() or {}
    profile = data.get("profile") or data
    return profile.get("username"), data


def test_create_sets_coherent_profile_not_empty_or_default(app_client):
    _app, client = app_client
    created = _post(
        client,
        "/api/user/create",
        {"user_id": "cycle_alice", "preferences": {"username": "AliceNoder"}},
    )
    body = created.get_json()
    assert created.status_code in (200, 201), body
    assert body.get("success") is True
    assert body.get("user_id") == "cycle_alice"

    username, raw = _profile_username(client, "cycle_alice")
    assert username
    assert username != "default_user"
    assert username != "cycle_alice" or body.get("display_name")
    # Preferred path: explicit preference username or wallet display name.
    assert username in ("AliceNoder", "MN2ADDR_cycle_alice") or (
        isinstance(username, str) and username.startswith("MN2ADDR_")
    )


def test_create_logout_login_keeps_same_user_and_profile(app_client):
    _app, client = app_client
    created = _post(
        client,
        "/api/user/create",
        {"user_id": "cycle_bob", "preferences": {"username": "BobStable"}},
    )
    assert created.status_code in (200, 201)
    create_body = created.get_json()
    assert create_body.get("success") is True

    before_name, _ = _profile_username(client, "cycle_bob")
    assert before_name

    out = _post(client, "/api/user/logout")
    assert out.status_code == 200
    assert out.get_json().get("signed_out") is True
    with client.session_transaction() as sess:
        assert "user_id" not in sess
        assert sess.get("signed_out") is True

    # Ambient identify must stay guest — no auto-minted second account.
    simple = _post(client, "/api/user/identify/simple", {})
    assert simple.get_json().get("user_id") == "default_user"
    assert simple.get_json().get("signed_out") is True

    logged = _post(client, "/api/user/login", {"user_id": "cycle_bob"})
    login_body = logged.get_json()
    assert logged.status_code == 200, login_body
    assert login_body.get("success") is True
    assert login_body.get("user_id") == "cycle_bob"
    assert login_body.get("created") in (False, None) or login_body.get("created") is False

    after_name, after_raw = _profile_username(client, "cycle_bob")
    assert after_name == before_name
    assert after_name != "default_user"
    with client.session_transaction() as sess:
        assert sess.get("user_id") == "cycle_bob"
        assert "signed_out" not in sess


def test_create_again_same_id_does_not_spawn_second_profile(app_client):
    from src.db.models import db, UserAccount, UserProfile

    _app, client = app_client
    first = _post(client, "/api/user/create", {"user_id": "cycle_cara"})
    assert first.status_code in (200, 201)
    _post(client, "/api/user/logout")

    second = _post(client, "/api/user/create", {"user_id": "cycle_cara"})
    body = second.get_json() or {}
    # Must not succeed as a brand-new mint; existing → conflict or existing payload.
    if second.status_code in (200, 201) and body.get("success"):
        assert body.get("existing") is True or body.get("created") is False
        assert body.get("user_id") == "cycle_cara"
    else:
        assert second.status_code in (400, 409)
        assert body.get("existing") is True or body.get("code") in (
            "user_exists",
            "USER_EXISTS",
        )

    with _app.app_context():
        accounts = UserAccount.query.filter_by(user_id="cycle_cara").count()
        profiles = UserProfile.query.filter_by(user_id="cycle_cara").count()
        assert accounts == 1
        assert profiles == 1


def test_create_without_id_while_signed_out_does_not_fingerprint_rebind(app_client, monkeypatch):
    """After logout, blank create must not silently reattach via identify_or_create."""
    from backend.services.user_identification import user_identification

    _app, client = app_client
    _post(client, "/api/user/create", {"user_id": "cycle_dave"})
    _post(client, "/api/user/logout")

    calls = {"n": 0}
    real = user_identification.identify_or_create_user

    def tracked(request_obj=None):
        calls["n"] += 1
        return real(request_obj)

    monkeypatch.setattr(user_identification, "identify_or_create_user", tracked)

    # Explicit new create without user_id is allowed, but must not call fingerprint
    # identify while signed_out (that path used to rebind / mint weird ids).
    created = _post(client, "/api/user/create", {})
    body = created.get_json() or {}
    # Either creates a fresh id without identify, or refuses — never fingerprint-rebinds dave.
    if created.status_code in (200, 201) and body.get("success"):
        assert body.get("user_id") != "cycle_dave" or body.get("existing") is True
        if body.get("existing"):
            assert body.get("user_id") == "cycle_dave"
        else:
            assert body.get("user_id") != "cycle_dave"
    assert calls["n"] == 0


def test_wallet_display_name_applied_once_and_survives_relogin(app_client):
    _app, client = app_client
    created = _post(client, "/api/user/create", {"user_id": "cycle_erin"})
    assert created.status_code in (200, 201)
    body = created.get_json()
    display = body.get("display_name") or (body.get("wallet_display_name") or {}).get(
        "display_name"
    )
    username, _ = _profile_username(client, "cycle_erin")
    assert username == "MN2ADDR_cycle_erin" or display == "MN2ADDR_cycle_erin"
    # Create response profile must match wallet display (no stale Player_*).
    profile = body.get("profile") or {}
    if profile.get("username"):
        assert profile.get("username") == username

    _post(client, "/api/user/logout")
    logged = _post(client, "/api/user/login", {"user_id": "cycle_erin"})
    assert logged.status_code == 200
    after, _ = _profile_username(client, "cycle_erin")
    assert after == username
    assert not str(after).startswith("Player_")


def test_create_existing_after_logout_is_conflict_not_remint(app_client):
    """UX contract: Create on an existing id returns 409 so the client can soft-login."""
    _app, client = app_client
    first = _post(client, "/api/user/create", {"user_id": "cycle_jade"})
    assert first.status_code in (200, 201)
    wallet_name, _ = _profile_username(client, "cycle_jade")
    _post(client, "/api/user/logout")

    second = _post(client, "/api/user/create", {"user_id": "cycle_jade"})
    body = second.get_json() or {}
    assert second.status_code == 409
    assert body.get("existing") is True or body.get("code") == "user_exists"
    assert body.get("success") is False

    # Soft path the UI uses: login after 409 keeps the same wallet/custom name.
    logged = _post(client, "/api/user/login", {"user_id": "cycle_jade"})
    assert logged.status_code == 200
    after, _ = _profile_username(client, "cycle_jade")
    assert after == wallet_name
