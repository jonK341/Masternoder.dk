"""R5 / R7 / U4: one live handler per shop URL and no shop caller pointing at a missing route."""
from __future__ import annotations

import importlib.util
import re
from pathlib import Path

import pytest
from flask import Flask

from tests.unit.test_utils import ensure_project_root

ensure_project_root()

ROOT = Path(__file__).resolve().parents[2]

OWNED_PREFIXES = ("/api/shop-v3/", "/api/game/shop/")
SCANNED_JS = (
    "static/js/shop-v2.js",
    "static/js/battle-shop-integration.js",
    "static/js/platform-upgrades-batch2.js",
)
REMOVED_PATHS = (
    "/api/shop/items",
    "/api/shop/daily-deal/ui",
    "/api/shop/order-pdf",
    "/api/shop/stall-orders",
)


def _shop_blueprints():
    from backend.routes.monetization_expansion_routes import monetization_expansion_bp
    from backend.routes.shop_monetization_routes import shop_monetization_bp
    from backend.routes.shop_routes import shop_bp

    return [shop_bp, shop_monetization_bp, monetization_expansion_bp]


def _build_app(game_first: bool) -> Flask:
    from backend.routes.game import game_bp

    app = Flask(__name__)
    app.config["TESTING"] = True
    app.secret_key = "t"
    shop = _shop_blueprints()
    if game_first:
        app.register_blueprint(game_bp)
    for bp in shop:
        app.register_blueprint(bp)
    if not game_first:
        app.register_blueprint(game_bp)
    return app


def foreign_owned_rules(app: Flask):
    """Rules under the owned prefixes that are not served by shop_bp."""
    bad = []
    for rule in app.url_map.iter_rules():
        if rule.rule.startswith(OWNED_PREFIXES) and not rule.endpoint.startswith("shop."):
            bad.append((rule.rule, rule.endpoint))
    return bad


@pytest.mark.parametrize("game_first", [True, False])
def test_shop_v3_and_game_shop_rules_belong_to_shop_bp(game_first):
    app = _build_app(game_first)
    owned = [r for r in app.url_map.iter_rules() if r.rule.startswith(OWNED_PREFIXES)]
    assert owned, "expected shop_bp to serve /api/shop-v3/* and /api/game/shop/*"
    assert foreign_owned_rules(app) == []


def test_each_owned_url_method_has_exactly_one_handler():
    app = _build_app(game_first=True)
    seen = {}
    for rule in app.url_map.iter_rules():
        if not rule.rule.startswith(OWNED_PREFIXES):
            continue
        for method in (rule.methods or set()) - {"HEAD", "OPTIONS"}:
            seen.setdefault((rule.rule, method), []).append(rule.endpoint)
    dupes = {k: v for k, v in seen.items() if len(v) > 1}
    assert dupes == {}


def test_ownership_check_detects_a_readded_duplicate():
    app = _build_app(game_first=True)

    @app.route("/api/game/shop/purchase", methods=["POST"], endpoint="rogue_purchase")
    def rogue_purchase():  # pragma: no cover - never called
        return "x"

    assert ("/api/game/shop/purchase", "rogue_purchase") in foreign_owned_rules(app)


def test_removed_duplicate_modules_are_gone():
    assert importlib.util.find_spec("backend.routes.shop_v3_routes") is None
    game_src = (ROOT / "backend" / "routes" / "game.py").read_text(encoding="utf-8")
    assert "/api/game/shop/" not in game_src
    assert "game_shop" not in game_src


def test_no_route_reaches_shop_v3_ultimate_purchase():
    app = _build_app(game_first=True)
    for rule in app.url_map.iter_rules():
        view = app.view_functions[rule.endpoint]
        assert getattr(view, "__module__", "") != "backend.routes.shop_v3_routes"


def test_shop_v3_aliases_carry_deprecation_headers_but_game_shop_does_not():
    app = _build_app(game_first=True)
    client = app.test_client()
    # Guest purchase attempts are refused (401) but the alias headers are still applied.
    deprecated = client.post("/api/shop-v3/purchase", json={"item_id": "x"})
    assert deprecated.headers.get("Deprecation") == "true"
    assert "/api/shop/api-purchase" in deprecated.headers.get("Link", "")
    canonical = client.post("/api/game/shop/purchase", json={"item_id": "x"})
    assert "Deprecation" not in canonical.headers
    assert client.get("/api/shop-v3/items").headers.get("Deprecation") == "true"
    assert "Deprecation" not in client.get("/api/shop-v3/categories").headers


def test_game_shop_items_category_filter(monkeypatch):
    from backend.routes import shop_routes

    monkeypatch.setattr(
        shop_routes,
        "_get_shop_items",
        lambda: [
            {"id": "b1", "category": "battle"},
            {"id": "x1", "category": "boosts"},
            {"id": "b2", "category": "Battle"},
        ],
    )
    app = _build_app(game_first=True)
    body = app.test_client().get("/api/game/shop/items?category=battle").get_json()
    assert [i["id"] for i in body["items"]] == ["b1", "b2"]


_LITERAL = re.compile(r"""['"`](/api/(?:shop|game/shop|shop-v3)/[A-Za-z0-9_\-./{}$<>]*)""")


def _literals(rel: str):
    text = (ROOT / rel).read_text(encoding="utf-8")
    found = set()
    for match in _LITERAL.finditer(text):
        path = match.group(1)
        if "${" in path or "{" in path or "<" in path:
            continue  # template placeholder
        found.add(path.rstrip("/") or "/")
    return found


def _is_served(app: Flask, path: str) -> bool:
    adapter = app.url_map.bind("localhost")
    for method in ("GET", "POST"):
        try:
            adapter.match(path, method=method)
            return True
        except Exception:
            continue
    return False


@pytest.mark.parametrize("rel", SCANNED_JS)
def test_scanned_shop_callers_resolve_to_registered_routes(rel):
    app = _build_app(game_first=True)
    missing = sorted(p for p in _literals(rel) if not _is_served(app, p))
    assert missing == [], f"{rel} references paths with no route: {missing}"


@pytest.mark.parametrize("rel", SCANNED_JS)
def test_phantom_paths_do_not_appear_in_scanned_scripts(rel):
    text = (ROOT / rel).read_text(encoding="utf-8")
    for phantom in REMOVED_PATHS:
        # "/api/shop/items" must not match "/api/shop/items-something" false positives, so use a boundary.
        assert not re.search(re.escape(phantom) + r"(?![A-Za-z0-9_\-])", text), f"{rel} still calls {phantom}"


def test_shop_order_list_script_is_deleted_and_unreferenced():
    assert not (ROOT / "static" / "js" / "shop-order-list.js").exists()
    for html in list((ROOT / "shop").rglob("*.html")) + [ROOT / "index.html"]:
        if html.exists():
            assert "shop-order-list" not in html.read_text(encoding="utf-8", errors="ignore")
