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
