from backend.services import ops_auth


def _clear(monkeypatch):
    for name in ("PRODUCTION", "FLASK_ENV", "T_OPS_SECRET"):
        monkeypatch.delenv(name, raising=False)


def test_no_secret_allowed_only_outside_production(monkeypatch):
    _clear(monkeypatch)
    assert ops_auth.secret_ok([None], ["T_OPS_SECRET"]) is True
    monkeypatch.setenv("PRODUCTION", "true")
    assert ops_auth.secret_ok(["anything"], ["T_OPS_SECRET"]) is False
    monkeypatch.delenv("PRODUCTION")
    monkeypatch.setenv("FLASK_ENV", "production")
    assert ops_auth.secret_ok(["anything"], ["T_OPS_SECRET"]) is False


def test_secret_must_match(monkeypatch):
    _clear(monkeypatch)
    monkeypatch.setenv("T_OPS_SECRET", "s3cret")
    assert ops_auth.secret_ok([None, ""], ["T_OPS_SECRET"]) is False
    assert ops_auth.secret_ok(["wrong"], ["T_OPS_SECRET"]) is False
    assert ops_auth.secret_ok([None, "s3cret"], ["T_OPS_SECRET"]) is True
    monkeypatch.setenv("PRODUCTION", "true")
    assert ops_auth.secret_ok(["s3cret"], ["T_OPS_SECRET"]) is True


def test_mn2_ops_route_fails_closed_in_production(monkeypatch):
    from flask import Flask
    from backend.routes.mn2_routes import mn2_bp

    _clear(monkeypatch)
    for name in ("MN2_OPS_SECRET", "MN2_SCAN_SECRET"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("PRODUCTION", "true")
    app = Flask(__name__)
    app.register_blueprint(mn2_bp)
    client = app.test_client()
    assert client.get("/api/mn2/ops/verified-users").status_code == 403
    assert client.post("/api/mn2/scan-deposits").status_code in (401, 403)
    monkeypatch.setenv("MN2_OPS_SECRET", "abc")
    assert client.get("/api/mn2/ops/verified-users", headers={"X-Ops-Token": "nope"}).status_code == 403
