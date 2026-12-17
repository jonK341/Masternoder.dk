"""Shop storefront assets and wiring (Shop v2 shell references external CSS/JS)."""
from pathlib import Path

from tests.unit.test_utils import ensure_project_root

ensure_project_root()

ROOT = Path(__file__).resolve().parents[2]


def test_shop_storefront_assets_exist():
    assert (ROOT / "static/css/shop-v2.css").is_file()
    assert (ROOT / "static/js/shop-v2.js").is_file()
    assert (ROOT / "static/css/shop.css").is_file()
    assert (ROOT / "static/js/shop-profile-manager.js").is_file()


def test_shop_index_is_the_shop_v2_storefront():
    """Shop v2 contracts: tabs, panels and external assets only (no inline style block)."""
    html = (ROOT / "shop/index.html").read_text(encoding="utf-8")
    assert "/static/css/shop-v2.css" in html
    assert "/static/js/shop-v2.js" in html
    assert "<style>" not in html
    for tab in ("buy", "catalog", "api", "wallet", "stall"):
        assert f'data-tab="{tab}"' in html, tab
        assert f'data-panel="{tab}"' in html, tab


def test_shop_index_does_not_claim_removed_storefront_markup():
    html = (ROOT / "shop/index.html").read_text(encoding="utf-8")
    assert "shop-storefront" not in html
    assert 'id="shop-panel-profile"' not in html
    assert 'class="shop-idea"' not in html


def test_profile_links_shop_profile_manager():
    html = (ROOT / "profile/index.html").read_text(encoding="utf-8")
    assert "/shop#shop-profile" in html
    assert "/static/css/shop.css" in html
