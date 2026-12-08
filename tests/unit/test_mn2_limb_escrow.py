"""2-key escrow — dual-approval release/refund + optional multisig commitment."""

from __future__ import annotations

from copy import deepcopy

from mn2_limb_daemon.tools import ToolsCore
from mn2_limb_daemon.tools.escrow import EscrowVault
from mn2_limb_daemon.tools.store import JsonStore


def test_escrow_release_requires_both_approvals(tmp_path):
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

    vault = EscrowVault(
        JsonStore(tmp_path / "escrows.json"),
        {
            "pay_mode": "ledger",
            "require_both_approvals": True,
            "allow_operator_force": True,
            "try_multisig": True,
        },
        fee_fn=fee_fn,
    )
    opened = vault.open(
        buyer_id="buyer1",
        agent_id="agent1",
        amount_mn2=1.0,
        buyer_address="BbuyerAddr111",
        agent_address="AagentAddr222",
        title="Clip job",
    )
    esc = opened["escrow"]
    assert esc["status"] == "open"
    assert esc["multisig_available"] is True
    assert esc["multisig"]["nrequired"] == 2

    funded = vault.fund(esc["escrow_id"], self_fund=True)
    assert funded["escrow"]["status"] == "funded"
    assert funded["escrow"]["fund_txid"].startswith("ledger:escrow_fund:")

    try:
        vault.release(esc["escrow_id"])
        assert False, "expected approvals_incomplete"
    except ValueError as exc:
        assert "approvals_incomplete" in str(exc)

    vault.approve(esc["escrow_id"], party="buyer", action="release")
    mid = vault.approve(esc["escrow_id"], party="agent", action="release")
    assert mid["approvals_satisfied"] is True

    released = vault.release(esc["escrow_id"])
    assert released["escrow"]["status"] == "released"
    assert released["settlement"]["txid"].startswith("ledger:escrow_release:")
    assert released["settlement"]["fee_mn2"] == fees[-1]["fee_mn2"]


def test_escrow_refund_path(tmp_path):
    vault = EscrowVault(
        JsonStore(tmp_path / "escrows.json"),
        {"pay_mode": "ledger", "require_both_approvals": True},
    )
    opened = vault.open(buyer_id="b", agent_id="a", amount_mn2=0.5, buyer_address="Bb", agent_address="Aa")
    eid = opened["escrow"]["escrow_id"]
    vault.fund(eid, self_fund=True)
    vault.approve(eid, party="buyer", action="refund")
    vault.approve(eid, party="agent", action="refund")
    out = vault.refund(eid)
    assert out["escrow"]["status"] == "refunded"


def test_operator_force_release(tmp_path):
    vault = EscrowVault(
        JsonStore(tmp_path / "escrows.json"),
        {"pay_mode": "ledger", "require_both_approvals": True, "allow_operator_force": True},
    )
    opened = vault.open(buyer_id="b", agent_id="a", amount_mn2=0.2)
    eid = opened["escrow"]["escrow_id"]
    vault.fund(eid, self_fund=True)
    vault.dispute(eid, reason="stuck", party="buyer")
    out = vault.release(eid, operator_force=True)
    assert out["settlement"]["operator_force"] is True
    assert out["escrow"]["status"] == "released"


def test_tools_core_lists_escrow(tmp_path):
    core = ToolsCore(
        tmp_path / "tools",
        {"tools": {"escrow": {"enabled": True, "pay_mode": "ledger"}}},
    )
    assert "escrow" in {t["id"] for t in core.catalog()["installed"]}
    assert core.catalog()["escrow"]["model"] == "dual_approval_custodial"


def test_escrow_api_open_fund_release(tmp_path):
    from mn2_limb_daemon.contracts.store import ContractStore
    from mn2_limb_daemon.head.config import DEFAULT_CONFIG
    from mn2_limb_daemon.head.controller import ControllerApp
    from mn2_limb_daemon.head import tools_api

    cfg = deepcopy(DEFAULT_CONFIG)
    cfg["bind_host"] = "127.0.0.1"
    cfg["bind_port"] = 18782
    cfg["auto_tick"] = False
    cfg["persist_events"] = False
    cfg["tools"]["escrow"] = {
        "enabled": True,
        "pay_mode": "ledger",
        "require_both_approvals": True,
        "allow_operator_force": False,
        "try_multisig": True,
    }
    cfg["limbs"] = {
        name: {"enabled": False, "mode": "dry_run", "data_dir": str(tmp_path), "auto_progress": False}
        for name in ("place", "mesh", "reputation", "referral", "sinks")
    }
    app = ControllerApp(cfg)
    app.tools = ToolsCore(tmp_path / "tools", cfg)
    app.contracts = ContractStore(tmp_path / "contracts.json")

    code, opened = tools_api.handle_post(
        app,
        "/api/tools/escrow/open",
        {
            "buyer_id": "buyer_x",
            "agent_id": "agent_y",
            "amount_mn2": 0.25,
            "buyer_address": "BuyerAddrX",
            "agent_address": "AgentAddrY",
            "title": "API escrow",
        },
    )
    assert code == 200
    assert opened.get("contract") is not None
    eid = opened["escrow"]["escrow_id"]
    assert opened["escrow"]["multisig_available"] is True

    code, funded = tools_api.handle_post(
        app, "/api/tools/escrow/fund", {"escrow_id": eid, "self_fund": True}
    )
    assert code == 200
    assert funded["escrow"]["status"] == "funded"

    tools_api.handle_post(
        app,
        "/api/tools/escrow/approve",
        {"escrow_id": eid, "party": "buyer", "action": "release", "party_id": "buyer_x"},
    )
    tools_api.handle_post(
        app,
        "/api/tools/escrow/approve",
        {"escrow_id": eid, "party": "agent", "action": "release", "party_id": "agent_y"},
    )
    code, released = tools_api.handle_post(app, "/api/tools/escrow/release", {"escrow_id": eid})
    assert code == 200
    assert released["escrow"]["status"] == "released"
    assert released.get("settle_contract") is not None
