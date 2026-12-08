"""Daemon core tools: fee, entitlements, upgrades, peers, rate limit, CLI."""

from __future__ import annotations

from copy import deepcopy

from mn2_limb_daemon.tools import ToolsCore, TOP_TOOL_IDEAS, ideas_payload
from mn2_limb_daemon.tools.fee_router import FeeRouter
from mn2_limb_daemon.tools.rate_limit import RateLimiter


def test_fee_router_quotes_and_waives():
    fee = FeeRouter({"enabled": True, "fee_bps": 100, "min_fee_mn2": 0.001, "max_fee_mn2": 1.0})
    q = fee.quote(1.0, kind="economic")
    assert q["fee_mn2"] == 0.01
    assert q["net_mn2"] == 0.99
    waived = fee.quote(1.0, kind="dry_run")
    assert waived["waived"] is True
    assert waived["fee_mn2"] == 0.0


def test_rate_limiter_blocks_after_max():
    lim = RateLimiter({"enabled": True, "max_per_minute": 2, "window_seconds": 60})
    assert lim.allow("a")["allowed"] is True
    assert lim.allow("a")["allowed"] is True
    blocked = lim.allow("a")
    assert blocked["allowed"] is False


def test_tools_core_upgrades_and_peers(tmp_path):
    cfg = {
        "mn2_rpc_url": "http://127.0.0.1:9332",
        "tools": {
            "fee": {"enabled": True, "fee_bps": 100},
            "entitlements": {"enabled": True, "default_tier": "free"},
            "upgrades": {"enabled": True},
            "peers": {"enabled": True},
            "wallet": {"enabled": True},
            "rate_limit": {"enabled": True, "max_per_minute": 50},
        },
    }
    core = ToolsCore(tmp_path / "tools", cfg)
    cat = core.catalog()
    assert {t["id"] for t in cat["installed"]} >= {
        "fee_router",
        "entitlements",
        "upgrades",
        "peers",
        "wallet_wizard",
        "rate_limit",
        "cli",
    }
    bought = core.purchase_upgrade("hands_basic", buyer_id="u1")
    assert bought["ok"] is True
    assert "hands_basic" in bought["owned"]
    assert bought["purchase"]["fee"]["fee_mn2"] > 0

    peer = core.peers.register(
        name="Community Head",
        head_url="http://127.0.0.1:8765",
        limbs=["place", "mesh"],
    )
    assert peer["peer"]["peer_id"].startswith("peer_")
    listed = core.peers.list_peers()
    assert len(listed["peers"]) == 1


def test_entitlements_activate_requires_key(tmp_path):
    core = ToolsCore(tmp_path / "tools", {"tools": {"entitlements": {"default_tier": "free"}}})
    free = core.entitlements.current()
    assert free["tier"] == "free"
    try:
        core.entitlements.activate(tier="pro", license_key="short")
        assert False, "expected ValueError"
    except ValueError as exc:
        assert "license_key" in str(exc)
    pro = core.entitlements.activate(tier="pro", license_key="pro-license-key-ok")
    assert pro["tier"] == "pro"


def test_ideas_ranked():
    payload = ideas_payload()
    assert payload["count"] >= 10
    assert TOP_TOOL_IDEAS[0]["id"] == "mission_board"
    ranks = [i["rank"] for i in TOP_TOOL_IDEAS]
    assert ranks == sorted(ranks)
    passport = next(i for i in TOP_TOOL_IDEAS if i["id"] == "agent_passport")
    assert passport["status"] == "installed"
    relay = next(i for i in TOP_TOOL_IDEAS if i["id"] == "live_relay")
    assert relay["status"] == "installed"
    battle = next(i for i in TOP_TOOL_IDEAS if i["id"] == "battle_bridge")
    assert battle["status"] == "installed"
    cron = next(i for i in TOP_TOOL_IDEAS if i["id"] == "scheduler_cron")
    assert cron["status"] == "installed"
    watchtower = next(i for i in TOP_TOOL_IDEAS if i["id"] == "watchtower")
    assert watchtower["status"] == "installed"
    treasury = next(i for i in TOP_TOOL_IDEAS if i["id"] == "treasury_splits")
    assert treasury["status"] == "installed"


def test_tools_api_via_controller(tmp_path):
    from mn2_limb_daemon.head.config import DEFAULT_CONFIG
    from mn2_limb_daemon.head.controller import ControllerApp
    from mn2_limb_daemon.head import tools_api

    cfg = deepcopy(DEFAULT_CONFIG)
    cfg["bind_host"] = "127.0.0.1"
    cfg["bind_port"] = 18780
    cfg["auto_tick"] = False
    cfg["persist_events"] = False
    cfg["limbs"] = {
        name: {"enabled": False, "mode": "dry_run", "data_dir": str(tmp_path), "auto_progress": False}
        for name in ("place", "mesh", "reputation", "referral", "sinks")
    }
    app = ControllerApp(cfg)
    # Point tools store at tmp
    app.tools = ToolsCore(tmp_path / "tools", cfg)

    code, payload = tools_api.handle_get(app, "/api/tools")
    assert code == 200
    assert payload["ok"] is True

    code, quote = tools_api.handle_post(
        app, "/api/tools/fee/quote", {"amount_mn2": 2.0, "kind": "economic"}
    )
    assert code == 200
    assert quote["fee_mn2"] > 0

    code, bought = tools_api.handle_post(
        app,
        "/api/tools/upgrades/purchase",
        {"upgrade_id": "feet_basic", "buyer_id": "cli-user"},
    )
    assert code == 200
    assert bought["purchase"]["upgrade_id"] == "feet_basic"

    code, issued = tools_api.handle_post(
        app,
        "/api/tools/passport/issue",
        {
            "agent_id": "api-alice",
            "display_name": "API Alice",
            "mn2_address": "JapiAlice",
            "limbs": ["place", "mesh"],
        },
    )
    assert code == 200
    assert issued["ok"] is True
    pid = issued["passport"]["passport_id"]
    code, verified = tools_api.handle_post(
        app, "/api/tools/passport/verify", {"passport_id": pid}
    )
    assert code == 200
    assert verified["verified"] is True
    code, listed = tools_api.handle_get(app, "/api/tools/passport")
    assert code == 200
    assert listed["active"] >= 1
