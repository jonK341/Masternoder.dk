"""Shop v2 shell, sales-copy seed quality, camgirls public feeds."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_camgirls_main_has_no_production_todo_list():
    html = (ROOT / "camgirls" / "index.html").read_text(encoding="utf-8")
    assert "cg-next-todos" not in html
    assert "cg-next-todo-block" not in html
    assert "Next todos" not in html
    assert "cg-news-feed" in html
    assert "intelligence-panels" in html


def test_shop_v2_shell_has_safer_checkout_hooks():
    html = (ROOT / "shop" / "index.html").read_text(encoding="utf-8")
    assert "shop-v2.css" in html
    assert "shop-v2.js" in html
    assert "shop2-confirm" in html
    assert "shop2-confirm-go" in html
    assert "shop2-news-feed" in html
    assert "intelligence-panels" in html
    js = (ROOT / "static" / "js" / "shop-v2.js").read_text(encoding="utf-8")
    assert "PASSWORD_VERIFICATION_REQUIRED" in js
    assert "verification_token" in js
    assert "/api/paypal/create-order" in js


def test_seed_shop_items_have_unique_long_sales_descriptions():
    # Import seed module directly without booting Flask app factories.
    import importlib.util

    path = ROOT / "backend" / "services" / "shop_catalog_seed.py"
    spec = importlib.util.spec_from_file_location("shop_catalog_seed_isolated", path)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    items = mod.build_seed_shop_items(include_dynamic_offers=False)
    assert len(items) >= 50
    descriptions = []
    for item in items:
        desc = (item.get("description") or "").strip()
        assert len(desc) >= 120, item.get("id")
        assert item.get("name", "").split(":")[0] in desc or item.get("name") in desc
        descriptions.append(desc)
    assert len(set(descriptions)) == len(descriptions)


def _shop_html() -> str:
    return (ROOT / "shop" / "index.html").read_text(encoding="utf-8")


def _shop_js() -> str:
    return (ROOT / "static" / "js" / "shop-v2.js").read_text(encoding="utf-8")


def test_shop_v2_has_deals_tab_panel_and_mounts():
    html = _shop_html()
    assert 'data-tab="deals"' in html
    assert 'data-panel="deals"' in html
    for mount in (
        "shop2-deals-vip",
        "shop2-deals-spin",
        "shop2-deals-loyalty",
        "shop2-deals-top25",
        "shop2-deals-battlepass",
        "shop2-deals-gift",
        "shop2-deals-boxes",
        "shop2-deals-flash",
        "shop2-deals-rtp",
    ):
        assert f'id="{mount}"' in html, mount
    assert "/api/shop/monetization/rtp-summary" in html


def test_shop_v2_deals_script_uses_every_monetization_route_and_deep_link():
    js = _shop_js()
    for route in (
        "/api/shop/monetization/overview",
        "/api/shop/battle-pass",
        "/api/shop/battle-pass/purchase",
        "/api/shop/spin-wheel/spin",
        "/api/shop/mystery-box/open",
        "/api/shop/vip/claim-daily",
        "/api/shop/loyalty/redeem",
        "/api/shop/top25/claim",
        "/api/shop/gift",
        "/api/shop/monetization/rtp-summary",
    ):
        assert route in js, route
    assert "'deals'" in js  # deep-link allowlist (?tab=deals)
    assert "vip-pass-monthly" in js


def test_shop_v2_deals_spends_are_confirmed_and_not_user_id_spoofable():
    js = _shop_js()
    # Paid spins send paid:true only through the confirm modal path.
    assert "paid: paid" in js
    assert "confirmDeal(" in js
    assert "guardSpend()" in js
    start = js.index("function onDealsClick")
    end = js.index("// Stall tab")
    deals_block = js[start:end]
    assert "user_id" not in deals_block  # spends bind to the session, never a client user_id


def test_shop_v2_stall_loads_session_inventory_and_purchases():
    html = _shop_html()
    js = _shop_js()
    assert 'id="shop2-stall-inventory"' in html
    assert 'id="shop2-stall-purchases"' in html
    assert 'id="shop2-orders"' not in html
    assert "/api/shop/inventory" in js
    assert "/api/shop/purchases?limit=25" in js
    assert "download_url" in js
    assert "Sign in" in js  # guest prompt without a network call


def test_shop_v2_stall_copy_states_auction_ownership():
    html = _shop_html()
    assert "href=\"/profile\"" in html
    assert "API-only" in html
    assert "/api/shop/auction/" in html
    assert "market" not in html.lower().split('data-panel="stall"')[1].split("</section>")[0]


def test_shop_v2_mn2_buy_uses_canonical_api_purchase_path():
    js = _shop_js()
    assert "/api/shop-v3/purchase" not in js
    assert js.count("/api/shop/api-purchase") >= 2
