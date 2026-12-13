"""API Monitor endpoint categorization (no full-app boot)."""

from backend.routes.api_monitor_routes import _annotate_endpoint, _categories_for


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
