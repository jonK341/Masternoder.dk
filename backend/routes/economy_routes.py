"""Public MN2 economy — HTML page + spend/earn engagement + limb head proxies.

Every endpoint that reads or changes a user's balance, debits/credits MN2 or
creates a deposit address takes the user from the signed-in session only.
"""

from __future__ import annotations

import os

from flask import Blueprint, jsonify, make_response, request, send_from_directory

from backend.services import economy_engagement_service as eng
from backend.services import mn2_limb_head_bridge as limb

economy_bp = Blueprint("economy", __name__)

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_ECONOMY_DIR = os.path.join(_REPO_ROOT, "economy")


_CLAIMED_USER_KEYS = ("user_id", "from_user", "buyer_id", "player_id")


def _claimed_user(body: dict | None = None) -> str:
    """A user id the client sent in the body or query string (never trusted on its own)."""
    body = body or {}
    for key in _CLAIMED_USER_KEYS:
        val = str(body.get(key) or "").strip()
        if val:
            return val
    return str(request.args.get("user_id") or "").strip()


def _session_uid() -> str:
    """Signed-in user from the Flask session only (no body/query/fingerprint fallback)."""
    from backend.services.account_resolution_service import resolve_user_id_with_source

    try:
        uid, source = resolve_user_id_with_source(
            from_body=False, from_query=False, use_identification=False
        )
    except Exception:
        return ""
    uid = (uid or "").strip()
    if source != "session" or not uid or uid.lower() == "default_user":
        return ""
    return uid


def _session_user(body: dict | None = None):
    """Require a signed-in user. Returns (uid, None) or (None, (response, status)).

    No session -> 401 SESSION_REQUIRED. A body/query user id that differs from
    the session user -> 403 USER_MISMATCH.
    """
    uid = _session_uid()
    if not uid:
        return None, (jsonify({"ok": False, "error": "Sign in first.", "code": "SESSION_REQUIRED"}), 401)
    claimed = _claimed_user(body)
    if claimed and claimed != uid:
        return None, (jsonify({
            "ok": False,
            "error": "user_id does not match the signed-in account.",
            "code": "USER_MISMATCH",
        }), 403)
    return uid, None


def _optional_user(body: dict | None = None):
    """Public endpoints that add the caller's own stats when signed in.

    Anonymous callers get public data only (any user id they send is ignored,
    so nothing per-user is returned). A signed-in caller naming a different
    user id gets 403 USER_MISMATCH.
    """
    uid = _session_uid()
    if not uid:
        return "", None
    return _session_user(body)


def _real_money_gate(uid: str, body: dict | None = None):
    """Password-verification gate for MN2 spends; fails closed on errors."""
    body = body or {}
    token = (str(body.get("verification_token") or body.get("security_token") or "").strip()) or None
    try:
        from backend.services.account_security_service import check_real_money_action

        sec_err = check_real_money_action(uid, verification_token=token)
    except Exception:
        sec_err = "Security verification unavailable; spend not processed."
    if sec_err:
        return (jsonify({
            "ok": False,
            "error": sec_err,
            "code": "PASSWORD_VERIFICATION_REQUIRED",
            "requires_verification": True,
        }), 403)
    return None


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
    uid, err = _optional_user()
    if err:
        return err
    result = limb.economy_snapshot()
    monitor = eng.monitor(user_id=uid)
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
    payload["me"] = eng.user_stats(uid) if uid else None
    return jsonify(payload)


@economy_bp.route("/api/economy/status", methods=["GET"])
def economy_status():
    uid, err = _optional_user()
    if err:
        return err
    result = limb.economy_status()
    mon = eng.monitor(user_id=uid)
    if not result.get("ok"):
        return jsonify({"ok": False, "error": result.get("error") or "head_unreachable", "monitor": mon}), 503
    payload = result.get("response") if isinstance(result.get("response"), dict) else dict(result)
    payload["monitor"] = mon
    return jsonify(payload)


@economy_bp.route("/api/economy/monitor", methods=["GET"])
def economy_monitor():
    uid, err = _optional_user()
    if err:
        return err
    return jsonify(eng.monitor(user_id=uid))


@economy_bp.route("/api/economy/revenue", methods=["GET"])
def economy_revenue():
    """Public read-only revenue breakdown (tips / packs / battles / treasury)."""
    return jsonify(eng.revenue_breakdown())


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
    uid, err = _optional_user()
    if err:
        return err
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
    uid, err = _session_user(body)
    if err:
        return err
    result = eng.claim_challenge(user_id=uid, challenge_id=str(body.get("challenge_id") or ""))
    status = 200 if result.get("ok") else 400
    result["me"] = eng.user_stats(uid)
    return jsonify(result), status


@economy_bp.route("/api/economy/boost", methods=["POST"])
def economy_boost():
    body = request.get_json(silent=True) or {}
    uid, err = _session_user(body)
    if err:
        return err
    gate = _real_money_gate(uid, body)
    if gate:
        return gate
    result = eng.buy_boost(user_id=uid)
    status = 200 if result.get("ok") else (400 if result.get("error") == "insufficient_mn2" else 400)
    result["me"] = eng.user_stats(uid)
    return jsonify(result), status


@economy_bp.route("/api/economy/pledge", methods=["POST"])
def economy_pledge_open():
    body = request.get_json(silent=True) or {}
    uid, err = _session_user(body)
    if err:
        return err
    gate = _real_money_gate(uid, body)
    if gate:
        return gate
    result = eng.open_pledge(user_id=uid, amount_mn2=float(body.get("amount_mn2") or body.get("amount") or 0))
    status = 200 if result.get("ok") else 400
    result["me"] = eng.user_stats(uid)
    return jsonify(result), status


@economy_bp.route("/api/economy/pledge/unlock", methods=["POST"])
def economy_pledge_unlock():
    body = request.get_json(silent=True) or {}
    uid, err = _session_user(body)
    if err:
        return err
    result = eng.unlock_pledge(user_id=uid)
    status = 200 if result.get("ok") else 400
    result["me"] = eng.user_stats(uid)
    return jsonify(result), status


@economy_bp.route("/api/economy/invite", methods=["GET", "POST"])
def economy_invite():
    body = request.get_json(silent=True) or {}
    uid, err = _session_user(body)
    if err:
        return err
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
    uid, err = _session_user()
    if err:
        return err
    return jsonify(eng.user_stats(uid))


@economy_bp.route("/api/economy/mechanics", methods=["GET"])
def economy_mechanics():
    return jsonify(eng.mechanics_catalog())


@economy_bp.route("/api/economy/heartbeat", methods=["POST"])
def economy_heartbeat():
    body = request.get_json(silent=True) or {}
    uid, err = _session_user(body)
    if err:
        return err
    viewer_id = str(body.get("viewer_id") or "").strip()
    page = str(body.get("page") or "/economy/")
    # Presence earn is credited to the signed-in user only, never to a viewer id.
    play_id = uid
    eng.record_view(user_id=uid, viewer_id=viewer_id, page=page)
    if eng.head_recently_down():
        # A head call just failed: do not make every poll wait on another timeout.
        result = {"ok": False, "error": "head_unreachable", "detail": "skipped: head recently down"}
    else:
        try:
            result = limb.economy_heartbeat(
                viewer_id=viewer_id or uid or "anon",
                page=page,
                referrer=str(body.get("referrer") or ""),
                user_id=uid,
            )
        except Exception as exc:
            result = {"ok": False, "error": "head_exception", "detail": str(exc)[:200]}
        eng.note_head_result("heartbeat", result if isinstance(result, dict) else {"ok": False})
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
    uid, err = _session_user(body)
    if err:
        return err
    result = eng.claim_daily_visit(user_id=uid)
    status = 200 if result.get("ok") else 400
    result["me"] = eng.user_stats(uid)
    return jsonify(result), status


@economy_bp.route("/api/economy/tip", methods=["POST"])
def economy_tip():
    body = request.get_json(silent=True) or {}
    uid, err = _session_user(body)
    if err:
        return err
    gate = _real_money_gate(uid, body)
    if gate:
        return gate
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
    uid, err = _session_user(body)
    if err:
        return err
    gate = _real_money_gate(uid, body)
    if gate:
        return gate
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
    uid, err = _session_user(body)
    if err:
        return err
    from backend.services.mn2_wallet_service import get_or_create_deposit_address

    wallet = get_or_create_deposit_address(uid)
    me = eng.user_stats(uid)
    return jsonify({
        "ok": bool(wallet.get("success")),
        "daemon_starting": str(wallet.get("error") or "").startswith("daemon_starting"),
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
    uid, err = _session_user(body)
    if err:
        return err
    if not action:
        return jsonify({"ok": False, "error": "action_required"}), 400
    gate = _real_money_gate(uid, body)
    if gate:
        return gate
    from backend.services.mn2_wallet_service import get_or_create_deposit_address

    wallet = get_or_create_deposit_address(uid)
    # Always the signed-in user's own deposit address; a client-supplied
    # pay_address/deposit_address is ignored.
    pay_address = str(wallet.get("deposit_address") or "").strip()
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
    uid, err = _session_user(body)
    if err:
        return err
    gate = _real_money_gate(uid, body)
    if gate:
        return gate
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
