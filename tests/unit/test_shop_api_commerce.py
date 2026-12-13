"""API-first shop commerce: ranked offers, batch helpers, agent tick volume."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_rank_api_sell_offers_prefers_impulse_skus():
    from backend.services.shop_api_commerce_service import rank_api_sell_offers

    items = [
        {"id": "cheap", "name": "Cheap", "category": "boosts", "price": 10, "description": "A"},
        {"id": "mid", "name": "Mid", "category": "boosts", "price": 50, "description": "B"},
        {"id": "pricey", "name": "Pricey", "category": "premium", "price": 500, "description": "C"},
        {"id": "external", "name": "Ext", "category": "other", "price": 5, "delivery": "external_checkout"},
        {"id": "dict_price", "name": "Pts", "category": "other", "price": {"xp": 10}},
    ]
    offers = rank_api_sell_offers(items, limit=10)
    ids = [o["id"] for o in offers]
    assert "external" not in ids
    assert "dict_price" not in ids
    assert ids[0] in ("cheap", "mid")
    assert offers[0]["buy"]["coins"]["path"] == "/api/shop-v3/purchase"
    assert offers[0]["buy"]["agent_mn2"]["path"] == "/api/agent/shop/execute-mn2-purchase"
    assert offers[0]["price_usd"] >= 0.99


def test_api_commerce_manifest_lists_high_volume_endpoints():
    from backend.services.shop_api_commerce_service import api_commerce_manifest

    m = api_commerce_manifest()
    assert m["offers"] == "GET /api/shop/api-offers"
    assert m["batch"] == "POST /api/shop/api-purchase/batch"
    assert m["agent_tick"] == "POST /api/agent/shop/tick"


def test_agent_shop_tick_defaults_are_high_volume():
    import inspect
    from backend.services.agent_shop_tick_service import run_agent_shop_tick

    sig = inspect.signature(run_agent_shop_tick)
    assert sig.parameters["max_purchases"].default >= 24
    assert sig.parameters["max_coins"].default >= 80
    assert sig.parameters["purchases_per_user"].default >= 3


def test_agent_shop_tick_dry_run_rotates_catalog(monkeypatch):
    from backend.services import agent_shop_tick_service as tick

    monkeypatch.setattr(
        tick,
        "_cheap_coin_items",
        lambda max_coins=80, limit=40: [
            {"id": "a", "name": "A", "price": 5},
            {"id": "b", "name": "B", "price": 8},
            {"id": "c", "name": "C", "price": 12},
        ],
    )
    monkeypatch.setattr(
        tick,
        "_bound_agent_users",
        lambda: [
            {"user_id": "u1", "agent_id": "agent_a"},
            {"user_id": "u2", "agent_id": "agent_b"},
        ],
    )
    out = tick.run_agent_shop_tick(max_purchases=5, purchases_per_user=3, dry_run=True)
    assert out["success"] is True
    assert out["purchases"] == 5
    assert len(out["results"]) == 5
    assert {r["item_id"] for r in out["results"]} == {"a", "b", "c"}


def test_batch_purchase_caps_lines(monkeypatch):
    from backend.services import shop_api_commerce_service as svc

    calls = []

    def fake_line(**kwargs):
        calls.append(kwargs)
        return {"success": True, "item_id": kwargs["item_id"]}, 200

    monkeypatch.setattr(svc, "execute_api_purchase_line", fake_line)
    lines = [{"item_id": f"i{i}", "quantity": 1} for i in range(40)]
    out = svc.execute_api_purchase_batch(user_id="buyer1", lines=lines, max_lines=25)
    assert out["purchased"] == 25
    assert out["failed"] == 0
    assert len(calls) == 25


def test_shop_v2_promotes_api_sells_ui():
    html = (ROOT / "shop" / "index.html").read_text(encoding="utf-8")
    js = (ROOT / "static" / "js" / "shop-v2.js").read_text(encoding="utf-8")
    assert 'data-tab="api"' in html
    assert "shop2-api-offers" in html
    assert "/api/shop/api-offers" in js
    assert "/api/shop/api-purchase" in js
    assert "api_coins" in js


def test_agent_shop_routes_expose_tick_and_batch():
    src = (ROOT / "backend" / "routes" / "agent_shop_crypto_routes.py").read_text(encoding="utf-8")
    assert '/api/agent/shop/tick' in src
    assert '/api/agent/shop/batch-purchase' in src
    assert '/api/agent/shop/offers' in src


def test_shop_routes_expose_api_commerce_endpoints():
    src = (ROOT / "backend" / "routes" / "shop_routes.py").read_text(encoding="utf-8")
    assert '/api/shop/api-offers' in src
    assert '/api/shop/api-purchase/batch' in src
    assert "api_sells_enabled" in src
