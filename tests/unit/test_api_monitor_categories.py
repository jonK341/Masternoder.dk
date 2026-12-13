"""API Monitor categorization, unit-test runner, and create-user helpers."""

import pytest
from flask import Flask

from backend.routes.api_monitor_routes import (
    MONITOR_UNIT_TEST_MODULES,
    _annotate_endpoint,
    _categories_for,
    _parse_pytest_counts,
    _resolve_unit_paths,
    api_monitor_bp,
    create_monitor_test_user,
    run_monitor_unit_tests,
)


def test_annotate_endpoint_adds_category_fields():
    ep = _annotate_endpoint("/api/shop/items", ["GET"], True)
    assert ep["path"] == "/api/shop/items"
    assert ep["category"] == "shop"
    assert ep["category_label"]
    assert ep["probe"] is True
    assert ep["methods"] == ["GET"]


def test_annotate_endpoint_health_and_mn2():
    health = _annotate_endpoint("/api/health", ["GET"], True)
    assert health["category"] == "health"
    mn2 = _annotate_endpoint("/api/mn2/balance", ["GET"], True)
    assert mn2["category"] == "mn2"


def test_categories_for_counts_and_sorts():
    endpoints = [
        _annotate_endpoint("/api/shop/items", ["GET"], True),
        _annotate_endpoint("/api/shop/currency", ["GET"], True),
        _annotate_endpoint("/api/health", ["GET"], True),
    ]
    cats = _categories_for(endpoints)
    assert cats[0]["id"] == "shop"
    assert cats[0]["count"] == 2
    ids = [c["id"] for c in cats]
    assert "health" in ids
    assert all("label" in c and "count" in c for c in cats)


def test_monitor_unit_modules_include_user_create_suite():
    ids = {m["id"] for m in MONITOR_UNIT_TEST_MODULES}
    assert "user_create_login" in ids
    assert "user_accounting" in ids
    assert "api_monitor_categories" in ids
    assert "website_benchmarks" in ids
    selected, paths = _resolve_unit_paths(["user_create_login", "api_monitor_categories"])
    assert {m["id"] for m in selected} == {"user_create_login", "api_monitor_categories"}
    assert len(paths) == 2


def test_monitor_benchmarks_describe(monitor_client):
    resp = monitor_client.get("/api/monitor/benchmarks")
    assert resp.status_code == 200
    data = resp.get_json()
    assert data.get("success") is True
    assert data.get("run") is False
    assert data.get("standards_version")
    assert data.get("sources")
    assert data.get("unit_tests")
    assert data["weights"].get("unit_tests", 0) > 0


def test_monitor_benchmarks_html_fixture(monitor_client):
    html = """<!DOCTYPE html><html lang="en"><head>
      <meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
      <title>Fixture story for news benchmarks</title>
      <meta name="description" content="A long enough description for the SEO length band used by Lighthouse-style checks.">
      <link rel="canonical" href="https://masternoder.dk/news/fixture">
      <meta property="og:title" content="Fixture story for news benchmarks">
      <meta property="og:description" content="A long enough description for the SEO length band used by Lighthouse-style checks.">
      <meta property="og:image" content="https://masternoder.dk/static/img/x.png">
      <meta property="og:type" content="article">
      <meta property="article:published_time" content="2026-03-22T09:00:00Z">
      <meta name="author" content="QA">
      <script type="application/ld+json">{"@context":"https://schema.org","@type":"NewsArticle","headline":"Fixture story for news benchmarks","datePublished":"2026-03-22T09:00:00Z","author":{"@type":"Person","name":"QA"}}</script>
    </head><body><main><h1>Fixture story for news benchmarks</h1></main></body></html>"""
    resp = monitor_client.post(
        "/api/monitor/benchmarks",
        json={
            "html": html,
            "url": "https://masternoder.dk/news/fixture",
            "lab_metrics": {"lcp_ms": 1600, "inp_ms": 100, "cls": 0.02, "ttfb_ms": 180},
        },
    )
    assert resp.status_code == 200
    data = resp.get_json()
    assert data.get("run") is True
    assert data.get("mode") == "html_fixture"
    assert data.get("overall_score", 0) >= 85
    assert data.get("news_ready_pages") == 1


def test_parse_pytest_counts_summary_line():
    out = "==== 5 passed, 1 failed, 2 skipped in 1.2s ===="
    counts = _parse_pytest_counts(out)
    assert counts["passed"] == 5
    assert counts["failed"] == 1
    assert counts["skipped"] == 2


def test_run_monitor_unit_tests_uses_allowlist(monkeypatch):
    calls = {}

    class FakeCompleted:
        returncode = 0
        stdout = "3 passed in 0.1s\n"
        stderr = ""

    def fake_run(cmd, **kwargs):
        calls["cmd"] = cmd
        calls["cwd"] = kwargs.get("cwd")
        return FakeCompleted()

    monkeypatch.setattr(
        "backend.routes.api_monitor_routes.subprocess.run",
        fake_run,
    )
    result = run_monitor_unit_tests(["api_monitor_categories"])
    assert result["success"] is True
    assert result["passed"] == 3
    assert result["failed"] == 0
    assert "pytest" in " ".join(calls["cmd"])
    assert any("test_api_monitor_categories.py" in str(p) for p in calls["cmd"])


@pytest.fixture
def monitor_client(monkeypatch):
    for name in ("PRODUCTION", "FLASK_ENV", "MN2_OPS_SECRET", "MN2_SCAN_SECRET", "T_OPS_SECRET"):
        monkeypatch.delenv(name, raising=False)
    app = Flask(__name__)
    app.config["TESTING"] = True
    app.register_blueprint(api_monitor_bp)
    return app.test_client()


def test_monitor_unit_tests_list(monitor_client):
    resp = monitor_client.get("/api/monitor/unit-tests")
    assert resp.status_code == 200
    data = resp.get_json()
    assert data.get("success") is True
    assert data.get("run") is False
    assert any(m["id"] == "user_create_login" for m in data.get("modules") or [])
    assert data.get("create_user") == "/api/monitor/create-user"


def test_monitor_unit_tests_run_endpoint(monitor_client, monkeypatch):
    monkeypatch.setattr(
        "backend.routes.api_monitor_routes.run_monitor_unit_tests",
        lambda module_ids=None, timeout_sec=180: {
            "success": True,
            "run": True,
            "passed": 2,
            "failed": 0,
            "skipped": 0,
            "modules": [{"id": "api_monitor_categories"}],
            "output": "2 passed",
        },
    )
    resp = monitor_client.post(
        "/api/monitor/unit-tests",
        json={"modules": ["api_monitor_categories"]},
    )
    assert resp.status_code == 200
    data = resp.get_json()
    assert data.get("run") is True
    assert data.get("passed") == 2


def test_monitor_unit_tests_forbidden_in_production(monitor_client, monkeypatch):
    monkeypatch.setenv("PRODUCTION", "true")
    resp = monitor_client.post(
        "/api/monitor/unit-tests",
        json={"modules": ["api_monitor_categories"]},
    )
    assert resp.status_code == 403
    assert resp.get_json().get("code") == "ops_forbidden"


class _FakeOnboarding:
    def create_new_user(self, request_data, user_id=None):
        uname = ((request_data or {}).get("preferences") or {}).get("username")
        return {
            "success": True,
            "user_id": user_id,
            "profile": {"username": uname, "user_id": user_id},
        }


def test_create_monitor_test_user_via_onboarding(monkeypatch):
    import types
    import sys

    fake_mod = types.ModuleType("backend.services.user_onboarding")
    fake_mod.user_onboarding = _FakeOnboarding()
    monkeypatch.setitem(sys.modules, "backend.services.user_onboarding", fake_mod)

    fake_db = types.ModuleType("backend.services.user_db_service")
    fake_db.ensure_user_account = lambda *a, **k: {"success": True, "created": True}
    fake_db.ensure_user_profile = lambda *a, **k: {"success": True}
    monkeypatch.setitem(sys.modules, "backend.services.user_db_service", fake_db)

    result = create_monitor_test_user(
        user_id="mon_test_alice",
        username="AliceMonitor",
        ip_address="198.51.100.40",
    )
    assert result.get("success") is True
    assert result.get("user_id") == "mon_test_alice"
    assert result.get("username") == "AliceMonitor"
    assert result.get("created") is True


def test_monitor_create_user_endpoint(monitor_client, monkeypatch):
    monkeypatch.setattr(
        "backend.routes.api_monitor_routes.create_monitor_test_user",
        lambda **kwargs: {
            "success": True,
            "created": True,
            "user_id": kwargs.get("user_id") or "mon_test_bob",
            "username": kwargs.get("username") or "BobMonitor",
            "display_name": kwargs.get("username") or "BobMonitor",
            "source": "api_monitor",
        },
    )
    resp = monitor_client.post(
        "/api/monitor/create-user",
        json={"user_id": "mon_test_bob", "username": "BobMonitor"},
    )
    assert resp.status_code == 201
    data = resp.get_json()
    assert data.get("success") is True
    assert data.get("user_id") == "mon_test_bob"
    assert data.get("username") == "BobMonitor"


def test_monitor_create_user_forbidden_in_production(monitor_client, monkeypatch):
    monkeypatch.setenv("PRODUCTION", "true")
    resp = monitor_client.post(
        "/api/monitor/create-user",
        json={"user_id": "mon_test_blocked", "username": "Nope"},
    )
    assert resp.status_code == 403
    assert resp.get_json().get("code") == "ops_forbidden"
