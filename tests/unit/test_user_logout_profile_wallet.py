"""Logout, profile edits, and wallet address as default username."""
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
    import backend.services.user_engagement as ue

    app = Flask(__name__)
    app.config.update(
        SQLALCHEMY_DATABASE_URI="sqlite:///" + str(tmp_path / "wallet_prof.db").replace("\\", "/"),
        SQLALCHEMY_TRACK_MODIFICATIONS=False,
        SECRET_KEY="wallet-prof-test",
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
    monkeypatch.setattr(
        ue,
        "award_event_achievement",
        lambda uid, aid: {"success": True, "newly_unlocked": True, "achievement_id": aid},
        raising=False,
    )

    app.register_blueprint(user_profile_bp)
    app.register_blueprint(user_identification_bp)
    app.register_blueprint(user_account_bp)
    return app, app.test_client()


def _post(client, url, body=None):
    return client.post(
        url,
        json=body or {},
        headers={"User-Agent": BROWSER_UA},
        environ_overrides={"REMOTE_ADDR": "198.51.100.44"},
    )


def _get(client, url):
    return client.get(
        url,
        headers={"User-Agent": BROWSER_UA},
        environ_overrides={"REMOTE_ADDR": "198.51.100.44"},
    )


def _profile(client, user_id):
    r = _get(client, f"/api/user/profile/{user_id}")
    data = r.get_json() or {}
    return data.get("profile") or data, data


def _prefs(profile):
    raw = (profile or {}).get("preferences") or {}
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        import json
        try:
            parsed = json.loads(raw)
            return parsed if isinstance(parsed, dict) else {}
        except Exception:
            return {}
    return {}


def test_create_defaults_username_to_wallet_address(app_client):
    _app, client = app_client
    created = _post(client, "/api/user/create", {"user_id": "wp_alice"})
    body = created.get_json()
    assert created.status_code in (200, 201), body
    assert body.get("success") is True

    wallet = "MN2ADDR_wp_alice"
    display = body.get("display_name") or (body.get("wallet_display_name") or {}).get(
        "display_name"
    )
    assert display == wallet

    profile, _ = _profile(client, "wp_alice")
    assert profile.get("username") == wallet
    assert not str(profile.get("username")).startswith("Player_")


def test_logout_keeps_wallet_default_username(app_client):
    _app, client = app_client
    _post(client, "/api/user/create", {"user_id": "wp_bob"})
    before, _ = _profile(client, "wp_bob")
    assert before.get("username") == "MN2ADDR_wp_bob"

    out = _post(client, "/api/user/logout")
    assert out.status_code == 200
    assert out.get_json().get("signed_out") is True
    with client.session_transaction() as sess:
        assert "user_id" not in sess
        assert sess.get("signed_out") is True

    after, _ = _profile(client, "wp_bob")
    assert after.get("username") == "MN2ADDR_wp_bob"

    # Guest while signed out; login restores same wallet name.
    ident = _get(client, "/api/user/identity")
    assert ident.get_json().get("signed_out") is True
    logged = _post(client, "/api/user/login", {"user_id": "wp_bob"})
    assert logged.status_code == 200
    again, _ = _profile(client, "wp_bob")
    assert again.get("username") == "MN2ADDR_wp_bob"


def test_profile_edit_custom_username_via_update(app_client):
    from backend.services.account_identity_service import is_username_customized

    _app, client = app_client
    _post(client, "/api/user/create", {"user_id": "wp_cara"})
    profile, _ = _profile(client, "wp_cara")
    assert profile.get("username") == "MN2ADDR_wp_cara"

    edited = _post(
        client,
        "/api/user/profile/update",
        {
            "user_id": "wp_cara",
            "update_data": {"username": "CaraCustom"},
        },
    )
    body = edited.get_json()
    assert edited.status_code == 200, body
    assert body.get("success") is True
    assert body.get("display_name") == "CaraCustom"
    assert (body.get("achievement") or {}).get("achievement_id") == "username_changed"

    profile, _ = _profile(client, "wp_cara")
    assert profile.get("username") == "CaraCustom"
    prefs = _prefs(profile)
    assert prefs.get("username_customized") or prefs.get("display_name_customized")
    with _app.app_context():
        assert is_username_customized("wp_cara") is True


def test_display_name_endpoint_customizes_and_survives_logout(app_client):
    from backend.services.account_identity_service import (
        apply_wallet_as_display_name,
        is_username_customized,
    )

    _app, client = app_client
    _post(client, "/api/user/create", {"user_id": "wp_dave"})
    renamed = _post(
        client,
        "/api/user/display-name",
        {"user_id": "wp_dave", "display_name": "DaveNoder"},
    )
    body = renamed.get_json()
    assert renamed.status_code == 200, body
    assert body.get("success") is True
    assert body.get("display_name") == "DaveNoder"

    profile, _ = _profile(client, "wp_dave")
    assert profile.get("username") == "DaveNoder"
    prefs = _prefs(profile)
    assert prefs.get("username_customized") or prefs.get("display_name_customized")
    with _app.app_context():
        assert is_username_customized("wp_dave") is True

        # Wallet default must not overwrite a customized name.
        applied = apply_wallet_as_display_name("wp_dave")
        assert applied.get("skipped") is True or applied.get("reason") == "username_customized"

    profile, _ = _profile(client, "wp_dave")
    assert profile.get("username") == "DaveNoder"

    _post(client, "/api/user/logout")
    _post(client, "/api/user/login", {"user_id": "wp_dave"})
    profile, _ = _profile(client, "wp_dave")
    assert profile.get("username") == "DaveNoder"
    with _app.app_context():
        assert is_username_customized("wp_dave") is True


def test_logout_then_edit_profile_after_login(app_client):
    _app, client = app_client
    _post(client, "/api/user/create", {"user_id": "wp_erin"})
    assert _profile(client, "wp_erin")[0].get("username") == "MN2ADDR_wp_erin"

    _post(client, "/api/user/logout")
    assert _post(client, "/api/user/identify/simple", {}).get_json().get("user_id") == "default_user"

    logged = _post(client, "/api/user/login", {"user_id": "wp_erin"})
    assert logged.status_code == 200

    edited = _post(
        client,
        "/api/user/profile/update",
        {
            "user_id": "wp_erin",
            "update_data": {
                "preferences": {"display_name": "ErinAfterLogout", "bio": "back again"},
            },
        },
    )
    assert edited.status_code == 200, edited.get_json()
    assert edited.get_json().get("success") is True

    profile, _ = _profile(client, "wp_erin")
    assert profile.get("username") == "ErinAfterLogout"

    # Second logout must not mint a new profile or revert the name.
    _post(client, "/api/user/logout")
    _post(client, "/api/user/login", {"user_id": "wp_erin"})
    profile, _ = _profile(client, "wp_erin")
    assert profile.get("username") == "ErinAfterLogout"


def test_wallet_pending_when_address_unavailable_then_applies(app_client, monkeypatch):
    from backend.services import account_identity_service as ais

    _app, client = app_client
    # First create with no wallet address available.
    monkeypatch.setattr(
        "backend.services.mn2_onchain_wallet.ensure_user_address",
        lambda uid: {},
        raising=False,
    )
    monkeypatch.setattr(ais, "resolve_wallet_address", lambda user_id: None)

    created = _post(client, "/api/user/create", {"user_id": "wp_frank"})
    assert created.status_code in (200, 201)
    wallet_meta = created.get_json().get("wallet_display_name") or {}
    assert wallet_meta.get("pending") is True or wallet_meta.get("reason") == "wallet_address_unavailable"
    profile, _ = _profile(client, "wp_frank")
    initial = profile.get("username")
    assert initial
    assert initial != "default_user"
    # Without a deposit address, create keeps Player_* (or similar), not the wallet label.
    assert initial != "MN2ADDR_wp_frank"

    # Address becomes available — apply wallet default (not customized yet).
    monkeypatch.setattr(ais, "resolve_wallet_address", lambda user_id: "MN2ADDR_wp_frank")
    with _app.app_context():
        applied = ais.apply_wallet_as_display_name("wp_frank")
        assert applied.get("wallet_address") == "MN2ADDR_wp_frank"
        assert applied.get("display_name") == "MN2ADDR_wp_frank"
    profile, _ = _profile(client, "wp_frank")
    assert profile.get("username") == "MN2ADDR_wp_frank"


def test_edit_preferences_without_rename_keeps_wallet_username(app_client):
    _app, client = app_client
    _post(client, "/api/user/create", {"user_id": "wp_gina"})
    assert _profile(client, "wp_gina")[0].get("username") == "MN2ADDR_wp_gina"

    edited = _post(
        client,
        "/api/user/profile/update",
        {
            "user_id": "wp_gina",
            "update_data": {"preferences": {"theme": "dark", "locale": "da"}},
        },
    )
    assert edited.status_code == 200, edited.get_json()
    assert edited.get_json().get("success") is True

    profile, _ = _profile(client, "wp_gina")
    assert profile.get("username") == "MN2ADDR_wp_gina"

    _post(client, "/api/user/logout")
    _post(client, "/api/user/login", {"user_id": "wp_gina"})
    profile, _ = _profile(client, "wp_gina")
    assert profile.get("username") == "MN2ADDR_wp_gina"


def test_create_logout_login_edit_logout_no_duplicate_accounts(app_client):
    from src.db.models import UserAccount, UserProfile

    _app, client = app_client
    uid = "wp_hank"
    assert _post(client, "/api/user/create", {"user_id": uid}).status_code in (200, 201)
    _post(client, "/api/user/logout")
    assert _post(client, "/api/user/login", {"user_id": uid}).status_code == 200
    assert _post(
        client,
        "/api/user/profile/update",
        {"user_id": uid, "update_data": {"username": "HankFinal"}},
    ).status_code == 200
    _post(client, "/api/user/logout")
    assert _post(client, "/api/user/login", {"user_id": uid}).status_code == 200

    profile, _ = _profile(client, uid)
    assert profile.get("username") == "HankFinal"
    with _app.app_context():
        assert UserAccount.query.filter_by(user_id=uid).count() == 1
        assert UserProfile.query.filter_by(user_id=uid).count() == 1
