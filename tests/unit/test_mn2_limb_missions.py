"""Mission board — claim → submit → approve with fee + contract hooks."""

from __future__ import annotations

from copy import deepcopy

from mn2_limb_daemon.tools import ToolsCore
from mn2_limb_daemon.tools.missions import DEFAULT_MISSIONS, MissionBoard
from mn2_limb_daemon.tools.store import JsonStore


def test_default_missions_seeded(tmp_path):
    board = MissionBoard(JsonStore(tmp_path / "missions.json"))
    listed = board.list_board()
    assert listed["ok"] is True
    ids = {m["mission_id"] for m in listed["missions"]}
    assert ids >= set(DEFAULT_MISSIONS.keys())


def test_claim_submit_approve_ledger_flow(tmp_path):
    fees = []

    def fee_fn(amount: float, kind: str):
        q = {
            "ok": True,
            "fee_mn2": round(amount * 0.01, 8),
            "net_mn2": round(amount * 0.99, 8),
            "kind": kind,
            "waived": False,
        }
        fees.append(q)
        return q

    board = MissionBoard(
        JsonStore(tmp_path / "missions.json"),
        {"pay_mode": "ledger", "auto_pay_on_approve": True, "require_pay_address": False},
        fee_fn=fee_fn,
    )
    claimed = board.claim("welcome_mesh", agent_id="agent_a", pay_address="")
    asg = claimed["assignment"]
    assert asg["status"] == "claimed"
    assert asg["assignment_id"].startswith("asg_")

    submitted = board.submit(asg["assignment_id"], proof="call_demo_1", note="mesh ok")
    assert submitted["assignment"]["status"] == "submitted"

    paid = board.approve(asg["assignment_id"])
    assert paid["assignment"]["status"] == "paid"
    assert paid["payout"]["txid"].startswith("ledger:mission:")
    assert paid["payout"]["fee_mn2"] == fees[-1]["fee_mn2"]
    assert paid["payout"]["net_mn2"] == fees[-1]["net_mn2"]


def test_cannot_double_claim(tmp_path):
    board = MissionBoard(
        JsonStore(tmp_path / "missions.json"),
        {"pay_mode": "ledger", "require_pay_address": False},
    )
    board.claim("welcome_place", agent_id="u1")
    try:
        board.claim("welcome_place", agent_id="u1")
        assert False, "expected ValueError"
    except ValueError as exc:
        assert "already_claimed" in str(exc)


def test_tools_core_missions_in_catalog(tmp_path):
    core = ToolsCore(
        tmp_path / "tools",
        {
            "tools": {
                "missions": {"enabled": True, "pay_mode": "ledger", "require_pay_address": False},
                "fee": {"enabled": True, "fee_bps": 100},
            }
        },
    )
    cat = core.catalog()
    assert "mission_board" in {t["id"] for t in cat["installed"]}
    assert cat["missions"]["mission_count"] >= 6


def test_missions_api_claim_opens_contract(tmp_path):
    from mn2_limb_daemon.head.config import DEFAULT_CONFIG
    from mn2_limb_daemon.head.controller import ControllerApp
    from mn2_limb_daemon.head import tools_api

    cfg = deepcopy(DEFAULT_CONFIG)
    cfg["bind_host"] = "127.0.0.1"
    cfg["bind_port"] = 18781
    cfg["auto_tick"] = False
    cfg["persist_events"] = False
    cfg["tools"]["missions"] = {
        "enabled": True,
        "pay_mode": "ledger",
        "require_pay_address": False,
        "auto_pay_on_approve": True,
    }
    cfg["limbs"] = {
        name: {"enabled": False, "mode": "dry_run", "data_dir": str(tmp_path), "auto_progress": False}
        for name in ("place", "mesh", "reputation", "referral", "sinks")
    }
    from mn2_limb_daemon.contracts.store import ContractStore

    app = ControllerApp(cfg)
    app.tools = ToolsCore(tmp_path / "tools", cfg)
    app.contracts = ContractStore(tmp_path / "contracts.json")

    code, board = tools_api.handle_get(app, "/api/tools/missions")
    assert code == 200
    assert len(board["missions"]) >= 6

    code, claimed = tools_api.handle_post(
        app,
        "/api/tools/missions/claim",
        {"mission_id": "contract_keeper", "agent_id": "scout1"},
    )
    assert code == 200
    assert claimed["assignment"]["status"] == "claimed"
    assert claimed.get("contract") is not None
    assert claimed["contract"]["kind"] == "job"

    asg_id = claimed["assignment"]["assignment_id"]
    code, submitted = tools_api.handle_post(
        app,
        "/api/tools/missions/submit",
        {"assignment_id": asg_id, "proof": "ctr_testproof"},
    )
    assert code == 200
    assert submitted["assignment"]["status"] == "submitted"

    code, paid = tools_api.handle_post(
        app,
        "/api/tools/missions/approve",
        {"assignment_id": asg_id},
    )
    assert code == 200
    assert paid["assignment"]["status"] == "paid"
    assert paid["payout"]["txid"].startswith("ledger:mission:")
    assert paid.get("payout_contract") is not None
