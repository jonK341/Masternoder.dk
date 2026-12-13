"""R4 / R10 / U2: battle pass, copy-trading premium, and promo apply act as the session user."""
from __future__ import annotations

import pytest

from tests.unit.shop_session_helpers import login, make_shop_app
from tests.unit.test_utils import ensure_project_root

ensure_project_root()


@pytest.fixture
def env(monkeypatch):
    from backend.routes.monetization_expansion_routes import monetization_expansion_bp
    from backend.services import (
        account_security_service,
        battle_pass_service,
        shop_checkout_promo_service,
        tier_b_monetization_service,
    )

    calls = {"bp": [], "copy": [], "promo": [], "security": []}

    monkeypatch.setattr(
        battle_pass_service, "get_battle_pass_status", lambda uid: {"success": True, "price_usd": 0, "owner": uid}
    )

    def fake_purchase(uid, source="shop"):
        calls["bp"].append(uid)
        return {"success": True, "user_id": uid}

    monkeypatch.setattr(battle_pass_service, "purchase_battle_pass_premium", fake_purchase)

    def fake_security(uid, verification_token=None, price_usd=0.0):
        calls["security"].append(uid)
        return None

    monkeypatch.setattr(account_security_service, "check_purchase_action", fake_security)

    def fake_copy(uid, source="shop_coins"):
        calls["copy"].append(uid)
        return {"success": True, "user_id": uid}

    monkeypatch.setattr(tier_b_monetization_service, "purchase_copy_trading_premium", fake_copy)

    def fake_apply(code, uid, amount_usd=9.99):
        calls["promo"].append(uid)
        mode = "redeem" if code.startswith("DISCORD") else "checkout_discount"
        return {"success": True, "mode": mode, "user_id": uid}

    monkeypatch.setattr(shop_checkout_promo_service, "apply_shop_promo", fake_apply)

    seen_validate = []

    def fake_validate(code, uid, amount_usd=0.0):
        seen_validate.append(uid)
        return {"success": True, "user_id": uid, "amount_usd_discounted": amount_usd}

    monkeypatch.setattr(shop_checkout_promo_service, "validate_checkout_promo", fake_validate)
    calls["validate"] = seen_validate

    return make_shop_app(monetization_expansion_bp), calls


def test_battle_pass_purchase_mismatch_is_403_and_no_debit(env):
    app, calls = env
    client = app.test_client()
    login(client, "alice")
    r = client.post("/api/shop/battle-pass/purchase", json={"user_id": "bob"})
    assert r.status_code == 403
    assert r.get_json()["code"] == "USER_MISMATCH"
    assert calls["bp"] == []
    assert calls["security"] == []


def test_battle_pass_purchase_guest_is_401(env):
    app, calls = env
    r = app.test_client().post("/api/shop/battle-pass/purchase", json={"user_id": "bob"})
    assert r.status_code == 401
    assert r.get_json()["code"] in ("ACCOUNT_REQUIRED", "SIGNED_OUT")
    assert calls["bp"] == []


def test_battle_pass_purchase_session_user_pays_and_hits_security_gate(env):
    app, calls = env
    client = app.test_client()
    login(client, "alice")
    r = client.post("/api/shop/battle-pass/purchase", json={"user_id": "alice"})
    assert r.status_code == 200
    assert calls["security"] == ["alice"]
    assert calls["bp"] == ["alice"]
    # No body user_id also resolves to the session user.
    assert client.post("/api/shop/battle-pass/purchase", json={}).status_code == 200
    assert calls["bp"] == ["alice", "alice"]


def test_battle_pass_purchase_security_gate_still_blocks(env, monkeypatch):
    from backend.services import account_security_service

    app, calls = env
    monkeypatch.setattr(account_security_service, "check_purchase_action", lambda *a, **k: "verify password")
    client = app.test_client()
    login(client, "alice")
    r = client.post("/api/shop/battle-pass/purchase", json={})
    assert r.status_code == 403
    assert r.get_json()["code"] == "PASSWORD_VERIFICATION_REQUIRED"
    assert calls["bp"] == []


def test_promo_apply_discord_mismatch_credits_nobody(env):
    app, calls = env
    client = app.test_client()
    login(client, "alice")
    r = client.post("/api/shop/promo/apply", json={"code": "DISCORD-1", "user_id": "bob"})
    assert r.status_code == 403
    assert r.get_json()["code"] == "USER_MISMATCH"
    assert calls["promo"] == []


def test_promo_apply_requires_session(env):
    app, calls = env
    r = app.test_client().post("/api/shop/promo/apply", json={"code": "DISCORD-1", "user_id": "bob"})
    assert r.status_code == 401
    assert calls["promo"] == []


def test_promo_apply_session_user_redeem_and_checkout_modes(env):
    app, calls = env
    client = app.test_client()
    login(client, "alice")
    redeem = client.post("/api/shop/promo/apply", json={"code": "DISCORD-1"}).get_json()
    assert redeem["mode"] == "redeem" and redeem["user_id"] == "alice"
    discount = client.post("/api/shop/promo/apply", json={"code": "SAVE10", "user_id": "alice"}).get_json()
    assert discount["mode"] == "checkout_discount"
    assert calls["promo"] == ["alice", "alice"]


def test_promo_validate_anonymous_skips_per_user_check(env):
    app, calls = env
    r = app.test_client().get("/api/shop/promo/validate?code=SAVE10&user_id=bob&amount_usd=10")
    assert r.status_code == 200
    assert calls["validate"] == [""]


def test_promo_validate_session_mismatch_is_403(env):
    app, calls = env
    client = app.test_client()
    login(client, "alice")
    assert client.get("/api/shop/promo/validate?code=SAVE10&user_id=bob").status_code == 403
    assert client.get("/api/shop/promo/validate?code=SAVE10").status_code == 200
    assert calls["validate"] == ["alice"]


def test_copy_trading_premium_purchase_mismatch_is_403(env):
    app, calls = env
    client = app.test_client()
    login(client, "alice")
    r = client.post("/api/mn2/copy-trading/premium/purchase", json={"user_id": "bob"})
    assert r.status_code == 403
    assert calls["copy"] == []
    guest = app.test_client().post("/api/mn2/copy-trading/premium/purchase", json={"user_id": "bob"})
    assert guest.status_code == 401
    ok = client.post("/api/mn2/copy-trading/premium/purchase", json={})
    assert ok.status_code == 200
    assert calls["copy"] == ["alice"]
