"""Treasury split router — quote weights/bps and distribute ledger legs."""

from __future__ import annotations

from copy import deepcopy

from mn2_limb_daemon.tools import ToolsCore
from mn2_limb_daemon.tools.store import JsonStore
from mn2_limb_daemon.tools.treasury import TreasurySplitRouter


def test_quote_weights_and_distribute(tmp_path):
    router = TreasurySplitRouter(
        JsonStore(tmp_path / "treasury.json"),
        {
            "enabled": True,
            "pay_mode": "ledger",
            "min_amount_mn2": 0.001,
            "recipients": [
                {"id": "shop", "weight": 50, "address": "Jshop"},
                {"id": "casino", "weight": 30, "address": "Jcasino"},
                {"id": "ops", "weight": 20, "address": "Jops"},
            ],
        },
    )
    quoted = router.quote(1.0)
    assert quoted["gross_mn2"] == 1.0
    assert len(quoted["legs"]) == 3
    assert round(sum(l["amount_mn2"] for l in quoted["legs"]), 8) == 1.0
    by_id = {l["recipient_id"]: l["amount_mn2"] for l in quoted["legs"]}
    assert by_id["shop"] == 0.5
    assert by_id["casino"] == 0.3
    assert by_id["ops"] == 0.2

    dist = router.distribute(1.0, source="fees", kind="protocol")
    assert dist["ok"] is True
    row = dist["distribution"]
    assert row["distribution_id"].startswith("tsplit_")
    assert all(leg["status"] == "ledger" for leg in row["legs"])
    assert router.status()["volume_mn2"] == 1.0


def test_bps_and_set_recipient(tmp_path):
    router = TreasurySplitRouter(
        JsonStore(tmp_path / "treasury.json"),
        {
            "recipients": [
                {"id": "a", "bps": 7000},
                {"id": "b", "bps": 3000},
            ]
        },
    )
    q = router.quote(10.0)
    by_id = {l["recipient_id"]: l["amount_mn2"] for l in q["legs"]}
    assert by_id["a"] == 7.0
    assert by_id["b"] == 3.0
    updated = router.set_recipient("b", address="Jb", weight=1)
    assert updated["recipient"]["address"] == "Jb"
    # weight mode after set clears bps path for that recipient; mix falls back carefully
    router.set_recipient("a", weight=1)
    q2 = router.quote(2.0)
    assert round(sum(l["amount_mn2"] for l in q2["legs"]), 8) == 2.0


def test_tools_api_treasury(tmp_path):
    from mn2_limb_daemon.head import tools_api
    from mn2_limb_daemon.head.config import DEFAULT_CONFIG
    from mn2_limb_daemon.head.controller import ControllerApp

    cfg = {
        "mn2_rpc_url": "http://127.0.0.1:9332",
        "limbs": {
            "sinks": {
                "shop_address": "JshopAddr",
                "casino_address": "JcasinoAddr",
            }
        },
        "tools": {
            "fee": {"enabled": True, "treasury_address": "JopsAddr"},
            "treasury": {
                "enabled": True,
                "pay_mode": "ledger",
                "recipients": [
                    {"id": "shop", "weight": 40},
                    {"id": "casino", "weight": 30},
                    {"id": "ops", "weight": 20},
                    {"id": "dev", "weight": 10},
                ],
            },
            "rate_limit": {"enabled": True, "max_per_minute": 100},
        },
    }
    core = ToolsCore(tmp_path / "tools", cfg)
    assert any(t["id"] == "treasury_splits" for t in core.catalog()["installed"])
    recips = {r["id"]: r for r in core.treasury.list_recipients()["recipients"]}
    assert recips["shop"]["address"] == "JshopAddr"
    assert recips["casino"]["address"] == "JcasinoAddr"
    assert recips["ops"]["address"] == "JopsAddr"

    app_cfg = deepcopy(DEFAULT_CONFIG)
    app_cfg["bind_host"] = "127.0.0.1"
    app_cfg["bind_port"] = 18785
    app_cfg["auto_tick"] = False
    app_cfg["persist_events"] = False
    app_cfg["limbs"] = {
        name: {"enabled": False, "mode": "dry_run", "data_dir": str(tmp_path), "auto_progress": False}
        for name in ("place", "mesh", "reputation", "referral", "sinks")
    }
    app = ControllerApp(app_cfg)
    app.tools = ToolsCore(tmp_path / "tools_api", cfg)

    code, quoted = tools_api.handle_post(
        app, "/api/tools/treasury/quote", {"amount_mn2": 1.0}
    )
    assert code == 200
    assert quoted["recipients"] == 4

    code, dist = tools_api.handle_post(
        app,
        "/api/tools/treasury/distribute",
        {"amount_mn2": 1.0, "source": "smoke", "kind": "fee"},
    )
    assert code == 200
    assert dist["ok"] is True
    assert (dist.get("contract") or {}).get("kind") == "sink_terms"
    assert dist.get("forwarded") is True
