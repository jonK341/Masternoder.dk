"""Mobile companion — snapshot, actions, API, catalog."""

from __future__ import annotations

from copy import deepcopy

from mn2_limb_daemon.tools import ToolsCore
from mn2_limb_daemon.tools.ideas import TOP_TOOL_IDEAS


def test_mobile_snapshot_and_actions(tmp_path):
    cfg = {
        "mn2_rpc_url": "http://127.0.0.1:9332",
        "tools": {
            "mobile": {"enabled": True, "default_demo_amount": 0.05},
            "fee": {"enabled": True, "fee_bps": 100, "treasury_address": "Jops"},
            "treasury": {
                "enabled": True,
                "pay_mode": "ledger",
                "recipients": [
                    {"id": "shop", "weight": 50, "address": "Jshop"},
                    {"id": "ops", "weight": 50, "address": "Jops"},
                ],
            },
            "rate_limit": {"enabled": False},
        },
    }
    core = ToolsCore(tmp_path / "tools", cfg)
    assert any(t["id"] == "mobile_companion" for t in core.catalog()["installed"])
    assert core.mobile.status()["enabled"] is True

    snap = core.mobile.snapshot()
    assert snap["ok"] is True
    assert "mobile_companion" in snap["installed"]
    assert "missions" in snap
    assert "treasury" in snap

    fee = core.mobile.run_action("fee_quote", amount_mn2=1.0)
    assert fee["ok"] is True
    assert fee["action"] == "fee_quote"
    assert "fee_mn2" in (fee.get("result") or {}) or "net_mn2" in (fee.get("result") or {})

    tre = core.mobile.run_action("treasury_quote", amount_mn2=1.0)
    assert tre["ok"] is True
    legs = (tre.get("result") or {}).get("legs") or []
    assert len(legs) >= 1

    text = core.mobile.tui_text()
    assert "MN2 Limb Mobile Companion" in text
    assert "actions:" in text

    idea = next(i for i in TOP_TOOL_IDEAS if i["id"] == "mobile_companion")
    assert idea["status"] == "installed"


def test_tools_api_mobile(tmp_path):
    from mn2_limb_daemon.head import tools_api
    from mn2_limb_daemon.head.config import DEFAULT_CONFIG
    from mn2_limb_daemon.head.controller import ControllerApp

    cfg = {
        "mn2_rpc_url": "http://127.0.0.1:9332",
        "tools": {
            "mobile": {"enabled": True, "default_demo_amount": 0.05},
            "fee": {"enabled": True, "fee_bps": 50},
            "treasury": {
                "enabled": True,
                "pay_mode": "ledger",
                "recipients": [{"id": "ops", "weight": 1, "address": "Jops"}],
            },
            "rate_limit": {"enabled": True, "max_per_minute": 100},
        },
    }
    app_cfg = deepcopy(DEFAULT_CONFIG)
    app_cfg["bind_host"] = "127.0.0.1"
    app_cfg["bind_port"] = 18786
    app_cfg["auto_tick"] = False
    app_cfg["persist_events"] = False
    app_cfg["limbs"] = {
        name: {"enabled": False, "mode": "dry_run", "data_dir": str(tmp_path), "auto_progress": False}
        for name in ("place", "mesh", "reputation", "referral", "sinks")
    }
    app = ControllerApp(app_cfg)
    app.tools = ToolsCore(tmp_path / "tools_api", cfg)

    code, st = tools_api.handle_get(app, "/api/tools/mobile")
    assert code == 200
    assert st["enabled"] is True
    assert "snapshot" in st["actions"]

    code, snap = tools_api.handle_get(app, "/api/tools/mobile/snapshot")
    assert code == 200
    assert snap["ok"] is True

    code, tui = tools_api.handle_get(app, "/api/tools/mobile/tui")
    assert code == 200
    assert "Mobile Companion" in (tui.get("text") or "")

    code, act = tools_api.handle_post(
        app, "/api/tools/mobile/action", {"action": "ideas"}
    )
    assert code == 200
    assert act["ok"] is True
    assert (act.get("result") or {}).get("count", 0) >= 10

    code, cat = tools_api.handle_get(app, "/api/tools")
    assert code == 200
    ids = [t["id"] for t in (cat.get("installed") or [])]
    assert "mobile_companion" in ids
    assert cat.get("mobile", {}).get("enabled") is True
