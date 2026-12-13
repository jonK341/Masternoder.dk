"""Generator v2: session-only identity, owner-scoped jobs, limits, estimate, degraded mode."""
from __future__ import annotations

import pytest
from flask import Flask

import backend.services.generator_v2_service as svc
from backend.routes import generator_shared as gs
from backend.routes.generator_routes import generator_bp


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("GENERATOR_V2_INDEX", str(tmp_path / "jobs.jsonl"))
    monkeypatch.setattr(svc, "readiness", lambda: {
        "can_generate": True, "degraded": True, "llm_ok": False, "disk_ok": True, "ffmpeg_ok": True,
        "providers": [], "problems": [], "warnings": ["AI planning is not configured"]})
    started = []
    monkeypatch.setattr(gs, "start_video_generation", lambda j, c: started.append((j, c)))
    monkeypatch.setattr(gs, "start_ai_clips_generation", lambda j, c: started.append((j, c)))
    import backend.services.video_job_queue as q
    monkeypatch.setattr(q, "enqueue", lambda j, c, runner=None: (runner(j, c), {"queued": False})[1])
    import backend.services.generator_entitlement_service as ent
    monkeypatch.setattr(ent, "check_and_reserve", lambda *a, **k: {"success": True, "reservation_id": "gr_test"})
    app = Flask(__name__)
    app.secret_key = "t"
    app.register_blueprint(generator_bp)
    c = app.test_client()
    c.started = started
    return c


def _login(c, uid="alice"):
    with c.session_transaction() as s:
        s["user_id"] = uid


def test_config_and_estimate_are_public(client):
    r = client.get("/api/generator/v2/config")
    assert r.status_code == 200 and r.get_json()["version"] == 2
    assert r.get_json()["signed_in"] is False
    r = client.post("/api/generator/v2/estimate", json={"title": "x", "duration": 90})
    j = r.get_json()
    assert r.status_code == 200 and j["credits_required"] > 0 and j["degraded"] is True


def test_estimate_rejects_bad_input(client):
    r = client.post("/api/generator/v2/estimate", json={"mode": "nope", "title": "x"})
    assert r.status_code == 400 and r.get_json()["code"] == "INVALID_INPUT"


def test_create_requires_session(client):
    r = client.post("/api/generator/v2/jobs", json={"title": "x"})
    assert r.status_code == 401 and r.get_json()["code"] == "SESSION_REQUIRED"
    assert client.started == []


def test_create_user_mismatch_403(client):
    _login(client)
    r = client.post("/api/generator/v2/jobs", json={"title": "x", "user_id": "mallory"})
    assert r.status_code == 403 and r.get_json()["code"] == "USER_MISMATCH"


def test_create_and_owner_scope(client):
    _login(client, "alice")
    r = client.post("/api/generator/v2/jobs", json={"title": "Moon", "duration": 60})
    assert r.status_code == 202, r.get_json()
    jid = r.get_json()["job_id"]
    assert client.started and client.started[0][1]["user_id"] == "alice"
    assert client.get(f"/api/generator/v2/jobs/{jid}").status_code == 200
    assert [j["job_id"] for j in client.get("/api/generator/v2/jobs").get_json()["jobs"]] == [jid]
    _login(client, "bob")
    assert client.get(f"/api/generator/v2/jobs/{jid}").status_code == 404
    assert client.get("/api/generator/v2/jobs").get_json()["jobs"] == []
    assert client.post(f"/api/generator/v2/jobs/{jid}/diagnose", json={}).status_code == 404


def test_active_job_cap(client, monkeypatch):
    _login(client)
    monkeypatch.setattr(svc, "_status_of", lambda jid: "processing")
    codes = [client.post("/api/generator/v2/jobs", json={"title": f"t{i}"}).status_code for i in range(3)]
    assert codes[:2] == [202, 202] and codes[2] == 429


def test_unavailable_pipeline_503(client, monkeypatch):
    _login(client)
    monkeypatch.setattr(svc, "readiness", lambda: {"can_generate": False, "degraded": True, "problems": ["disk full"], "warnings": []})
    r = client.post("/api/generator/v2/jobs", json={"title": "x"})
    assert r.status_code == 503 and r.get_json()["code"] == "GENERATOR_UNAVAILABLE"


def test_generation_user_guard():
    app = Flask(__name__)
    app.secret_key = "t"
    with app.test_request_context("/x", method="POST", json={"user_id": "victim", "pay_with_mn2": True}):
        uid, err = gs.generation_user(__import__("flask").request, {"user_id": "victim", "pay_with_mn2": True})
        assert err and err[1] == 401
    with app.test_request_context("/x", method="POST", json={"user_id": "someone"}):
        uid, err = gs.generation_user(__import__("flask").request, {"user_id": "someone"})
        assert err is None and uid == "someone"


def test_list_scope_anonymous_denied():
    app = Flask(__name__)
    app.secret_key = "t"
    with app.test_request_context("/x?user_id=victim"):
        allowed, uid = gs.list_scope(__import__("flask").request)
        assert allowed is False


def test_template_ideas_never_empty():
    ideas = svc.template_ideas("space", 5)
    assert len(ideas) == 5 and all("space" in i for i in ideas)
