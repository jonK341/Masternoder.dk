"""One canonical wallet snapshot for every page.

Every balance widget (header chip, wallet FAB, profile, shop, exchange, casino, economy, NFT, games ...) must
read the same payload so the same user sees the same numbers, in the same units, everywhere.

Source of truth: UnifiedPointsDatabase.get_money_balance(), the rule get_all_points, the exchange wallet and
every debit already use (file key, legacy top-level key, SQL snapshot, 0). This module adds the holds,
staked, coin and display fields on top and never reads a second store.

Units: MN2 amounts are floats rounded to 8 places (the chain precision). "display" carries the strings every
widget should render: MN2 with 4 decimals (grouped), full precision with 8, coins as whole numbers.
"""
from __future__ import annotations

import json
import os
import time
from typing import Any, Dict, Optional

MN2_DECIMALS = 8
MN2_DISPLAY_DECIMALS = 4
SCHEMA_VERSION = 2


def _round8(value: Any) -> float:
    try:
        v = float(value or 0)
    except (TypeError, ValueError):
        return 0.0
    if v != v or v in (float("inf"), float("-inf")):
        return 0.0
    return round(v, MN2_DECIMALS)


def fmt_mn2(value: Any, decimals: int = MN2_DISPLAY_DECIMALS) -> str:
    """Grouped fixed-decimal MN2 string, e.g. 12,345.6789. Same format the shared JS module produces."""
    return f"{_round8(value):,.{decimals}f}"


def fmt_coins(value: Any) -> str:
    try:
        return f"{int(round(float(value or 0))):,}"
    except (TypeError, ValueError):
        return "0"


def _config() -> Dict[str, Any]:
    try:
        from backend.services.mn2_onchain_wallet import load_mn2_config

        return load_mn2_config() or {}
    except Exception:
        base = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        try:
            with open(os.path.join(base, "data", "mn2_config.json"), "r", encoding="utf-8") as fh:
                data = json.load(fh)
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}


def _points_db():
    from backend.services.unified_points_database import unified_points_db

    return unified_points_db


def get_wallet_snapshot(user_id: str, *, enrich: bool = False, onchain_timeout: float = 2.5) -> Dict[str, Any]:
    """The canonical wallet payload for one user.

    enrich=False is the fast path (file read, no RPC). enrich=True adds the on-chain balance, the
    reconcile result and the USD price. In hybrid and onchain mode the on-chain block is always attached.
    """
    uid = str(user_id or "").strip()
    if not uid:
        return {"success": False, "error": "user_id required", "schema": SCHEMA_VERSION}

    db = _points_db()
    cfg = _config()
    try:
        from backend.services.mn2_onchain_wallet import wallet_mode, settlement_mode, shows_onchain_balance

        mode = wallet_mode(cfg)
        settlement = settlement_mode(cfg)
        with_chain = shows_onchain_balance(cfg)
    except Exception:
        mode, settlement, with_chain = "ledger", "ledger", False

    mn2 = _round8(db.get_money_balance(uid, "mn2_balance"))
    staked = _round8(db.get_money_balance(uid, "mn2_staked"))
    coins = db.get_money_balance(uid, "coins")
    credits = db.get_money_balance(uid, "credits", allow_sql=False)

    try:
        from backend.services.mn2_hold_registry import get_holds

        holds = get_holds(uid)
        held = _round8(holds.get("held_mn2"))
        hold_rows = holds.get("holds") or []
    except Exception:
        held, hold_rows = 0.0, []
    withdrawable = _round8(max(0.0, mn2 - held))

    try:
        coins_per_mn2 = float(cfg.get("coins_per_mn2") or 100)
    except (TypeError, ValueError):
        coins_per_mn2 = 100.0

    store = {}
    try:
        store = db._load_file_store(uid) or {}
    except Exception:
        pass
    updated_at = str(store.get("updated_at") or "")

    snap: Dict[str, Any] = {
        "success": True,
        "schema": SCHEMA_VERSION,
        "user_id": uid,
        "unit": "MN2",
        "decimals": MN2_DECIMALS,
        "wallet_mode": mode,
        "settlement": settlement,
        # canonical amounts
        "mn2_balance": mn2,
        "liquid_mn2": mn2,
        "held_mn2": held,
        "withdrawable_mn2": withdrawable,
        "staked_mn2": staked,
        "total_mn2": _round8(mn2 + staked),
        "coins": coins,
        "credits": credits,
        "coins_per_mn2": coins_per_mn2,
        "holds": hold_rows,
        # a value that changes whenever the user's points file is written: clients use it to detect a change
        "version": updated_at,
        "server_time": time.time(),
        "display": {
            "mn2": fmt_mn2(mn2),
            "mn2_full": fmt_mn2(mn2, MN2_DECIMALS),
            "withdrawable_mn2": fmt_mn2(withdrawable),
            "held_mn2": fmt_mn2(held),
            "staked_mn2": fmt_mn2(staked),
            "coins": fmt_coins(coins),
        },
        "onchain": None,
        "reconcile": None,
        "lite": not (enrich or with_chain),
    }

    if enrich or with_chain:
        try:
            from backend.services.mn2_onchain_wallet import chain_balance_for_user, reconcile_user
            from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutTimeout

            def _pack():
                chain = chain_balance_for_user(uid)
                return chain, reconcile_user(uid, mn2, chain=chain)

            ex = ThreadPoolExecutor(max_workers=1, thread_name_prefix="wallet-chain")
            fut = ex.submit(_pack)
            try:
                snap["onchain"], snap["reconcile"] = fut.result(timeout=onchain_timeout)
            except FutTimeout:
                fut.cancel()
            finally:
                ex.shutdown(wait=False)
        except Exception:
            pass

    if enrich:
        try:
            from backend.services.mn2_chainz import chainz_ticker_usd_with_updated

            ticker = chainz_ticker_usd_with_updated()
            if isinstance(ticker, dict) and ticker.get("price") is not None:
                price = round(float(ticker["price"]), 8)
                snap["mn2_usd_price"] = price
                snap["mn2_usd_value"] = round(mn2 * price, 4)
                if ticker.get("last_updated_iso"):
                    snap["mn2_usd_price_updated_iso"] = ticker["last_updated_iso"]
        except Exception:
            pass
    return snap
