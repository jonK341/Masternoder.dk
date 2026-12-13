"""
Agent automation: MN2-backed shop purchases for headless / cron / LLM agents.
Requires AGENT_MN2_SHOP_SECRET; send X-Agent-Shop-Key on POST.
"""
import os
import json
from flask import Blueprint, jsonify, request

from backend.services.shop_api_hit_service import record_hit

agent_shop_crypto_bp = Blueprint("agent_shop_crypto", __name__)


def _data_path() -> str:
    base = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    return os.path.join(base, "data", "agent_crypto_wallet_agents.json")


def _authorized() -> bool:
    secret = (os.environ.get("AGENT_MN2_SHOP_SECRET") or "").strip()
    if not secret:
        return False
    got = (request.headers.get("X-Agent-Shop-Key") or request.args.get("agent_shop_key") or "").strip()
    return got == secret


@agent_shop_crypto_bp.route("/api/agent/shop/crypto-wallet-agents", methods=["GET"])
def list_crypto_wallet_agents():
    """Personas that can obtain shop items via MN2 (configure user_id per environment)."""
    agents = []
    path = _data_path()
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                raw = json.load(f)
            if isinstance(raw, list):
                agents = raw
            elif isinstance(raw, dict) and isinstance(raw.get("agents"), list):
                agents = raw["agents"]
        except Exception:
            pass
    secret_set = bool((os.environ.get("AGENT_MN2_SHOP_SECRET") or "").strip())
    return jsonify({
        "success": True,
        "agents": agents,
        "execute_endpoint": "/api/agent/shop/execute-mn2-purchase",
        "tick_endpoint": "/api/agent/shop/tick",
        "offers_endpoint": "/api/agent/shop/offers",
        "batch_endpoint": "/api/agent/shop/batch-purchase",
        "auth": "Header X-Agent-Shop-Key (set AGENT_MN2_SHOP_SECRET on server)" if secret_set else "AGENT_MN2_SHOP_SECRET not set — POST execute is disabled",
    }), 200


@agent_shop_crypto_bp.route("/api/agent/shop/offers", methods=["GET"])
def agent_shop_offers():
    """Ranked API-sellable catalog for headless buyers (no secret required)."""
    try:
        limit = int(request.args.get("limit") or 48)
    except (TypeError, ValueError):
        limit = 48
    category = (request.args.get("category") or "").strip() or None
    from backend.routes.shop_routes import _get_shop_items
    from backend.services.shop_api_commerce_service import api_commerce_manifest, rank_api_sell_offers

    offers = rank_api_sell_offers(_get_shop_items() or [], limit=limit, category=category)
    record_hit(
        "/api/agent/shop/offers",
        method="GET",
        status=200,
        success=True,
        meta={"count": len(offers), "category": category},
    )
    return jsonify({
        "success": True,
        "count": len(offers),
        "offers": offers,
        "manifest": api_commerce_manifest(),
    }), 200


@agent_shop_crypto_bp.route("/api/agent/shop/execute-mn2-purchase", methods=["POST"])
def execute_mn2_purchase():
    """
    Body JSON: user_id, item_id, quantity (optional), agent_id (optional, for activity log).
    Deducts in-wallet MN2 and grants item (same as shop payment_method=mn2).
    """
    if not _authorized():
        record_hit(
            "/api/agent/shop/execute-mn2-purchase",
            method="POST",
            status=403,
            success=False,
            meta={"auth": "unauthorized"},
        )
        return jsonify({
            "success": False,
            "error": "Unauthorized",
            "hint": "Set AGENT_MN2_SHOP_SECRET in .env and send header X-Agent-Shop-Key with the same value.",
        }), 403
    data = request.get_json() or {}
    try:
        from backend.services.agent_kill_switch import check_action
        agent_id = (data.get("agent_id") or "").strip() or "crypto_wallet_agent"
        halt = check_action("execute_mn2_purchase", agent_id=agent_id)
        if not halt.get("allowed"):
            record_hit(
                "/api/agent/shop/execute-mn2-purchase",
                method="POST",
                status=503,
                success=False,
                agent_id=agent_id,
                meta={"kill_switch": True},
            )
            return jsonify({"success": False, **halt}), 503
    except ImportError:
        pass
    user_id = (data.get("user_id") or request.args.get("user_id") or "").strip()
    item_id = (data.get("item_id") or "").strip()
    agent_id = (data.get("agent_id") or "").strip() or "crypto_wallet_agent"
    try:
        quantity = max(1, int(data.get("quantity", 1)))
    except (TypeError, ValueError):
        quantity = 1
    if not user_id or not item_id:
        record_hit(
            "/api/agent/shop/execute-mn2-purchase",
            method="POST",
            status=400,
            success=False,
            agent_id=agent_id,
            meta={"error": "user_id_item_id_required"},
        )
        return jsonify({"success": False, "error": "user_id and item_id required"}), 400

    from backend.services.shop_mn2_purchase_core import purchase_with_mn2_balance

    body, status = purchase_with_mn2_balance(user_id, item_id, quantity, agent_id=agent_id)
    record_hit(
        "/api/agent/shop/execute-mn2-purchase",
        method="POST",
        status=status,
        success=bool(body.get("success")),
        user_id=user_id,
        item_id=item_id,
        payment_method="agent_mn2",
        agent_id=agent_id,
        meta={"quantity": quantity},
    )
    return jsonify(body), status


@agent_shop_crypto_bp.route("/api/agent/shop/batch-purchase", methods=["POST"])
def agent_shop_batch_purchase():
    """Batch MN2 purchases for agents — body: user_id, lines[{item_id,quantity}], agent_id."""
    if not _authorized():
        record_hit(
            "/api/agent/shop/batch-purchase",
            method="POST",
            status=403,
            success=False,
            meta={"auth": "unauthorized"},
        )
        return jsonify({
            "success": False,
            "error": "Unauthorized",
            "hint": "Set AGENT_MN2_SHOP_SECRET and send X-Agent-Shop-Key.",
        }), 403
    data = request.get_json() or {}
    user_id = (data.get("user_id") or "").strip()
    agent_id = (data.get("agent_id") or "").strip() or "crypto_wallet_agent"
    lines = data.get("lines") or data.get("items") or []
    if not user_id:
        record_hit(
            "/api/agent/shop/batch-purchase",
            method="POST",
            status=400,
            success=False,
            agent_id=agent_id,
            meta={"error": "user_id_required"},
        )
        return jsonify({"success": False, "error": "user_id required"}), 400
    if not isinstance(lines, list) or not lines:
        record_hit(
            "/api/agent/shop/batch-purchase",
            method="POST",
            status=400,
            success=False,
            user_id=user_id,
            agent_id=agent_id,
            meta={"error": "lines_required"},
        )
        return jsonify({"success": False, "error": "lines array required"}), 400
    try:
        from backend.services.agent_kill_switch import check_action
        halt = check_action("execute_mn2_purchase", agent_id=agent_id)
        if not halt.get("allowed"):
            record_hit(
                "/api/agent/shop/batch-purchase",
                method="POST",
                status=503,
                success=False,
                user_id=user_id,
                agent_id=agent_id,
                meta={"kill_switch": True},
            )
            return jsonify({"success": False, **halt}), 503
    except ImportError:
        pass
    from backend.services.shop_api_commerce_service import execute_api_purchase_batch

    payload = execute_api_purchase_batch(
        user_id=user_id,
        lines=lines,
        payment_method="agent_mn2",
        agent_id=agent_id,
        max_lines=25,
    )
    status = 200 if payload.get("purchased") else 400
    record_hit(
        "/api/agent/shop/batch-purchase",
        method="POST",
        status=status,
        success=bool(payload.get("purchased")),
        user_id=user_id,
        payment_method="agent_mn2",
        agent_id=agent_id,
        meta={
            "lines": len(lines),
            "purchased": payload.get("purchased"),
            "failed": payload.get("failed"),
        },
    )
    return jsonify(payload), status


@agent_shop_crypto_bp.route("/api/agent/shop/tick", methods=["POST"])
def agent_shop_tick():
    """
    High-volume agent finish-move tick.
    Body JSON (optional): user_ids[], max_purchases, max_coins, purchases_per_user, dry_run.
    """
    if not _authorized():
        record_hit(
            "/api/agent/shop/tick",
            method="POST",
            status=403,
            success=False,
            meta={"auth": "unauthorized"},
        )
        return jsonify({
            "success": False,
            "error": "Unauthorized",
            "hint": "Set AGENT_MN2_SHOP_SECRET and send X-Agent-Shop-Key.",
        }), 403
    data = request.get_json(silent=True) or {}
    try:
        from backend.services.agent_kill_switch import check_action
        halt = check_action("agent_shop_tick", agent_id="shop_tick")
        if not halt.get("allowed"):
            record_hit(
                "/api/agent/shop/tick",
                method="POST",
                status=503,
                success=False,
                agent_id="shop_tick",
                meta={"kill_switch": True},
            )
            return jsonify({"success": False, **halt}), 503
    except ImportError:
        pass
    user_ids = data.get("user_ids") if isinstance(data.get("user_ids"), list) else None
    try:
        max_purchases = int(data.get("max_purchases") or 24)
    except (TypeError, ValueError):
        max_purchases = 24
    try:
        max_coins = int(data.get("max_coins") or 80)
    except (TypeError, ValueError):
        max_coins = 80
    try:
        purchases_per_user = int(data.get("purchases_per_user") or 3)
    except (TypeError, ValueError):
        purchases_per_user = 3
    dry_run = bool(data.get("dry_run"))
    from backend.services.agent_shop_tick_service import run_agent_shop_tick

    result = run_agent_shop_tick(
        user_ids=user_ids,
        max_purchases=max(1, min(max_purchases, 100)),
        max_coins=max(1, min(max_coins, 500)),
        purchases_per_user=max(1, min(purchases_per_user, 10)),
        dry_run=dry_run,
    )
    record_hit(
        "/api/agent/shop/tick",
        method="POST",
        status=200,
        success=bool(result.get("success", True)),
        payment_method="agent_mn2",
        agent_id="shop_tick",
        meta={
            "dry_run": dry_run,
            "max_purchases": max_purchases,
            "purchased": result.get("purchased") or result.get("purchase_count"),
        },
    )
    return jsonify(result), 200
