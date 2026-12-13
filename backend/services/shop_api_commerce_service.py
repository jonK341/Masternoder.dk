"""
API-first shop commerce helpers — ranked offers + batch purchase for high API sell volume.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from backend.services.shop_db_service import fulfill_shop_purchase
from backend.services.shop_mn2_purchase_core import purchase_with_mn2_balance
from backend.services.shop_monetization_service import accrue_purchase_loyalty
from backend.services.unified_points_database import unified_points_db


# Canonical machine-buy paths (KTD6). /api/shop-v3/purchase stays only as a deprecated alias.
API_PURCHASE_PATH = "/api/shop/api-purchase"
API_PURCHASE_BATCH_PATH = "/api/shop/api-purchase/batch"
MAX_BATCH_LINES = 25


def _coin_price(item: Dict[str, Any]) -> Optional[float]:
    price = item.get("price")
    if isinstance(price, (int, float)) and price > 0:
        return float(price)
    if isinstance(price, dict) and price.get("coins") is not None:
        try:
            return float(price.get("coins"))
        except (TypeError, ValueError):
            return None
    if item.get("price_coins") is not None:
        try:
            return float(item.get("price_coins"))
        except (TypeError, ValueError):
            return None
    return None


def _is_api_sellable(item: Dict[str, Any]) -> bool:
    if not isinstance(item, dict) or not item.get("id"):
        return False
    delivery = (item.get("delivery") or "").lower()
    if delivery in ("external_checkout", "external_link", "free_info"):
        return False
    if _coin_price(item) is not None:
        return True
    if item.get("price_usd") is not None:
        try:
            return float(item.get("price_usd")) > 0
        except (TypeError, ValueError):
            return False
    return False


def rank_api_sell_offers(
    items: List[Dict[str, Any]],
    *,
    limit: int = 48,
    category: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Return conversion-oriented offers ready for machine buyers."""
    cat = (category or "").strip().lower()
    offers: List[Dict[str, Any]] = []
    for item in items or []:
        if not _is_api_sellable(item):
            continue
        item_cat = (item.get("category") or "").lower()
        if cat and item_cat != cat:
            continue
        coins = _coin_price(item)
        usd = item.get("price_usd")
        try:
            usd_f = float(usd) if usd is not None else None
        except (TypeError, ValueError):
            usd_f = None
        if usd_f is None and coins is not None:
            usd_f = max(0.99, round(coins / 100.0, 2))

        # Prefer mid-price impulse buys, then cheap finish-moves, then premium.
        if coins is None:
            score = 40.0
        elif coins <= 25:
            score = 100.0 - coins
        elif coins <= 80:
            score = 90.0 - (coins / 10.0)
        elif coins <= 200:
            score = 70.0 - (coins / 20.0)
        else:
            score = 35.0 - min(coins / 100.0, 20.0)
        if item_cat in ("boosts", "bundles", "digital_goods", "premium"):
            score += 8.0
        if (item.get("rarity") or "").lower() in ("rare", "epic", "legendary"):
            score += 4.0

        offers.append({
            "id": item.get("id"),
            "name": item.get("name"),
            "category": item.get("category"),
            "rarity": item.get("rarity"),
            "icon": item.get("icon"),
            "description": item.get("description"),
            "short_description": item.get("short_description"),
            "price_coins": coins,
            "price_usd": usd_f,
            "api_score": round(score, 2),
            "buy": {
                "coins": {
                    "method": "POST",
                    "path": API_PURCHASE_PATH,
                    "body": {"item_id": item.get("id"), "quantity": 1, "payment_method": "coins"},
                },
                "mn2": {
                    "method": "POST",
                    "path": API_PURCHASE_PATH,
                    "body": {"item_id": item.get("id"), "quantity": 1, "payment_method": "mn2"},
                },
                "batch": {
                    "method": "POST",
                    "path": API_PURCHASE_BATCH_PATH,
                    "body": {
                        "payment_method": "coins",
                        "lines": [{"item_id": item.get("id"), "quantity": 1}],
                    },
                    "max_lines": MAX_BATCH_LINES,
                },
                "paypal": {
                    "method": "POST",
                    "path": "/api/paypal/create-order",
                    "body": {
                        "item_id": item.get("id"),
                        "amount": usd_f,
                        "description": item.get("name"),
                    },
                } if usd_f else None,
                "agent_mn2": {
                    "method": "POST",
                    "path": "/api/agent/shop/execute-mn2-purchase",
                    "headers": ["X-Agent-Shop-Key"],
                    "body": {"user_id": "<bound_user_id>", "item_id": item.get("id"), "quantity": 1},
                },
            },
        })

    offers.sort(key=lambda row: (-float(row.get("api_score") or 0), float(row.get("price_coins") or 9999)))
    return offers[: max(1, min(int(limit or 48), 200))]


def api_commerce_manifest() -> Dict[str, Any]:
    return {
        "offers": "GET /api/shop/api-offers",
        "purchase": "POST /api/shop/api-purchase",
        "batch": "POST /api/shop/api-purchase/batch",
        "hits": "GET /api/shop/api-commerce/hits",
        "catalog": "GET /api/game/shop/items",
        "coin_packs": "GET /api/shop/coin-packs",
        "paypal_create": "POST /api/paypal/create-order",
        "agent_execute": "POST /api/agent/shop/execute-mn2-purchase",
        "agent_tick": "POST /api/agent/shop/tick",
        "notes": [
            "Session or resolved money user_id required for coin/MN2 purchases.",
            "Agent MN2 path requires AGENT_MN2_SHOP_SECRET + X-Agent-Shop-Key.",
            "Batch endpoint processes up to 25 lines and returns per-line results; the payment rail is fixed per request (lines cannot override payment_method).",
            "/api/shop-v3/purchase is a deprecated alias of the shop purchase route; use /api/shop/api-purchase for coin and MN2 buys.",
            "Unified-points priced items (price is an object) are bought with POST /api/game/shop/purchase.",
            "Sell-API hit counters append to logs/shop_api_sells/ (hits.jsonl + counters.json).",
        ],
    }


def execute_api_purchase_line(
    *,
    user_id: str,
    item_id: str,
    quantity: int = 1,
    payment_method: str = "coins",
    agent_id: Optional[str] = None,
) -> Tuple[Dict[str, Any], int]:
    """Execute one API sell line via existing purchase cores."""
    method = (payment_method or "coins").strip().lower()
    qty = max(1, min(int(quantity or 1), 50))
    iid = (item_id or "").strip()
    uid = (user_id or "").strip()
    if not uid or not iid:
        return {"success": False, "error": "user_id and item_id required", "code": "missing_fields"}, 400

    if method in ("mn2", "agent_mn2"):
        body, status = purchase_with_mn2_balance(
            uid,
            iid,
            qty,
            agent_id=(agent_id or "api_commerce") if method == "agent_mn2" else agent_id,
        )
        body = dict(body or {})
        body["payment_method"] = method
        body["item_id"] = iid
        body["user_id"] = uid
        body["quantity"] = qty
        return body, status

    # Lazy import: shop_routes <-> commerce service cycle (same pattern as shop_mn2_purchase_core).
    from backend.routes.shop_routes import _apply_shop_item_effects, _get_shop_items

    item = next((i for i in (_get_shop_items() or []) if i.get("id") == iid), None)
    if not item:
        return {"success": False, "error": f"Item {iid} not found", "code": "not_found"}, 404

    price = item.get("price", 0)
    if isinstance(price, dict):
        return {
            "success": False,
            "error": "Unified-points priced items require POST /api/game/shop/purchase",
            "code": "use_legacy_purchase",
            "item_id": iid,
        }, 400
    try:
        total_cost = int(price) * qty
    except (TypeError, ValueError):
        return {"success": False, "error": "Item is not coin-priced", "code": "not_coin_priced"}, 400

    try:
        points_result = unified_points_db.get_all_points(uid)
        if not points_result.get("success"):
            return {"success": False, "error": "Failed to retrieve user currency"}, 500
        coins = int((points_result.get("points") or {}).get("coins", 0) or 0)
        if coins < total_cost:
            return {
                "success": False,
                "error": f"Insufficient coins. Need {total_cost}, have {coins}",
                "code": "insufficient_coins",
                "need": total_cost,
                "have": coins,
            }, 400
        deduct = unified_points_db.add_points(
            user_id=uid,
            point_type="coins",
            amount=-total_cost,
            source="shop_api_purchase",
            metadata={"item_id": iid, "quantity": qty},
        )
        if not deduct.get("success"):
            return {"success": False, "error": "Failed to deduct coins"}, 500
        try:
            purchase_id = fulfill_shop_purchase(
                user_id=uid,
                item_id=iid,
                item_name=item.get("name") or iid,
                quantity=qty,
                price_type="coins",
                price_paid_coins=total_cost,
            )
            _apply_shop_item_effects(uid, iid, item, qty, purchase_ref=str(purchase_id) if purchase_id else None)
        except Exception as ex:
            unified_points_db.add_points(
                user_id=uid,
                point_type="coins",
                amount=total_cost,
                source="shop_api_purchase_refund",
                metadata={"item_id": iid, "error": str(ex)},
            )
            return {"success": False, "error": f"Fulfillment failed: {ex}"}, 500
        loyalty_earned = 0
        try:
            loyalty_earned = int((accrue_purchase_loyalty(uid, total_cost) or {}).get("earned") or 0)
        except Exception:
            loyalty_earned = 0
        return {
            "success": True,
            "item_id": iid,
            "user_id": uid,
            "quantity": qty,
            "price_paid": total_cost,
            "payment_method": "coins",
            "loyalty_earned": loyalty_earned,
            "purchase_id": purchase_id,
            "message": f"Purchased {qty}x {item.get('name')}",
        }, 200
    except Exception as ex:
        return {"success": False, "error": str(ex)}, 500


def execute_api_purchase_batch(
    *,
    user_id: str,
    lines: List[Dict[str, Any]],
    payment_method: str = "coins",
    agent_id: Optional[str] = None,
    max_lines: int = 25,
) -> Dict[str, Any]:
    rows = []
    ok = 0
    fail = 0
    for raw in (lines or [])[: max(1, min(int(max_lines or MAX_BATCH_LINES), MAX_BATCH_LINES))]:
        if not isinstance(raw, dict):
            fail += 1
            rows.append({"success": False, "error": "line must be an object"})
            continue
        try:
            line_qty = int(raw.get("quantity") or 1)
        except (TypeError, ValueError):
            line_qty = 1
        body, status = execute_api_purchase_line(
            user_id=user_id,
            item_id=str(raw.get("item_id") or ""),
            quantity=line_qty,
            payment_method=payment_method,  # rail is fixed per request; a line cannot switch it
            agent_id=agent_id or raw.get("agent_id"),
        )
        body = dict(body or {})
        body["http"] = status
        rows.append(body)
        if body.get("success"):
            ok += 1
        else:
            fail += 1
    return {
        "success": fail == 0 and ok > 0,
        "purchased": ok,
        "failed": fail,
        "count": len(rows),
        "results": rows,
        "user_id": user_id,
        "manifest": api_commerce_manifest(),
    }
