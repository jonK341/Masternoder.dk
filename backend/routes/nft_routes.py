"""NFT catalog, primary sale, and resale book."""
from __future__ import annotations

import os
import urllib.parse

from flask import Blueprint, Response, jsonify, request

from backend.services.account_resolution_service import resolve_user_id
from backend.services.account_security_service import check_purchase_action
from backend.services import nft_exchange_service as nft

nft_bp = Blueprint("nft", __name__)


def _uid(from_body: bool = False) -> str:
    if from_body:
        data = request.get_json(silent=True) or {}
        if data.get("user_id"):
            return str(data["user_id"]).strip()
    return resolve_user_id(from_body=from_body, from_query=True)


def _int_arg(name: str, default: int, lo: int, hi: int) -> int:
    """Query int that never raises on junk input (a bad ?limit= used to be a 500)."""
    try:
        value = int(request.args.get(name) or default)
    except (TypeError, ValueError):
        value = default
    return max(lo, min(hi, value))


def _signed_in_user():
    """Signed-in session user for routes that spend coins or change ownership.

    The old code took user_id from the request body before the session, so anyone could
    spend another account's coins, list or cancel its editions, or change its avatar by
    sending that account's id. Same rule as the points routes: the session decides, and a
    body/query id that differs from it is refused. Returns (user_id, None) or (None, response).
    """
    from backend.services.points_api_auth import claimed_user, session_uid

    uid = session_uid()
    if not uid:
        return None, (jsonify({"success": False, "error": "Sign in first.", "code": "SESSION_REQUIRED"}), 401)
    claimed = claimed_user(request.get_json(silent=True) or {}, request)
    if claimed and claimed != uid:
        return None, (jsonify({
            "success": False,
            "error": "user_id does not match the signed-in account.",
            "code": "USER_MISMATCH",
        }), 403)
    if uid.lower().startswith(("house:", "agent:")):
        return None, (jsonify({"success": False, "error": "reserved_user_id"}), 403)
    return uid, None


def _base_url() -> str:
    base = (os.environ.get("BASE_URL") or "").strip().rstrip("/")
    if base.endswith("/vidgenerator"):
        base = base.rsplit("/vidgenerator", 1)[0]
    return base or request.url_root.rstrip("/")


@nft_bp.route("/api/nft/catalog", methods=["GET"])
def nft_catalog():
    return jsonify(nft.catalog())


@nft_bp.route("/api/nft/listings", methods=["GET"])
def nft_listings():
    return jsonify(nft.open_listings(limit=_int_arg("limit", 50, 1, 200)))


@nft_bp.route("/api/nft/deals", methods=["GET"])
def nft_deals():
    return jsonify(nft.deals(limit=_int_arg("limit", 20, 1, 100)))


@nft_bp.route("/api/nft/holdings", methods=["GET"])
def nft_holdings():
    return jsonify(nft.holdings(_uid()))


@nft_bp.route("/api/nft/buy-coins", methods=["POST"])
def nft_buy_coins():
    data = request.get_json(silent=True) or {}
    uid, denied = _signed_in_user()
    if denied:
        return denied
    result = nft.buy_with_coins(uid, data.get("sku"))
    return jsonify(result), 200 if result.get("success") else 400


@nft_bp.route("/api/nft/buy-paypal", methods=["POST"])
def nft_buy_paypal():
    """Start a PayPal checkout at the catalog USD price. Capture mints the serial."""
    data = request.get_json(silent=True) or {}
    user_id = _uid(from_body=True)
    sku = str(data.get("sku") or "").strip()
    sku_row = nft.paypal_item_map().get(sku)
    if not sku_row:
        return jsonify({"success": False, "error": "unknown_sku"}), 400
    if not user_id or user_id.lower() == "default_user":
        return jsonify({
            "success": False,
            "error": "Create an account first",
            "code": "ACCOUNT_REQUIRED",
        }), 400

    amount = float(sku_row["price_usd"])
    token = (data.get("verification_token") or data.get("security_token") or "").strip() or None
    sec_err = check_purchase_action(user_id, verification_token=token, price_usd=amount)
    if sec_err:
        return jsonify({
            "success": False,
            "error": sec_err,
            "code": "PASSWORD_VERIFICATION_REQUIRED",
            "requires_verification": True,
        }), 403

    base = _base_url()
    item_name = sku_row.get("name") or sku
    return_to = str(data.get("return_to") or "market").strip().lower()
    page_path = "/nft" if return_to == "nft" else "/market"
    return_url = (
        f"{base}{page_path}?paypal=success"
        f"&item_id={urllib.parse.quote(sku)}"
        f"&user_id={urllib.parse.quote(user_id)}"
    )
    cancel_url = f"{base}{page_path}?paypal=cancel"
    try:
        from backend.services.paypal_service import create_order, remember_shop_order

        result = create_order(
            amount=amount,
            currency="USD",
            item_name=item_name,
            return_url=return_url,
            cancel_url=cancel_url,
            metadata={"item_id": sku, "user_id": user_id, "kind": "nft"},
        )
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500
    if not result.get("success"):
        return jsonify({"success": False, "error": result.get("error", "Unknown error")}), 500
    try:
        remember_shop_order(result.get("order_id"), {
            "status": "pending",
            "item_id": sku,
            "item_name": item_name,
            "user_id": user_id,
            "amount": amount,
            "currency": "USD",
        })
    except Exception:
        pass
    return jsonify({
        "success": True,
        "order_id": result.get("order_id"),
        "approve_url": result.get("approve_url"),
        "amount": amount,
        "item_id": sku,
        "item_name": item_name,
    })


@nft_bp.route("/api/nft/list", methods=["POST"])
def nft_list():
    data = request.get_json(silent=True) or {}
    uid, denied = _signed_in_user()
    if denied:
        return denied
    result = nft.list_for_sale(uid, data.get("edition_id"), data.get("price_coins"))
    return jsonify(result), 200 if result.get("success") else 400


@nft_bp.route("/api/nft/buy", methods=["POST"])
def nft_buy_listing():
    data = request.get_json(silent=True) or {}
    uid, denied = _signed_in_user()
    if denied:
        return denied
    result = nft.buy_listing(uid, data.get("listing_id"))
    return jsonify(result), 200 if result.get("success") else 400


@nft_bp.route("/api/nft/cancel", methods=["POST"])
def nft_cancel():
    data = request.get_json(silent=True) or {}
    uid, denied = _signed_in_user()
    if denied:
        return denied
    result = nft.cancel_listing(uid, data.get("listing_id"))
    return jsonify(result), 200 if result.get("success") else 400


@nft_bp.route("/api/nft/wallet", methods=["GET"])
def nft_wallet():
    return jsonify(nft.wallet_summary(_uid()))


@nft_bp.route("/api/nft/avatar-presets", methods=["GET"])
def nft_avatar_presets():
    return jsonify(nft.avatar_presets_for_user(_uid()))


@nft_bp.route("/api/nft/emblems", methods=["GET"])
def nft_emblems():
    return jsonify(nft.emblems_for_user(_uid()))


@nft_bp.route("/api/nft/equip-avatar", methods=["POST"])
def nft_equip_avatar():
    data = request.get_json(silent=True) or {}
    uid, denied = _signed_in_user()
    if denied:
        return denied
    result = nft.equip_avatar(uid, data.get("edition_id"))
    return jsonify(result), 200 if result.get("success") else 400


# ---- chain-driven mints (docs/NFT_CHAIN_MINT.md) ----------------------------

def _chain():
    from backend.services import nft_chain_mint_service

    return nft_chain_mint_service


def _viewer() -> str:
    from backend.services.points_api_auth import session_uid

    try:
        return session_uid()
    except Exception:
        return ""


@nft_bp.route("/api/nft/chain/status", methods=["GET"])
def nft_chain_status():
    """Countdown, latest mints and totals. Also pulls: mints any newly eligible block (throttled)."""
    try:
        body = _chain().status(run_sync=True, latest=_int_arg("latest", 6, 1, 24), viewer=_viewer())
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)[:200]}), 500
    resp = jsonify(body)
    resp.headers["Cache-Control"] = "no-store"
    return resp


@nft_bp.route("/api/nft/chain/mints", methods=["GET"])
def nft_chain_mints():
    return jsonify(_chain().mints(
        limit=_int_arg("limit", 24, 1, 100),
        offset=_int_arg("offset", 0, 0, 1_000_000),
        rarity=(request.args.get("rarity") or "").strip().lower(),
        owner=(request.args.get("owner") or "").strip(),
        viewer=_viewer(),
    ))


@nft_bp.route("/api/nft/chain/sync", methods=["POST"])
def nft_chain_sync():
    """Pull-mint now (idempotent). Safe for anyone to call: it only mints heights that are already final."""
    try:
        return jsonify(_chain().sync())
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)[:200]}), 500


@nft_bp.route("/api/nft/chain/mint/<int:height>", methods=["GET"])
def nft_chain_mint_one(height: int):
    row = _chain().get_edition_by_height(height)
    if not row:
        return jsonify({"success": False, "error": "not_minted"}), 404
    return jsonify({"success": True, "mint": _chain()._gallery_row(row, _viewer()), "seed": row.get("seed"), "traits": row.get("traits")})


@nft_bp.route("/api/nft/chain/art/<int:height>.svg", methods=["GET"])
def nft_chain_art(height: int):
    row = _chain().get_edition_by_height(height)
    if not row:
        return Response("not minted", status=404, mimetype="text/plain")
    resp = Response(_chain().render_svg(row), mimetype="image/svg+xml")
    resp.headers["Cache-Control"] = "public, max-age=86400, immutable"
    return resp


@nft_bp.route("/api/nft/chain/claim", methods=["POST"])
def nft_chain_claim():
    data = request.get_json(silent=True) or {}
    uid, denied = _signed_in_user()
    if denied:
        return denied
    result = _chain().claim(uid, data.get("edition_id"))
    return jsonify(result), 200 if result.get("success") else 400
