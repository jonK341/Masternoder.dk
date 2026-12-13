"""R10 / U1: private shop reads are session-first (AE6)."""
from __future__ import annotations

import pytest

from tests.unit.shop_session_helpers import login, make_shop_app
from tests.unit.test_utils import ensure_project_root

ensure_project_root()


@pytest.fixture
def shop_app(monkeypatch):
    from backend.routes.shop_routes import shop_bp
    from backend.services import shop_db_service

    inv = {
        "alice": [{"item_id": "a-item", "quantity": 1}],
        "bob": [{"item_id": "b-item", "quantity": 2}],
    }
    purchases = {"alice": [{"id": 1}], "bob": [{"id": 2}]}
    monkeypatch.setattr(shop_db_service, "get_inventory", lambda uid: list(inv.get(uid, [])))
    monkeypatch.setattr(shop_db_service, "get_purchases", lambda uid, limit=50: list(purchases.get(uid, [])))
    return make_shop_app(shop_bp)


def test_session_a_reading_b_inventory_is_403(shop_app):
    client = shop_app.test_client()
    login(client, "alice")
    r = client.get("/api/shop/inventory?user_id=bob")
    assert r.status_code == 403
    body = r.get_json()
    assert body["code"] == "USER_MISMATCH"
    assert "b-item" not in r.get_data(as_text=True)


def test_session_without_claim_returns_own_inventory(shop_app):
    client = shop_app.test_client()
    login(client, "alice")
    r = client.get("/api/shop/inventory")
    assert r.status_code == 200
    body = r.get_json()
    assert body["user_id"] == "alice"
    assert [row["item_id"] for row in body["inventory"]] == ["a-item"]


def test_session_with_matching_claim_returns_own_inventory(shop_app):
    client = shop_app.test_client()
    login(client, "alice")
    r = client.get("/api/shop/inventory?user_id=alice")
    assert r.status_code == 200
    assert r.get_json()["user_id"] == "alice"


def test_guest_claim_is_ignored_and_payload_is_empty(shop_app):
    client = shop_app.test_client()
    r = client.get("/api/shop/inventory?user_id=bob")
    assert r.status_code == 200
    body = r.get_json()
    assert body["user_id"] == "default_user"
    assert body["inventory"] == []
    assert "b-item" not in r.get_data(as_text=True)


def test_default_user_session_counts_as_unsigned(shop_app):
    client = shop_app.test_client()
    login(client, "default_user")
    r = client.get("/api/shop/inventory?user_id=bob")
    assert r.status_code == 200
    assert r.get_json()["inventory"] == []


def test_purchases_are_session_first(shop_app):
    client = shop_app.test_client()
    login(client, "alice")
    assert client.get("/api/shop/purchases?user_id=bob").status_code == 403
    mine = client.get("/api/shop/purchases").get_json()
    assert mine["user_id"] == "alice" and mine["purchases"] == [{"id": 1}]
    guest = shop_app.test_client().get("/api/shop/purchases?user_id=bob").get_json()
    assert guest["purchases"] == []


def test_currency_mismatch_is_403(shop_app):
    client = shop_app.test_client()
    login(client, "alice")
    r = client.get("/api/shop/currency?user_id=bob")
    assert r.status_code == 403
    assert r.get_json()["code"] == "USER_MISMATCH"


def test_auction_my_listings_mismatch_is_403_and_guest_empty(shop_app):
    client = shop_app.test_client()
    login(client, "alice")
    assert client.get("/api/shop/auction/my-listings?user_id=bob").status_code == 403
    guest = shop_app.test_client().get("/api/shop/auction/my-listings?user_id=bob")
    assert guest.status_code == 200
    assert guest.get_json()["selling"] == []


def test_analytics_user_spending_requires_matching_session(shop_app, monkeypatch):
    from backend.services import shop_db_service

    monkeypatch.setattr(shop_db_service, "get_analytics_popular_items", lambda limit=10: [])
    monkeypatch.setattr(shop_db_service, "get_analytics_revenue_by_item", lambda: [])
    monkeypatch.setattr(shop_db_service, "get_analytics_revenue_by_category", lambda days=None: [])
    monkeypatch.setattr(shop_db_service, "get_analytics_refund_stats", lambda: {})
    monkeypatch.setattr(shop_db_service, "get_analytics_user_spending", lambda uid: {"user": uid})

    client = shop_app.test_client()
    # Public aggregates stay public.
    assert "user_spending" not in client.get("/api/shop/analytics").get_json()
    # Guest claim is ignored.
    assert "user_spending" not in client.get("/api/shop/analytics?user_id=bob").get_json()
    login(client, "alice")
    assert client.get("/api/shop/analytics?user_id=bob").status_code == 403
    assert client.get("/api/shop/analytics?user_id=alice").get_json()["user_spending"] == {"user": "alice"}


@pytest.fixture
def download_app(shop_app, monkeypatch, tmp_path):
    from backend.routes import shop_routes

    artifact = tmp_path / "guide.md"
    artifact.write_text("hello", encoding="utf-8")
    goods = {
        "paid-good": {"id": "paid-good", "delivery": "download", "price_coins": 100, "download_filename": "guide.md"},
        "free-good": {"id": "free-good", "delivery": "free_info", "price_coins": 0, "download_filename": "free.md"},
    }
    monkeypatch.setattr(shop_routes, "_digital_good_by_id", lambda iid: goods.get(iid))
    monkeypatch.setattr(shop_routes, "_artifact_abs_path", lambda good: str(artifact))
    owners = {("bob", "paid-good")}
    monkeypatch.setattr(shop_routes, "_user_owns_shop_item", lambda uid, iid: (uid, iid) in owners)
    return shop_app


def test_download_paid_good_without_session_is_401(download_app):
    r = download_app.test_client().get("/api/shop/digital-goods/paid-good/download?user_id=bob")
    assert r.status_code == 401


def test_download_paid_good_non_owner_is_403(download_app):
    client = download_app.test_client()
    login(client, "alice")
    r = client.get("/api/shop/digital-goods/paid-good/download")
    assert r.status_code == 403


def test_download_paid_good_claiming_owner_is_403_mismatch(download_app):
    client = download_app.test_client()
    login(client, "alice")
    r = client.get("/api/shop/digital-goods/paid-good/download?user_id=bob")
    assert r.status_code == 403
    assert r.get_json()["code"] == "USER_MISMATCH"


def test_download_paid_good_owner_succeeds(download_app):
    client = download_app.test_client()
    login(client, "bob")
    r = client.get("/api/shop/digital-goods/paid-good/download")
    assert r.status_code == 200
    assert r.data == b"hello"


def test_download_free_good_for_guest(download_app):
    r = download_app.test_client().get("/api/shop/digital-goods/free-good/download")
    assert r.status_code == 200


@pytest.fixture
def monetization_app(monkeypatch):
    from backend.routes.shop_monetization_routes import shop_monetization_bp
    from backend.services import shop_monetization_service as mon

    monkeypatch.setattr(mon, "get_vip_status", lambda uid: {"owner": uid})
    monkeypatch.setattr(mon, "get_loyalty", lambda uid: {"owner": uid})
    monkeypatch.setattr(mon, "list_gifts", lambda uid, limit=50: {"sent": [], "received": [], "owner": uid})
    monkeypatch.setattr(mon, "get_top25_status", lambda uid: {"owner": uid})
    monkeypatch.setattr(mon, "get_spin_status", lambda uid: {"owner": uid})
    monkeypatch.setattr(mon, "list_mystery_boxes", lambda uid=None: [{"owner": uid}])
    monkeypatch.setattr(mon, "get_overview", lambda uid: {"owner": uid})
    return make_shop_app(shop_monetization_bp)


@pytest.mark.parametrize(
    "path",
    [
        "/api/shop/monetization/overview",
        "/api/shop/vip/status",
        "/api/shop/loyalty",
        "/api/shop/gifts",
        "/api/shop/top25/status",
        "/api/shop/spin-wheel",
        "/api/shop/mystery-boxes",
    ],
)
def test_monetization_reads_are_session_first(monetization_app, path):
    client = monetization_app.test_client()
    login(client, "alice")
    assert client.get(path + "?user_id=bob").status_code == 403
    ok = client.get(path + "?user_id=alice")
    assert ok.status_code == 200
    assert "alice" in ok.get_data(as_text=True)
    own = client.get(path)
    assert own.status_code == 200
    guest = monetization_app.test_client().get(path + "?user_id=bob")
    assert guest.status_code == 200
    assert "bob" not in guest.get_data(as_text=True)


@pytest.fixture
def expansion_app(monkeypatch):
    from backend.routes.monetization_expansion_routes import monetization_expansion_bp
    from backend.services import battle_pass_service, shop_auction_service, tier_b_monetization_service

    monkeypatch.setattr(battle_pass_service, "get_battle_pass_status", lambda uid: {"success": True, "owner": uid})
    monkeypatch.setattr(shop_auction_service, "get_user_bid_escrow_summary", lambda uid: {"success": True, "owner": uid})
    monkeypatch.setattr(
        tier_b_monetization_service, "get_copy_trading_premium_status", lambda uid: {"success": True, "owner": uid}
    )
    return make_shop_app(monetization_expansion_bp)


@pytest.mark.parametrize(
    "path",
    [
        "/api/shop/battle-pass",
        "/api/shop/battle-pass/quests",
        "/api/shop/marketplace/escrow",
        "/api/mn2/copy-trading/premium",
    ],
)
def test_expansion_reads_are_session_first(expansion_app, path):
    client = expansion_app.test_client()
    login(client, "alice")
    assert client.get(path + "?user_id=bob").status_code == 403
    ok = client.get(path + "?user_id=alice")
    assert ok.status_code == 200 and ok.get_json()["owner"] == "alice"
    guest = expansion_app.test_client().get(path + "?user_id=bob")
    assert guest.status_code == 200 and guest.get_json()["owner"] == "default_user"
