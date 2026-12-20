"""Page-length guard must leave document scrolling enabled."""
from pathlib import Path

BASE = Path(__file__).resolve().parents[2]
GUARD = (BASE / "static/js/page-length-guard.js").read_text(encoding="utf-8")
CAP_CSS = (BASE / "static/css/page-length-cap.css").read_text(encoding="utf-8")
TOOLBAR = (BASE / "static/js/navigation-toolbar.js").read_text(encoding="utf-8")
TOPNAV = (BASE / "static/js/mn-portal-topnav.js").read_text(encoding="utf-8")
LOCK_CLASS = "page-length-" + "root" + "-locked"  # pragma: allowlist secret


def test_guard_does_not_lock_html_or_cap_page_shells():
    assert "IfNeeded" not in GUARD
    assert "classList.add('" + LOCK_CLASS + "')" not in GUARD
    assert "unlockDocument" in GUARD
    for sel in (
        "'main#mainContent'",
        "'main.fp-main'",
        "'.page-main'",
        "'.page-main-wrap'",
        "'.shop-page'",
        "'[data-page-layout=\"standard\"]'",
    ):
        assert sel not in GUARD, sel
    assert "|| document.body" not in GUARD
    assert ".game-tab-content.active" in GUARD
    assert ".tab-content.active" in GUARD


def test_cap_css_keeps_document_overflow_visible():
    lock_block = CAP_CSS.split("html." + LOCK_CLASS, 1)[1].split(".page-length-capped", 1)[0]
    assert "overflow: hidden" not in lock_block
    assert "overflow: visible" in lock_block
    assert "page-length-capped" in CAP_CSS
    assert "overflow-y: auto" in CAP_CSS


def test_scroll_fix_cache_keys_are_bumped():
    assert "page-length-guard.js?v=20261220scroll" in TOOLBAR
    assert "page-length-cap.css?v=20261220scroll" in GUARD
    assert "var ASSET_V = '20261220scroll'" in TOPNAV
