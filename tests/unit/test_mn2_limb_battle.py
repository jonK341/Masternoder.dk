"""Battle / casino outcome bridge — house sinks + mesh duels."""

from __future__ import annotations

from copy import deepcopy

from mn2_limb_daemon.tools import ToolsCore
from mn2_limb_daemon.tools.battle import BattleBridge
from mn2_limb_daemon.tools.store import JsonStore


def test_house_and_duel_routes(tmp_path):
    fees = []

    def fee_fn(amount: float, kind: str):
        q = {
            "ok": True,
            "fee_mn2": round(amount * 0.05, 8),
            "net_mn2": round(amount * 0.95, 8),
            "kind": kind,
            "waived": False,
        }
        fees.append(q)
        return q

    bridge = BattleBridge(
        JsonStore(tmp_path / "battle.json"),
        {"enabled": True, "house_id": "house", "default_route": "auto"},
        fee_fn=fee_fn,
    )
    house = bridge.settle_house(
        player_id="alice",
        game="battle_outcome",
        bet_mn2=1.0,
        outcome="loss",
        payout_mn2=0.0,
        bet_id="bet_1",
    )
    assert house["ok"] is True
    assert house["outcome"]["route"] == "sinks"
    assert house["outcome"]["contract_kind"] == "sink_terms"
    assert house["outcome"]["house_take_mn2"] == 1.0
    assert house["forward"]["sink_source"] == "casino"
    assert fees and fees[0]["kind"] == "battle_outcome"

    # Dedup by bet_id
    again = bridge.settle_house(
        player_id="alice",
        game="battle_outcome",
        bet_mn2=1.0,
        outcome="loss",
        bet_id="bet_1",
    )
    assert again["deduped"] is True

    duel = bridge.settle_duel(
        player_id="alice",
        opponent_id="bob",
        bet_mn2=0.5,
        winner_id="alice",
        game="arena_duel",
    )
    assert duel["outcome"]["route"] == "mesh"
    assert duel["outcome"]["contract_kind"] == "service"
    assert duel["outcome"]["payout_mn2"] == 1.0
    assert duel["outcome"]["result"] == "win"

    auto = bridge.settle(
        player_id="carol",
        opponent_id="dave",
        game="pvp",
        bet_mn2=0.2,
        outcome="loss",
        payout_mn2=0.0,
        route="auto",
    )
    assert auto["outcome"]["route"] == "mesh"

    listed = bridge.list_outcomes(route="sinks")
    assert listed["sinks"] >= 1
    assert listed["mesh"] >= 1


def test_tools_core_and_api_battle(tmp_path):
    from mn2_limb_daemon.head import tools_api
    from mn2_limb_daemon.head.config import DEFAULT_CONFIG
    from mn2_limb_daemon.head.controller import ControllerApp

    cfg = {
        "mn2_rpc_url": "http://127.0.0.1:9332",
        "tools": {
            "fee": {"enabled": True, "fee_bps": 100, "min_fee_mn2": 0.0001},
            "battle": {"enabled": True, "forward_to_limbs": False},
            "rate_limit": {"enabled": True, "max_per_minute": 100},
        },
    }
    core = ToolsCore(tmp_path / "tools", cfg)
    assert any(t["id"] == "battle_bridge" for t in core.catalog()["installed"])
    assert core.catalog()["battle"]["enabled"] is True

    app_cfg = deepcopy(DEFAULT_CONFIG)
    app_cfg["bind_host"] = "127.0.0.1"
    app_cfg["bind_port"] = 18782
    app_cfg["auto_tick"] = False
    app_cfg["persist_events"] = False
    app_cfg["limbs"] = {
        name: {"enabled": False, "mode": "dry_run", "data_dir": str(tmp_path), "auto_progress": False}
        for name in ("place", "mesh", "reputation", "referral", "sinks")
    }
    app = ControllerApp(app_cfg)
    app.tools = ToolsCore(tmp_path / "tools_api", cfg)

    code, house = tools_api.handle_post(
        app,
        "/api/tools/battle/house",
        {
            "player_id": "api_player",
            "game": "slots",
            "bet_mn2": 0.25,
            "outcome": "win",
            "payout_mn2": 0.5,
            "bet_id": "api_bet_1",
        },
    )
    assert code == 200
    assert house["ok"] is True
    assert house.get("forwarded") is True
    assert (house.get("contract") or {}).get("kind") == "sink_terms"

    code, duel = tools_api.handle_post(
        app,
        "/api/tools/battle/duel",
        {
            "player_id": "api_player",
            "opponent_id": "api_rival",
            "bet_mn2": 0.1,
            "winner_id": "api_rival",
            "game": "duel",
        },
    )
    assert code == 200
    assert duel["outcome"]["route"] == "mesh"
    assert (duel.get("contract") or {}).get("kind") == "service"

    code, status = tools_api.handle_get(app, "/api/tools/battle")
    assert code == 200
    assert status["outcomes"] >= 2
