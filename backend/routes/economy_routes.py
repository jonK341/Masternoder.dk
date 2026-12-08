"""Public MN2 economy — HTML page + spend/earn engagement + limb head proxies."""

from __future__ import annotations

import os

from flask import Blueprint, jsonify, make_response, request, send_from_directory

from backend.services import economy_engagement_service as eng
from backend.services import mn2_limb_head_bridge as limb

economy_bp = Blueprint("economy", __name__)

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_ECONOMY_DIR = os.path.join(_REPO_ROOT, "economy")


def _uid(body: dict | None = None) -> str:
    body = body or {}
    q = request.args.get("user_id") or ""
    return str(body.get("user_id") or body.get("from_user") or body.get("buyer_id") or q or "").strip()


@economy_bp.route("/economy/", methods=["GET"])
@economy_bp.route("/economy", methods=["GET"])
@economy_bp.route("/economy/index.html", methods=["GET"])
def economy_page():
    """Serve the public economy hub HTML (explicit route — avoids hub 404 gaps)."""
    index_path = os.path.join(_ECONOMY_DIR, "index.html")
    if not os.path.isfile(index_path):
        return (
            "<!DOCTYPE html><html><body><h1>MN2 Economy</h1>"
            "<p>economy/index.html missing on server.</p>"
            "<p><a href=\"/\">Home</a></p></body></html>",
            404,
            {"Content-Type": "text/html; charset=utf-8"},
        )
    resp = make_response(send_from_directory(_ECONOMY_DIR, "index.html", mimetype="text/html; charset=utf-8"))
    resp.headers["Cache-Control"] = "no-cache, max-age=0, must-revalidate"
    resp.headers["X-Economy-Page"] = "1"
    return resp


@economy_bp.route("/api/economy/snapshot", methods=["GET"])
@economy_bp.route("/api/economy/hub", methods=["GET"])
@economy_bp.route("/api/economy", methods=["GET"])
def economy_snapshot():
    result = limb.economy_snapshot()
    monitor = eng.monitor(user_id=_uid())
    if not result.get("ok"):
        return jsonify({
            "ok": False,
            "error": result.get("error") or "head_unreachable",
            "detail": result.get("detail"),
            "viewers_live": monitor.get("viewers_live") or 0,
            "revenue_mn2": 0,
            "monitor": monitor,
            "money_loop": [
                "Open /economy/ and claim daily commitment",
                "Spend MN2 on tips or packs",
                "Earn through presence heartbeats",
                "Climb the earnings highscore",
            ],
        }), 503
    payload = result.get("response") if isinstance(result.get("response"), dict) else dict(result)
    payload["monitor"] = monitor
    payload["me"] = eng.user_stats(_uid()) if _uid() else None
    return jsonify(payload)


@economy_bp.route("/api/economy/status", methods=["GET"])
def economy_status():
    result = limb.economy_status()
    mon = eng.monitor(user_id=_uid())
    if not result.get("ok"):
        return jsonify({"ok": False, "error": result.get("error") or "head_unreachable", "monitor": mon}), 503
    payload = result.get("response") if isinstance(result.get("response"), dict) else dict(result)
    payload["monitor"] = mon
    return jsonify(payload)


@economy_bp.route("/api/economy/monitor", methods=["GET"])
def economy_monitor():
    return jsonify(eng.monitor(user_id=_uid()))


@economy_bp.route("/api/economy/leaderboard", methods=["GET"])
def economy_leaderboard():
    limit = request.args.get("limit", 20, type=int)
    period = (request.args.get("period") or "all").strip().lower()
    if period not in ("all", "weekly"):
        period = "all"
    return jsonify(eng.leaderboard(limit=limit or 20, period=period))


@economy_bp.route("/api/economy/activity", methods=["GET"])
def economy_activity():
    limit = request.args.get("limit", 30, type=int)
    return jsonify(eng.activity_feed(limit=limit or 30))


@economy_bp.route("/api/economy/challenges", methods=["GET"])
def economy_challenges():
    uid = _uid()
    if not uid:
        return jsonify({"ok": True, "challenges": [
            {
                "id": c["id"],
                "title": c["title"],
                "description": c["description"],
                "goal": c["goal"],
                "progress": 0,
                "reward_mn2": c["reward_mn2"],
                "completed": False,
                "claimed": False,
            }
            for c in eng.CHALLENGES
        ]})
    return jsonify({"ok": True, "challenges": eng.user_stats(uid).get("challenges") or []})


@economy_bp.route("/api/economy/challenges/claim", methods=["POST"])
def economy_challenge_claim():
    body = request.get_json(silent=True) or {}
    uid = _uid(body)
    if not uid:
        return jsonify({"ok": False, "error": "user_id_required"}), 400
    result = eng.claim_challenge(user_id=uid, challenge_id=str(body.get("challenge_id") or ""))
    status = 200 if result.get("ok") else 400
    result["me"] = eng.user_stats(uid)
    return jsonify(result), status


@economy_bp.route("/api/economy/boost", methods=["POST"])
def economy_boost():
    body = request.get_json(silent=True) or {}
    uid = _uid(body)
    if not uid:
        return jsonify({"ok": False, "error": "user_id_required"}), 400
    result = eng.buy_boost(user_id=uid)
    status = 200 if result.get("ok") else (400 if result.get("error") == "insufficient_mn2" else 400)
    result["me"] = eng.user_stats(uid)
    return jsonify(result), status


@economy_bp.route("/api/economy/pledge", methods=["POST"])
def economy_pledge_open():
    body = request.get_json(silent=True) or {}
    uid = _uid(body)
    if not uid:
        return jsonify({"ok": False, "error": "user_id_required"}), 400
    result = eng.open_pledge(user_id=uid, amount_mn2=float(body.get("amount_mn2") or body.get("amount") or 0))
    status = 200 if result.get("ok") else 400
    result["me"] = eng.user_stats(uid)
    return jsonify(result), status


@economy_bp.route("/api/economy/pledge/unlock", methods=["POST"])
def economy_pledge_unlock():
    body = request.get_json(silent=True) or {}
    uid = _uid(body)
    if not uid:
        return jsonify({"ok": False, "error": "user_id_required"}), 400
    result = eng.unlock_pledge(user_id=uid)
    status = 200 if result.get("ok") else 400
    result["me"] = eng.user_stats(uid)
    return jsonify(result), status


@economy_bp.route("/api/economy/invite", methods=["GET", "POST"])
def economy_invite():
    body = request.get_json(silent=True) or {}
    uid = _uid(body)
    if not uid:
        return jsonify({"ok": False, "error": "user_id_required"}), 400
    if request.method == "GET":
        return jsonify(eng.ensure_invite_code(user_id=uid))
    code = str(body.get("code") or body.get("invite_code") or request.args.get("code") or "")
    if code:
        result = eng.redeem_invite(user_id=uid, code=code)
        status = 200 if result.get("ok") else 400
        result["me"] = eng.user_stats(uid)
        return jsonify(result), status
    return jsonify(eng.ensure_invite_code(user_id=uid))


@economy_bp.route("/api/economy/me", methods=["GET"])
def economy_me():
    uid = _uid()
    if not uid:
        return jsonify({"ok": False, "error": "user_id_required"}), 400
    return jsonify(eng.user_stats(uid))


@economy_bp.route("/api/economy/mechanics", methods=["GET"])
def economy_mechanics():
    return jsonify(eng.mechanics_catalog())


@economy_bp.route("/api/economy/heartbeat", methods=["POST"])
def economy_heartbeat():
    body = request.get_json(silent=True) or {}
    uid = _uid(body)
    viewer_id = str(body.get("viewer_id") or "").strip()
    page = str(body.get("page") or "/economy/")
    play_id = uid or viewer_id
    eng.record_view(user_id=uid, viewer_id=viewer_id, page=page)
    try:
        result = limb.economy_heartbeat(
            viewer_id=viewer_id or uid or "anon",
            page=page,
            referrer=str(body.get("referrer") or ""),
            user_id=uid,
        )
    except Exception as exc:
        result = {"ok": False, "error": "head_exception", "detail": str(exc)[:200]}
    earn = eng.record_heartbeat_earn(user_id=play_id, viewer_id=viewer_id)
    me = eng.user_stats(play_id) if play_id else None
    if not result.get("ok"):
        # Keep presence earn loop alive without the limb head.
        return jsonify({
            "ok": True,
            "head_online": False,
            "error": result.get("error") or "head_unreachable",
            "detail": result.get("detail"),
            "earn": earn,
            "me": me,
        })
    payload = result.get("response") if isinstance(result.get("response"), dict) else dict(result)
    payload["ok"] = True
    payload["head_online"] = True
    payload["earn"] = earn
    payload["me"] = me
    return jsonify(payload)


@economy_bp.route("/api/economy/claim-daily", methods=["POST"])
def economy_claim_daily():
    body = request.get_json(silent=True) or {}
    uid = _uid(body)
    if not uid:
        return jsonify({"ok": False, "error": "user_id_required"}), 400
    result = eng.claim_daily_visit(user_id=uid)
    status = 200 if result.get("ok") else 400
    result["me"] = eng.user_stats(uid)
    return jsonify(result), status


@economy_bp.route("/api/economy/tip", methods=["POST"])
def economy_tip():
    body = request.get_json(silent=True) or {}
    uid = _uid(body)
    if not uid:
        return jsonify({"ok": False, "error": "user_id_required"}), 400
    amount = float(body.get("amount_mn2") or body.get("amount") or 0)
    result = eng.spend_and_tip(
        user_id=uid,
        amount_mn2=amount,
        note=str(body.get("note") or ""),
    )
    if result.get("ok"):
        status = 200
    elif result.get("error") == "insufficient_mn2":
        status = 400
    elif result.get("error") in ("invalid_debit", "amount_required", "user_id_required"):
        status = 400
    else:
        status = 400
    result["me"] = eng.user_stats(uid)
    return jsonify(result), status


@economy_bp.route("/api/economy/buy-pack", methods=["POST"])
@economy_bp.route("/api/economy/buy", methods=["POST"])
def economy_buy_pack():
    body = request.get_json(silent=True) or {}
    uid = _uid(body)
    if not uid:
        return jsonify({"ok": False, "error": "user_id_required"}), 400
    result = eng.spend_and_buy_pack(
        user_id=uid,
        pack_id=str(body.get("pack_id") or ""),
        price_hint=float(body.get("price_mn2") or 0),
    )
    if result.get("ok"):
        status = 200
    elif result.get("error") == "insufficient_mn2":
        status = 400
    elif result.get("head_error"):
        status = 503
    else:
        status = 400
    result["me"] = eng.user_stats(uid)
    return jsonify(result), status


def _proxy_get(path: str):
    result = limb._get_json(path)
    if not result.get("ok"):
        return jsonify({"ok": False, "error": result.get("error") or "head_unreachable", "detail": result.get("detail")}), 503
    payload = result.get("response") if isinstance(result.get("response"), dict) else result
    return jsonify(payload)


@economy_bp.route("/api/economy/tools/missions", methods=["GET"])
def economy_tools_missions():
    return _proxy_get("/api/tools/missions")


@economy_bp.route("/api/economy/tools/upgrades", methods=["GET"])
def economy_tools_upgrades():
    return _proxy_get("/api/tools/upgrades")


@economy_bp.route("/api/economy/tools/packs", methods=["GET"])
def economy_tools_packs():
    return _proxy_get("/api/tools/packs")


@economy_bp.route("/api/economy/tools/treasury", methods=["GET"])
def economy_tools_treasury():
    return _proxy_get("/api/tools/treasury")


@economy_bp.route("/api/economy/tools/battle", methods=["GET"])
def economy_tools_battle():
    return _proxy_get("/api/tools/battle")


@economy_bp.route("/api/economy/tools/mobile", methods=["GET"])
def economy_tools_mobile():
    return _proxy_get("/api/tools/mobile")


@economy_bp.route("/api/economy/tools/machine", methods=["GET"])
def economy_tools_machine():
    return _proxy_get("/api/tools/machine")


_PLAY_FALLBACK = (
    ("mission_earn", "Mission earn", "Claim → submit → approve payout"),
    ("escrow_round", "Escrow round", "Open → fund → dual-approve → release"),
    ("pack_buy", "Buy pack", "Ensure offers then buy cheapest pack"),
    ("battle_house", "House battle", "Settle a 0.05 MN2 casino outcome"),
    ("battle_duel", "Duel", "Settle a PvP duel"),
    ("passport_issue", "Issue passport", "Mint an agent passport"),
    ("relay_ping", "Relay ping", "Register relay client + post"),
    ("cron_due", "Run cron due", "Fire due scheduler jobs"),
    ("watchtower_case", "Watchtower case", "Open a dispute case"),
    ("tip", "Tip 0.05", "Money-machine tip"),
    ("tour", "Play tour", "Run the safe money-loop demo set"),
)


@economy_bp.route("/api/economy/play", methods=["GET"])
def economy_play_catalog():
    result = limb.economy_play_catalog()
    if not result.get("ok"):
        return jsonify({
            "ok": True,
            "head_online": False,
            "plays": [
                {"id": pid, "label": label, "blurb": blurb}
                for pid, label, blurb in _PLAY_FALLBACK
            ],
            "error": result.get("error"),
        })
    payload = result.get("response") if isinstance(result.get("response"), dict) else dict(result)
    payload["ok"] = True
    payload["head_online"] = True
    return jsonify(payload)


@economy_bp.route("/api/economy/wallet", methods=["GET", "POST"])
def economy_wallet():
    """Ensure / return the player's MN2 deposit wallet + in-app balance."""
    body = request.get_json(silent=True) or {} if request.method == "POST" else {}
    uid = _uid(body)
    if not uid:
        return jsonify({"ok": False, "error": "user_id_required"}), 400
    from backend.services.mn2_wallet_service import get_or_create_deposit_address

    wallet = get_or_create_deposit_address(uid)
    me = eng.user_stats(uid)
    return jsonify({
        "ok": bool(wallet.get("success")),
        "user_id": uid,
        "deposit_address": wallet.get("deposit_address"),
        "mn2_balance": me.get("mn2_balance"),
        "earned_mn2": me.get("earned_mn2"),
        "wallet_error": wallet.get("error"),
        "wallets_url": "/wallets",
    })


@economy_bp.route("/api/economy/play", methods=["POST"])
@economy_bp.route("/api/economy/play/run", methods=["POST"])
def economy_play_run():
    body = request.get_json(silent=True) or {}
    action = str(body.get("action") or body.get("play") or "").strip()
    uid = _uid(body) or str(body.get("player_id") or "").strip() or "player"
    if not action:
        return jsonify({"ok": False, "error": "action_required"}), 400
    from backend.services.mn2_wallet_service import get_or_create_deposit_address

    wallet = get_or_create_deposit_address(uid)
    pay_address = str(
        body.get("pay_address")
        or body.get("deposit_address")
        or wallet.get("deposit_address")
        or ""
    ).strip()
    result = limb.economy_play(action=action, player_id=uid, pay_address=pay_address)
    if not result.get("ok"):
        return jsonify({
            "ok": False,
            "error": result.get("error") or "head_unreachable",
            "detail": result.get("detail"),
            "deposit_address": pay_address or None,
        }), 503
    payload = result.get("response") if isinstance(result.get("response"), dict) else dict(result)
    payload["ok"] = True
    payload["deposit_address"] = pay_address or None
    payload["me"] = eng.user_stats(uid)
    return jsonify(payload)


@economy_bp.route("/api/economy/buy-upgrade", methods=["POST"])
def economy_buy_upgrade():
    body = request.get_json(silent=True) or {}
    uid = _uid(body)
    if not uid:
        return jsonify({"ok": False, "error": "user_id_required"}), 400
    result = eng.spend_and_buy_upgrade(
        user_id=uid,
        upgrade_id=str(body.get("upgrade_id") or "hands_basic"),
    )
    if result.get("ok"):
        status = 200
    elif result.get("error") == "insufficient_mn2":
        status = 400
    elif result.get("head_error"):
        status = 503
    else:
        status = 400
    result["me"] = eng.user_stats(uid)
    return jsonify(result), status
