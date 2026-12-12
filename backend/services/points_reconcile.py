"""Read-only reconciliation of the three MN2 records: points files, mn2_ledger.json and user_points.

Nothing here writes. The SQLite database is opened with ``mode=ro`` and the JSON files are only read.
Findings are reported, never repaired; any fix is a separate, reviewed step.
"""
from __future__ import annotations

import glob
import hashlib
import json
import os
import sqlite3
from collections import defaultdict
from typing import Any, Dict, List, Optional

# Ledger rows that are inflow credits to a user's in-app balance.
CREDIT_TYPES = frozenset({
    "deposit", "treasury_deposit", "chain_reward_payout", "staking_reward", "trophy_reward",
    "economy_heartbeat", "economy_daily_visit", "economy_tip_commit", "generator_mn2_earn",
    "aggregator_mn2_earn", "compendium_page_read", "paypal_mn2_pack", "exchange_paypal_mn2",
    "test_reward", "onramp_purchase",
})
# Rows that move funds between balance and stake, so they are not net inflow.
STAKE_TYPES = frozenset({"stake", "unstake"})
# Both are recorded for one on-chain transfer, so only the first may credit.
DOUBLE_CREDIT_PAIR = frozenset({"chain_reward_payout", "deposit"})


def mask_user(user_id: str) -> str:
    u = str(user_id)
    return f"{u[:3]}~{hashlib.sha1(u.encode()).hexdigest()[:6]}({len(u)})"


def _load_json(path: str, default: Any) -> Any:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return default


def load_points_files(points_dir: str) -> Dict[str, Dict[str, Any]]:
    out: Dict[str, Dict[str, Any]] = {}
    for path in glob.glob(os.path.join(points_dir, "*.json")):
        data = _load_json(path, None)
        if isinstance(data, dict):
            out[os.path.basename(path)[:-5]] = data
    return out


def load_ledger(ledger_path: str) -> List[Dict[str, Any]]:
    raw = _load_json(ledger_path, {})
    entries = raw.get("entries") if isinstance(raw, dict) else raw
    return [e for e in (entries or []) if isinstance(e, dict)]


def load_user_points(db_path: Optional[str]) -> Dict[str, Dict[str, float]]:
    """Latest-per-type ``user_points`` amounts, read through a read-only SQLite handle."""
    if not db_path or not os.path.exists(db_path):
        return {}
    uri = "file:" + os.path.abspath(db_path).replace("\\", "/") + "?mode=ro"
    try:
        con = sqlite3.connect(uri, uri=True)
    except sqlite3.Error:
        return {}
    try:
        rows = con.execute(
            "SELECT user_id, point_type, amount FROM user_points WHERE id IN "
            "(SELECT MAX(id) FROM user_points GROUP BY user_id, point_type)"
        ).fetchall()
    except sqlite3.Error:
        rows = []
    finally:
        con.close()
    out: Dict[str, Dict[str, float]] = defaultdict(dict)
    for uid, pt, amt in rows:
        out[str(uid)][str(pt)] = float(amt or 0)
    return dict(out)


def _points_value(store: Dict[str, Any], key: str) -> float:
    systems = store.get("systems") if isinstance(store.get("systems"), dict) else {}
    try:
        return float(systems.get(key, store.get(key, 0)) or 0)
    except (TypeError, ValueError):
        return 0.0


def reconcile(points_dir: str, ledger_path: str, db_path: Optional[str] = None, *, mask: bool = True, tolerance: float = 1e-6) -> Dict[str, Any]:
    """Return findings; every list is empty when the records agree."""
    label = mask_user if mask else str
    points = load_points_files(points_dir)
    ledger = load_ledger(ledger_path)
    user_points = load_user_points(db_path)

    inflow: Dict[str, float] = defaultdict(float)
    spent: Dict[str, float] = defaultdict(float)
    by_txid: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for e in ledger:
        uid = str(e.get("user_id") or "")
        try:
            amt = float(e.get("amount") or 0)
        except (TypeError, ValueError):
            continue
        etype = str(e.get("type") or "")
        if etype in CREDIT_TYPES and amt > 0:
            inflow[uid] += amt
        elif amt < 0 and etype not in STAKE_TYPES:
            spent[uid] += -amt
        txid = str(e.get("txid") or "").strip()
        if txid:
            by_txid[txid].append(e)

    double_credits = []
    for txid, rows in by_txid.items():
        types = {str(r.get("type")) for r in rows}
        users = {str(r.get("user_id")) for r in rows}
        if DOUBLE_CREDIT_PAIR <= types and len(users) == 1:
            amount = max(float(r.get("amount") or 0) for r in rows)
            double_credits.append({
                "txid": txid[:16] + "...",
                "user": label(next(iter(users))),
                "types": sorted(types),
                "amount": amount,
                "extra_credit_if_both_applied": amount,
            })

    ledger_without_points = []
    for uid, total in inflow.items():
        store = points.get(uid)
        bal = _points_value(store, "mn2_balance") if store else 0.0
        staked = _points_value(store, "mn2_staked") if store else 0.0
        if total - spent.get(uid, 0.0) > tolerance and bal + staked <= tolerance:
            ledger_without_points.append({
                "user": label(uid),
                "has_points_file": store is not None,
                "ledger_inflow": round(total, 8),
                "ledger_outflow": round(spent.get(uid, 0.0), 8),
                "points_mn2_balance": bal,
            })

    points_vs_user_points = []
    for uid, store in points.items():
        up = user_points.get(uid)
        if up is None:
            continue
        for key in sorted(set(up) | set((store.get("systems") or {}).keys())):
            if key in ("level", "xp_total"):
                continue
            fv = _points_value(store, key)
            uv = up.get(key, 0.0)
            if abs(fv - uv) > tolerance:
                points_vs_user_points.append({"user": label(uid), "type": key, "points_file": fv, "user_points": uv})

    users_without_file = sorted(label(u) for u in user_points if u not in points)

    return {
        "read_only": True,
        "counts": {
            "points_files": len(points),
            "ledger_entries": len(ledger),
            "user_points_users": len(user_points),
        },
        "double_credits": sorted(double_credits, key=lambda r: r["user"]),
        "ledger_inflow_without_points_balance": sorted(ledger_without_points, key=lambda r: -r["ledger_inflow"]),
        "points_file_vs_user_points": points_vs_user_points,
        "user_points_without_points_file": users_without_file,
    }
