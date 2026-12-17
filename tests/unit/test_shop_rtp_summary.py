"""R9 / U5: shop monetization RTP summary (config audit, separate from the casino RTP audit)."""
from __future__ import annotations

import pytest

from backend.services import shop_monetization_service as mon
from tests.unit.shop_session_helpers import make_shop_app
from tests.unit.test_utils import ensure_project_root

ensure_project_root()


def _cfg(**overrides):
    cfg = {
        "version": "test",
        "loyalty": {
            "redeem": [
                {"id": "r1", "cost_points": 400, "grant": {"type": "coins", "amount": 500}},  # 1.25
                {"id": "r2", "cost_points": 1000, "grant": {"type": "coins", "amount": 1500}},  # 1.5 (best)
                {"id": "r3", "cost_points": 300, "grant": {"type": "booster", "ref": "x"}},
            ]
        },
        "mystery_boxes": [],
        "spin_wheel": {"spin_cost_coins": 100, "prizes": [{"type": "coins", "amount": 10, "weight": 1}]},
    }
    cfg.update(overrides)
    return cfg


def _box(loot, price=100, box_id="box"):
    return {"id": box_id, "name": box_id, "price_coins": price, "loot": loot}


def _no_prices(ref):
    return None


def test_box_with_equal_weight_50_and_150_has_rtp_100():
    cfg = _cfg(mystery_boxes=[_box([
        {"type": "coins", "amount": 50, "weight": 50},
        {"type": "coins", "amount": 150, "weight": 50},
    ])])
    out = mon.get_rtp_summary(cfg, price_lookup=_no_prices)
    box = out["boxes"][0]
    assert box["coin_expected_value"] == 100.0
    assert box["rtp_coin_only_pct"] == 100.0
    assert box["rtp_valued_pct"] == 100.0
    assert box["violations"] == []  # exactly 100% is within policy
    assert [round(o["probability_pct"], 2) for o in box["outcomes"]] == [50.0, 50.0]


def test_booster_without_price_is_unvalued_not_valued():
    cfg = _cfg(mystery_boxes=[_box([
        {"type": "coins", "amount": 100, "weight": 50},
        {"type": "booster", "ref": "mystery-booster", "weight": 50},
    ])])
    box = mon.get_rtp_summary(cfg, price_lookup=_no_prices)["boxes"][0]
    assert box["unvalued_weight_pct"] == 50.0
    assert box["rtp_coin_only_pct"] == 50.0
    assert box["rtp_valued_pct"] == 50.0  # booster contributes nothing until a price exists
    assert [o["valued"] for o in box["outcomes"]] == [True, False]


def test_booster_with_catalog_price_is_valued():
    cfg = _cfg(mystery_boxes=[_box([
        {"type": "coins", "amount": 100, "weight": 50},
        {"type": "booster", "ref": "priced", "weight": 50},
    ])])
    box = mon.get_rtp_summary(cfg, price_lookup=lambda ref: 40.0 if ref == "priced" else None)["boxes"][0]
    assert box["unvalued_weight_pct"] == 0.0
    assert box["rtp_valued_pct"] == 70.0
    assert box["rtp_coin_only_pct"] == 50.0


def test_loyalty_outcome_valued_at_best_coin_redeem_rate():
    cfg = _cfg(mystery_boxes=[_box([{"type": "loyalty", "amount": 100, "weight": 1}])])
    box = mon.get_rtp_summary(cfg, price_lookup=_no_prices)["boxes"][0]
    assert box["outcomes"][0]["value_coins"] == 150.0  # 100 points x 1.5 coins/point
    assert box["rtp_valued_pct"] == 150.0
    assert "valued_rtp_above_policy" in box["violations"]


def test_valued_rtp_above_100_is_a_violation_and_ok_false():
    cfg = _cfg(mystery_boxes=[_box([{"type": "coins", "amount": 150, "weight": 1}], box_id="leaky")])
    out = mon.get_rtp_summary(cfg, price_lookup=_no_prices)
    assert out["ok"] is False
    assert "leaky:valued_rtp_above_policy" in out["violations"]


def test_empty_loot_and_zero_price_are_violations_without_raising():
    cfg = _cfg(mystery_boxes=[
        _box([], box_id="empty"),
        _box([{"type": "coins", "amount": 5, "weight": 1}], price=0, box_id="free"),
        _box([{"type": "coins", "amount": 5, "weight": 0}], box_id="zero-weight"),
    ])
    out = mon.get_rtp_summary(cfg, price_lookup=_no_prices)
    assert out["ok"] is False
    assert "empty:empty_or_zero_weight_loot" in out["violations"]
    assert "free:non_positive_price" in out["violations"]
    assert "zero-weight:empty_or_zero_weight_loot" in out["violations"]
    free = next(b for b in out["boxes"] if b["id"] == "free")
    assert free["rtp_valued_pct"] is None


def test_wheel_is_reported_with_cost_and_free_spin_value():
    cfg = _cfg(spin_wheel={"spin_cost_coins": 50, "prizes": [
        {"type": "coins", "amount": 25, "weight": 1},
        {"type": "nothing", "weight": 1},
    ]})
    wheel = mon.get_rtp_summary(cfg, price_lookup=_no_prices)["spin_wheel"]
    assert wheel["spin_cost_coins"] == 50
    assert wheel["rtp_coin_only_pct"] == 25.0
    assert wheel["free_spin_expected_value_coins"] == 12.5


def test_missing_wheel_config_is_reported_not_raised():
    cfg = _cfg(spin_wheel={})
    out = mon.get_rtp_summary(cfg, price_lookup=_no_prices)
    assert out["spin_wheel"] is None
    assert "spin_wheel:not_configured" in out["violations"]


def test_shipped_config_is_ok_and_covers_every_box_and_the_wheel():
    configured = mon.get_config()
    out = mon.get_rtp_summary()
    assert out["ok"] is True, out["violations"]
    assert {b["id"] for b in out["boxes"]} == {b["id"] for b in configured["mystery_boxes"]}
    assert out["spin_wheel"] is not None
    for audit in out["boxes"] + [out["spin_wheel"]]:
        assert audit["rtp_valued_pct"] is not None
        assert "unvalued_weight_pct" in audit
    assert out["policy"]["max_valued_rtp_pct"] == 100.0


def test_rtp_route_is_public_and_returns_no_user_data():
    from backend.routes.shop_monetization_routes import shop_monetization_bp

    client = make_shop_app(shop_monetization_bp).test_client()
    r = client.get("/api/shop/monetization/rtp-summary?user_id=victim")
    assert r.status_code == 200
    body = r.get_json()
    assert body["success"] is True and body["ok"] is True
    assert "user_id" not in body
    assert "victim" not in r.get_data(as_text=True)


@pytest.mark.parametrize("bad", [None, "x", {"type": "coins"}])
def test_garbage_outcomes_do_not_raise(bad):
    cfg = _cfg(mystery_boxes=[_box([bad, {"type": "coins", "amount": 10, "weight": 1}])])
    out = mon.get_rtp_summary(cfg, price_lookup=_no_prices)
    assert out["boxes"][0]["outcomes"]
