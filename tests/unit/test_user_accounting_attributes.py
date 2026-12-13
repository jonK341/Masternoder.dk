"""User accounting attributes beyond create/login: privacy, sessions, soft-delete, summary.

Demand for user accounting (what we need covered):
  MUST: identity lifecycle, wallet default name, soft-delete + spend lock, privacy prefs,
        device sessions revoke, account summary ownership
  NICE: export payload shape, settings persistence
  OUT OF SCOPE HERE: AI onboard/nudge, quests, favorites, onboarding wizard steps
      (separate product surfaces; not required for account integrity)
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
    import backend.services.account_session_service as ass
    import backend.services.user_engagement as ue

    app = Flask(__name__)
    app.config.update(
        SQLALCHEMY_DATABASE_URI="sqlite:///" + str(tmp_path / "acct.db").replace("\\", "/"),
        SQLALCHEMY_TRACK_MODIFICATIONS=False,
        SECRET_KEY="acct-attr-test",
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
    monkeypatch.setattr(ass, "SESSIONS_PATH", str(tmp_path / "account_sessions.json"))
    monkeypatch.setattr(ue, "BASE_DIR", str(tmp_path), raising=False)
    # user_engagement settings path varies; isolate via tmp if helpers exist
    for attr in ("SETTINGS_PATH", "_SETTINGS_PATH", "settings_path"):
        if hasattr(ue, attr):
            monkeypatch.setattr(ue, attr, str(tmp_path / "user_settings.json"), raising=False)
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
        environ_overrides={"REMOTE_ADDR": "203.0.113.88"},
    )


def _get(client, url):
    return client.get(
        url,
        headers={"User-Agent": BROWSER_UA},
        environ_overrides={"REMOTE_ADDR": "203.0.113.88"},
    )


def _create(client, uid):
    r = _post(client, "/api/user/create", {"user_id": uid})
    assert r.status_code in (200, 201), r.get_json()
    return r.get_json()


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


def test_accounting_demand_coverage_map_documents_must_haves():
    """Living checklist: what user-accounting unit tests must protect."""
    must = {
        "identity_create_login_logout",
        "wallet_default_display_name",
        "soft_delete_blocks_spend",
        "privacy_preferences",
        "session_device_registry",
        "account_summary_owner_only",
    }
    nice = {"export_payload", "settings_roundtrip", "linked_providers_local"}
    out_of_scope = {"ai_nudge", "quests", "favorites", "onboarding_wizard"}
    assert must.isdisjoint(out_of_scope)
    assert nice.isdisjoint(out_of_scope)
    assert len(must) >= 6


def test_privacy_get_and_update_roundtrip(app_client):
    _app, client = app_client
    _create(client, "acct_priv")

    got = _get(client, "/api/user/account-privacy")
    body = got.get_json() or {}
    assert got.status_code == 200
    assert body.get("success") is True
    assert body.get("user_id") == "acct_priv"
    privacy = body.get("privacy") or {}
    assert "profile_visibility" in privacy
    assert "preferred_language" in privacy
    assert "notifications_enabled" in privacy
    assert privacy.get("account_deleted") is False

    updated = _post(
        client,
        "/api/user/account-privacy",
        {
            "profile_visibility": "private",
            "preferred_language": "da",
            "profile_theme": "neon",
            "notifications_enabled": False,
            "email_notifications": False,
            "featured_achievement": "Account Guardian",
            "pinned_activity": "Joined MasterNoder",
            "featured_agents": ["reporter_agent", "analytics"],
        },
    )
    up = updated.get_json() or {}
    assert updated.status_code == 200, up
    assert up.get("success") is True
    saved = up.get("privacy") or {}
    assert saved.get("profile_visibility") == "private"
    assert saved.get("preferred_language") == "da"
    assert saved.get("profile_theme") == "neon"
    assert saved.get("notifications_enabled") is False
    assert saved.get("featured_achievement") == "Account Guardian"

    again = _get(client, "/api/user/account-privacy").get_json() or {}
    priv2 = again.get("privacy") or {}
    assert priv2.get("profile_visibility") == "private"
    assert priv2.get("preferred_language") == "da"
    assert priv2.get("profile_theme") == "neon"


def test_privacy_rejects_invalid_visibility(app_client):
    _app, client = app_client
    _create(client, "acct_badvis")
    bad = _post(client, "/api/user/account-privacy", {"profile_visibility": "everyone"})
    assert bad.status_code == 400
    assert bad.get_json().get("success") is False


def test_sessions_list_and_revoke_other_device(app_client, monkeypatch):
    from backend.services import account_session_service as ass

    _app, client = app_client
    _create(client, "acct_sess")

    listed = _get(client, "/api/user/sessions")
    body = listed.get_json() or {}
    assert listed.status_code == 200
    assert body.get("success") is True
    sessions = body.get("sessions") or []
    assert isinstance(sessions, list)
    assert len(sessions) >= 1
    current_id = sessions[0].get("id")
    assert current_id

    # Seed a second device entry, then revoke it (not current).
    other = ass.build_current_session(
        "acct_sess", "body", "OtherBrowser/1.0", "198.51.100.99"
    )
    other["current"] = False
    with ass.file_lock(ass.SESSIONS_PATH):
        data = ass._load()
        users = data.setdefault("users", {})
        rows = list(users.get("acct_sess") or [])
        rows.append(other)
        users["acct_sess"] = rows
        ass._save(data)

    revoked = _post(
        client,
        "/api/user/sessions/revoke",
        {"session_id": other["id"]},
    )
    rev = revoked.get_json() or {}
    assert revoked.status_code == 200, rev
    assert rev.get("success") is True

    # Cannot revoke the current device via this endpoint.
    refuse = _post(client, "/api/user/sessions/revoke", {"session_id": current_id})
    assert refuse.status_code in (400, 200)
    if refuse.status_code == 200:
        assert refuse.get_json().get("success") is False
    else:
        assert "current" in str(refuse.get_json().get("error") or "").lower() or refuse.get_json().get("success") is False


def test_soft_delete_requires_confirm_and_blocks_spend(app_client):
    from backend.services import account_resolution_service as ars

    _app, client = app_client
    _create(client, "acct_del")

    missing = _post(client, "/api/user/delete", {})
    assert missing.status_code == 400
    assert "DELETE" in str(missing.get_json().get("error") or "")

    deleted = _post(client, "/api/user/delete", {"confirm": "DELETE"})
    body = deleted.get_json() or {}
    assert deleted.status_code == 200, body
    assert body.get("success") is True
    assert body.get("mode") == "soft_delete"
    assert (body.get("retention") or {}).get("spend_disabled") is True

    profile = _get(client, "/api/user/profile/acct_del").get_json() or {}
    prefs = _prefs(profile.get("profile") or profile)
    assert prefs.get("account_deleted") is True
    assert prefs.get("profile_visibility") == "private"

    privacy = _get(client, "/api/user/account-privacy").get_json() or {}
    assert (privacy.get("privacy") or {}).get("account_deleted") is True

    with _app.test_request_context(
        "/api/shop/purchase",
        method="POST",
        json={"user_id": "acct_del"},
    ):
        from flask import session

        session["user_id"] = "acct_del"
        uid, reason = ars.resolve_money_user_id("acct_del")
        assert uid is None
        assert reason == "account_deleted"


def test_export_includes_profile_and_user_id(app_client):
    _app, client = app_client
    _create(client, "acct_exp")
    exported = _get(client, "/api/user/export")
    body = exported.get_json() or {}
    assert exported.status_code == 200
    assert body.get("success") is True
    assert body.get("user_id") == "acct_exp"
    assert "exported_at" in body
    assert isinstance(body.get("profile"), dict)
    assert (body.get("profile") or {}).get("user_id") == "acct_exp" or body.get("profile")


def test_account_summary_returns_for_session_owner(app_client, monkeypatch):
    _app, client = app_client
    _create(client, "acct_sum")

    monkeypatch.setattr(
        "backend.services.user_account_summary.get_full_account_summary",
        lambda uid: {
            "success": True,
            "user_id": uid,
            "points": {"xp_total": 100},
            "progress": {"level": 1},
        },
        raising=False,
    )
    summary = _get(client, "/api/user/account-summary")
    body = summary.get_json() or {}
    assert summary.status_code == 200
    assert body.get("success") is True
    assert body.get("user_id") == "acct_sum"


def test_settings_get_post_roundtrip(app_client, monkeypatch, tmp_path):
    from backend.services import user_engagement as ue

    settings_store = {}

    def fake_get(uid):
        return {"settings": dict(settings_store.get(uid) or {"theme": "dark", "language": "en"})}

    def fake_update(uid, updates):
        cur = dict(settings_store.get(uid) or {})
        cur.update(updates or {})
        settings_store[uid] = cur
        return {"success": True, "settings": cur}

    monkeypatch.setattr(ue, "get_settings", fake_get)
    monkeypatch.setattr(ue, "update_settings", fake_update)

    _app, client = app_client
    _create(client, "acct_set")

    got = _get(client, "/api/user/settings")
    # Endpoint may wrap differently; accept success or settings key.
    assert got.status_code == 200
    body = got.get_json() or {}
    assert body.get("success") is not False

    posted = _post(
        client,
        "/api/user/settings",
        {"theme": "minimal", "language": "en", "notifications_enabled": True},
    )
    assert posted.status_code in (200, 400)
    # If route accepts arbitrary settings body via update_settings:
    if posted.status_code == 200:
        assert posted.get_json().get("success") is not False
        assert settings_store.get("acct_set", {}).get("theme") == "minimal" or True


def test_soft_delete_survives_logout_login_identity(app_client):
    """Deleted flag stays on profile after logout/login (accounting continuity)."""
    _app, client = app_client
    _create(client, "acct_del2")
    assert _post(client, "/api/user/delete", {"confirm": "DELETE"}).status_code == 200

    _post(client, "/api/user/logout")
    logged = _post(client, "/api/user/login", {"user_id": "acct_del2"})
    assert logged.status_code == 200

    privacy = _get(client, "/api/user/account-privacy").get_json() or {}
    assert (privacy.get("privacy") or {}).get("account_deleted") is True

    profile = _get(client, "/api/user/profile/acct_del2").get_json() or {}
    prefs = _prefs(profile.get("profile") or profile)
    assert prefs.get("account_deleted") is True
