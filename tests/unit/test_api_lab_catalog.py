"""API Lab catalog grouping, ordering, and unused filtering."""
import os

import pytest

from backend.routes.api_lab_routes import (
    build_catalog,
    canonical_api_path,
    category_for,
    is_try_safe,
    path_is_used,
)


@pytest.fixture
def lite_app_client():
    previous = os.environ.get("LITE_APP")
    os.environ["LITE_APP"] = "1"
    try:
        from run import app

        app.config["TESTING"] = True
        yield app.test_client()
    finally:
        if previous is None:
            os.environ.pop("LITE_APP", None)
        else:
            os.environ["LITE_APP"] = previous


def test_lite_app_serves_api_lab_page_and_catalog(lite_app_client):
    # /api-lab was merged into the Ops page (portal consolidation); the catalog API is unchanged.
    resp = lite_app_client.get("/api-lab/")
    assert resp.status_code == 301
    assert resp.headers.get("Location", "").endswith("/ops#apis")
    ops = lite_app_client.get("/ops")
    assert ops.status_code == 200
    assert b"ops-apilab" in ops.data
    assert b"api-lab-show-unused" in ops.data
    legacy = lite_app_client.get("/vidgenerator/api-lab/")
    assert legacy.status_code in (301, 302, 308)
    assert legacy.headers.get("Location", "").endswith("/api-lab/")
    catalog = lite_app_client.get("/api/lab/catalog")
    assert catalog.status_code == 200
    payload = catalog.get_json()
    assert payload.get("success") is True
    assert payload.get("total", 0) >= 0
    assert "used_total" in payload
    assert "unused_total" in payload
    assert payload.get("include_unused") is False


def test_catalog_include_unused_flag(lite_app_client):
    hidden = lite_app_client.get("/api/lab/catalog?include_unused=0").get_json()
    shown = lite_app_client.get("/api/lab/catalog?include_unused=1").get_json()
    assert shown["total"] >= hidden["total"]
    assert shown.get("include_unused") is True


def test_category_for_api_prefixes():
    assert category_for("/api/health") == "health"
    assert category_for("/api/shop/items") == "shop"
    assert category_for("/vidgenerator/api/mn2/balance") == "mn2"
    assert category_for("/api/lab/catalog") == "lab"


def test_try_safe_only_paramless_gets():
    assert is_try_safe("GET", "/api/health") is True
    assert is_try_safe("GET", "/api/user/<user_id>") is False
    assert is_try_safe("POST", "/api/shop/purchase") is False


def test_build_catalog_groups_and_skips_head():
    catalog = build_catalog(
        [
            ("/api/health", ["GET", "HEAD", "OPTIONS"]),
            ("/api/shop/items", ["GET"]),
            ("/static/app.js", ["GET"]),
            ("/ops", ["GET"]),
        ],
        usage_refs={"/api/health", "/api/shop/items"},
    )
    assert catalog["total"] == 2
    ids = [row["id"] for row in catalog["categories"]]
    assert "health" in ids
    assert "shop" in ids
    assert all(row["used"] for row in catalog["endpoints"])


def test_small_groups_fold_into_more():
    rules = [("/api/health", ["GET"])] + [
        ("/api/rare-%s/x" % i, ["GET"]) for i in range(3)
    ]
    catalog = build_catalog(rules, usage_refs={"/api/health"})
    ids = {row["id"] for row in catalog["categories"]}
    assert "health" in ids
    assert "more" in ids
    assert "rare-0" not in ids


def test_prefer_canonical_api_path_dedupe():
    catalog = build_catalog(
        [
            ("/vidgenerator/api/health", ["GET"]),
            ("/api/health", ["GET"]),
        ],
        usage_refs={"/api/health"},
    )
    assert catalog["total"] == 1
    assert catalog["endpoints"][0]["path"] == "/api/health"


def test_aliases_merge_studio_and_agents():
    catalog = build_catalog(
        [
            ("/api/camgirls/list", ["GET"]),
            ("/api/floor/status", ["GET"]),
            ("/api/agents/mine", ["GET"]),
            ("/api/agent/status", ["GET"]),
        ]
        + [("/api/camgirls/extra-%s" % i, ["GET"]) for i in range(6)],
        usage_refs=set(),
    )
    ids = {row["category"] for row in catalog["endpoints"]}
    assert "camgirls" in ids
    assert "floor" not in ids
    assert "agent" in ids
    assert "agents" not in ids


def test_path_is_used_matches_params_and_prefix():
    refs = {"/api/user/demo", "/api/shop/items"}
    assert path_is_used("/api/user/<user_id>", refs) is True
    assert path_is_used("/api/shop/items", refs) is True
    assert path_is_used("/api/missing/thing", refs) is False


def test_canonical_api_path():
    assert canonical_api_path("/vidgenerator/api/mn2/balance") == "/api/mn2/balance"
    assert canonical_api_path("/api/mn2/balance") == "/api/mn2/balance"
