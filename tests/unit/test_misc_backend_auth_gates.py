"""Auth gates added in the prod-split misc-backend PR."""
from __future__ import annotations

from flask import Flask


def _app():
    from backend.routes.all_page_routes import all_page_bp
    from backend.routes.gap_fix_routes import gap_fix_bp
    from backend.routes.system_logbook_routes import system_logbook_bp

    app = Flask(__name__)
    app.secret_key = "test"
    app.register_blueprint(gap_fix_bp)
    app.register_blueprint(system_logbook_bp)
    app.register_blueprint(all_page_bp)
    return app


def test_reward_claims_need_session():
    client = _app().test_client()
    for path in ("/api/game/crypto/level-rewards/claim", "/api/trophies/level/collect"):
        r = client.post(path, json={"user_id": "someone_else", "level": 1})
        assert r.status_code == 401, path


def test_reward_claim_rejects_other_user_id():
    client = _app().test_client()
    with client.session_transaction() as s:
        s["user_id"] = "alice"
    r = client.post("/api/trophies/level/collect", json={"user_id": "bob"})
    assert r.status_code == 403
    assert r.get_json()["code"] == "USER_MISMATCH"


def test_system_log_check_fails_closed_in_production(monkeypatch):
    monkeypatch.delenv("MN2_OPS_SECRET", raising=False)
    monkeypatch.delenv("MN2_SCAN_SECRET", raising=False)
    monkeypatch.setenv("PRODUCTION", "true")
    assert _app().test_client().get("/api/system/open-items").status_code == 403


def test_system_log_check_needs_matching_header(monkeypatch):
    monkeypatch.setenv("MN2_OPS_SECRET", "s3cret-value")
    client = _app().test_client()
    assert client.get("/api/system/open-items?token=s3cret-value").status_code == 403
    assert client.get("/api/system/open-items", headers={"X-Ops-Token": "wrong"}).status_code == 403


def test_seo_ping_is_post_and_ops_only(monkeypatch):
    monkeypatch.delenv("MN2_OPS_SECRET", raising=False)
    monkeypatch.setenv("FLASK_ENV", "production")
    client = _app().test_client()
    assert client.get("/api/seo/ping-sitemap").status_code == 405
    assert client.post("/api/seo/ping-sitemap").status_code == 403
