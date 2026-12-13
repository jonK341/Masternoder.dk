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
    assert offers[0]["buy"]["coins"]["path"] == "/api/shop/api-purchase"
    assert offers[0]["buy"]["coins"]["body"]["payment_method"] == "coins"
    assert offers[0]["buy"]["mn2"]["path"] == "/api/shop/api-purchase"
    assert offers[0]["buy"]["mn2"]["body"]["payment_method"] == "mn2"
    assert offers[0]["buy"]["batch"]["path"] == "/api/shop/api-purchase/batch"
    assert offers[0]["buy"]["batch"]["max_lines"] == 25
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


def _commerce_env(monkeypatch, *, coins=1000):
    """Patch the coin purchase line dependencies; returns (svc, mock_points, loyalty_calls)."""
    from unittest.mock import MagicMock

    from backend.routes import shop_routes
    from backend.services import shop_api_commerce_service as svc

    items = [
        {"id": "a", "name": "A", "price": 10},
        {"id": "b", "name": "B", "price": 20},
        {"id": "pts", "name": "Pts", "price": {"xp": 10}},
    ]
    monkeypatch.setattr(shop_routes, "_get_shop_items", lambda: items)
    monkeypatch.setattr(shop_routes, "_apply_shop_item_effects", lambda *a, **k: None)
    points = MagicMock()
    points.get_all_points.return_value = {"success": True, "points": {"coins": coins}}
    points.add_points.return_value = {"success": True}
    monkeypatch.setattr(svc, "unified_points_db", points)
    monkeypatch.setattr(svc, "fulfill_shop_purchase", lambda **k: 77)
    loyalty_calls = []

    def fake_loyalty(uid, spent):
        loyalty_calls.append((uid, spent))
        return {"earned": 3}

    monkeypatch.setattr(svc, "accrue_purchase_loyalty", fake_loyalty)
    return svc, points, loyalty_calls


def test_batch_unknown_item_fails_alone_and_lines_cannot_switch_rail(monkeypatch):
    svc, points, _ = _commerce_env(monkeypatch)
    mn2_calls = []
    monkeypatch.setattr(svc, "purchase_with_mn2_balance", lambda *a, **k: mn2_calls.append(a) or ({"success": True}, 200))
    lines = [
        {"item_id": "a", "quantity": 1},
        {"item_id": "does-not-exist", "quantity": 1},
        {"item_id": "b", "quantity": 2, "payment_method": "mn2"},  # must be ignored: request rail is coins
    ]
    out = svc.execute_api_purchase_batch(user_id="buyer", lines=lines, payment_method="coins")
    assert out["purchased"] == 2
    assert out["failed"] == 1
    assert out["results"][1]["code"] == "not_found"
    assert all(r.get("payment_method") == "coins" for r in out["results"] if r.get("success"))
    assert mn2_calls == []


def test_batch_line_cannot_downgrade_agent_rail(monkeypatch):
    svc, _, _ = _commerce_env(monkeypatch)
    seen = []

    def fake_mn2(uid, iid, qty, agent_id=None):
        seen.append((uid, iid, agent_id))
        return {"success": True}, 200

    monkeypatch.setattr(svc, "purchase_with_mn2_balance", fake_mn2)
    out = svc.execute_api_purchase_batch(
        user_id="buyer",
        lines=[{"item_id": "a", "payment_method": "coins"}],
        payment_method="agent_mn2",
        agent_id="agent_x",
    )
    assert out["purchased"] == 1
    assert out["results"][0]["payment_method"] == "agent_mn2"
    assert seen == [("buyer", "a", "agent_x")]


def test_coin_line_returns_loyalty_earned(monkeypatch):
    svc, _, loyalty_calls = _commerce_env(monkeypatch)
    body, status = svc.execute_api_purchase_line(user_id="buyer", item_id="b", quantity=2)
    assert status == 200
    assert body["price_paid"] == 40
    assert body["loyalty_earned"] == 3
    assert loyalty_calls == [("buyer", 40)]


def test_unified_points_item_points_at_game_shop_purchase(monkeypatch):
    svc, _, _ = _commerce_env(monkeypatch)
    body, status = svc.execute_api_purchase_line(user_id="buyer", item_id="pts")
    assert status == 400
    assert body["code"] == "use_legacy_purchase"
    assert "/api/game/shop/purchase" in body["error"]


def _batch_client():
    from backend.routes.shop_routes import shop_bp
    from tests.unit.shop_session_helpers import login, make_shop_app

    client = make_shop_app(shop_bp).test_client()
    login(client, "buyer")
    return client


def test_session_batch_route_rejects_agent_mn2_rail(monkeypatch):
    svc, points, _ = _commerce_env(monkeypatch)
    client = _batch_client()
    r = client.post(
        "/api/shop/api-purchase/batch",
        json={"payment_method": "agent_mn2", "lines": [{"item_id": "a"}]},
    )
    assert r.status_code == 400
    points.add_points.assert_not_called()


def test_session_batch_route_buys_lines_with_per_line_results(monkeypatch):
    _commerce_env(monkeypatch)
    client = _batch_client()
    r = client.post(
        "/api/shop/api-purchase/batch",
        json={"lines": [{"item_id": "a"}, {"item_id": "nope"}, {"item_id": "b"}]},
    )
    body = r.get_json()
    assert r.status_code == 200
    assert body["purchased"] == 2 and body["failed"] == 1
    assert [row["success"] for row in body["results"]] == [True, False, True]


def test_manifest_notes_deprecated_alias_and_fixed_rail():
    from backend.services.shop_api_commerce_service import api_commerce_manifest

    notes = " ".join(api_commerce_manifest()["notes"])
    assert "/api/shop-v3/purchase is a deprecated alias" in notes
    assert "fixed per request" in notes


def test_shop_v2_api_tab_exposes_batch_buy_and_canonical_path():
    html = (ROOT / "shop" / "index.html").read_text(encoding="utf-8")
    js = (ROOT / "static" / "js" / "shop-v2.js").read_text(encoding="utf-8")
    assert 'id="shop2-api-batch"' in html
    assert 'id="shop2-api-batch-results"' in html
    assert "/api/shop/api-purchase/batch" in js
    assert "MAX_BATCH_LINES = 25" in js
    assert "data-api-select" in js
    # The copied curl uses the offer's own path (now /api/shop/api-purchase) and names the rail.
    assert "offer.buy.coins.path" in js
    assert "payment_method: 'coins'" in js
