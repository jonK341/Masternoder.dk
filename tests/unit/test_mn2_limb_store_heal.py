"""Limb JSON stores recover when durable files have concatenated dumps."""

from __future__ import annotations

import json

from mn2_limb_daemon.contracts.store import ContractStore
from mn2_limb_daemon.json_file import load_json_object
from mn2_limb_daemon.limbs.mesh_store import MeshStore
from mn2_limb_daemon.limbs.place_store import PlaceStore
from mn2_limb_daemon.limbs.referral_store import ReferralStore
from mn2_limb_daemon.limbs.reputation_store import ReputationStore
from mn2_limb_daemon.limbs.sinks_store import SinksStore
from mn2_limb_daemon.tools.store import JsonStore


def _write_concat(path, first: dict, second: dict) -> None:
    path.write_text(
        json.dumps(first, indent=2) + "\n" + json.dumps(second, indent=2) + "\n",
        encoding="utf-8",
    )


def test_load_json_object_merges_calls_without_forcing_jobs(tmp_path):
    path = tmp_path / "mesh_calls.json"
    first = {"calls": {"call_a": {"call_id": "call_a", "status": "open", "updated_at": 1.0}}}
    second = {
        "calls": {
            "call_a": {"call_id": "call_a", "status": "paid", "updated_at": 9.0},
            "call_b": {"call_id": "call_b", "status": "open", "updated_at": 2.0},
        }
    }
    _write_concat(path, first, second)

    data = load_json_object(path, default={"calls": {}})
    assert data.get("_recovered_from_corrupt")
    assert not data.get("jobs")
    assert set(data["calls"]) == {"call_a", "call_b"}
    assert data["calls"]["call_a"]["status"] == "paid"
    healed = json.loads(path.read_text(encoding="utf-8"))
    assert "jobs" not in healed
    assert set(healed["calls"]) == {"call_a", "call_b"}


def test_mesh_store_boots_after_concatenated_dump(tmp_path):
    path = tmp_path / "mesh_calls.json"
    blob = {
        "calls": {
            "call_x": {
                "call_id": "call_x",
                "status": "open",
                "created_at": 1.0,
                "updated_at": 1.0,
            }
        }
    }
    _write_concat(path, blob, blob)
    store = MeshStore(path)
    assert store.pending_count() == 1
    assert store.get("call_x")["status"] == "open"
    store.update_fields("call_x", status="paid")
    json.loads(path.read_text(encoding="utf-8"))


def test_referral_reputation_sinks_contract_and_tools_heal(tmp_path):
    ref = tmp_path / "referral_ledger.json"
    _write_concat(
        ref,
        {"referrals": {"ref_a": {"referral_id": "ref_a", "status": "qualified", "updated_at": 1}}},
        {"referrals": {"ref_a": {"referral_id": "ref_a", "status": "paid", "updated_at": 2}}},
    )
    assert ReferralStore(ref).get("ref_a")["status"] == "paid"

    stakes = tmp_path / "reputation_stakes.json"
    _write_concat(
        stakes,
        {"stakes": {"stake_a": {"stake_id": "stake_a", "status": "pending", "updated_at": 1}}},
        {"stakes": {"stake_a": {"stake_id": "stake_a", "status": "active", "updated_at": 2}}},
    )
    assert ReputationStore(stakes).get("stake_a")["status"] == "active"

    sinks = tmp_path / "sinks_ledger.json"
    _write_concat(
        sinks,
        {"sinks": {"sink_a": {"sink_id": "sink_a", "status": "pending", "updated_at": 1}}},
        {"sinks": {"sink_a": {"sink_id": "sink_a", "status": "sent", "updated_at": 2}}},
    )
    assert SinksStore(sinks).get("sink_a")["status"] == "sent"

    contracts = tmp_path / "limb_contracts.json"
    _write_concat(
        contracts,
        {"contracts": {"ctr_a": {"contract_id": "ctr_a", "status": "active", "updated_at": 1}}},
        {"contracts": {"ctr_a": {"contract_id": "ctr_a", "status": "settled", "updated_at": 2}}},
    )
    assert ContractStore(contracts).get("ctr_a")["status"] == "settled"

    tools = tmp_path / "tools_state.json"
    _write_concat(tools, {"fee": {"enabled": 0}}, {"fee": {"enabled": 1}, "extra": 1})
    state = JsonStore(tools, default={}).get()
    assert state["fee"]["enabled"] == 1
    assert state["extra"] == 1
    json.loads(tools.read_text(encoding="utf-8"))


def test_place_store_still_heals(tmp_path):
    path = tmp_path / "place_jobs.json"
    blob = {"jobs": {"job_x": {"job_id": "job_x", "status": "open", "created_at": 1.0, "updated_at": 1.0}}}
    _write_concat(path, blob, blob)
    assert PlaceStore(path).get("job_x")["status"] == "open"
