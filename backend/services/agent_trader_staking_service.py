"""Trader agent staking pool bootstrap — stake treasury-funded agents into MN2 pool."""
from __future__ import annotations

import hashlib
from typing import Any, Dict, List, Optional

import backend.services.mn2_staking_agents_service as staking_agents
import backend.services.mn2_staking_service as staking
from backend.services.agent_wallet_service import (
    credit as credit_agent_wallet,
    get_balance as agent_wallet_balance,
    get_treasury,
)


def _trader_cfg() -> Dict[str, Any]:
    cfg = staking.get_config()
    ta = cfg.get("trader_agents") if isinstance(cfg.get("trader_agents"), dict) else {}
    return ta


def trader_agent_ids() -> List[str]:
    treasury = get_treasury()
    count = int(treasury.get("trader_agent_count") or 6)
    return [f"trader_agent_{i + 1}" for i in range(count)]


def is_trader_agent(user_id: str) -> bool:
    uid = (user_id or "").strip()
    return uid.startswith("trader_agent_") and uid in trader_agent_ids()


def target_stake_for_agent(agent_id: str) -> float:
    ta = _trader_cfg()
    base = float(ta.get("target_stake_mn2") or 1000)
    variance = int(ta.get("stake_variance_mn2") or 0)
    if variance <= 0:
        minimum = float(ta.get("min_target_stake_mn2") or base or 1000)
        return round(max(minimum, base), 8)
    h = int(hashlib.sha256(agent_id.encode("utf-8")).hexdigest()[:8], 16)
    jitter = (h % (2 * variance + 1)) - variance
    minimum = float(ta.get("min_target_stake_mn2") or 1000)
    return round(max(minimum, base + jitter), 8)


def ensure_trader_agent_address(agent_id: str) -> Dict[str, Any]:
    """One daemon deposit address per trader agent (framed primary)."""
    aid = (agent_id or "").strip()
    if not aid:
        return {"success": False, "error": "agent_id required", "deposit_address": None}
    try:
        from backend.services.mn2_wallet_service import list_user_addresses

        listed = list_user_addresses(aid)
        rows = listed.get("addresses") or []
        existing = None
        if rows and isinstance(rows[0], dict):
            existing = (rows[0].get("address") or "").strip() or None
        if existing:
            return {"success": True, "agent_id": aid, "deposit_address": existing, "reused": True}
    except Exception:
        pass
    try:
        from backend.services.mn2_onchain_wallet import ensure_user_address

        created = ensure_user_address(aid)
    except Exception as exc:
        return {
            "success": False,
            "agent_id": aid,
            "error": str(exc),
            "code": "address_exception",
            "deposit_address": None,
        }
    if not created.get("success"):
        return {
            "success": False,
            "agent_id": aid,
            "error": created.get("error") or "address_failed",
            "code": created.get("code"),
            "deposit_address": None,
        }
    return {
        "success": True,
        "agent_id": aid,
        "deposit_address": created.get("deposit_address"),
        "label": created.get("label"),
        "reused": False,
    }


def fund_trader_agent_to_target(agent_id: str, *, target: Optional[float] = None) -> Dict[str, Any]:
    """Credit points (+ mirror agent wallet) so liquid+staked can reach the stake target."""
    aid = (agent_id or "").strip()
    want = float(target if target is not None else target_stake_for_agent(aid))
    bal, staked = staking.get_balances(aid)
    have = round(float(bal or 0) + float(staked or 0), 8)
    gap = round(max(0.0, want - have), 8)
    if gap <= 0:
        return {"success": True, "agent_id": aid, "funded": 0.0, "balance": have, "target": want}
    ref = f"trader-stake-fund:{aid}:{want}"
    points = staking._points().add_points(
        aid,
        "mn2_balance",
        gap,
        source="trader_stake_bootstrap",
        metadata={"reference": ref, "agent_id": aid, "target": want},
    )
    if not points.get("success", True) or points.get("duplicate"):
        return {
            "success": False,
            "agent_id": aid,
            "funded": 0.0,
            "error": points.get("error") or "points_credit_failed",
            "points": points,
            "target": want,
        }
    credited = credit_agent_wallet(aid, gap, reference=ref, source="trader_stake_bootstrap")
    bal_after, staked_after = staking.get_balances(aid)
    return {
        "success": True,
        "agent_id": aid,
        "funded": gap,
        "credit": credited,
        "target": want,
        "balance": round(float(bal_after or 0) + float(staked_after or 0), 8),
        "wallet_balance": agent_wallet_balance(aid),
    }


def sync_trader_wallet_to_points(agent_id: str) -> Dict[str, Any]:
    """Align unified_points mn2_balance with agent_wallets ledger for a trader agent."""
    agent_id = (agent_id or "").strip()
    wallet_bal = agent_wallet_balance(agent_id)
    bal, _staked = staking.get_balances(agent_id)
    delta = round(wallet_bal - bal, 8)
    if abs(delta) < 1e-8:
        return {"success": True, "agent_id": agent_id, "synced": False, "balance": wallet_bal}
    r = staking._points().add_points(
        agent_id,
        "mn2_balance",
        delta,
        source="agent_wallet_sync",
        metadata={"reference": f"wallet-sync:{agent_id}", "agent_id": agent_id},
    )
    return {
        "success": bool(r.get("success", True)),
        "agent_id": agent_id,
        "synced": not r.get("duplicate"),
        "delta": delta,
        "balance": wallet_bal,
    }


def _policy_for_agent(agent_id: str, target: float) -> Dict[str, Any]:
    ta = _trader_cfg()
    keep = float(ta.get("keep_balance_min_mn2") if ta.get("keep_balance_min_mn2") is not None else 0)
    mult = float(ta.get("max_staked_multiplier") if ta.get("max_staked_multiplier") is not None else 1.0)
    override = float(ta.get("max_stake_per_user_override") or 0)
    max_staked = round(target * mult, 8)
    if override > 0:
        max_staked = min(max_staked, override) if max_staked > 0 else override
    return {
        "enabled": True,
        "target_staked": target,
        "max_staked": max_staked,
        "keep_balance_min": keep,
        "auto_compound": bool(ta.get("auto_compound", True)),
        "heartbeat": bool(ta.get("heartbeat", True)),
        "auto_accept_terms": True,
        "allowed_actions": ["accept_terms", "heartbeat", "set_auto_compound", "stake", "unstake"],
        "rebalance_step_max": float(ta.get("rebalance_step_max_mn2") or target or 0),
    }


def join_trader_agents_to_pool(*, dry_run: bool = False, fund: bool = True) -> Dict[str, Any]:
    """Sync wallets, one address each, accept terms, auto-compound, stake to target (default 1000)."""
    ta = _trader_cfg()
    if not bool(ta.get("enabled", True)):
        return {"success": False, "error": "trader_agents disabled in config"}

    results: List[Dict[str, Any]] = []
    total_staked = 0.0
    keep = float(ta.get("keep_balance_min_mn2") if ta.get("keep_balance_min_mn2") is not None else 0)
    want_address = bool(ta.get("one_address_per_agent", True))

    for aid in trader_agent_ids():
        target = target_stake_for_agent(aid)
        row: Dict[str, Any] = {"agent_id": aid, "target_staked": target}

        if dry_run:
            wallet = agent_wallet_balance(aid)
            cur = staking.get_stake(aid)
            staked = float(cur.get("staked") or 0)
            gap = round(max(0.0, target - staked), 8)
            row.update({
                "dry_run": True,
                "wallet_balance": wallet,
                "staked": staked,
                "would_stake": min(gap, max(0.0, wallet - keep)),
                "would_fund": max(0.0, target - max(wallet, float(cur.get("mn2_balance") or 0) + staked)),
            })
            results.append(row)
            continue

        if want_address:
            addr = ensure_trader_agent_address(aid)
            row["address"] = addr.get("deposit_address")
            row["address_ok"] = bool(addr.get("success"))
            if not addr.get("success"):
                row["address_error"] = addr.get("error") or addr.get("code")

        if fund:
            row["fund"] = fund_trader_agent_to_target(aid, target=target)
        else:
            sync_trader_wallet_to_points(aid)

        if not staking.has_accepted_terms(aid):
            staking.accept_terms(aid)

        staking_agents.upsert_agent(aid, aid, policy=_policy_for_agent(aid, target))
        staking.set_auto_compound(aid, bool(ta.get("auto_compound", True)))

        cur = staking.get_stake(aid)
        staked = float(cur.get("staked") or 0)
        gap = round(max(0.0, target - staked), 8)
        free = max(0.0, float(cur.get("mn2_balance") or 0) - keep)
        amt = round(min(gap, free), 8)
        override = float(ta.get("max_stake_per_user_override") or 0)
        if override > 0:
            amt = round(min(amt, max(0.0, override - staked)), 8)

        if amt <= 0:
            row.update({
                "skipped": True,
                "reason": "already_at_target_or_insufficient_free",
                "staked": staked,
                "auto_compound": bool(cur.get("auto_compound")),
            })
            results.append(row)
            continue

        res = staking.stake(aid, amt)
        if res.get("success"):
            staking.set_auto_compound(aid, bool(ta.get("auto_compound", True)))
            staking_agents._tag_managed(aid, aid)
            total_staked += amt
            try:
                from backend.services.mn2_copy_trading import mirror_agent_run
                mirror_agent_run(aid, aid, [{"action": "stake", "amount": amt, "result": res}])
            except Exception:
                pass
        after = staking.get_stake(aid)
        row.update({
            "staked_amount": amt,
            "result": res,
            "staked": after.get("staked"),
            "auto_compound": after.get("auto_compound"),
            "mn2_balance": after.get("mn2_balance"),
        })
        results.append(row)

    return {
        "success": True,
        "dry_run": dry_run,
        "agents": len(results),
        "total_staked_mn2": round(total_staked, 8),
        "target_stake_mn2": float(ta.get("target_stake_mn2") or 1000),
        "auto_compound": bool(ta.get("auto_compound", True)),
        "results": results,
    }


def list_trader_agents_status(*, follower_user_id: Optional[str] = None) -> Dict[str, Any]:
    """Public status for profile dashboard + optional follower copy-trade state."""
    agents_out: List[Dict[str, Any]] = []
    pool_staked = 0.0
    for aid in trader_agent_ids():
        target = target_stake_for_agent(aid)
        try:
            st = staking.get_stake(aid)
            wallet = agent_wallet_balance(aid)
            staked = float(st.get("staked") or 0)
            pool_staked += staked
            deposit_address = None
            try:
                from backend.services.mn2_wallet_service import list_user_addresses
                listed = list_user_addresses(aid)
                rows = listed.get("addresses") or []
                if rows and isinstance(rows[0], dict):
                    deposit_address = (rows[0].get("address") or "").strip() or None
            except Exception:
                deposit_address = None
            agents_out.append({
                "agent_id": aid,
                "label": aid.replace("_", " ").title(),
                "wallet_balance_mn2": wallet,
                "staked_mn2": staked,
                "target_staked_mn2": target,
                "available_mn2": float(st.get("mn2_balance") or 0),
                "total_rewards_mn2": float(st.get("total_earned") or 0),
                "auto_compound": bool(st.get("auto_compound")),
                "deposit_address": deposit_address,
                "terms_accepted": bool(st.get("terms_accepted")),
                "managed": bool(st.get("managed_by_agent") or st.get("managed")),
            })
        except Exception as exc:
            agents_out.append({
                "agent_id": aid,
                "label": aid.replace("_", " ").title(),
                "error": str(exc),
                "wallet_balance_mn2": 0.0,
                "staked_mn2": 0.0,
                "target_staked_mn2": target,
                "available_mn2": 0.0,
                "total_rewards_mn2": 0.0,
                "auto_compound": False,
                "deposit_address": None,
                "terms_accepted": False,
                "managed": False,
            })

    follower: Dict[str, Any] = {"following": False}
    if follower_user_id:
        try:
            from backend.services.mn2_copy_trading import get_follower
            follower = get_follower(follower_user_id)
        except Exception:
            pass

    ta = _trader_cfg()
    return {
        "success": True,
        "trader_agents": agents_out,
        "pool_staked_by_traders_mn2": round(pool_staked, 8),
        "target_stake_mn2": float(ta.get("target_stake_mn2") or 1000),
        "stake_variance_mn2": int(ta.get("stake_variance_mn2") or 0),
        "max_stake_per_agent_mn2": float(ta.get("max_stake_per_user_override") or 1000),
        "auto_compound": bool(ta.get("auto_compound", True)),
        "follower": follower,
        "copy_trading": {
            "follow_endpoint": "/api/mn2/copy-trading/follow",
            "unfollow_endpoint": "/api/mn2/copy-trading/unfollow",
            "default_scale": float(ta.get("default_follow_scale") or 0.25),
            "default_max_mn2_per_step": float(ta.get("default_max_mn2_per_step") or 25),
        },
    }
