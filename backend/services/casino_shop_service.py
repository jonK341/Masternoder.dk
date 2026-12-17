"""Casino shop — catalog and purchases with coins / MN2 / USD rails."""
from __future__ import annotations

import json
import os
import threading
from typing import Any, Dict, List, Optional

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_LOCK = threading.Lock()
_CATALOG_PATH = os.path.join(_ROOT, "data", "casino_shop_catalog.json")


def _log_dir() -> str:
    return os.environ.get("MASTERNODER_LOG_DIR") or os.path.join(_ROOT, "logs")


def _owned_path() -> str:
    os.makedirs(_log_dir(), exist_ok=True)
    return os.path.join(_log_dir(), "casino_shop_owned.json")


def _load_catalog() -> Dict[str, Any]:
    if not os.path.isfile(_CATALOG_PATH):
        return {"items": []}
    try:
        with open(_CATALOG_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {"items": []}
    except Exception:
        return {"items": []}


def _load_owned() -> Dict[str, List[str]]:
    path = _owned_path()
    if not os.path.isfile(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_owned(data: Dict[str, List[str]]) -> None:
    try:
        with open(_owned_path(), "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except OSError:
        pass


def _find_item(item_id: str) -> Optional[Dict[str, Any]]:
    for item in _load_catalog().get("items") or []:
        if isinstance(item, dict) and item.get("id") == item_id:
            return item
    return None


def _casino_level(user_id: Optional[str]) -> int:
    if not user_id:
        return 1
    try:
        from backend.services import casino_progression
        profile = casino_progression.get_profile(user_id)
        xp = profile.get("xp") if isinstance(profile.get("xp"), dict) else {}
        return max(1, int(xp.get("level") or 1))
    except Exception:
        return 1


def _discounted_price(base: int, level: int) -> int:
    """Level discount for coin prices (capped at 25%), matching casino_earnings_service."""
    if base <= 0:
        return 0
    discount = min(0.25, max(0, (level - 4) * 0.02))
    return max(0, int(round(base * (1 - discount))))


def list_catalog(user_id: Optional[str] = None) -> Dict[str, Any]:
    owned = set(_load_owned().get(user_id or "", []) or [])
    level = _casino_level(user_id)
    items = []
    for item in _load_catalog().get("items") or []:
        if not isinstance(item, dict):
            continue
        iid = item.get("id")
        min_lv = int(item.get("min_level") or 1)
        raw_price = item.get("price_coins")
        try:
            base = int(raw_price) if raw_price is not None else None
        except (TypeError, ValueError):
            base = None
        discounted = _discounted_price(base, level) if base is not None else None
        items.append({
            **item,
            "owned": iid in owned,
            "min_level": min_lv,
            "purchasable": bool(iid) and level >= min_lv and iid not in owned,
            "discounted_price": discounted,
        })
    return {"success": True, "items": items, "count": len(items), "user_level": level}


def list_owned(user_id: str) -> Dict[str, Any]:
    owned_ids = _load_owned().get(user_id) or []
    catalog = {i.get("id"): i for i in (_load_catalog().get("items") or []) if isinstance(i, dict)}
    rows = []
    for iid in owned_ids:
        item = catalog.get(iid)
        if item:
            rows.append(item)
        else:
            rows.append({"id": iid, "name": iid})
    return {"success": True, "user_id": user_id, "owned": rows, "count": len(rows)}


def owned_count(user_id: str) -> int:
    return len(_load_owned().get(user_id) or [])


def purchase(user_id: str, item_id: str, currency: str = "coins") -> Dict[str, Any]:
    item = _find_item(item_id)
    if not item:
        return {"success": False, "error": "Item not found"}
    if not item.get("cosmetic_only", True):
        return {"success": False, "error": "Item is not available"}
    currency = (currency or "coins").lower()
    if currency == "fiat":
        currency = "usd"

    level = _casino_level(user_id)
    min_lv = int(item.get("min_level") or 1)
    if level < min_lv:
        return {
            "success": False,
            "error": f"Requires casino level {min_lv}",
            "code": "LEVEL_LOCKED",
            "min_level": min_lv,
            "user_level": level,
        }

    with _LOCK:
        owned = _load_owned()
        user_owned = set(owned.get(user_id) or [])
        if item_id in user_owned and item.get("category") != "booster":
            return {"success": False, "error": "Already owned", "code": "ALREADY_OWNED"}

    price_key = f"price_{currency}"
    price = item.get(price_key)
    if price is None:
        if currency != "coins":
            return {"success": False, "error": f"Item not available for {currency}"}
        price = item.get("price_coins")
    if price is None or float(price) <= 0:
        return {"success": False, "error": "Invalid price"}
    # Coin purchases use the same level discount the catalog advertises.
    if currency == "coins":
        price = _discounted_price(int(price), level)

    try:
        from backend.services.casino_service import _apply_balance_delta, _normalize_currency, _validate_bet
        currency = _normalize_currency(currency)
        err = _validate_bet(user_id, price, currency)
        if err:
            return {"success": False, "error": err}
        _apply_balance_delta(user_id, -float(price), currency, "casino_shop", {"item_id": item_id})
    except Exception as exc:
        return {"success": False, "error": str(exc)}

    qty = int(item.get("quantity") or 1)
    with _LOCK:
        owned = _load_owned()
        user_list = list(owned.get(user_id) or [])
        for _ in range(qty):
            user_list.append(item_id)
        owned[user_id] = user_list
        _save_owned(owned)

    try:
        from backend.services.shop_db_service import add_to_inventory
        add_to_inventory(user_id, item_id, item.get("name") or item_id, qty)
    except Exception:
        pass

    try:
        from backend.services import casino_progression
        casino_progression.on_event(user_id, "shop_purchase", {"item_id": item_id, "owned_count": len(user_list)})
    except Exception:
        pass

    return {
        "success": True,
        "item": item,
        "currency": currency,
        "price": float(price),
        "quantity": qty,
    }


_RTP_FORBIDDEN_KEYS = frozenset({
    "rtp_boost", "rtp_multiplier", "house_edge_delta", "win_rate_boost",
    "affects_rtp", "edge_perk", "payout_multiplier_boost",
})


def audit_rtp_compliance() -> Dict[str, Any]:
    """Ensure shop catalog items are cosmetic-only and carry no RTP-affecting keys."""
    items = _load_catalog().get("items") or []
    violations: List[Dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        item_id = str(item.get("id") or "")
        issues: List[str] = []
        if not item.get("cosmetic_only", False):
            issues.append("cosmetic_only must be true")
        for key in item:
            lk = str(key).lower()
            if lk in _RTP_FORBIDDEN_KEYS or "rtp" in lk and lk not in ("description",):
                issues.append(f"forbidden key: {key}")
        effect = str(item.get("effect") or "").lower()
        if effect in ("rtp_boost", "house_edge", "win_boost"):
            issues.append(f"forbidden effect: {effect}")
        if issues:
            violations.append({"id": item_id, "issues": issues})
    return {
        "success": True,
        "ok": len(violations) == 0,
        "item_count": len(items),
        "violations": violations,
        "policy": "Shop items are cosmetic-only — never affect RTP or house edge.",
    }
