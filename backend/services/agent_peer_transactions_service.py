"""
Agent-to-agent MN2 mesh — cron-driven on-chain transfers between agent wallets.

Each agent gets a stable deposit address via user_id `agent:{agent_id}`.
The platform hot wallet sends dust MN2 to the recipient's address; txs are
logged as peer transfers (from_agent → to_agent) for chain activity + monitoring.
"""
from __future__ import annotations

import itertools
import json
import os
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

_BASE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_STATE_FILE = os.path.join(_BASE, "data", "mn2_agent_peer_tx_state.json")
_CFG_FILE = os.path.join(_BASE, "data", "mn2_config.json")

# Platform agents that participate in the mesh when no bound_user_id is set.
_MESH_AGENT_IDS = (
    "monitoring_agent",
    "battle_strategy_agent",
    "analytics_agent",
    "content_generator_agent",
    "security_agent",
    "ai_intelligence_agent",
    "mn2_scout",
    "mn2_curator",
    "casino_kelly_agent",
    "casino_safe_grinder",
    "casino_meta_oracle",
    "arb_agent_internal",
    "arb_agent_payments",
    "ai_market_trader",
)


def _utc_day() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _read_json(path: str) -> dict:
    if not os.path.isfile(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _write_json(path: str, data: dict) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, path)


def peer_config() -> Dict[str, Any]:
    root = _read_json(_CFG_FILE)
    peer = root.get("agent_peer_transactions") if isinstance(root.get("agent_peer_transactions"), dict) else {}
    chain = root.get("chain_reward_payouts") if isinstance(root.get("chain_reward_payouts"), dict) else {}
    return {
        "enabled": bool(peer.get("enabled", True)),
        "amount_mn2": float(peer.get("amount_mn2") or 0.00001),
        "max_per_run": int(peer.get("max_per_run") or 50),
        "max_per_pair_per_day": int(peer.get("max_per_pair_per_day") or 24),
        "user_id_prefix": str(peer.get("user_id_prefix") or "agent:"),
        "chain_enabled": bool(chain.get("enabled", False)),
        "min_chain_mn2": float(chain.get("min_amount_mn2") or 0.00001),
    }


def agent_peer_mesh_enabled() -> bool:
    cfg = peer_config()
    return cfg["enabled"] and cfg["chain_enabled"]


def _agent_user_id(agent_id: str, prefix: str) -> str:
    aid = str(agent_id or "").strip()
    if not aid:
        return ""
    if aid.startswith(prefix):
        return aid
    return f"{prefix}{aid}"


def discover_mesh_agents() -> List[Dict[str, str]]:
    """Collect unique agents from wallet config, casino, crypto shop, and settlement map."""
    seen: Dict[str, Dict[str, str]] = {}
    prefix = peer_config()["user_id_prefix"]

    def add(agent_id: str, user_id: Optional[str] = None, source: str = "default") -> None:
        aid = str(agent_id or "").strip()
        if not aid or aid in ("platform_treasury", "agent_treasury"):
            return
        uid = (user_id or "").strip() or _agent_user_id(aid, prefix)
        if aid not in seen:
            seen[aid] = {"agent_id": aid, "user_id": uid, "source": source}

    for aid in _MESH_AGENT_IDS:
        add(aid, source="mesh_defaults")

    try:
        from backend.services.agent_mn2_settlement_service import _AGENT_MAP
        for system, aid in (_AGENT_MAP or {}).items():
            add(aid, source=f"settlement:{system}")
    except Exception:
        pass

    try:
        from backend.services.agent_wallet_service import list_wallets
        for row in list_wallets() or []:
            add(row.get("agent_id") or "", source="agent_wallets")
    except Exception:
        pass

    path = os.path.join(_BASE, "data", "agent_crypto_wallet_agents.json")
    raw = _read_json(path)
    agents = raw.get("agents") if isinstance(raw.get("agents"), list) else []
    for a in agents:
        if not isinstance(a, dict):
            continue
        aid = (a.get("id") or "").strip()
        uid = (a.get("bound_user_id") or a.get("user_id") or "").strip()
        add(aid, uid or None, source="crypto_wallet_agents")

    casino_path = os.path.join(_BASE, "data", "casino_agents.json")
    casino = _read_json(casino_path)
    for aid, row in (casino or {}).items():
        if isinstance(row, dict):
            add(aid, row.get("user_id"), source="casino_agents")

    acct_dir = os.path.join(_BASE, "data", "crypto_exchange", "agent_accounts")
    if os.path.isdir(acct_dir):
        for name in os.listdir(acct_dir):
            if not name.endswith(".json"):
                continue
            row = _read_json(os.path.join(acct_dir, name))
            aid = (row.get("agent_id") or name.replace(".json", "")).strip()
            uid = (row.get("user_id") or row.get("wallet_user_id") or "").strip()
            add(aid, uid or None, source="exchange_agent")

    return list(seen.values())


def _resolve_addresses(agents: List[Dict[str, str]]) -> List[Dict[str, str]]:
    from backend.services.mn2_wallet_service import get_or_create_deposit_address

    out: List[Dict[str, str]] = []
    for row in agents:
        uid = row.get("user_id") or ""
        res = get_or_create_deposit_address(uid)
        if not res.get("success"):
            continue
        addr = (res.get("deposit_address") or "").strip()
        if not addr:
            continue
        out.append({**row, "address": addr})
    return out


def list_mesh_agent_wallets(provision: bool = True) -> Dict[str, Any]:
    """Return mesh agents with distinct deposit addresses and in-app MN2 balances."""
    from backend.services.mn2_wallet_service import get_balance, list_user_addresses, get_or_create_deposit_address

    agents = discover_mesh_agents()
    resolved: List[Dict[str, str]] = []
    for row in agents:
        uid = (row.get("user_id") or "").strip()
        if not uid:
            continue
        addr = (row.get("address") or "").strip()
        if not addr:
            listed = list_user_addresses(uid)
            rows = listed.get("addresses") or []
            if rows and isinstance(rows[0], dict):
                addr = (rows[0].get("address") or "").strip()
            if not addr:
                primary = (listed.get("deposit_address") or "").strip() if isinstance(listed, dict) else ""
                addr = primary
        if not addr and provision:
            created = get_or_create_deposit_address(uid)
            addr = (created.get("deposit_address") or "").strip() if created.get("success") else ""
        resolved.append({**row, "address": addr})
    agents = resolved

    out_rows: List[Dict[str, Any]] = []
    seen_addrs: Dict[str, str] = {}
    for row in agents:
        aid = row.get("agent_id") or ""
        uid = row.get("user_id") or ""
        addr = (row.get("address") or "").strip()
        if not aid:
            continue
        if addr and addr in seen_addrs and seen_addrs[addr] != aid:
            continue
        if addr:
            seen_addrs[addr] = aid
        bal = get_balance(uid) if uid else {"success": False}
        mn2_balance = float(bal.get("mn2_balance") or 0) if bal.get("success") else 0.0
        try:
            from backend.services.agent_wallet_service import get_balance as agent_ledger_balance
            internal = float(agent_ledger_balance(aid) or 0)
        except Exception:
            internal = 0.0
        out_rows.append({
            "agent_id": aid,
            "user_id": uid,
            "address": addr or None,
            "address_pending": not bool(addr),
            "mn2_balance": mn2_balance,
            "internal_balance": internal,
            "source": row.get("source") or "",
        })

    out_rows.sort(key=lambda r: (r.get("agent_id") or "").lower())
    unique_addrs = len({r["address"] for r in out_rows if r.get("address")})
    return {
        "success": True,
        "agents": out_rows,
        "count": len(out_rows),
        "unique_addresses": unique_addrs,
        "mesh_enabled": agent_peer_mesh_enabled(),
    }


def provision_mesh_agent_wallets() -> Dict[str, Any]:
    """Ensure every mesh agent has its own deposit address (agent:{agent_id})."""
    listed = list_mesh_agent_wallets(provision=True)
    return {
        "success": True,
        "provisioned": listed.get("count") or 0,
        "unique_addresses": listed.get("unique_addresses") or 0,
        "agents": listed.get("agents") or [],
    }


def _pair_key(from_id: str, to_id: str) -> str:
    return f"{from_id}->{to_id}"


def _directed_pairs(agent_ids: List[str]) -> List[Tuple[str, str]]:
    pairs: List[Tuple[str, str]] = []
    for a, b in itertools.permutations(agent_ids, 2):
        pairs.append((a, b))
    return pairs


def _load_state() -> dict:
    return _read_json(_STATE_FILE)


def _save_state(state: dict) -> None:
    _write_json(_STATE_FILE, state)


def _pair_daily_count(state: dict, from_id: str, to_id: str) -> int:
    day = _utc_day()
    pairs = state.get("pair_counts") if isinstance(state.get("pair_counts"), dict) else {}
    row = pairs.get(_pair_key(from_id, to_id)) if isinstance(pairs.get(_pair_key(from_id, to_id)), dict) else {}
    if row.get("date") != day:
        return 0
    try:
        return int(row.get("count") or 0)
    except (TypeError, ValueError):
        return 0


def _bump_pair_count(state: dict, from_id: str, to_id: str) -> None:
    day = _utc_day()
    pairs = state.setdefault("pair_counts", {})
    key = _pair_key(from_id, to_id)
    row = pairs.setdefault(key, {})
    if row.get("date") != day:
        row["date"] = day
        row["count"] = 0
    row["count"] = int(row.get("count") or 0) + 1


def _send_peer_tx(
    from_agent: Dict[str, str],
    to_agent: Dict[str, str],
    amount: float,
    *,
    slot: int,
    dry_run: bool = False,
) -> Dict[str, Any]:
    ref = f"agent-peer:{from_agent['agent_id']}:{to_agent['agent_id']}:{datetime.now(timezone.utc).strftime('%Y%m%d%H')}:{slot}"
    if dry_run:
        return {
            "success": True,
            "dry_run": True,
            "reference": ref,
            "from_agent": from_agent["agent_id"],
            "to_agent": to_agent["agent_id"],
            "address": to_agent.get("address"),
            "amount": amount,
        }

    from backend.services.mn2_chain_rewards_service import chain_payouts_enabled
    from backend.services.mn2_ledger import append_entry, is_txid_processed

    if not chain_payouts_enabled():
        return {"success": False, "error": "chain_payouts_disabled"}

    ref_key = f"chain-peer:{ref}"
    if is_txid_processed(ref_key):
        return {"success": True, "duplicate": True, "reference": ref}

    from backend.services.mn2_rpc_client import sendtoaddress

    send = sendtoaddress(to_agent["address"], round(amount, 8))
    if send.get("error"):
        return {"success": False, "error": send.get("error"), "reference": ref}
    txid = (send.get("result") or "").strip()
    if not txid:
        return {"success": False, "error": "rpc_no_txid", "reference": ref}

    meta = {
        "reference": ref,
        "from_agent": from_agent["agent_id"],
        "to_agent": to_agent["agent_id"],
        "to_user_id": to_agent.get("user_id"),
        "cron": True,
        "peer_mesh": True,
        "chain_paid": True,
        "chain_txid": txid,
    }
    append_entry(
        user_id=to_agent.get("user_id") or to_agent["agent_id"],
        entry_type="agent_peer_transaction",
        amount=amount,
        txid=txid,
        address=to_agent.get("address"),
        metadata=meta,
    )

    try:
        from backend.services.agent_db_service import agent_db_service
        agent_db_service.record_agent_activity(
            user_id=to_agent.get("user_id") or "platform_mn2",
            agent_id=from_agent["agent_id"],
            action="agent_peer_send",
            skill="mn2_peer_mesh",
            xp_gained=2,
            points_gained=amount,
            metadata=meta,
        )
        agent_db_service.record_agent_activity(
            user_id=to_agent.get("user_id") or "platform_mn2",
            agent_id=to_agent["agent_id"],
            action="agent_peer_receive",
            skill="mn2_peer_mesh",
            xp_gained=2,
            points_gained=amount,
            metadata=meta,
        )
    except Exception:
        pass

    limb_mesh: Dict[str, Any] = {}
    try:
        from backend.services.mn2_limb_head_bridge import notify_mesh_hire

        limb_mesh = notify_mesh_hire(
            caller_id=from_agent["agent_id"],
            provider_id=to_agent["agent_id"],
            amount_mn2=amount,
            service="agent_peer_mesh",
            txid=txid,
            caller_address=str(from_agent.get("address") or ""),
            provider_address=str(to_agent.get("address") or ""),
            payload=ref,
        )
    except Exception as ex:  # noqa: BLE001
        limb_mesh = {"ok": False, "error": str(ex)}

    return {
        "success": True,
        "txid": txid,
        "reference": ref,
        "from_agent": from_agent["agent_id"],
        "to_agent": to_agent["agent_id"],
        "amount": amount,
        "limb_mesh": limb_mesh,
    }


def _resolve_two_agents(orchestrator_id: str, worker_id: str) -> Tuple[Optional[Dict[str, str]], Optional[Dict[str, str]]]:
    prefix = peer_config()["user_id_prefix"]
    agents = _resolve_addresses(discover_mesh_agents())
    by_id = {a["agent_id"]: a for a in agents}

    def pick(agent_id: str) -> Optional[Dict[str, str]]:
        if agent_id in by_id:
            return by_id[agent_id]
        uid = _agent_user_id(agent_id, prefix)
        res = None
        try:
            from backend.services.mn2_wallet_service import get_or_create_deposit_address
            res = get_or_create_deposit_address(uid)
        except Exception:
            res = None
        addr = (res.get("deposit_address") or "").strip() if isinstance(res, dict) and res.get("success") else ""
        if not addr:
            return None
        return {"agent_id": agent_id, "user_id": uid, "address": addr, "source": "assignment_provision"}

    return pick(orchestrator_id), pick(worker_id)


def fire_aggregator_assignment_transfers(
    user_id: str,
    orchestrator_agent_id: str,
    worker_agent_id: str,
    *,
    aggregator_id: str = "",
    burst: int = 5,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """
    On completing an aggregator assignment, fire a burst of agent→agent MN2 transfers
    (each is a separate on-chain tx when chain payouts are enabled).
    """
    cfg = peer_config()
    burst = max(1, min(int(burst), 20))
    out: Dict[str, Any] = {
        "success": True,
        "user_id": user_id,
        "aggregator_id": aggregator_id,
        "orchestrator_agent": orchestrator_agent_id,
        "worker_agent": worker_agent_id,
        "burst_requested": burst,
        "attempted": 0,
        "on_chain": 0,
        "transfers": [],
        "errors": [],
    }

    if not cfg["enabled"]:
        out["skipped_reason"] = "agent_peer_transactions_disabled"
        return out

    provision_mesh_agent_wallets()
    from_agent, to_agent = _resolve_two_agents(orchestrator_agent_id, worker_agent_id)
    if not from_agent or not to_agent:
        out["success"] = False
        out["skipped_reason"] = "missing_agent_addresses"
        return out

    chain_ok = cfg["chain_enabled"] or dry_run
    if not chain_ok:
        out["skipped_reason"] = "chain_reward_payouts_disabled"
        dry_run = True

    amount = max(cfg["amount_mn2"], cfg["min_chain_mn2"])
    state = _load_state()

    for slot in range(burst):
        if _pair_daily_count(state, from_agent["agent_id"], to_agent["agent_id"]) >= cfg["max_per_pair_per_day"]:
            out["errors"].append("pair_daily_cap")
            break
        out["attempted"] += 1
        try:
            res = _send_peer_tx(from_agent, to_agent, amount, slot=slot, dry_run=dry_run)
            if res.get("txid"):
                out["on_chain"] += 1
                out["transfers"].append(
                    {
                        "from": from_agent["agent_id"],
                        "to": to_agent["agent_id"],
                        "txid": res["txid"],
                        "amount": amount,
                        "aggregator_id": aggregator_id,
                    }
                )
                _bump_pair_count(state, from_agent["agent_id"], to_agent["agent_id"])
            elif res.get("dry_run"):
                out["transfers"].append(
                    {
                        "from": from_agent["agent_id"],
                        "to": to_agent["agent_id"],
                        "dry_run": True,
                        "amount": amount,
                    }
                )
            else:
                out["errors"].append(res.get("error") or "send_failed")
        except Exception as exc:
            out["errors"].append(str(exc)[:120])

    if not dry_run:
        state.setdefault("assignment_runs", []).append(
            {
                "at": datetime.now(timezone.utc).isoformat(),
                "user_id": user_id,
                "aggregator_id": aggregator_id,
                "on_chain": out["on_chain"],
            }
        )
        state["assignment_runs"] = state["assignment_runs"][-100:]
        _save_state(state)

    if out["errors"] and out["on_chain"] == 0 and not out["transfers"]:
        out["success"] = False
    return out


def run_agent_peer_mesh(
    *,
    max_txs: Optional[int] = None,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """
    Rotate through agent→agent pairs and fire on-chain dust transfers.
    With N agents, up to N*(N-1) directed pairs per full cycle.
    """
    cfg = peer_config()
    out: Dict[str, Any] = {
        "success": True,
        "enabled": cfg["enabled"],
        "chain_enabled": cfg["chain_enabled"],
        "dry_run": dry_run,
        "agents": 0,
        "attempted": 0,
        "on_chain": 0,
        "skipped": 0,
        "errors": [],
        "txids": [],
        "transfers": [],
    }

    if not cfg["enabled"]:
        out["skipped_reason"] = "agent_peer_transactions_disabled"
        return out
    if not cfg["chain_enabled"] and not dry_run:
        out["skipped_reason"] = "chain_reward_payouts_disabled"
        out["success"] = False
        return out

    provision_mesh_agent_wallets()
    agents = _resolve_addresses(discover_mesh_agents())
    out["agents"] = len(agents)
    out["unique_addresses"] = len({a.get("address") for a in agents if a.get("address")})
    if len(agents) < 2:
        out["skipped_reason"] = "need_at_least_two_agents_with_addresses"
        out["success"] = False
        return out

    by_id = {a["agent_id"]: a for a in agents}
    pairs = _directed_pairs(list(by_id.keys()))
    if not pairs:
        out["skipped_reason"] = "no_pairs"
        return out

    cap = max_txs if max_txs is not None else cfg["max_per_run"]
    cap = max(1, min(cap, 200))
    amount = max(cfg["amount_mn2"], cfg["min_chain_mn2"])

    state = _load_state()
    try:
        start_idx = int(state.get("pair_cursor") or 0)
    except (TypeError, ValueError):
        start_idx = 0

    slot = 0
    idx = start_idx % len(pairs)
    tried = 0

    while out["attempted"] < cap and tried < len(pairs) * 2:
        from_id, to_id = pairs[idx]
        idx = (idx + 1) % len(pairs)
        tried += 1

        if _pair_daily_count(state, from_id, to_id) >= cfg["max_per_pair_per_day"]:
            out["skipped"] += 1
            continue

        from_agent = by_id[from_id]
        to_agent = by_id[to_id]
        out["attempted"] += 1
        try:
            res = _send_peer_tx(from_agent, to_agent, amount, slot=slot, dry_run=dry_run)
            slot += 1
            if res.get("txid"):
                out["on_chain"] += 1
                out["txids"].append(res["txid"])
                out["transfers"].append(
                    {"from": from_id, "to": to_id, "txid": res["txid"], "amount": amount}
                )
                _bump_pair_count(state, from_id, to_id)
            elif res.get("duplicate"):
                out["skipped"] += 1
            elif res.get("dry_run"):
                out["transfers"].append({"from": from_id, "to": to_id, "dry_run": True, "amount": amount})
            else:
                out["errors"].append(f"{from_id}->{to_id}:{res.get('error') or 'failed'}")
        except Exception as e:
            out["errors"].append(f"{from_id}->{to_id}:{str(e)[:120]}")

    if not dry_run:
        state["pair_cursor"] = idx
        state.setdefault("runs", []).append(
            {
                "at": datetime.now(timezone.utc).isoformat(),
                "agents": len(agents),
                "on_chain": out["on_chain"],
            }
        )
        state["runs"] = state["runs"][-50:]
        _save_state(state)

    if out["errors"] and out["on_chain"] == 0:
        out["success"] = False
    return out
