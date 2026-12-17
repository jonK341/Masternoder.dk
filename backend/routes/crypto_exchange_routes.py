"""MasterNoder crypto exchange API — 25 assets, swap, limit orders, tax, bonuses."""
import hmac
import math
import os
import urllib.parse

from flask import Blueprint, jsonify, request

from backend.services.account_resolution_service import resolve_user_id
from backend.services import crypto_exchange_service as ex

crypto_exchange_bp = Blueprint("crypto_exchange", __name__)


@crypto_exchange_bp.errorhandler(ValueError)
def _bad_number_handler(exc):
    """A malformed number in a request (float('abc')) is a 400, not a 500 stack trace."""
    return jsonify({"success": False, "error": "invalid_input"}), 400


def _uid(from_body: bool = False) -> str:
    # resolve_user_id prefers the signed-in session over any body/query user_id.
    return resolve_user_id(from_body=from_body, from_query=True)



def _owner_read():
    """Identity for per-user balance/history reads: the signed-in user only.

    The ops secret may read any user_id (admin tooling). Otherwise no session -> 401 and a
    query/body user_id naming someone else -> 403. Returns (user_id, None) or (None, (response, status)).
    """
    from backend.services.points_api_auth import claimed_user, ops_authorized, session_uid

    claimed = claimed_user(request.get_json(silent=True), request)
    if claimed and (ops_authorized(request) or _admin_authorized()):
        return claimed, None
    uid = session_uid()
    if not uid:
        return None, (jsonify({"success": False, "error": "Sign in to see your wallet.", "code": "SESSION_REQUIRED"}), 401)
    if claimed and claimed != uid:
        return None, (jsonify({"success": False, "error": "user_id does not match the signed-in account.", "code": "USER_MISMATCH"}), 403)
    return uid, None

def _num(value, default=None):
    """Finite float or default (NaN/inf/garbage/bool never reach money code)."""
    if isinstance(value, bool):
        return default
    try:
        x = float(value)
    except (TypeError, ValueError):
        return default
    return x if math.isfinite(x) else default


def _bad_request(error: str, **extra):
    out = {"success": False, "error": error}
    out.update(extra)
    return jsonify(out), 400


def _trade_caller():
    """Signed-in session user for endpoints that move balances (same pattern as the points routes, #208/#209).

    No session -> 401. A body/query user_id that differs from the session -> 403. The id is never taken
    from the client. Returns (user_id, None) or (None, (response, status)).
    """
    from backend.services.points_api_auth import claimed_user, session_uid

    uid = session_uid()
    if not uid:
        return None, (jsonify({
            "success": False,
            "error": "Sign in to trade.",
            "code": "SESSION_REQUIRED",
        }), 401)
    claimed = claimed_user(request.get_json(silent=True), request)
    if claimed and claimed != uid:
        return None, (jsonify({
            "success": False,
            "error": "user_id does not match the signed-in account.",
            "code": "USER_MISMATCH",
        }), 403)
    return uid, None


def _uid_pay() -> str:
    """PayPal create/capture identity: session first, then the posted user_id.

    These routes only credit the buyer recorded on the pending order (order_user_mismatch otherwise), so a
    posted id cannot redirect a payment; a capture with no usable id falls back to the stored buyer.
    """
    sid = _soft_session_uid()
    if sid:
        return sid
    data = request.get_json(silent=True) or {}
    if data.get("user_id"):
        return str(data["user_id"]).strip()
    return resolve_user_id(from_body=False, from_query=True)


def _soft_session_uid() -> str:
    """Viewer id for read endpoints (empty when anonymous). Never used to authorise a change."""
    from backend.services.points_api_auth import session_uid

    return session_uid()


def _money_out_guard():
    """Identity + password gate for endpoints that move real funds off the platform.

    The user must come from the signed-in session (a body/query user_id is not
    enough), a conflicting body user_id is rejected, and check_real_money_action
    must pass. Returns (user_id, None) or (None, (response, status)).
    """
    from backend.services.account_resolution_service import resolve_user_id_with_source

    data = request.get_json(silent=True) or {}
    uid, source = resolve_user_id_with_source(from_body=False, from_query=False)
    if source != "session" or not uid or uid.strip().lower() == "default_user":
        return None, (jsonify({
            "success": False,
            "error": "Sign in to withdraw.",
            "code": "SESSION_REQUIRED",
        }), 401)
    claimed = str(data.get("user_id") or request.args.get("user_id") or "").strip()
    if claimed and claimed != uid:
        return None, (jsonify({
            "success": False,
            "error": "user_id does not match the signed-in account.",
            "code": "USER_MISMATCH",
        }), 403)
    try:
        from backend.services.account_security_service import check_real_money_action

        token = (data.get("verification_token") or data.get("security_token") or "").strip() or None
        sec_err = check_real_money_action(uid, verification_token=token)
    except Exception:
        sec_err = "Security verification unavailable; withdraw not processed."
    if sec_err:
        return None, (jsonify({
            "success": False,
            "error": sec_err,
            "code": "PASSWORD_VERIFICATION_REQUIRED",
            "requires_verification": True,
        }), 403)
    return uid, None


def _clamp(value, lo: float, hi: float, default: float) -> float:
    x = _num(value)
    if x is None:
        return float(default)
    return max(lo, min(hi, x))


def _ops_ok() -> bool:
    """Ops secret for global ticks. Fail closed in production when no secret is set."""
    import hmac

    secret = ""
    for name in ("EXCHANGE_OPS_SECRET", "MN2_OPS_SECRET", "MN2_SCAN_SECRET"):
        secret = (os.environ.get(name) or "").strip()
        if secret:
            break
    if not secret:
        prod = (os.environ.get("FLASK_ENV") == "production") or (
            str(os.environ.get("PRODUCTION", "")).strip().lower() in ("1", "true", "yes")
        )
        return not prod
    for c in (request.headers.get("X-Ops-Token"), request.headers.get("X-Ops-Secret"), request.args.get("token")):
        if c and hmac.compare_digest(str(c).strip().encode(), secret.encode()):
            return True
    return False


def _base_url() -> str:
    base = (os.environ.get("BASE_URL") or "").strip().rstrip("/")
    if base.endswith("/vidgenerator"):
        base = base.rsplit("/vidgenerator", 1)[0]
    return base or request.url_root.rstrip("/")


def _mn2_paypal_pack(pack_id: str):
    from backend.routes.shop_routes import get_mn2_pack_map

    pack = get_mn2_pack_map().get((pack_id or "").strip())
    if not pack:
        return None
    rails = [str(r).lower() for r in (pack.get("payment_rails") or pack.get("rails") or [])]
    if rails and "paypal" not in rails:
        return None
    if float(pack.get("price_usd") or 0) <= 0 or float(pack.get("mn2_granted") or 0) <= 0:
        return None
    return pack


@crypto_exchange_bp.route("/api/exchange/health", methods=["GET"])
def exchange_health():
    return jsonify(ex.health()), 200


@crypto_exchange_bp.route("/api/exchange/catalog", methods=["GET"])
def exchange_catalog():
    return jsonify(ex.get_catalog())


@crypto_exchange_bp.route("/api/exchange/tickers", methods=["GET"])
def exchange_tickers():
    return jsonify(ex.get_all_tickers())


@crypto_exchange_bp.route("/api/exchange/ticker/<symbol>", methods=["GET"])
def exchange_ticker(symbol):
    result = ex.get_ticker(symbol)
    code = 200 if result.get("success") else 404
    return jsonify(result), code


@crypto_exchange_bp.route("/api/exchange/wallet", methods=["GET"])
def exchange_wallet():
    uid, err = _owner_read()
    if err:
        return err
    return jsonify(ex.get_wallet(uid))


@crypto_exchange_bp.route("/api/exchange/wallets/ensure", methods=["POST"])
def exchange_wallets_ensure():
    """Ensure the caller (and optionally agents) have slots for every tradeable coin."""
    data = request.get_json(silent=True) or {}
    uid = _uid(from_body=True)
    wallet = ex.get_wallet(uid) if uid else {"success": False, "error": "user_id required"}
    agents = None
    if data.get("agents") or data.get("include_agents"):
        agents = ex.ensure_agent_wallets()
    return jsonify({"success": bool(wallet.get("success")), "wallet": wallet, "agents": agents})


@crypto_exchange_bp.route("/api/exchange/stable-markets", methods=["GET"])
def exchange_stable_markets():
    from backend.services.exchange_stable_markets_service import stable_markets_status
    return jsonify(stable_markets_status())


@crypto_exchange_bp.route("/api/exchange/stable-markets/sync", methods=["POST"])
def exchange_stable_markets_sync():
    from backend.services.exchange_stable_markets_service import sync_sales_pool_stables_from_venue
    if not (_admin_authorized() or _ops_ok()):
        return jsonify({"success": False, "error": "ops_secret_required"}), 403
    data = request.get_json(silent=True) or {}
    return jsonify(sync_sales_pool_stables_from_venue(dry_run=bool(data.get("dry_run"))))


@crypto_exchange_bp.route("/api/exchange/withdraw/stable", methods=["POST"])
def exchange_withdraw_stable():
    from backend.services.exchange_stable_markets_service import withdraw_user_stable
    uid, err = _money_out_guard()
    if err:
        return err
    data = request.get_json(silent=True) or {}
    amount = _num(data.get("amount"))
    if amount is None or amount <= 0:
        return _bad_request("invalid_amount")
    result = withdraw_user_stable(
        uid,
        data.get("asset") or data.get("symbol") or "",
        amount,
        (data.get("address") or "").strip(),
        data.get("network"),
    )
    code = 200 if result.get("success") else 400
    return jsonify(result), code


@crypto_exchange_bp.route("/api/exchange/multi-wallet", methods=["GET"])
def exchange_multi_wallet():
    uid, err = _owner_read()
    if err:
        return err
    from backend.services.exchange_multi_wallet_service import multi_wallet_overview
    return jsonify(multi_wallet_overview(uid))


@crypto_exchange_bp.route("/api/exchange/deposit", methods=["GET"])
def exchange_deposit_info():
    uid, err = _owner_read()
    if err:
        return err
    from backend.services.exchange_multi_wallet_service import get_deposit_instructions
    amount = request.args.get("amount")
    if amount not in (None, "") and _num(amount) is None:
        return _bad_request("invalid_amount")
    return jsonify(get_deposit_instructions(
        uid,
        (request.args.get("asset") or request.args.get("symbol") or "").strip(),
        amount=_num(amount) if amount not in (None, "") else None,
        network=request.args.get("network"),
    ))


@crypto_exchange_bp.route("/api/exchange/deposit/intent", methods=["POST"])
def exchange_deposit_intent():
    from backend.services.exchange_multi_wallet_service import create_deposit_intent
    uid, err = _trade_caller()
    if err:
        return err
    data = request.get_json(silent=True) or {}
    amount = _num(data.get("amount"))
    if amount is None or amount <= 0:
        return _bad_request("invalid_amount")
    result = create_deposit_intent(
        uid,
        data.get("asset") or data.get("symbol") or "",
        amount,
        network=data.get("network"),
    )
    return jsonify(result), (200 if result.get("success") else 400)


@crypto_exchange_bp.route("/api/exchange/deposit/confirm", methods=["POST"])
def exchange_deposit_confirm():
    from backend.services.exchange_multi_wallet_service import confirm_deposit_txid
    uid, err = _trade_caller()
    if err:
        return err
    data = request.get_json(silent=True) or {}
    amount = data.get("amount")
    if amount not in (None, "") and _num(amount) is None:
        return _bad_request("invalid_amount")
    result = confirm_deposit_txid(
        uid,
        data.get("asset") or data.get("symbol") or "",
        str(data.get("txid") or "").strip(),
        amount=_num(amount) if amount not in (None, "") else None,
        intent_id=data.get("intent_id"),
    )
    return jsonify(result), (200 if result.get("success") else 400)


@crypto_exchange_bp.route("/api/exchange/withdraw", methods=["POST"])
def exchange_withdraw_any():
    from backend.services.exchange_multi_wallet_service import withdraw_user_asset
    uid, err = _money_out_guard()
    if err:
        return err
    data = request.get_json(silent=True) or {}
    amount = _num(data.get("amount"))
    if amount is None or amount <= 0:
        return _bad_request("invalid_amount")
    result = withdraw_user_asset(
        uid,
        data.get("asset") or data.get("symbol") or "",
        amount,
        (data.get("address") or "").strip(),
        data.get("network"),
    )
    return jsonify(result), (200 if result.get("success") else 400)


@crypto_exchange_bp.route("/api/exchange/multi-wallet/daemon", methods=["GET"])
def exchange_multi_wallet_daemon_status():
    from backend.services.exchange_multi_wallet_service import daemon_status
    return jsonify(daemon_status())


@crypto_exchange_bp.route("/api/exchange/multi-wallet/tick", methods=["POST"])
def exchange_multi_wallet_tick():
    from backend.services.exchange_multi_wallet_service import run_multi_wallet_tick
    if not _ops_ok():
        return jsonify({"success": False, "error": "ops_secret_required"}), 403
    data = request.get_json(silent=True) or {}
    return jsonify(run_multi_wallet_tick(force=bool(data.get("force"))))


@crypto_exchange_bp.route("/api/exchange/quote", methods=["POST"])
def exchange_quote():
    data = request.get_json(silent=True) or {}
    # A quote moves no money, so it keeps the legacy identity resolution (session first).
    return jsonify(ex.quote_swap(
        _uid(from_body=True),
        data.get("symbol"),
        data.get("side"),
        _num(data.get("amount"), 0.0),
        data.get("quote") or "MN2",
    ))


@crypto_exchange_bp.route("/api/exchange/swap", methods=["POST"])
def exchange_swap():
    uid, err = _trade_caller()
    if err:
        return err
    data = request.get_json(silent=True) or {}
    amount = _num(data.get("amount"))
    if amount is None or amount <= 0:
        return _bad_request("invalid_amount")
    return jsonify(ex.execute_swap(
        uid,
        str(data.get("quote_id") or ""),
        data.get("symbol"),
        data.get("side"),
        amount,
        data.get("quote") or "MN2",
    ))


@crypto_exchange_bp.route("/api/exchange/orders", methods=["GET"])
def exchange_orders_list():
    symbol = request.args.get("symbol")
    side = request.args.get("side")
    limit = _num(request.args.get("limit"), 50)
    mine = str(request.args.get("mine") or "").strip().lower() in ("1", "true", "yes")
    return jsonify(ex.list_orders(
        symbol=symbol, side=side, limit=int(limit),
        public=True, viewer=_soft_session_uid(), mine_only=mine,
    ))


@crypto_exchange_bp.route("/api/exchange/orders", methods=["POST"])
def exchange_orders_create():
    uid, err = _trade_caller()
    if err:
        return err
    data = request.get_json(silent=True) or {}
    amount = _num(data.get("amount"))
    price = _num(data.get("limit_price"))
    if amount is None or amount <= 0 or price is None or price <= 0:
        return _bad_request("invalid_order")
    return jsonify(ex.create_limit_order(
        uid,
        data.get("symbol"),
        data.get("side"),
        amount,
        price,
        data.get("quote") or "MN2",
    ))


@crypto_exchange_bp.route("/api/exchange/orders/cancel", methods=["POST"])
def exchange_orders_cancel():
    uid, err = _trade_caller()
    if err:
        return err
    data = request.get_json(silent=True) or {}
    return jsonify(ex.cancel_order(uid, str(data.get("order_id") or "")))


@crypto_exchange_bp.route("/api/exchange/trades", methods=["GET"])
def exchange_trades():
    limit = _num(request.args.get("limit"), 30)
    return jsonify(ex.list_trades(limit=int(limit), public=True, viewer=_soft_session_uid()))


@crypto_exchange_bp.route("/api/exchange/bonus/claim", methods=["POST"])
def exchange_bonus_claim():
    uid, err = _trade_caller()
    if err:
        return err
    data = request.get_json(silent=True) or {}
    return jsonify(ex.claim_welcome_bonus(
        uid,
        data.get("terms_version") or "",
        bool(data.get("accepted")),
    ))


@crypto_exchange_bp.route("/api/exchange/staking/claim", methods=["POST"])
def exchange_staking_claim():
    uid, err = _trade_caller()
    if err:
        return err
    data = request.get_json(silent=True) or {}
    return jsonify(ex.claim_staking_rewards(uid, data.get("symbol")))


@crypto_exchange_bp.route("/api/exchange/tax-report", methods=["GET"])
def exchange_tax_report():
    uid, err = _owner_read()
    if err:
        return err
    year = _num(request.args.get("year"))
    return jsonify(ex.get_tax_report(uid, int(year) if year else None))


@crypto_exchange_bp.route("/api/exchange/rewards", methods=["GET"])
def exchange_rewards():
    uid, err = _owner_read()
    if err:
        return err
    return jsonify(ex.get_rewards_status(uid))


@crypto_exchange_bp.route("/api/exchange/user-progress", methods=["GET"])
def exchange_user_progress():
    return jsonify(ex.get_user_progress_report(_uid()))


@crypto_exchange_bp.route("/api/exchange/profit-agent", methods=["GET"])
def exchange_profit_agent():
    from backend.services.crypto_exchange_profit_agent_service import build_profit_report

    return jsonify(build_profit_report(_uid()))


@crypto_exchange_bp.route("/api/exchange/gateway/status", methods=["GET"])
def exchange_gateway_status():
    from backend.services.crypto_exchange_gateway_service import gateway_status

    return jsonify(gateway_status())


def _admin_authorized() -> bool:
    secret = (
        os.environ.get("EXCHANGE_ADMIN_KEY")
        or os.environ.get("COGS_ADMIN_REPORT_KEY")
        or ""
    ).strip()
    if not secret:
        return False
    got = (
        request.headers.get("X-Exchange-Admin-Key")
        or request.headers.get("X-Admin-Key")
        or request.args.get("admin_key")
        or ""
    ).strip()
    return bool(got) and hmac.compare_digest(got.encode(), secret.encode())


@crypto_exchange_bp.route("/api/exchange/admin/board", methods=["GET"])
def exchange_admin_board():
    if not _admin_authorized():
        return jsonify({"success": False, "error": "unauthorized"}), 401
    from backend.services.crypto_exchange_admin_service import admin_board

    return jsonify(admin_board())


@crypto_exchange_bp.route("/api/exchange/admin/audit", methods=["GET"])
def exchange_admin_audit():
    if not _admin_authorized():
        return jsonify({"success": False, "error": "unauthorized"}), 401
    limit = int(request.args.get("limit") or 50)
    tail = ex.get_audit_tail(limit=limit)
    tail["chain"] = ex.verify_audit_chain()
    return jsonify(tail)


@crypto_exchange_bp.route("/api/exchange/arbitrage/venues", methods=["GET"])
def exchange_arbitrage_venues():
    from backend.services.external_exchange_connector_service import list_venues

    return jsonify(list_venues())


@crypto_exchange_bp.route("/api/exchange/arbitrage/overview", methods=["GET"])
def exchange_arbitrage_overview():
    from backend.services.exchange_arbitrage_service import arbitrage_overview

    return jsonify(arbitrage_overview())


@crypto_exchange_bp.route("/api/exchange/arbitrage/scan", methods=["GET"])
def exchange_arbitrage_scan():
    if not _admin_authorized():
        return jsonify({"success": False, "error": "unauthorized"}), 401
    from backend.services.exchange_arbitrage_service import scan_opportunities

    syms = request.args.get("symbols")
    symbols = [s.strip().upper() for s in syms.split(",")] if syms else None
    return jsonify(scan_opportunities(symbols))


@crypto_exchange_bp.route("/api/exchange/arbitrage/run", methods=["POST"])
def exchange_arbitrage_run():
    if not _admin_authorized():
        return jsonify({"success": False, "error": "unauthorized"}), 401
    from backend.services.exchange_arbitrage_service import run_paper_tick

    return jsonify(run_paper_tick())


@crypto_exchange_bp.route("/api/exchange/cross-trade/hook", methods=["POST"])
def exchange_cross_trade_hook():
    """Cron hook. Sends limit orders only when the process live gates are on."""
    from backend.services.exchange_cross_trade_service import cron_hook_ok, run_once

    presented = (
        request.headers.get("X-Cron-Hook-Key")
        or request.headers.get("X-Exchange-Admin-Key")
        or ""
    )
    if not cron_hook_ok(presented):
        return jsonify({"success": False, "error": "unauthorized"}), 401
    return jsonify(run_once(force_live=True))


@crypto_exchange_bp.route("/api/exchange/arbitrage/accounts", methods=["GET"])
def exchange_arbitrage_accounts():
    if not _admin_authorized():
        return jsonify({"success": False, "error": "unauthorized"}), 401
    from backend.services.exchange_arbitrage_service import agent_accounts

    return jsonify(agent_accounts())


@crypto_exchange_bp.route("/api/exchange/arbitrage/vault/status", methods=["GET"])
def exchange_arbitrage_vault_status():
    if not _admin_authorized():
        return jsonify({"success": False, "error": "unauthorized"}), 401
    from backend.services.exchange_secrets_vault_service import vault_status, list_secret_names

    status = vault_status()
    status["secret_names"] = list_secret_names()
    return jsonify(status)


@crypto_exchange_bp.route("/api/exchange/arbitrage/vault/secret", methods=["POST"])
def exchange_arbitrage_vault_set_secret():
    if not _admin_authorized():
        return jsonify({"success": False, "error": "unauthorized"}), 401
    from backend.services.exchange_secrets_vault_service import set_secret

    data = request.get_json(silent=True) or {}
    return jsonify(set_secret(data.get("name"), data.get("value")))


@crypto_exchange_bp.route("/api/exchange/arbitrage/wallets", methods=["GET"])
def exchange_arbitrage_wallets():
    if not _admin_authorized():
        return jsonify({"success": False, "error": "unauthorized"}), 401
    from backend.services.exchange_secrets_vault_service import list_wallets

    return jsonify({"success": True, "wallets": list_wallets()})


@crypto_exchange_bp.route("/api/exchange/arbitrage/wallets", methods=["POST"])
def exchange_arbitrage_wallet_register():
    if not _admin_authorized():
        return jsonify({"success": False, "error": "unauthorized"}), 401
    from backend.services.exchange_secrets_vault_service import register_wallet

    data = request.get_json(silent=True) or {}
    return jsonify(register_wallet(
        data.get("label"),
        data.get("address"),
        venue=data.get("venue", ""),
        asset=data.get("asset", ""),
        note=data.get("note", ""),
    ))


@crypto_exchange_bp.route("/api/exchange/ai-trading/status", methods=["GET"])
def exchange_ai_trading_status():
    from backend.services.exchange_ai_trading_service import ai_trading_status

    return jsonify(ai_trading_status())


@crypto_exchange_bp.route("/api/exchange/ai-trading/analyze", methods=["GET"])
def exchange_ai_trading_analyze():
    from backend.services.exchange_ai_trading_service import analyze_market

    syms = request.args.get("symbols")
    symbols = [s.strip().upper() for s in syms.split(",")] if syms else None
    probe = request.args.get("probe", "0").strip() == "1"
    return jsonify(analyze_market(symbols=symbols, probe_venues=probe))


@crypto_exchange_bp.route("/api/exchange/ai-trading/run", methods=["POST"])
def exchange_ai_trading_run():
    if not _admin_authorized():
        return jsonify({"success": False, "error": "unauthorized"}), 401
    from backend.services.exchange_ai_trading_service import run_ai_tick

    return jsonify(run_ai_tick())


@crypto_exchange_bp.route("/api/exchange/ai-trading/venues", methods=["GET"])
def exchange_ai_trading_venues():
    from backend.services import exchange_venue_api_service as vapi

    return jsonify(vapi.list_venue_capabilities())


@crypto_exchange_bp.route("/api/exchange/ai-trading/probe", methods=["POST"])
def exchange_ai_trading_probe():
    if not _admin_authorized():
        return jsonify({"success": False, "error": "unauthorized"}), 401
    from backend.services import exchange_venue_api_service as vapi

    return jsonify(vapi.probe_all_venues())


@crypto_exchange_bp.route("/api/exchange/treasury/status", methods=["GET"])
def exchange_treasury_status():
    from backend.services.exchange_treasury_service import treasury_status
    mode = (request.args.get("mode") or "").strip() or None
    return jsonify(treasury_status(mode=mode))


@crypto_exchange_bp.route("/api/exchange/treasury/stash", methods=["GET"])
def exchange_treasury_stash():
    from backend.services.exchange_treasury_service import treasury_status
    st = treasury_status()
    return jsonify({
        "success": True,
        "live_stash_usd": st.get("live_stash_usd", st.get("ledger_stashed_usd_live")),
        "paper_stash_usd": st.get("ledger_stashed_usd_paper"),
        "total_stash_usd": st.get("ledger_stashed_usd"),
        "ledger_entries": st.get("ledger_entries"),
        "treasury_user_id": st.get("treasury_user_id"),
        "mn2_balance": st.get("mn2_balance"),
    })


@crypto_exchange_bp.route("/api/exchange/treasury/liquidity/run", methods=["POST"])
def exchange_treasury_liquidity_run():
    if not _admin_authorized():
        return jsonify({"success": False, "error": "unauthorized"}), 401
    from backend.services.exchange_treasury_liquidity_service import run_liquidity_tick

    return jsonify(run_liquidity_tick())


@crypto_exchange_bp.route("/api/exchange/venues/credentials", methods=["POST"])
def exchange_venues_credentials_onboard():
    if not _admin_authorized():
        return jsonify({"success": False, "error": "unauthorized"}), 401
    from backend.services import exchange_venue_api_service as vapi

    data = request.get_json(silent=True) or {}
    return jsonify(vapi.onboard_venue_credentials(
        str(data.get("venue_id") or ""),
        api_key=data.get("api_key"),
        api_secret=data.get("api_secret"),
        passphrase=data.get("passphrase"),
    ))


@crypto_exchange_bp.route("/api/exchange/arbitrage/rebalance/run", methods=["POST"])
def exchange_arbitrage_rebalance_run():
    if not _admin_authorized():
        return jsonify({"success": False, "error": "unauthorized"}), 401
    from backend.services.exchange_arbitrage_service import run_rebalance_tick

    return jsonify(run_rebalance_tick())


@crypto_exchange_bp.route("/api/exchange/sales-pool/status", methods=["GET"])
def exchange_sales_pool_status():
    from backend.services.exchange_sales_pool_service import sales_pool_status

    return jsonify(sales_pool_status())


@crypto_exchange_bp.route("/api/exchange/sales-pool/transfer", methods=["POST"])
def exchange_sales_pool_transfer():
    if not _admin_authorized():
        return jsonify({"success": False, "error": "unauthorized"}), 401
    from backend.services.exchange_sales_pool_service import transfer_to_sales_pool

    data = request.get_json(silent=True) or {}
    return jsonify(transfer_to_sales_pool(force=bool(data.get("force"))))


@crypto_exchange_bp.route("/api/exchange/live/readiness", methods=["GET"])
def exchange_live_readiness():
    from backend.services.exchange_live_execution_service import live_readiness
    return jsonify(live_readiness())


@crypto_exchange_bp.route("/api/exchange/daemon-mesh/run", methods=["POST"])
def exchange_daemon_mesh_run():
    if not _admin_authorized():
        return jsonify({"success": False, "error": "unauthorized"}), 401
    from backend.services.exchange_daemon_matcher_service import run_mesh_tick
    return jsonify(run_mesh_tick())


@crypto_exchange_bp.route("/api/exchange/control-board/overview", methods=["GET"])
def exchange_control_board_overview():
    if not _admin_authorized():
        return jsonify({"success": False, "error": "unauthorized"}), 401
    from backend.services.trading_bots_control_service import business_overview

    return jsonify(business_overview())


@crypto_exchange_bp.route("/api/exchange/control-board/preflight", methods=["GET"])
def exchange_control_board_preflight():
    if not _admin_authorized():
        return jsonify({"success": False, "error": "unauthorized"}), 401
    from backend.services.business_control_preflight_service import run_preflight

    return jsonify(run_preflight())


@crypto_exchange_bp.route("/api/exchange/control-board/run-fleet", methods=["POST"])
def exchange_control_board_run_fleet():
    if not _admin_authorized():
        return jsonify({"success": False, "error": "unauthorized"}), 401
    from backend.services.trading_bots_control_service import run_supervisor_fleet

    data = request.get_json(silent=True) or {}
    kind = str(data.get("kind") or "all")
    return jsonify(run_supervisor_fleet(kind=kind))


@crypto_exchange_bp.route("/api/exchange/control-board/run", methods=["POST"])
def exchange_control_board_run():
    if not _admin_authorized():
        return jsonify({"success": False, "error": "unauthorized"}), 401
    from backend.services.trading_bots_control_service import run_all_bots

    data = request.get_json(silent=True) or {}
    return jsonify(run_all_bots(force=bool(data.get("force"))))


@crypto_exchange_bp.route("/api/exchange/control-board/bot", methods=["POST"])
def exchange_control_board_bot():
    if not _admin_authorized():
        return jsonify({"success": False, "error": "unauthorized"}), 401
    from backend.services.trading_bots_control_service import set_bot_enabled

    data = request.get_json(silent=True) or {}
    return jsonify(set_bot_enabled(data.get("bot_id"), bool(data.get("enabled"))))


@crypto_exchange_bp.route("/api/exchange/control-board/supervisor", methods=["POST"])
def exchange_control_board_supervisor():
    if not _admin_authorized():
        return jsonify({"success": False, "error": "unauthorized"}), 401
    from backend.services.trading_bots_control_service import set_supervisor_enabled

    data = request.get_json(silent=True) or {}
    return jsonify(set_supervisor_enabled(data.get("supervisor_id"), bool(data.get("enabled"))))


@crypto_exchange_bp.route("/api/exchange/control-board/kill-switch", methods=["POST"])
def exchange_control_board_kill_switch():
    if not _admin_authorized():
        return jsonify({"success": False, "error": "unauthorized"}), 401
    from backend.services.trading_bots_control_service import set_kill_switch

    data = request.get_json(silent=True) or {}
    return jsonify(set_kill_switch(bool(data.get("on"))))


@crypto_exchange_bp.route("/api/exchange/bot-skills", methods=["GET"])
def exchange_bot_skills():
    from backend.services.exchange_bot_skills_service import list_skills

    return jsonify(list_skills())


@crypto_exchange_bp.route("/api/exchange/calculator/cross-trade", methods=["POST"])
def exchange_calculator_cross_trade():
    from backend.services.exchange_profit_calculator_service import cross_trade_projection

    data = request.get_json(silent=True) or {}
    skill_ids = data.get("skills") or []
    if isinstance(skill_ids, str):
        skill_ids = [s.strip() for s in skill_ids.split(",") if s.strip()]
    return jsonify(cross_trade_projection(
        _clamp(data.get("capital_usd"), 0, 1e9, 0),
        skill_ids[:50],
        volatility=_clamp(data.get("volatility"), 0, 5, 0.35),
        cycles_per_day=_clamp(data.get("cycles_per_day"), 0, 1440, 24),
        risk_level=str(data.get("risk_level") or "medium")[:20],
    ))


@crypto_exchange_bp.route("/api/exchange/nft/market", methods=["GET"])
def exchange_nft_market():
    from backend.services import nft_exchange_service as nft_svc

    limit = int(request.args.get("limit") or 30)
    return jsonify(nft_svc.exchange_market_payload(limit=limit))


@crypto_exchange_bp.route("/api/exchange/marketplace/catalog", methods=["GET"])
def exchange_marketplace_catalog():
    from backend.services.agent_marketplace_service import get_catalog

    return jsonify(get_catalog())


@crypto_exchange_bp.route("/api/exchange/marketplace/purchase", methods=["POST"])
def exchange_marketplace_purchase():
    uid, err = _trade_caller()
    if err:
        return err
    from backend.services.agent_marketplace_service import purchase_agent

    data = request.get_json(silent=True) or {}
    return jsonify(purchase_agent(uid, data.get("template_id")))


@crypto_exchange_bp.route("/api/exchange/marketplace/my-agents", methods=["GET"])
def exchange_marketplace_my_agents():
    from backend.services.agent_marketplace_service import list_user_agents

    return jsonify(list_user_agents(_uid()))


@crypto_exchange_bp.route("/api/exchange/marketplace/run", methods=["POST"])
def exchange_marketplace_run():
    from backend.services.agent_marketplace_service import run_user_agent_tick, run_all_user_agents

    data = request.get_json(silent=True) or {}
    uid = _uid(from_body=True)
    agent_id = (data.get("agent_id") or "").strip()
    if agent_id:
        return jsonify(run_user_agent_tick(uid, agent_id))
    out = run_all_user_agents(uid)
    try:
        from backend.services.exchange_user_daemon_service import get_config, run_user_daemon
        cfg = get_config(uid).get("config") or {}
        if cfg.get("auto_run_with_marketplace", True) and cfg.get("enabled", True):
            out["daemon"] = run_user_daemon(uid)
    except Exception as exc:
        out["daemon"] = {"success": False, "error": str(exc)}
    return jsonify(out)


@crypto_exchange_bp.route("/api/exchange/daemon/config", methods=["GET"])
def exchange_daemon_config_get():
    from backend.services.exchange_user_daemon_service import get_config
    return jsonify(get_config(_uid()))


@crypto_exchange_bp.route("/api/exchange/daemon/config", methods=["POST"])
def exchange_daemon_config_post():
    from backend.services.exchange_user_daemon_service import save_config
    data = request.get_json(silent=True) or {}
    return jsonify(save_config(_uid(from_body=True), data))


@crypto_exchange_bp.route("/api/exchange/daemon/preview", methods=["GET", "POST"])
def exchange_daemon_preview():
    from backend.services.exchange_user_daemon_service import preview_farm
    data = request.get_json(silent=True) or {}
    venues = data.get("venues") or request.args.getlist("venues") or None
    symbols = data.get("symbols") or request.args.getlist("symbols") or None
    notional = data.get("notional_usd") or request.args.get("notional_usd")
    return jsonify(preview_farm(
        _uid(from_body=(request.method == "POST")),
        venues=venues,
        symbols=symbols,
        notional_usd=float(notional) if notional is not None else None,
    ))


@crypto_exchange_bp.route("/api/exchange/daemon/run", methods=["POST"])
def exchange_daemon_run():
    from backend.services.exchange_user_daemon_service import run_user_daemon
    data = request.get_json(silent=True) or {}
    vol = data.get("volatility")
    return jsonify(run_user_daemon(_uid(from_body=True), volatility=float(vol) if vol is not None else None))


@crypto_exchange_bp.route("/api/exchange/marketplace/portfolio", methods=["GET"])
def exchange_marketplace_portfolio():
    uid, err = _owner_read()
    if err:
        return err
    from backend.services.agent_marketplace_service import user_portfolio

    return jsonify(user_portfolio(uid))


@crypto_exchange_bp.route("/api/exchange/marketplace/claim-profit", methods=["POST"])
def exchange_marketplace_claim_profit():
    from backend.services.agent_marketplace_service import claim_profit
    data = request.get_json(silent=True) or {}
    return jsonify(claim_profit(_uid(from_body=True), (data.get("agent_id") or "").strip() or None))


@crypto_exchange_bp.route("/api/exchange/prediction", methods=["GET"])
def exchange_prediction():
    from backend.services.exchange_prediction_service import predict_symbol
    from backend.services.external_exchange_connector_service import fetch_prices

    symbol = (request.args.get("symbol") or "BTC").strip().upper()
    prices = fetch_prices([symbol]).get("prices") or {}
    return jsonify({"success": True, **predict_symbol(symbol, prices)})


@crypto_exchange_bp.route("/api/exchange/prediction/batch", methods=["GET"])
def exchange_prediction_batch():
    from backend.services.exchange_prediction_service import predict_batch
    from backend.services.external_exchange_connector_service import fetch_prices

    syms = request.args.get("symbols")
    symbols = [s.strip().upper() for s in syms.split(",")] if syms else None
    prices = fetch_prices(symbols).get("prices") or {}
    return jsonify(predict_batch(symbols, prices))


@crypto_exchange_bp.route("/api/exchange/profit-tools/radar", methods=["GET"])
def exchange_profit_tools_radar():
    from backend.services.exchange_profit_tools_service import opportunity_radar

    syms = request.args.get("symbols")
    symbols = [s.strip().upper() for s in syms.split(",")] if syms else None
    return jsonify(opportunity_radar(symbols, limit=int(request.args.get("limit") or 10)))


@crypto_exchange_bp.route("/api/exchange/profit-tools/compounding", methods=["POST"])
def exchange_profit_tools_compounding():
    from backend.services.exchange_profit_tools_service import compounding_plan

    data = request.get_json(silent=True) or {}
    return jsonify(compounding_plan(
        _clamp(data.get("capital_usd"), 0, 1e9, 0),
        _clamp(data.get("daily_profit_usd"), 0, 1e9, 0),
        _clamp(data.get("target_usd"), 0, 1e12, 0),
        reinvest_pct=_clamp(data.get("reinvest_pct"), 0, 100, 100),
    ))


@crypto_exchange_bp.route("/api/exchange/profit-tools/simulate", methods=["POST"])
def exchange_profit_tools_simulate():
    from backend.services.exchange_profit_tools_service import simulate_strategy

    data = request.get_json(silent=True) or {}
    return jsonify(simulate_strategy(
        _clamp(data.get("capital_usd"), 0, 1e9, 0),
        _clamp(data.get("edge_bps"), -10000, 10000, 0),
        cycles=int(_clamp(data.get("cycles"), 1, 2000, 100)),
        volatility=_clamp(data.get("volatility"), 0, 5, 0.35),
        risk_level=str(data.get("risk_level") or "medium")[:20],
        runs=int(_clamp(data.get("runs"), 1, 1000, 500)),
    ))


@crypto_exchange_bp.route("/api/exchange/profit-path/search", methods=["GET"])
def exchange_profit_path_search():
    from backend.services.exchange_profit_path_service import search_paths

    hours_raw = request.args.get("hours")
    hours = float(hours_raw) if hours_raw not in (None, "") else 24.0
    min_bps_raw = request.args.get("min_net_bps")
    return jsonify(search_paths(
        agent_id=(request.args.get("agent") or "").strip() or None,
        symbol=(request.args.get("symbol") or "").strip() or None,
        hours=hours,
        min_net_bps=float(min_bps_raw) if min_bps_raw not in (None, "") else None,
        decision=(request.args.get("decision") or "").strip() or None,
        venue=(request.args.get("venue") or "").strip() or None,
        phase=(request.args.get("phase") or "").strip() or None,
        limit=int(request.args.get("limit") or 50),
    ))


@crypto_exchange_bp.route("/api/exchange/profit-path/summary", methods=["GET"])
def exchange_profit_path_summary():
    from backend.services.exchange_profit_path_service import profit_path_summary

    hours_raw = request.args.get("hours")
    hours = float(hours_raw) if hours_raw not in (None, "") else None
    return jsonify(profit_path_summary(hours=hours))


@crypto_exchange_bp.route("/api/exchange/profit-path/suggestions", methods=["GET"])
def exchange_profit_path_suggestions():
    from backend.services.exchange_profit_path_service import suggest_improvements

    hours_raw = request.args.get("hours")
    hours = float(hours_raw) if hours_raw not in (None, "") else None
    return jsonify(suggest_improvements(hours=hours))


@crypto_exchange_bp.route("/api/exchange/profit-path/export", methods=["GET"])
def exchange_profit_path_export():
    if not _admin_authorized():
        return jsonify({"success": False, "error": "unauthorized"}), 401
    from backend.services.exchange_profit_path_service import export_rows

    return jsonify(export_rows(limit=int(request.args.get("limit") or 200)))


@crypto_exchange_bp.route("/api/exchange/profit-path/skills", methods=["GET"])
def exchange_profit_path_skills():
    from backend.services.exchange_profit_agent_skills_service import get_agent_profit_skills

    agent_id = (request.args.get("agent") or "").strip() or None
    return jsonify(get_agent_profit_skills(agent_id))


@crypto_exchange_bp.route("/api/exchange/profit-path/skills/sync", methods=["POST"])
def exchange_profit_path_skills_sync():
    if not _admin_authorized():
        return jsonify({"success": False, "error": "unauthorized"}), 401
    from backend.services.exchange_profit_agent_skills_service import sync_from_ledger_research

    data = request.get_json(silent=True) or {}
    hours = float(data.get("hours") or request.args.get("hours") or 168)
    return jsonify(sync_from_ledger_research(hours=hours))


@crypto_exchange_bp.route("/api/exchange/profit-path/critical-top25", methods=["GET"])
def exchange_profit_path_critical_top25():
    from backend.services.exchange_profit_agent_skills_service import critical_problems_top25

    refresh_raw = (request.args.get("refresh") or "true").strip().lower()
    refresh = refresh_raw not in ("0", "false", "no", "off")
    dynamic_raw = (request.args.get("dynamic") or "true").strip().lower()
    dynamic = dynamic_raw not in ("0", "false", "no", "off")
    return jsonify(critical_problems_top25(refresh=refresh, dynamic=dynamic))


@crypto_exchange_bp.route("/api/exchange/profit-path/baselines", methods=["GET"])
def exchange_profit_path_baselines():
    from backend.services.exchange_profit_baseline_service import list_baselines

    hours_raw = request.args.get("hours")
    hours = float(hours_raw) if hours_raw not in (None, "") else 168.0
    source = (request.args.get("source") or "").strip() or None
    limit = int(request.args.get("limit") or 50)
    return jsonify(list_baselines(hours=hours, source=source, limit=limit))


@crypto_exchange_bp.route("/api/exchange/profit-path/baselines/summary", methods=["GET"])
def exchange_profit_path_baselines_summary():
    from backend.services.exchange_profit_baseline_service import baseline_summary

    hours_raw = request.args.get("hours")
    hours = float(hours_raw) if hours_raw not in (None, "") else 168.0
    return jsonify(baseline_summary(hours=hours))


@crypto_exchange_bp.route("/api/exchange/swap-rotation/analyze", methods=["GET"])
def exchange_swap_rotation_analyze():
    from backend.services.exchange_swap_rotation_service import analyze_funding_gaps

    agent_id = (request.args.get("agent") or request.args.get("agent_id") or "").strip()
    symbol = (request.args.get("symbol") or "").strip().upper()
    notional_raw = request.args.get("notional_usd") or request.args.get("notional")
    notional = float(notional_raw) if notional_raw not in (None, "") else 0.0
    if not agent_id:
        return jsonify({"success": False, "error": "agent required"}), 400
    return jsonify(analyze_funding_gaps(agent_id, symbol, notional))


@crypto_exchange_bp.route("/api/exchange/swap-rotation/suggestions", methods=["GET"])
def exchange_swap_rotation_suggestions():
    from backend.services.exchange_swap_rotation_service import suggest_swap_actions

    hours_raw = request.args.get("hours")
    hours = float(hours_raw) if hours_raw not in (None, "") else None
    agent_id = (request.args.get("agent") or request.args.get("agent_id") or "").strip() or None
    limit = int(request.args.get("limit") or 12)
    return jsonify(suggest_swap_actions(hours=hours, limit=limit, agent_id=agent_id))


@crypto_exchange_bp.route("/api/exchange/swap-rotation/execute", methods=["POST"])
def exchange_swap_rotation_execute():
    if not _admin_authorized():
        return jsonify({"success": False, "error": "unauthorized"}), 401
    from backend.services.exchange_swap_rotation_service import execute_rotation

    data = request.get_json(silent=True) or {}
    action = data.get("action") if isinstance(data.get("action"), dict) else data
    dry_run = data.get("dry_run", True)
    if isinstance(dry_run, str):
        dry_run = dry_run.strip().lower() not in ("0", "false", "no", "off")
    return jsonify(execute_rotation(action, dry_run=bool(dry_run)))


@crypto_exchange_bp.route("/api/exchange/profit-path/hit-rate", methods=["GET"])
def exchange_profit_path_hit_rate():
    from backend.services.exchange_profit_agent_skills_service import hit_rate_by_route

    days_raw = request.args.get("days")
    days = float(days_raw) if days_raw not in (None, "") else 7.0
    return jsonify(hit_rate_by_route(days=days))


@crypto_exchange_bp.route("/api/exchange/profit-path/critical-top25/check", methods=["POST"])
def exchange_profit_path_critical_check():
    if not _admin_authorized():
        return jsonify({"success": False, "error": "admin_key_required"}), 403
    data = request.get_json(silent=True) or {}
    problem_id = str(data.get("id") or data.get("problem_id") or "").strip()
    if not problem_id:
        return jsonify({"success": False, "error": "id required"}), 400
    from backend.services.exchange_profit_agent_skills_service import update_critical_checkbox

    return jsonify(update_critical_checkbox(problem_id, bool(data.get("checked"))))


@crypto_exchange_bp.route("/api/exchange/premium/features", methods=["GET"])
def exchange_premium_features():
    from backend.services.exchange_premium_service import premium_features

    return jsonify(premium_features())


@crypto_exchange_bp.route("/api/exchange/profit-tools/boost", methods=["POST"])
def exchange_profit_tools_boost():
    from backend.services.exchange_profit_tools_service import boost_scenarios

    data = request.get_json(silent=True) or {}
    skill_ids = data.get("skills") or ["spatial_arbitrage", "triangular_arbitrage"]
    if isinstance(skill_ids, str):
        skill_ids = [s.strip() for s in skill_ids.split(",") if s.strip()]
    return jsonify(boost_scenarios(
        _clamp(data.get("capital_usd"), 0, 1e9, 0),
        skill_ids[:50],
        base_cycles=_clamp(data.get("base_cycles"), 0, 1440, 24),
    ))


@crypto_exchange_bp.route("/api/exchange/monitor/live", methods=["GET"])
def exchange_monitor_live():
    try:
        from backend.services.exchange_trading_monitor_service import live_monitor

        return jsonify(live_monitor(_uid(), feed_limit=int(request.args.get("limit") or 40)))
    except Exception as exc:
        return jsonify({"success": False, "error": "monitor_unavailable", "message": str(exc)[:200]}), 500


@crypto_exchange_bp.route("/api/exchange/trust/me", methods=["GET"])
def exchange_trust_me():
    try:
        from backend.services.exchange_trust_service import user_trust_profile

        return jsonify(user_trust_profile(_uid()))
    except Exception as exc:
        return jsonify({"success": False, "error": "trust_unavailable", "message": str(exc)[:200]}), 500


@crypto_exchange_bp.route("/api/exchange/trust/controls", methods=["POST"])
def exchange_trust_controls():
    from backend.services.exchange_trust_service import set_user_controls

    data = request.get_json(silent=True) or {}
    return jsonify(set_user_controls(_uid(from_body=True), **{
        k: data[k] for k in ("global_auto_run", "trust_alerts") if k in data
    }))


@crypto_exchange_bp.route("/api/exchange/trust/agent/activate", methods=["POST"])
def exchange_trust_agent_activate():
    from backend.services.exchange_trust_service import set_agent_activation

    data = request.get_json(silent=True) or {}
    return jsonify(set_agent_activation(
        _uid(from_body=True),
        (data.get("agent_id") or "").strip(),
        (data.get("activation") or "active").strip(),
    ))


@crypto_exchange_bp.route("/api/exchange/live-watch", methods=["GET"])
def exchange_live_watch_user():
    try:
        from backend.services.exchange_live_watch_service import user_live_watch

        return jsonify(user_live_watch(_uid(), feed_limit=int(request.args.get("limit") or 50)))
    except Exception as exc:
        return jsonify({"success": False, "error": "live_watch_unavailable", "message": str(exc)[:200]}), 500


@crypto_exchange_bp.route("/api/exchange/rental/catalog", methods=["GET"])
def exchange_rental_catalog():
    from backend.services.exchange_rental_service import rental_catalog

    return jsonify(rental_catalog())


@crypto_exchange_bp.route("/api/exchange/rental/mine", methods=["GET"])
def exchange_rental_mine():
    from backend.services.exchange_rental_service import list_user_rentals

    return jsonify(list_user_rentals(_uid()))


@crypto_exchange_bp.route("/api/exchange/rental/rent", methods=["POST"])
def exchange_rental_rent():
    uid, err = _trade_caller()
    if err:
        return err
    from backend.services.exchange_rental_service import rent_agent

    data = request.get_json(silent=True) or {}
    return jsonify(rent_agent(
        uid,
        (data.get("rental_id") or "").strip(),
        auto_renew=bool(data.get("auto_renew")),
    ))


@crypto_exchange_bp.route("/api/exchange/rental/add-skill", methods=["POST"])
def exchange_rental_add_skill():
    from backend.services.exchange_rental_service import add_skill_addon

    data = request.get_json(silent=True) or {}
    return jsonify(add_skill_addon(
        _uid(from_body=True),
        (data.get("agent_id") or "").strip(),
        (data.get("addon_id") or "").strip(),
    ))


@crypto_exchange_bp.route("/api/exchange/rental/claim-reward", methods=["POST"])
def exchange_rental_claim_reward():
    from backend.services.exchange_rental_service import claim_rental_reward

    data = request.get_json(silent=True) or {}
    return jsonify(claim_rental_reward(_uid(from_body=True), (data.get("agent_id") or "").strip()))


@crypto_exchange_bp.route("/api/exchange/rental/auto-renew", methods=["POST"])
def exchange_rental_auto_renew():
    from backend.services.exchange_rental_service import set_auto_renew

    data = request.get_json(silent=True) or {}
    return jsonify(set_auto_renew(
        _uid(from_body=True),
        (data.get("agent_id") or "").strip(),
        bool(data.get("enabled")),
    ))


@crypto_exchange_bp.route("/api/exchange/rental/convert-to-purchase", methods=["POST"])
def exchange_rental_convert_to_purchase():
    uid, err = _trade_caller()
    if err:
        return err
    from backend.services.exchange_rental_service import convert_rental_to_purchase

    data = request.get_json(silent=True) or {}
    return jsonify(convert_rental_to_purchase(
        uid,
        (data.get("agent_id") or "").strip(),
    ))


@crypto_exchange_bp.route("/api/exchange/controller/hub", methods=["GET"])
def exchange_controller_hub():
    from backend.services.exchange_user_controller_service import hub_state

    return jsonify(hub_state(_uid()))


@crypto_exchange_bp.route("/api/exchange/casino-bridge/quests", methods=["GET"])
def exchange_casino_bridge_quests():
    from backend.services.exchange_casino_quest_service import quest_status

    return jsonify(quest_status(_uid()))


@crypto_exchange_bp.route("/api/exchange/casino-bridge/leaderboard", methods=["GET"])
def exchange_casino_bridge_leaderboard():
    from backend.services.exchange_casino_leaderboard_service import weekly_leaderboard

    return jsonify(weekly_leaderboard(
        limit=int(request.args.get("limit") or 15),
        user_id=_uid(),
    ))


@crypto_exchange_bp.route("/api/exchange/controller/catalog", methods=["GET"])
def exchange_controller_catalog():
    from backend.services.exchange_user_controller_service import catalog_for_controller

    return jsonify(catalog_for_controller())


@crypto_exchange_bp.route("/api/exchange/controller/quote", methods=["POST"])
def exchange_controller_quote():
    from backend.services.exchange_user_controller_service import quote_purchase

    data = request.get_json(silent=True) or {}
    return jsonify(quote_purchase(
        _uid(from_body=True),
        (data.get("action") or "").strip(),
        (data.get("target_id") or "").strip(),
    ))


@crypto_exchange_bp.route("/api/exchange/controller/checkout", methods=["POST"])
def exchange_controller_checkout():
    uid, err = _trade_caller()
    if err:
        return err
    from backend.services.exchange_user_controller_service import checkout

    data = request.get_json(silent=True) or {}
    return jsonify(checkout(
        uid,
        (data.get("action") or "").strip(),
        (data.get("target_id") or "").strip(),
        payment_method=(data.get("payment_method") or "mn2").strip(),
        agent_id=(data.get("agent_id") or "").strip() or None,
        auto_renew=bool(data.get("auto_renew")),
    ))


@crypto_exchange_bp.route("/api/exchange/controller/cash-out", methods=["POST"])
def exchange_controller_cash_out():
    uid, err = _trade_caller()
    if err:
        return err
    from backend.services.exchange_user_controller_service import cash_out_profit

    data = request.get_json(silent=True) or {}
    return jsonify(cash_out_profit(
        uid,
        float(data.get("amount_usd") or 0),
        destination=(data.get("destination") or "mn2").strip(),
    ))


@crypto_exchange_bp.route("/api/exchange/controller/paypal/create", methods=["POST"])
def exchange_controller_paypal_create():
    from backend.services.exchange_user_controller_service import (
        quote_purchase, record_paypal_order,
    )

    data = request.get_json(silent=True) or {}
    user_id = _uid_pay()
    if not user_id or str(user_id).strip().lower() == "default_user":
        return jsonify({"success": False, "error": "Create an account first", "code": "ACCOUNT_REQUIRED"}), 400

    action = (data.get("action") or "").strip()
    target_id = (data.get("target_id") or "").strip()
    q = quote_purchase(user_id, action, target_id)
    if not q.get("success"):
        return jsonify(q), 400

    try:
        from backend.services.crypto_exchange_risk_service import check_fiat_buy

        risk = check_fiat_buy(user_id, float(q.get("price_usd") or 0))
        if not risk.get("ok"):
            ex._audit("risk_denied", user_id=user_id, amount_usd=float(q.get("price_usd") or 0),
                      kind="controller", reason=risk.get("error"))
            return jsonify({"success": False, "error": risk.get("error", "risk_blocked"), "risk": risk}), 429
    except Exception:
        pass

    payload = {
        "action": action,
        "target_id": target_id,
        "agent_id": (data.get("agent_id") or "").strip() or None,
        "auto_renew": bool(data.get("auto_renew")),
        "price_usd": float(q.get("price_usd") or 0),
        "name": q.get("name"),
    }
    try:
        from backend.services.paypal_service import create_order

        base = _base_url()
        return_url = (
            f"{base}/exchange?controller_paypal=success"
            f"&action={urllib.parse.quote(action)}"
            f"&target_id={urllib.parse.quote(target_id)}"
            f"&user_id={urllib.parse.quote(user_id)}"
        )
        cancel_url = f"{base}/exchange?controller_paypal=cancel"
        result = create_order(
            amount=float(q.get("price_usd") or 0),
            currency="USD",
            item_name=q.get("name") or "Exchange agent purchase",
            return_url=return_url,
            cancel_url=cancel_url,
            metadata={"source": "exchange_controller", "user_id": user_id, **payload},
        )
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500

    if not result.get("success"):
        return jsonify({"success": False, "error": result.get("error", "PayPal order failed")}), 500

    record_paypal_order(result.get("order_id"), user_id, payload, approve_url=result.get("approve_url") or "")
    return jsonify({
        "success": True,
        "order_id": result.get("order_id"),
        "approve_url": result.get("approve_url"),
        "quote": q,
    })


@crypto_exchange_bp.route("/api/exchange/controller/paypal/capture", methods=["POST"])
def exchange_controller_paypal_capture():
    from backend.services.exchange_user_controller_service import fulfill_paypal_order

    data = request.get_json(silent=True) or {}
    order_id = (data.get("order_id") or request.args.get("token") or "").strip()
    user_id = _uid_pay()
    if not order_id:
        return jsonify({"success": False, "error": "order_id required"}), 400
    try:
        from backend.services.paypal_service import capture_order

        capture = capture_order(order_id)
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500
    result = fulfill_paypal_order(user_id, order_id, capture)
    return jsonify(result), (200 if result.get("success") else 400)


@crypto_exchange_bp.route("/api/exchange/shop/catalog", methods=["GET"])
def exchange_shop_catalog_route():
    from backend.services.exchange_shop_service import shop_catalog

    return jsonify(shop_catalog())


@crypto_exchange_bp.route("/api/exchange/shop/state", methods=["GET"])
def exchange_shop_state():
    from backend.services.exchange_shop_service import user_shop_state

    return jsonify(user_shop_state(_uid()))


@crypto_exchange_bp.route("/api/exchange/shop/purchase", methods=["POST"])
def exchange_shop_purchase():
    uid, err = _trade_caller()
    if err:
        return err
    from backend.services.exchange_shop_service import purchase_item

    data = request.get_json(silent=True) or {}
    return jsonify(purchase_item(
        uid,
        (data.get("item_id") or "").strip(),
        agent_id=(data.get("agent_id") or "").strip() or None,
    ))


@crypto_exchange_bp.route("/api/exchange/live-watch/owner", methods=["GET"])
def exchange_live_watch_owner():
    if not _admin_authorized():
        return jsonify({"success": False, "error": "unauthorized"}), 401
    from backend.services.exchange_live_watch_service import owner_live_watch

    return jsonify(owner_live_watch(feed_limit=int(request.args.get("limit") or 80)))


@crypto_exchange_bp.route("/api/exchange/trust/policy", methods=["GET", "POST"])
def exchange_trust_policy():
    if not _admin_authorized():
        return jsonify({"success": False, "error": "unauthorized"}), 401
    from backend.services.exchange_trust_service import owner_set_policy, _policy

    if request.method == "GET":
        return jsonify({"success": True, "policy": _policy()})
    data = request.get_json(silent=True) or {}
    return jsonify(owner_set_policy(**data))


@crypto_exchange_bp.route("/api/exchange/leveling/me", methods=["GET"])
def exchange_leveling_me():
    from backend.services.exchange_leveling_service import user_progress

    return jsonify(user_progress(_uid()))


@crypto_exchange_bp.route("/api/exchange/leveling/claim", methods=["POST"])
def exchange_leveling_claim():
    from backend.services.exchange_leveling_service import claim_level_reward

    data = request.get_json(silent=True) or {}
    return jsonify(claim_level_reward(_uid(from_body=True), int(data.get("level") or 0)))


@crypto_exchange_bp.route("/api/exchange/leveling/daily", methods=["POST"])
def exchange_leveling_daily():
    from backend.services.exchange_leveling_service import record_daily_login

    return jsonify(record_daily_login(_uid(from_body=True)))


@crypto_exchange_bp.route("/api/exchange/payout/status", methods=["GET"])
def exchange_payout_status():
    if not _admin_authorized():
        return jsonify({"success": False, "error": "unauthorized"}), 401
    from backend.services.exchange_payout_service import payout_status

    return jsonify(payout_status())


@crypto_exchange_bp.route("/api/exchange/payout/binance-preflight", methods=["GET"])
def exchange_payout_binance_preflight():
    if not _admin_authorized():
        return jsonify({"success": False, "error": "unauthorized"}), 401
    from backend.services.exchange_payout_service import binance_preflight_status

    amt = request.args.get("amount_usdt")
    return jsonify(binance_preflight_status(
        float(amt) if amt is not None and str(amt).strip() != "" else None,
    ))


@crypto_exchange_bp.route("/api/exchange/payout/configure-binance", methods=["POST"])
def exchange_payout_configure_binance():
    if not _admin_authorized():
        return jsonify({"success": False, "error": "unauthorized"}), 401
    from backend.services.exchange_payout_service import configure_binance

    data = request.get_json(silent=True) or {}
    max_day = data.get("max_withdraw_per_day")
    w_enabled = data.get("withdraw_enabled")
    return jsonify(configure_binance(
        (data.get("api_key") or "").strip(),
        (data.get("api_secret") or "").strip(),
        deposit_addresses=data.get("deposit_addresses") or {},
        account_label=(data.get("account_label") or "primary").strip(),
        withdraw_address=(data.get("withdraw_address") or data.get("address") or "").strip(),
        network=(data.get("network") or data.get("withdraw_network") or "").strip(),
        withdraw_enabled=bool(w_enabled) if w_enabled is not None else None,
        max_withdraw_per_day=float(max_day) if max_day is not None else None,
    ))


@crypto_exchange_bp.route("/api/exchange/payout/withdraw-binance", methods=["POST"])
def exchange_payout_withdraw_binance():
    if not _admin_authorized():
        return jsonify({"success": False, "error": "unauthorized"}), 401
    from backend.services.exchange_payout_service import withdraw_binance

    data = request.get_json(silent=True) or {}
    amt = data.get("amount_usdt")
    mn = data.get("min_amount")
    return jsonify(withdraw_binance(
        float(amt) if amt is not None else None,
        min_amount=float(mn) if mn is not None else None,
    ))


@crypto_exchange_bp.route("/api/exchange/payout/configure-paypal", methods=["POST"])
def exchange_payout_configure_paypal():
    if not _admin_authorized():
        return jsonify({"success": False, "error": "unauthorized"}), 401
    from backend.services.exchange_payout_service import configure_paypal

    data = request.get_json(silent=True) or {}
    share = data.get("share_pct")
    return jsonify(configure_paypal(
        (data.get("email") or "").strip(),
        share_pct=float(share) if share is not None else None,
    ))


@crypto_exchange_bp.route("/api/exchange/payout/plan", methods=["POST"])
def exchange_payout_plan():
    if not _admin_authorized():
        return jsonify({"success": False, "error": "unauthorized"}), 401
    from backend.services.exchange_payout_service import plan_sweep

    data = request.get_json(silent=True) or {}
    mn = data.get("min_sweep_usd")
    return jsonify(plan_sweep(float(mn) if mn is not None else None))


@crypto_exchange_bp.route("/api/exchange/payout/sweep", methods=["POST"])
def exchange_payout_sweep():
    if not _admin_authorized():
        return jsonify({"success": False, "error": "unauthorized"}), 401
    from backend.services.exchange_payout_service import execute_sweep

    data = request.get_json(silent=True) or {}
    mn = data.get("min_sweep_usd")
    return jsonify(execute_sweep(float(mn) if mn is not None else None))


@crypto_exchange_bp.route("/api/exchange/payout/history", methods=["GET"])
def exchange_payout_history():
    if not _admin_authorized():
        return jsonify({"success": False, "error": "unauthorized"}), 401
    from backend.services.exchange_payout_service import sweep_history

    return jsonify(sweep_history(limit=int(request.args.get("limit") or 20)))


@crypto_exchange_bp.route("/api/exchange/payout/withdraw-targets", methods=["GET"])
def exchange_payout_withdraw_targets():
    if not _admin_authorized():
        return jsonify({"success": False, "error": "unauthorized"}), 401
    from backend.services.exchange_payout_service import withdraw_targets_status

    return jsonify(withdraw_targets_status())


@crypto_exchange_bp.route("/api/exchange/payout/real-cash-readiness", methods=["GET"])
def exchange_payout_real_cash_readiness():
    if not _admin_authorized():
        return jsonify({"success": False, "error": "unauthorized"}), 401
    from backend.services.exchange_payout_service import real_cash_readiness

    probe = str(request.args.get("probe") or "").strip().lower() in ("1", "true", "yes")
    return jsonify(real_cash_readiness(probe=probe))


@crypto_exchange_bp.route("/api/exchange/payout/configure-venue-withdraw", methods=["POST"])
def exchange_payout_configure_venue_withdraw():
    if not _admin_authorized():
        return jsonify({"success": False, "error": "unauthorized"}), 401
    from backend.services.exchange_payout_service import configure_venue_withdraw

    data = request.get_json(silent=True) or {}
    return jsonify(configure_venue_withdraw(
        str(data.get("venue") or "").strip().lower(),
        data.get("targets") or {},
    ))


@crypto_exchange_bp.route("/api/exchange/payout/asset-preflight", methods=["GET"])
def exchange_payout_asset_preflight():
    if not _admin_authorized():
        return jsonify({"success": False, "error": "unauthorized"}), 401
    from backend.services.exchange_payout_service import asset_preflight_status

    amt = request.args.get("amount")
    return jsonify(asset_preflight_status(
        (request.args.get("coin") or "USDT").strip().upper(),
        venue=(request.args.get("venue") or "binance").strip().lower(),
        amount=float(amt) if amt is not None and str(amt).strip() != "" else None,
    ))


@crypto_exchange_bp.route("/api/exchange/payout/withdraw-asset", methods=["POST"])
def exchange_payout_withdraw_asset():
    if not _admin_authorized():
        return jsonify({"success": False, "error": "unauthorized"}), 401
    from backend.services.exchange_payout_service import withdraw_pool_asset

    data = request.get_json(silent=True) or {}
    amt = data.get("amount")
    mn = data.get("min_amount")
    return jsonify(withdraw_pool_asset(
        (data.get("coin") or "").strip().upper(),
        float(amt) if amt is not None else None,
        venue=(data.get("venue") or "binance").strip().lower(),
        min_amount=float(mn) if mn is not None else None,
    ))


@crypto_exchange_bp.route("/api/exchange/fiat/valuation", methods=["GET"])
def exchange_fiat_valuation():
    if not _admin_authorized():
        return jsonify({"success": False, "error": "unauthorized"}), 401
    from backend.services.exchange_fiat_converter_service import pool_valuation

    return jsonify(pool_valuation())


@crypto_exchange_bp.route("/api/exchange/fiat/status", methods=["GET"])
def exchange_fiat_status():
    if not _admin_authorized():
        return jsonify({"success": False, "error": "unauthorized"}), 401
    from backend.services.exchange_fiat_converter_service import fiat_converter_status

    return jsonify(fiat_converter_status())


@crypto_exchange_bp.route("/api/exchange/fiat/plan", methods=["POST"])
def exchange_fiat_plan():
    if not _admin_authorized():
        return jsonify({"success": False, "error": "unauthorized"}), 401
    from backend.services.exchange_fiat_converter_service import plan_fiat_conversion

    data = request.get_json(silent=True) or {}
    mn = data.get("min_usd")
    dust = data.get("dust_usd")
    return jsonify(plan_fiat_conversion(
        venue=(data.get("venue") or "binance").strip().lower(),
        target=(data.get("target") or "USD").strip().upper(),
        min_usd=float(mn) if mn is not None else None,
        dust_usd=float(dust) if dust is not None else None,
    ))


@crypto_exchange_bp.route("/api/exchange/fiat/convert", methods=["POST"])
def exchange_fiat_convert():
    if not _admin_authorized():
        return jsonify({"success": False, "error": "unauthorized"}), 401
    from backend.services.exchange_fiat_converter_service import execute_fiat_conversion

    data = request.get_json(silent=True) or {}
    mn = data.get("min_usd")
    dust = data.get("dust_usd")
    dry = data.get("dry_run")
    return jsonify(execute_fiat_conversion(
        venue=(data.get("venue") or "binance").strip().lower(),
        target=(data.get("target") or "USD").strip().upper(),
        min_usd=float(mn) if mn is not None else None,
        dust_usd=float(dust) if dust is not None else None,
        dry_run=bool(dry) if dry is not None else None,
    ))


@crypto_exchange_bp.route("/api/exchange/fiat/history", methods=["GET"])
def exchange_fiat_history():
    if not _admin_authorized():
        return jsonify({"success": False, "error": "unauthorized"}), 401
    from backend.services.exchange_fiat_converter_service import conversion_history

    return jsonify(conversion_history(limit=int(request.args.get("limit") or 20)))


@crypto_exchange_bp.route("/api/exchange/signals", methods=["GET"])
def exchange_signals():
    if not _admin_authorized():
        return jsonify({"success": False, "error": "unauthorized"}), 401
    from backend.services.exchange_signals_service import get_signals

    mn = request.args.get("min_net_bps")
    lim = request.args.get("limit")
    return jsonify(get_signals(
        min_net_bps=float(mn) if mn is not None and str(mn).strip() != "" else 5.0,
        limit=int(lim) if lim is not None and str(lim).strip() != "" else 25,
    ))


@crypto_exchange_bp.route("/api/exchange/balances", methods=["GET"])
def exchange_balances_agg():
    if not _admin_authorized():
        return jsonify({"success": False, "error": "unauthorized"}), 401
    from backend.services.exchange_signals_service import account_balances

    vs = request.args.get("venues")
    venues = [s.strip() for s in vs.split(",")] if vs else None
    return jsonify(account_balances(venues))


@crypto_exchange_bp.route("/api/exchange/grid/profit", methods=["GET"])
def exchange_grid_profit():
    if not _admin_authorized():
        return jsonify({"success": False, "error": "unauthorized"}), 401
    from backend.services.exchange_grid_bot_service import grid_profit

    return jsonify(grid_profit())


@crypto_exchange_bp.route("/api/exchange/grid/config", methods=["POST"])
def exchange_grid_config():
    if not _admin_authorized():
        return jsonify({"success": False, "error": "unauthorized"}), 401
    from backend.services.exchange_grid_bot_service import save_config

    data = request.get_json(silent=True) or {}
    return jsonify({"success": True, "config": save_config(data)})


@crypto_exchange_bp.route("/api/exchange/grid/enable", methods=["POST"])
def exchange_grid_enable():
    if not _admin_authorized():
        return jsonify({"success": False, "error": "unauthorized"}), 401
    from backend.services.exchange_grid_bot_service import set_enabled

    data = request.get_json(silent=True) or {}
    return jsonify(set_enabled(bool(data.get("enabled"))))


@crypto_exchange_bp.route("/api/exchange/grid/run", methods=["POST"])
def exchange_grid_run():
    if not _admin_authorized():
        return jsonify({"success": False, "error": "unauthorized"}), 401
    from backend.services.exchange_grid_bot_service import run_all, run_grid_tick

    data = request.get_json(silent=True) or {}
    dry = data.get("dry_run")
    dry = bool(dry) if dry is not None else None
    if data.get("asset"):
        return jsonify(run_grid_tick(
            str(data.get("venue") or "binance"), str(data.get("asset")), dry_run=dry,
        ))
    return jsonify(run_all(dry_run=dry))


@crypto_exchange_bp.route("/api/exchange/paypal/crypto-quote", methods=["POST"])
def exchange_paypal_crypto_quote():
    data = request.get_json(silent=True) or {}
    return jsonify(ex.quote_paypal_crypto(
        data.get("symbol"),
        _num(data.get("usd_amount"), 0.0),
        user_id=_uid_pay(),
    ))


@crypto_exchange_bp.route("/api/exchange/paypal/create-crypto-order", methods=["POST"])
def exchange_paypal_create_crypto_order():
    data = request.get_json(silent=True) or {}
    user_id = _uid_pay()
    if not user_id or str(user_id).strip().lower() == "default_user":
        return jsonify({
            "success": False,
            "error": "Create an account first",
            "code": "ACCOUNT_REQUIRED",
        }), 400

    quote = ex.quote_paypal_crypto(
        data.get("symbol"),
        _num(data.get("usd_amount"), 0.0),
        user_id=user_id,
    )
    if not quote.get("success"):
        return jsonify(quote), 400

    try:
        from backend.services.paypal_service import create_order

        base = _base_url()
        symbol = quote.get("symbol")
        return_url = (
            f"{base}/exchange?crypto_paypal=success"
            f"&symbol={urllib.parse.quote(symbol)}"
            f"&user_id={urllib.parse.quote(user_id)}"
        )
        cancel_url = f"{base}/exchange?crypto_paypal=cancel"
        result = create_order(
            amount=float(quote.get("usd_amount") or 0),
            currency="USD",
            item_name=f"Buy {symbol} on MasterNoder Exchange",
            return_url=return_url,
            cancel_url=cancel_url,
            metadata={"item_id": f"crypto:{symbol}", "user_id": user_id, "source": "exchange_crypto"},
        )
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500

    if not result.get("success"):
        return jsonify({"success": False, "error": result.get("error", "PayPal order failed")}), 500
    ex.record_paypal_crypto_order(
        result.get("order_id"),
        quote,
        approve_url=result.get("approve_url") or "",
    )
    return jsonify({
        "success": True,
        "order_id": result.get("order_id"),
        "approve_url": result.get("approve_url"),
        "quote": quote,
    })


@crypto_exchange_bp.route("/api/exchange/paypal/capture-crypto-order", methods=["POST"])
def exchange_paypal_capture_crypto_order():
    data = request.get_json(silent=True) or {}
    order_id = (data.get("order_id") or request.args.get("token") or "").strip()
    user_id = _uid_pay()
    if not order_id:
        return jsonify({"success": False, "error": "order_id required"}), 400
    try:
        from backend.services.paypal_service import capture_order

        capture = capture_order(order_id)
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500
    result = ex.fulfill_paypal_crypto_order(user_id, order_id, capture)
    code = 200 if result.get("success") else 400
    return jsonify(result), code


@crypto_exchange_bp.route("/api/exchange/agents", methods=["GET"])
def exchange_agents():
    from backend.services.crypto_exchange_agent_service import list_agents

    return jsonify(list_agents())


@crypto_exchange_bp.route("/api/exchange/agents/tick", methods=["POST"])
def exchange_agents_tick():
    secret = (os.environ.get("EXCHANGE_AGENT_SECRET") or "").strip()
    if not secret:
        return jsonify({"success": False, "error": "EXCHANGE_AGENT_SECRET not configured"}), 403
    got = (request.headers.get("X-Exchange-Agent-Secret") or request.args.get("token") or "").strip()
    if got != secret:
        return jsonify({"success": False, "error": "unauthorized"}), 401
    from backend.services.crypto_exchange_agent_service import tick

    data = request.get_json(silent=True) or {}
    return jsonify(tick(force=bool(data.get("force"))))


@crypto_exchange_bp.route("/api/exchange/paypal/mn2-packs", methods=["GET"])
def exchange_paypal_mn2_packs():
    from backend.routes.shop_routes import get_mn2_packs

    packs = []
    for pack in get_mn2_packs():
        rails = [str(r).lower() for r in (pack.get("payment_rails") or pack.get("rails") or [])]
        if rails and "paypal" not in rails:
            continue
        if float(pack.get("price_usd") or 0) <= 0 or float(pack.get("mn2_granted") or 0) <= 0:
            continue
        packs.append({
            "id": pack.get("id"),
            "name": pack.get("name") or pack.get("label") or pack.get("id"),
            "price_usd": float(pack.get("price_usd") or 0),
            "mn2_granted": float(pack.get("mn2_granted") or 0),
            "description": pack.get("description") or "Buy MN2 with PayPal and receive it in your platform wallet.",
        })
    return jsonify({
        "success": True,
        "enabled": True,
        "currency": "USD",
        "packs": packs,
        "settlement_note": "PayPal settles to the configured PayPal business account; MN2 is credited after capture.",
    })


@crypto_exchange_bp.route("/api/exchange/paypal/create-mn2-order", methods=["POST"])
def exchange_paypal_create_mn2_order():
    data = request.get_json(silent=True) or {}
    user_id = _uid_pay()
    if not user_id or str(user_id).strip().lower() == "default_user":
        return jsonify({
            "success": False,
            "error": "Create an account first",
            "code": "ACCOUNT_REQUIRED",
        }), 400

    pack = _mn2_paypal_pack(data.get("pack_id"))
    if not pack:
        return jsonify({"success": False, "error": "Unknown PayPal MN2 pack"}), 404

    try:
        from backend.services.crypto_exchange_risk_service import check_fiat_buy

        risk = check_fiat_buy(user_id, float(pack.get("price_usd") or 0))
        if not risk.get("ok"):
            ex._audit("risk_denied", user_id=user_id, amount_usd=float(pack.get("price_usd") or 0), kind="mn2_pack", reason=risk.get("error"))
            return jsonify({"success": False, "error": risk.get("error", "risk_blocked"), "risk": risk}), 429
    except Exception:
        pass

    try:
        from backend.services.paypal_service import create_order

        base = _base_url()
        item_id = pack.get("id")
        return_url = (
            f"{base}/exchange?exchange_paypal=success"
            f"&pack_id={urllib.parse.quote(item_id)}"
            f"&user_id={urllib.parse.quote(user_id)}"
        )
        cancel_url = f"{base}/exchange?exchange_paypal=cancel"
        result = create_order(
            amount=float(pack.get("price_usd") or 0),
            currency="USD",
            item_name=pack.get("name") or "MN2 exchange pack",
            return_url=return_url,
            cancel_url=cancel_url,
            metadata={"item_id": item_id, "user_id": user_id, "source": "exchange"},
        )
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500

    if not result.get("success"):
        return jsonify({"success": False, "error": result.get("error", "PayPal order failed")}), 500
    ex.record_paypal_mn2_order(
        result.get("order_id"),
        user_id,
        pack,
        approve_url=result.get("approve_url") or "",
    )
    return jsonify({
        "success": True,
        "order_id": result.get("order_id"),
        "approve_url": result.get("approve_url"),
        "pack": {
            "id": pack.get("id"),
            "name": pack.get("name"),
            "price_usd": float(pack.get("price_usd") or 0),
            "mn2_granted": float(pack.get("mn2_granted") or 0),
        },
    })


@crypto_exchange_bp.route("/api/exchange/paypal/capture-mn2-order", methods=["POST"])
def exchange_paypal_capture_mn2_order():
    data = request.get_json(silent=True) or {}
    order_id = (data.get("order_id") or request.args.get("token") or "").strip()
    user_id = _uid_pay()
    if not order_id:
        return jsonify({"success": False, "error": "order_id required"}), 400

    try:
        from backend.services.paypal_service import capture_order

        capture = capture_order(order_id)
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500

    result = ex.fulfill_paypal_mn2_order(user_id, order_id, capture)
    code = 200 if result.get("success") else 400
    return jsonify(result), code


# --- Wallet mega prototype (v32.6.6.0 Train F priority X-set + 12 knobs) ---


@crypto_exchange_bp.route("/api/exchange/wallet-mega/knobs", methods=["GET"])
def exchange_wallet_mega_knobs():
    """Walk all 12 improvement knobs per X-* enrichment (50 × 12)."""
    from backend.services import exchange_wallet_mega_prototype_service as mega

    eid = (request.args.get("id") or request.args.get("enrichment") or "").strip() or None
    min_only = str(request.args.get("min") or "").lower() in ("1", "true", "yes")
    return jsonify(mega.knob_walkthrough(enrichment_id=eid, installed_min_only=min_only))


@crypto_exchange_bp.route("/api/exchange/wallet-mega/knobs/<enrichment_id>", methods=["GET"])
def exchange_wallet_mega_knobs_one(enrichment_id: str):
    from backend.services import exchange_wallet_mega_prototype_service as mega

    min_only = str(request.args.get("min") or "").lower() in ("1", "true", "yes")
    return jsonify(mega.knob_walkthrough(enrichment_id=enrichment_id, installed_min_only=min_only))


@crypto_exchange_bp.route("/api/exchange/wallet-mega/priority", methods=["GET"])
def exchange_wallet_mega_priority():
    from backend.services import exchange_wallet_mega_prototype_service as mega

    return jsonify(mega.priority_install_set())


@crypto_exchange_bp.route("/api/exchange/wallet-mega/priority/run", methods=["GET", "POST"])
def exchange_wallet_mega_priority_run():
    """Run all priority enrichment install snapshots (status/dry-run)."""
    from backend.services import exchange_wallet_mega_prototype_service as mega

    data = request.get_json(silent=True) or {} if request.method == "POST" else {}
    symbol = data.get("symbol") or request.args.get("symbol") or "BTC"
    return jsonify(
        mega.run_priority_install(
            user_id=_uid(from_body=request.method == "POST"),
            symbol=str(symbol),
        )
    )


@crypto_exchange_bp.route("/api/exchange/wallet-mega/priority/<enrichment_id>", methods=["GET", "POST"])
def exchange_wallet_mega_priority_one(enrichment_id: str):
    from backend.services import exchange_wallet_mega_prototype_service as mega

    data = request.get_json(silent=True) or {} if request.method == "POST" else {}
    args = request.args
    return jsonify(
        mega.run_enrichment(
            enrichment_id,
            user_id=_uid(from_body=request.method == "POST"),
            symbol=str(data.get("symbol") or args.get("symbol") or "BTC"),
            venue=data.get("venue") or args.get("venue"),
            limit=int(data.get("limit") or args.get("limit") or 40),
            step=str(data.get("step") or args.get("step") or "status"),
            amount_mn2=float(data.get("amount_mn2") or args.get("amount_mn2") or 0),
            amount=float(data.get("amount") or args.get("amount") or 0),
            balance=float(data.get("balance") or args.get("balance") or 0),
            address=str(data.get("address") or args.get("address") or ""),
            withdraw_address=str(data.get("withdraw_address") or args.get("withdraw_address") or ""),
            to_asset=str(data.get("to_asset") or args.get("to_asset") or "BTC"),
            kind=str(data.get("kind") or args.get("kind") or "withdraw"),
            dry_run=str(data.get("dry_run", args.get("dry_run", "1"))).lower() not in ("0", "false", "no"),
            execute_withdraw=bool(data.get("execute_withdraw"))
            if request.method == "POST"
            else str(args.get("execute_withdraw") or "").lower() in ("1", "true", "yes"),
        )
    )


@crypto_exchange_bp.route("/api/exchange/wallet-mega/por-glance", methods=["GET"])
def exchange_wallet_mega_por_glance():
    from backend.services import exchange_wallet_mega_prototype_service as mega

    venue = request.args.get("venue")
    limit = request.args.get("limit", 40, type=int)
    return jsonify(mega.por_glance(venue=venue, limit=limit or 40))


@crypto_exchange_bp.route("/api/exchange/wallet-mega/failover", methods=["GET"])
def exchange_wallet_mega_failover():
    from backend.services import exchange_wallet_mega_prototype_service as mega

    return jsonify(mega.failover_status())


@crypto_exchange_bp.route("/api/exchange/wallet-mega/assess", methods=["POST"])
def exchange_wallet_mega_assess():
    from backend.services import exchange_wallet_mega_prototype_service as mega

    data = request.get_json(silent=True) or {}
    return jsonify(
        mega.assess_anomaly(
            user_id=_uid(from_body=True),
            kind=str(data.get("kind") or "withdraw"),
            address=str(data.get("address") or ""),
            amount=float(data.get("amount") or 0),
            balance=float(data.get("balance") or 0),
            symbol=str(data.get("symbol") or "MN2"),
        )
    )


@crypto_exchange_bp.route("/api/exchange/wallet-mega/guided", methods=["GET", "POST"])
def exchange_wallet_mega_guided():
    from backend.services import exchange_wallet_mega_prototype_service as mega

    data = request.get_json(silent=True) or {} if request.method == "POST" else {}
    args = request.args
    step = data.get("step") or args.get("step") or "status"
    amount = data.get("amount_mn2", args.get("amount_mn2", 0))
    return jsonify(
        mega.guided_onchain(
            user_id=_uid(from_body=request.method == "POST"),
            step=str(step),
            amount_mn2=float(amount or 0),
            to_asset=str(data.get("to_asset") or args.get("to_asset") or "BTC"),
            withdraw_address=str(data.get("withdraw_address") or args.get("withdraw_address") or ""),
            execute_withdraw=bool(data.get("execute_withdraw"))
            if request.method == "POST"
            else str(args.get("execute_withdraw") or "").lower() in ("1", "true", "yes"),
        )
    )


@crypto_exchange_bp.route("/api/exchange/wallet-mega/bundle", methods=["GET"])
def exchange_wallet_mega_bundle():
    from backend.services import exchange_wallet_mega_prototype_service as mega

    return jsonify(mega.prototype_bundle(user_id=_uid(from_body=False)))


@crypto_exchange_bp.route("/api/exchange/wallet-mega/sporks", methods=["GET"])
def exchange_wallet_mega_sporks():
    """Unused spork inventory + new wallet gates 116–121 + live gate_status."""
    from backend.services import mn2_spork_service as spork

    recap = spork.unused_and_new_spork_recap()
    recap["gate_status"] = spork.gate_status()
    return jsonify(recap)


@crypto_exchange_bp.route("/api/exchange/wallet-mega/version", methods=["GET"])
def exchange_wallet_mega_version():
    from backend.services import exchange_wallet_mega_prototype_service as mega

    return jsonify(mega.mega_version())


@crypto_exchange_bp.route("/api/exchange/wallet-mega/train-f-core", methods=["GET"])
def exchange_wallet_mega_train_f_core():
    from backend.services import exchange_wallet_mega_prototype_service as mega

    return jsonify(mega.run_train_f_core(user_id=_uid(from_body=False)))


@crypto_exchange_bp.route("/api/exchange/wallet-mega/train-f-desk", methods=["GET"])
def exchange_wallet_mega_train_f_desk():
    """T5.11–T5.20 — X-11…X-20 desk quality / tools & debuggers."""
    from backend.services import exchange_wallet_mega_prototype_service as mega

    return jsonify(mega.run_train_f_desk(user_id=_uid(from_body=False)))


@crypto_exchange_bp.route("/api/exchange/wallet-mega/train-f-desk/<enrichment_id>", methods=["GET", "POST"])
def exchange_wallet_mega_train_f_desk_one(enrichment_id: str):
    from backend.services import exchange_wallet_mega_prototype_service as mega

    data = request.get_json(silent=True) or {} if request.method == "POST" else {}
    symbol = data.get("symbol") or request.args.get("symbol") or "BTC"
    return jsonify(
        mega.run_enrichment(
            enrichment_id,
            user_id=_uid(from_body=request.method == "POST"),
            symbol=str(symbol),
        )
    )


@crypto_exchange_bp.route("/api/exchange/wallet-mega/train-f-sense", methods=["GET"])
def exchange_wallet_mega_train_f_sense():
    """T5.21–T5.30 — X-21…X-30 market + risk sensing."""
    from backend.services import exchange_wallet_mega_prototype_service as mega

    return jsonify(mega.run_train_f_sense(user_id=_uid(from_body=False)))


@crypto_exchange_bp.route("/api/exchange/wallet-mega/train-f-sense/<enrichment_id>", methods=["GET", "POST"])
def exchange_wallet_mega_train_f_sense_one(enrichment_id: str):
    from backend.services import exchange_wallet_mega_prototype_service as mega

    data = request.get_json(silent=True) or {} if request.method == "POST" else {}
    symbol = data.get("symbol") or request.args.get("symbol") or "BTC"
    return jsonify(
        mega.run_enrichment(
            enrichment_id,
            user_id=_uid(from_body=request.method == "POST"),
            symbol=str(symbol),
            append_heartbeat=str(enrichment_id or "").upper() == "X-24",
        )
    )


@crypto_exchange_bp.route("/api/exchange/wallet-mega/train-f-ops", methods=["GET"])
def exchange_wallet_mega_train_f_ops():
    """T5.31–T5.40 — X-31…X-40 live trading ops monitors/navigation."""
    from backend.services import exchange_wallet_mega_prototype_service as mega

    return jsonify(mega.run_train_f_ops(user_id=_uid(from_body=False)))


@crypto_exchange_bp.route("/api/exchange/wallet-mega/train-f-ops/<enrichment_id>", methods=["GET", "POST"])
def exchange_wallet_mega_train_f_ops_one(enrichment_id: str):
    from backend.services import exchange_wallet_mega_prototype_service as mega

    data = request.get_json(silent=True) or {} if request.method == "POST" else {}
    symbol = data.get("symbol") or request.args.get("symbol") or "BTC"
    step = data.get("step") or request.args.get("step") or "status"
    return jsonify(
        mega.run_enrichment(
            enrichment_id,
            user_id=_uid(from_body=request.method == "POST"),
            symbol=str(symbol),
            step=str(step),
        )
    )


@crypto_exchange_bp.route("/api/exchange/wallet-mega/train-f-adv", methods=["GET"])
def exchange_wallet_mega_train_f_adv():
    """T5.41–T5.50 — X-41…X-50 advanced exchange differentiators."""
    from backend.services import exchange_wallet_mega_prototype_service as mega

    return jsonify(mega.run_train_f_adv(user_id=_uid(from_body=False)))


@crypto_exchange_bp.route("/api/exchange/wallet-mega/train-f-adv/<enrichment_id>", methods=["GET", "POST"])
def exchange_wallet_mega_train_f_adv_one(enrichment_id: str):
    from backend.services import exchange_wallet_mega_prototype_service as mega

    data = request.get_json(silent=True) or {} if request.method == "POST" else {}
    symbol = data.get("symbol") or request.args.get("symbol") or "BTC"
    step = data.get("step") or request.args.get("step") or "status"
    eid = str(enrichment_id or "").upper()
    return jsonify(
        mega.run_enrichment(
            enrichment_id,
            user_id=_uid(from_body=request.method == "POST"),
            symbol=str(symbol),
            step=str(step),
            append_heartbeat=eid == "X-50",
            address=str(data.get("address") or request.args.get("address") or ""),
            amount=float(data.get("amount") or request.args.get("amount") or 0),
            balance=float(data.get("balance") or request.args.get("balance") or 0),
        )
    )


@crypto_exchange_bp.route("/api/exchange/wallet-mega/acceptance", methods=["GET", "POST"])
def exchange_wallet_mega_acceptance():
    """Paper trade → settle posture → withdraw dry-run acceptance pack."""
    from backend.services import exchange_wallet_mega_prototype_service as mega

    data = request.get_json(silent=True) or {} if request.method == "POST" else {}
    symbol = data.get("symbol") or request.args.get("symbol") or "BTC"
    return jsonify(
        mega.paper_trade_acceptance(
            user_id=_uid(from_body=request.method == "POST"),
            symbol=str(symbol),
        )
    )
