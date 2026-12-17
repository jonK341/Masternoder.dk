"""Sell-API hit counters and jsonl logs."""
import json
import os

import pytest


@pytest.fixture()
def hit_dir(tmp_path, monkeypatch):
    import backend.services.shop_api_hit_service as hits

    log_dir = tmp_path / "shop_api_sells"
    monkeypatch.setattr(hits, "_LOG_DIR", str(log_dir))
    monkeypatch.setattr(hits, "_HITS_PATH", str(log_dir / "hits.jsonl"))
    monkeypatch.setattr(hits, "_COUNTERS_PATH", str(log_dir / "counters.json"))
    return log_dir


def test_record_hit_writes_jsonl_and_counters(hit_dir):
    from backend.services.shop_api_hit_service import get_hit_stats, record_hit

    record_hit(
        "/api/shop/api-offers",
        method="GET",
        status=200,
        success=True,
        meta={"count": 3},
    )
    record_hit(
        "/api/shop/api-purchase",
        method="POST",
        status=400,
        success=False,
        user_id="buyer-1",
        item_id="sku-a",
        payment_method="coins",
    )

    hits_path = hit_dir / "hits.jsonl"
    assert hits_path.is_file()
    lines = [json.loads(line) for line in hits_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(lines) == 2
    assert lines[0]["endpoint"] == "/api/shop/api-offers"
    assert lines[1]["success"] is False
    assert lines[1]["item_id"] == "sku-a"

    stats = get_hit_stats(tail=5)
    assert stats["success"] is True
    assert stats["endpoints"]["/api/shop/api-offers"]["hits"] == 1
    assert stats["endpoints"]["/api/shop/api-offers"]["ok"] == 1
    assert stats["endpoints"]["/api/shop/api-purchase"]["error"] == 1
    assert len(stats["recent"]) == 2


def test_shop_api_commerce_hits_route(tmp_path, monkeypatch):
    from flask import Flask
    import backend.services.shop_api_hit_service as hits
    from backend.routes.shop_routes import shop_bp

    log_dir = tmp_path / "shop_api_sells"
    monkeypatch.setattr(hits, "_LOG_DIR", str(log_dir))
    monkeypatch.setattr(hits, "_HITS_PATH", str(log_dir / "hits.jsonl"))
    monkeypatch.setattr(hits, "_COUNTERS_PATH", str(log_dir / "counters.json"))

    app = Flask(__name__)
    app.register_blueprint(shop_bp)
    with app.test_client() as client:
        client.get("/api/shop/api-offers?limit=2")
        stats = client.get("/api/shop/api-commerce/hits?tail=10")
    assert stats.status_code == 200
    body = stats.get_json()
    assert body["success"] is True
    assert body["endpoints"]["/api/shop/api-offers"]["hits"] >= 1
    assert body["recent"]


def test_manifest_lists_hits_endpoint():
    from backend.services.shop_api_commerce_service import api_commerce_manifest

    m = api_commerce_manifest()
    assert m["hits"] == "GET /api/shop/api-commerce/hits"
    assert any("shop_api_sells" in note for note in m["notes"])
