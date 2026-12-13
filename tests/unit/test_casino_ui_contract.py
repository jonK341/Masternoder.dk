"""Contract checks between casino.js / casino/index.html and the casino API (U4: R1, R3, R6, R8, R9, R10).

The JS is not executed here; these tests pin the wiring that previously drifted (wrong rivals path,
frozen user id, unwired shop panel, toast-only wheel) so a regression fails in CI.
"""
from __future__ import annotations

import os
import re

import pytest

from tests.unit.test_utils import ensure_project_root

ensure_project_root()

_ROOT = os.path.join(os.path.dirname(__file__), "..", "..")


def _read(*parts: str) -> str:
    with open(os.path.join(_ROOT, *parts), encoding="utf-8") as fh:
        return fh.read()


@pytest.fixture(scope="module")
def casino_js() -> str:
    return _read("static", "js", "casino.js")


@pytest.fixture(scope="module")
def casino_html() -> str:
    return _read("casino", "index.html")


@pytest.fixture(scope="module")
def casino_rules() -> set:
    from flask import Flask
    from backend.routes.casino_routes import casino_bp

    app = Flask(__name__)
    app.register_blueprint(casino_bp)
    return {rule.rule for rule in app.url_map.iter_rules()}


def test_user_id_is_not_frozen_at_module_load(casino_js):
    assert not re.search(r"^\s*const userId\b", casino_js, re.M)
    assert re.search(r"^\s*let userId = getUserId\(\)", casino_js, re.M)
    # Refreshed on login/logout/storage events and before every API call.
    assert "function refreshUserId()" in casino_js
    assert "bindUserIdRefresh" in casino_js
    assert "'mn:logout'" in casino_js and "'mn:login'" in casino_js and "'storage'" in casino_js
    assert re.search(r"async function api\([^)]*\) \{\s*refreshUserId\(\);", casino_js)
    # Login must fire the same-tab event casino listens for (storage events are cross-tab only).
    user_id_js = _read("static", "js", "user-id.js")
    assert "mn:login" in user_id_js and "dispatchEvent" in user_id_js


def test_api_sends_session_cookies(casino_js):
    assert "credentials: 'same-origin'" in casino_js


def test_rivals_use_the_working_path(casino_js, casino_rules):
    assert "/api/casino/rival-board" not in casino_js
    assert "/api/casino/rivals" in casino_js
    assert "/api/casino/rivals" in casino_rules
    assert "/api/casino/rival-board" in casino_rules  # alias keeps old clients alive
    assert "rivals.leaderboard" in casino_js


def test_shop_and_rtp_panels_are_wired(casino_js, casino_html, casino_rules):
    for path in (
        "/api/casino/shop/catalog",
        "/api/casino/shop/purchase",
        "/api/casino/shop/rtp-audit",
    ):
        assert path in casino_js
        assert path in casino_rules
    assert 'id="casino-shop"' in casino_html
    assert 'id="casino-rtp-audit"' in casino_html
    assert "refreshCasinoShop" in casino_js and "refreshRtpAudit" in casino_js
    compete = casino_js[casino_js.index("async function refreshCompeteTab()"):]
    assert "refreshCasinoShop" in compete[:400] and "refreshRtpAudit" in compete[:400]


def test_daily_wheel_ui_is_not_toast_only(casino_js, casino_html, casino_rules):
    assert "/api/casino/daily-wheel'" in casino_js  # GET status
    assert "/api/casino/daily-wheel/spin" in casino_js
    assert "/api/casino/daily-wheel" in casino_rules
    for element_id in (
        "casino-daily-wheel",
        "casino-daily-wheel-status",
        "daily-wheel-canvas",
        "casino-daily-wheel-result",
        "daily-wheel-fairness",
    ):
        assert f'id="{element_id}"' in casino_html
    assert "renderFairnessProof(fairEl, data.fairness)" in casino_js
    assert "animateDailyWheel" in casino_js
    for code in ("DAILY_WHEEL_LOCKED", "DAILY_WHEEL_USED", "DAILY_WHEEL_CREDIT_FAILED"):
        assert code in casino_js


def test_trophies_panel_is_wired(casino_js):
    assert "/api/casino/trophies" in casino_js
    assert "refreshCasinoTrophies" in casino_js


def test_no_casino_lootbox_references(casino_js, casino_html):
    assert "lootbox" not in casino_js.lower()
    assert "lootbox" not in casino_html.lower()
