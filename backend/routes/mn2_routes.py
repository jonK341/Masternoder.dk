"""
MN2 API routes (Phase 2–3): balance, deposit address, transactions.
Auth: user resolved via session > query > identification (same as points/shop).
See docs/MASTERNODER2_CRYPTO_INTEGRATION_EXPANDED.md Phase 2–3.
"""
import logging
import os
import json
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeoutError
from flask import Blueprint, jsonify, request

_log = logging.getLogger(__name__)

from backend.services.account_resolution_service import resolve_user_id
from backend.routes.wallet_canonical_routes import (
    no_store,
    resolve_wallet_user,
    wallet_balance as _wallet_balance_view,
    wallet_payload,
)
from backend.services.mn2_wallet_service import (
    frame_user_mn2_wallet,
    generate_daemon_address,
    get_balance,
    get_balance_fast,
    get_or_create_deposit_address,
    refresh_deposit_address,
)
from backend.services.mn2_ledger import get_entries_by_user, append_entry, count_withdrawals_since, sum_withdrawals_since

_BALANCE_SIDE_POOL = ThreadPoolExecutor(max_workers=2, thread_name_prefix="mn2-bal")


def _run_brief(fn, timeout_sec: float = 2.5, default=None):
    """Run a side call with a hard timeout so wallet balance stays responsive."""
    fut = _BALANCE_SIDE_POOL.submit(fn)
    try:
        return fut.result(timeout=timeout_sec)
    except FuturesTimeoutError:
        fut.cancel()
        return default
    except Exception:
        return default


def _explorer_base_url() -> str:
    """Prefer env-aware helper so MN2_EXPLORER_* overrides reach wallet/tx links."""
    try:
        from backend.services.mn2_explorer_urls import explorer_base_url

        return explorer_base_url()
    except Exception:
        base = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        path = os.path.join(base, "data", "mn2_config.json")
        if os.path.exists(path):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    return (json.load(f).get("explorer_base_url") or "").strip() or "https://chainz.cryptoid.info/mn2/"
            except Exception:
                pass
        return "https://chainz.cryptoid.info/mn2/"


def _explorer_tx_url(txid: str) -> str:
    if not (txid or "").strip():
        return ""
    try:
        from backend.services.mn2_explorer_urls import explorer_tx_url

        return explorer_tx_url(txid.strip()) or ""
    except Exception:
        base = _explorer_base_url().rstrip("/")
        return f"{base}/tx.dws?txid={txid.strip()}"


def _load_mn2_config() -> dict:
    base = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    path = os.path.join(base, "data", "mn2_config.json")
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {"withdrawal_fee": 0.001, "confirmations": 6}


mn2_bp = Blueprint("mn2", __name__)

_FAST_CACHE_HEADERS = {
    "Cache-Control": "private, no-store",
}


@mn2_bp.route("/api/mn2/balance/fast", methods=["GET"])
def mn2_balance_fast_ledger():
    """
    Ledger-only chrome read (no RPC / Chainz). Toolbar and page strips refresh on this
    route so shop settlement stays ledger-mode while /api/mn2/balance/onchain covers UTXOs.
    """
    user_id, info = resolve_wallet_user()
    if info.get("error"):
        return no_store(jsonify(info["error"][0])), info["error"][1]
    config = _cached_mn2_config()
    if not user_id or user_id.lower() == "default_user":
        return no_store(jsonify({
            "success": False,  # pragma: allowlist secret
            "signed_in": bool(info.get("session_user")),
            "error": "sign_in_required",
            "balance_source": "ledger",
        })), 200
    try:
        snap = wallet_payload(user_id, enrich=False)  # pragma: allowlist secret
    except Exception as exc:
        return no_store(jsonify({"success": False, "error": str(exc), "balance_source": "ledger"})), 500  # pragma: allowlist secret
    if not snap.get("success"):
        return no_store(jsonify({"success": False, "error": snap.get("error", "Unknown error"), "balance_source": "ledger"})), 500  # pragma: allowlist secret
    payload = dict(snap)
    payload["signed_in"] = bool(info["session_user"])
    payload["balance_source"] = "ledger"
    payload["wallet_mode"] = str(config.get("wallet_mode") or "ledger")
    payload["shop_wallet_mode"] = str(config.get("wallet_mode") or "ledger")
    return no_store(jsonify(payload)), 200, _FAST_CACHE_HEADERS


@mn2_bp.route("/api/mn2/balance/onchain", methods=["GET"])
def mn2_balance_onchain_chrome():
    """
    Chrome / wallet glance balance from the chain only.

    Ensures a deposit address (RPC getnewaddress when missing) so deposits can
    land on-chain, then returns confirmed UTXO balance. Does not read the
    custodial ledger and does not call Chainz.
    """
    from backend.services.account_resolution_service import resolve_user_id_with_source
    from backend.services.mn2_onchain_wallet import chain_balance_for_user, ensure_user_address

    user_id, source = resolve_user_id_with_source(
        from_body=False,
        from_query=True,
        use_identification=False,
    )
    signed_in = source == "session"
    config = _load_mn2_config()
    payload = {
        "success": True,
        "signed_in": signed_in,
        "wallet_mode": "onchain",
        "balance_source": "onchain",
        "shop_wallet_mode": str(config.get("wallet_mode") or "ledger"),
    }
    if not user_id or user_id == "default_user":
        return jsonify(payload), 200, _FAST_CACHE_HEADERS

    # quick=True: no validateaddress / help probes — chrome must not wait on a dead RPC.
    created = ensure_user_address(user_id, label=False, quick=True)
    if not created.get("success"):
        err = created.get("error") or "Could not create on-chain deposit address"
        return jsonify({
            "success": False,
            "signed_in": signed_in,
            "user_id": user_id,
            "wallet_mode": "onchain",
            "balance_source": "onchain",
            "error": _user_facing_rpc_error(str(err)),
            "code": created.get("code"),
            "deposit_address": None,
        }), 200, _FAST_CACHE_HEADERS

    addr = created.get("deposit_address") or created.get("address")
    chain = chain_balance_for_user(user_id)
    confirmed = chain.get("confirmed_mn2")
    if chain.get("available") and confirmed is not None:
        mn2_balance = float(confirmed)
    elif chain.get("error") == "no_deposit_address":
        mn2_balance = 0.0
    else:
        # Address exists but RPC scan failed — surface the fault, do not fall back to ledger.
        return jsonify({
            "success": False,
            "signed_in": signed_in,
            "user_id": user_id,
            "wallet_mode": "onchain",
            "balance_source": "onchain",
            "deposit_address": addr,
            "onchain": chain,
            "error": _user_facing_rpc_error(str(chain.get("error") or "On-chain balance unavailable")),
        }), 200, _FAST_CACHE_HEADERS

    base = _explorer_base_url().rstrip("/")
    payload.update({
        "user_id": user_id,
        "mn2_balance": mn2_balance,
        "deposit_address": addr,
        "explorer_address_url": f"{base}/address.dws?addr={addr}" if addr else "",
        "onchain": chain,
        "address_created": bool(created.get("created") or created.get("generated")),
    })
    return jsonify(payload), 200, _FAST_CACHE_HEADERS


_MN2_CONFIG_CACHE = {"ts": 0.0, "data": None}
_MN2_CONFIG_TTL = 30.0


def _cached_mn2_config() -> dict:
    now = time.time()
    cached = _MN2_CONFIG_CACHE.get("data")
    if cached is not None and now - float(_MN2_CONFIG_CACHE.get("ts") or 0) < _MN2_CONFIG_TTL:
        return cached
    data = _load_mn2_config()
    _MN2_CONFIG_CACHE["ts"] = now
    _MN2_CONFIG_CACHE["data"] = data
    return data


mn2_bp.add_url_rule("/api/wallet/balance", "wallet_balance", _wallet_balance_view, methods=["GET"])


@mn2_bp.route("/api/mn2/balance", methods=["GET"])
def mn2_balance():
    """Return the current user's in-app MN2 balance (unified points) and shop rate (coins_per_mn2).

    Serves the same canonical snapshot as /api/wallet/balance (backend.services.wallet_canonical), plus the
    legacy shop fields older clients read. The signed-in session user wins over a user_id query parameter.

    Query:
      lite=1   - skip the on-chain call (fast first paint). Amounts are identical to the full payload.
      enrich=1 - also attach the on-chain balance, reconcile and the USD ticker (slower).
    With neither flag the payload is enriched (older clients).
    """
    # Owner only (same rule as /api/wallet/balance): session user, a user_id query must match it; ops secret reads any id.
    user_id, info = resolve_wallet_user()
    if info.get("error"):
        return no_store(jsonify(info["error"][0])), info["error"][1]
    want_lite = str(request.args.get("lite") or "").strip().lower() in ("1", "true", "yes")
    want_enrich = str(request.args.get("enrich") or "").strip().lower() in ("1", "true", "yes")
    do_enrich = (not want_lite) and (want_enrich or ("lite" not in request.args and "enrich" not in request.args))
    config = _cached_mn2_config()
    if not user_id or user_id.lower() == "default_user":
        return no_store(jsonify({"success": False, "error": "sign_in_required", "signed_in": False})), 200
    try:
        snap = wallet_payload(user_id, enrich=do_enrich)
    except Exception as exc:
        return no_store(jsonify({"success": False, "error": str(exc)})), 500
    if not snap.get("success"):
        return no_store(jsonify({"success": False, "error": snap.get("error", "Unknown error")})), 500

    shop_revenue_address = (config.get("shop_revenue_address") or "").strip()
    try:
        from backend.services.mn2_explorer_urls import explorer_address_url

        shop_revenue_explorer_url = explorer_address_url(shop_revenue_address) if shop_revenue_address else ""
    except Exception:
        base = _explorer_base_url().rstrip("/")
        shop_revenue_explorer_url = f"{base}/address.dws?addr={shop_revenue_address}" if shop_revenue_address else ""

    payload = dict(snap)
    payload["shop_revenue_address"] = shop_revenue_address or None
    payload["shop_revenue_explorer_url"] = shop_revenue_explorer_url or None
    payload["signed_in"] = bool(info["session_user"])
    payload["user_mismatch"] = bool(info["mismatch"])
    if info["mismatch"]:
        payload["requested_user_id"] = info["requested_user"]
    if config.get("withdrawal_requires_verification"):
        try:
            from backend.services.mn2_verification import is_verified

            payload["withdrawal_verified"] = is_verified(user_id)
        except Exception:
            payload["withdrawal_verified"] = False
    return no_store(jsonify(payload)), 200


@mn2_bp.route("/api/mn2/price", methods=["GET"])
def mn2_price():
    """Return MN2/USD price and coins_per_mn2 (Phase 9: live price feed). No auth required for public price."""
    config = _load_mn2_config()
    coins_per_mn2 = float(config.get("coins_per_mn2") or 100)
    payload = {"success": True, "coins_per_mn2": coins_per_mn2}
    try:
        from backend.services.mn2_chainz import chainz_ticker_usd_with_updated
        ticker = chainz_ticker_usd_with_updated()
        if isinstance(ticker, dict) and ticker.get("price") is not None:
            payload["mn2_usd_price"] = round(ticker["price"], 8)
            if ticker.get("last_updated_iso"):
                payload["last_updated_iso"] = ticker["last_updated_iso"]
    except Exception:
        pass
    return jsonify(payload), 200


def _fetch_release_manifest(url: str, timeout_sec: float = 2.0) -> dict:
    """Fetch a GitHub release manifest JSON. Returns {} on failure."""
    import urllib.error
    import urllib.request

    try:
        req = urllib.request.Request(url, headers={"User-Agent": "MasterNoder-wallets/9.2.6.5"})
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            data = json.loads(raw)
            return data if isinstance(data, dict) else {}
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, ValueError, OSError, json.JSONDecodeError):
        return {}


_RELEASE_CACHE: dict = {"at": 0.0, "payload": None}
_RELEASE_CACHE_TTL_SEC = 300.0


def _sha_from_manifest(manifest: dict, filename: str):
    if not manifest:
        return None
    files = (
        manifest.get("files")
        or manifest.get("assets")
        or manifest.get("qt_assets")
        or {}
    )
    if isinstance(files, dict) and filename in files:
        entry = files[filename]
        if isinstance(entry, dict):
            return entry.get("sha256") or entry.get("sha256sum")
        if isinstance(entry, str):
            return entry
    digests = manifest.get("sha256") or manifest.get("checksums") or {}
    if isinstance(digests, dict) and filename in digests:
        return digests.get(filename)
    if manifest.get("name") == filename and manifest.get("sha256"):
        return manifest.get("sha256")
    # Daemon RELEASE_MANIFEST.json uses tarball_name + tarball_sha256.
    if filename == manifest.get("tarball_name") and manifest.get("tarball_sha256"):
        return manifest.get("tarball_sha256")
    return None


def _build_releases_payload() -> dict:
    import concurrent.futures
    import sys
    import time as _time

    cached = _RELEASE_CACHE.get("payload")
    if cached and (_time.time() - float(_RELEASE_CACHE.get("at") or 0)) < _RELEASE_CACHE_TTL_SEC:
        return cached

    repo_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    scripts_dir = os.path.join(repo_root, "scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    from mn2_release_config import (  # type: ignore
        MANIFEST_URL,
        PUBLIC_VERSION,
        RELEASE_BASE,
        SOURCE_TARBALL_NAME,
        SOURCE_URL,
        TARBALL_NAME,
    )

    qt_manifest_url = f"{RELEASE_BASE}/QT_RELEASE_MANIFEST.json"
    flatpak_manifest_url = f"{RELEASE_BASE}/FLATPAK_RELEASE_MANIFEST.json"
    android_manifest_url = f"{RELEASE_BASE}/ANDROID_RELEASE_MANIFEST.json"
    daemon_manifest: dict = {}
    qt_manifest: dict = {}
    flatpak_manifest: dict = {}
    android_manifest: dict = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        fut_daemon = pool.submit(_fetch_release_manifest, MANIFEST_URL, 2.0)
        fut_qt = pool.submit(_fetch_release_manifest, qt_manifest_url, 2.0)
        fut_flatpak = pool.submit(_fetch_release_manifest, flatpak_manifest_url, 2.0)
        fut_android = pool.submit(_fetch_release_manifest, android_manifest_url, 2.0)
        try:
            daemon_manifest = fut_daemon.result(timeout=2.5) or {}
        except Exception:
            daemon_manifest = {}
        try:
            qt_manifest = fut_qt.result(timeout=2.5) or {}
        except Exception:
            qt_manifest = {}
        try:
            flatpak_manifest = fut_flatpak.result(timeout=2.5) or {}
        except Exception:
            flatpak_manifest = {}
        try:
            android_manifest = fut_android.result(timeout=2.5) or {}
        except Exception:
            android_manifest = {}

    unavailable = not bool(daemon_manifest) and not bool(qt_manifest)
    flatpak_name = "dk.masternoder.MasterNoder2.flatpak"
    android_name = "MasterNoder2-wallet-android.apk"
    assets = [
        {
            "id": "daemon",
            "label": "Daemon (Linux tarball)",
            "filename": TARBALL_NAME,
            "url": f"{RELEASE_BASE}/{TARBALL_NAME}",
            "sha256": _sha_from_manifest(daemon_manifest, TARBALL_NAME),
            "platform": "linux",
        },
        {
            "id": "daemon-flatpak",
            "label": "Daemon (Linux Flatpak)",
            "filename": flatpak_name,
            "url": f"{RELEASE_BASE}/{flatpak_name}",
            "sha256": _sha_from_manifest(flatpak_manifest, flatpak_name),
            "platform": "linux",
        },
        {
            "id": "qt-linux",
            "label": "Desktop wallet (Linux)",
            "filename": "MasterNoder2-qt-linux.tar.gz",
            "url": f"{RELEASE_BASE}/MasterNoder2-qt-linux.tar.gz",
            "sha256": _sha_from_manifest(qt_manifest, "MasterNoder2-qt-linux.tar.gz"),
            "platform": "linux",
        },
        {
            "id": "qt-win",
            "label": "Desktop wallet (Windows)",
            "filename": "MasterNoder2-qt-win.zip",
            "url": f"{RELEASE_BASE}/MasterNoder2-qt-win.zip",
            "sha256": _sha_from_manifest(qt_manifest, "MasterNoder2-qt-win.zip"),
            "platform": "windows",
        },
    ]
    # Only advertise Android when a release manifest proves the APK exists.
    if android_manifest:
        assets.append(
            {
                "id": "android",
                "label": "Mobile wallet (Android)",
                "filename": android_name,
                "url": f"{RELEASE_BASE}/{android_name}",
                "sha256": _sha_from_manifest(android_manifest, android_name),
                "platform": "android",
            }
        )
    assets.append(
        {
            "id": "source",
            "label": "Source code",
            "filename": SOURCE_TARBALL_NAME,
            "url": SOURCE_URL,
            "sha256": _sha_from_manifest(daemon_manifest, SOURCE_TARBALL_NAME),
            "platform": "source",
        }
    )
    payload = {
        "success": True,
        "version": PUBLIC_VERSION,
        "release_base": RELEASE_BASE,
        "manifest_unavailable": unavailable,
        "assets": assets,
        "platform_ui_version": "9.2.6.5",
    }
    _RELEASE_CACHE["at"] = _time.time()
    _RELEASE_CACHE["payload"] = payload
    return payload


@mn2_bp.route("/api/mn2/sporks", methods=["GET"])
def mn2_sporks_snapshot():
    """Read-only intelligence snapshot for every known MN2 spork."""
    from backend.services.mn2_spork_service import spork_catalog_snapshot

    # Prefer cache; one forced refresh is enough for the wallets portal.
    payload = spork_catalog_snapshot(force_refresh=True)
    return jsonify(payload), 200, {"Cache-Control": "public, max-age=15"}


@mn2_bp.route("/api/mn2/releases", methods=["GET"])
def mn2_releases_payload():
    """
    Current daemon + Qt wallet download rows.
    URLs come from release-config base + fixed filenames; sha256 from manifests.
    """
    try:
        payload = _build_releases_payload()
    except Exception as exc:
        return jsonify({
            "success": False,
            "error": f"release config unavailable: {exc}",
            "version": None,
            "assets": [],
        }), 500
    return jsonify(payload), 200, {"Cache-Control": "public, max-age=60"}


def _user_facing_rpc_error(rpc_error: str) -> str:
    """Turn RPC error into a short message for the profile/API (no server internals)."""
    if not rpc_error:
        return "Wallet temporarily unavailable."
    err = (rpc_error or "").strip()
    if "401" in err:
        return "Wallet RPC authentication failed. Server must set MN2_RPC_USER and MN2_RPC_PASSWORD to match the wallet node."
    if "403" in err:
        return "Wallet RPC access forbidden. Check RPC user/password."
    if "connection" in err.lower() or "refused" in err.lower() or "timeout" in err.lower():
        return "Wallet RPC unreachable. Ensure the MN2 wallet node is running and MN2_RPC_URL is correct."
    if "passphrase" in err.lower() or "wallet is locked" in err.lower() or "unlock" in err.lower():
        return "Wallet is locked. The server needs MN2_WALLET_PASSPHRASE to create a new address."
    if len(err) > 120:
        return err[:117] + "..."
    return err


@mn2_bp.route("/api/mn2/deposit-address", methods=["GET"])
def mn2_deposit_address():
    """Return the deposit address for the current user (create via RPC if first time)."""
    user_id = resolve_user_id(from_body=False, from_query=True)
    result = get_or_create_deposit_address(user_id)
    if not result.get("success"):
        err = result.get("error", "Unknown error")
        return jsonify({
            "success": False,
            "error": _user_facing_rpc_error(err),
            "user_id": user_id,
            "deposit_address": None,
        }), 200
    addr = result.get("deposit_address") or ""
    base = _explorer_base_url().rstrip("/")
    explorer_address_url = f"{base}/address.dws?addr={addr}" if addr else ""
    return jsonify({
        "success": True,
        "user_id": result.get("user_id"),
        "deposit_address": addr,
        "explorer_address_url": explorer_address_url,
    }), 200


@mn2_bp.route("/api/mn2/wallet-frame", methods=["GET"])
def mn2_wallet_frame():
    """Create the user's single MN2 address if needed and frame coins to it."""
    user_id = resolve_user_id(from_body=False, from_query=True)
    result = frame_user_mn2_wallet(user_id)
    if not result.get("success"):
        return jsonify({
            "success": False,
            "error": _user_facing_rpc_error(result.get("error") or "Could not frame wallet"),
            "user_id": user_id,
            "deposit_address": None,
        }), 200
    addr = result.get("deposit_address") or ""
    base = _explorer_base_url().rstrip("/")
    result["explorer_address_url"] = f"{base}/address.dws?addr={addr}" if addr else ""
    return jsonify(result), 200


@mn2_bp.route("/api/mn2/wallet/refresh", methods=["POST"])
def mn2_wallet_refresh():
    """Rotate the user's deposit address on the site daemon wallet."""
    user_id = resolve_user_id(from_body=True, from_query=True)
    result = refresh_deposit_address(user_id)
    if not result.get("success"):
        return jsonify({
            "success": False,
            "error": _user_facing_rpc_error(result.get("error") or "Could not create address"),
            "code": result.get("code"),
            "user_id": user_id,
            "deposit_address": None,
        }), 200
    addr = result.get("deposit_address") or ""
    base = _explorer_base_url().rstrip("/")
    return jsonify({
        "success": True,
        "user_id": result.get("user_id") or user_id,
        "deposit_address": addr,
        "explorer_address_url": f"{base}/address.dws?addr={addr}" if addr else "",
    }), 200


@mn2_bp.route("/api/mn2/address-book", methods=["GET", "POST"])
def mn2_address_book():
    user_id = resolve_user_id(from_body=False, from_query=False, use_session=True, use_identification=True)
    if not user_id or user_id == "default_user":
        return jsonify({"success": False, "error": "Sign in to manage trusted addresses.", "code": "auth_required"}), 401
    from backend.services.mn2_address_book import add_address, list_addresses

    if request.method == "GET":
        return jsonify({"success": True, "user_id": user_id, "addresses": list_addresses(user_id)}), 200
    data = request.get_json(silent=True) or {}
    try:
        from backend.services.account_security_service import check_real_money_action
        token = (data.get("verification_token") or data.get("password") or "").strip() or None
        blocked = check_real_money_action(user_id, token)
        if blocked:
            return jsonify({"success": False, "error": blocked, "code": "password_verification_required"}), 403
    except ImportError:
        pass
    saved = add_address(user_id, data.get("address") or "", data.get("label") or "")
    status = 200 if saved.get("success") else 400
    return jsonify(saved), status


@mn2_bp.route("/api/mn2/transfer", methods=["POST"])
def mn2_transfer():
    """User-to-user send.

    In ``wallet_mode=ledger`` (default), internal peer sends move in-app balances
    via the gift/ledger path (no RPC / fee payer required). In ``onchain`` mode,
    internal sends use site-pays-fee coin control. External chain addresses always
    use the withdrawal path.
    """
    user_id = resolve_user_id(from_body=False, from_query=False, use_session=True, use_identification=True)
    if not user_id or user_id == "default_user":
        return jsonify({"success": False, "error": "You must be signed in to transfer.", "code": "auth_required"}), 401
    data = request.get_json(silent=True) or {}
    target = str(data.get("to") or data.get("recipient") or data.get("address") or "").strip()
    try:
        amount = float(data.get("amount") or 0)
    except (TypeError, ValueError):
        amount = 0
    if not target:
        return jsonify({"success": False, "error": "to is required"}), 400
    if amount <= 0:
        return jsonify({"success": False, "error": "amount must be positive"}), 400
    try:
        from backend.services.account_security_service import check_real_money_action
        token = (data.get("verification_token") or data.get("verify_token") or "").strip() or None
        blocked = check_real_money_action(user_id, token)
        if blocked:
            return jsonify({"success": False, "error": blocked, "code": "password_verification_required"}), 403
    except ImportError:
        pass

    from backend.services.mn2_gift_service import looks_like_chain_address, transfer as ledger_transfer
    from backend.services.mn2_onchain_wallet import ensure_user_address, send_from_user_site_pays_fee, wallet_mode
    from backend.services.mn2_wallet_service import get_address_to_user_map

    mapped = (get_address_to_user_map(include_ledger=True).get(target) or "").strip()
    internal = bool(mapped) or (not looks_like_chain_address(target) and not str(target).startswith("LGR"))
    if str(target).startswith("LGR") and not mapped:
        return jsonify({
            "success": False,
            "error": "Unknown ledger receive id.",
            "code": "recipient_not_found",
        }), 400
    if internal:
        recipient = mapped or target
        if recipient == user_id:
            return jsonify({"success": False, "error": "Cannot send to yourself.", "code": "self_transfer"}), 400
        if wallet_mode() == "ledger":
            note = str(data.get("note") or data.get("memo") or "")[:200]
            sent = ledger_transfer(user_id, recipient, amount, note=note)
            if sent.get("success"):
                sent["mode"] = "ledger"
                sent["wallet_mode"] = "ledger"
                return jsonify(sent), 200
            status = 400
            if sent.get("code") in ("auth_required",):
                status = 401
            elif sent.get("code") in ("hold_blocked", "cap_exceeded", "daily_cap", "disabled"):
                status = 403
            return jsonify(sent), status
        dest = ensure_user_address(recipient)
        if not dest.get("success"):
            return jsonify({"success": False, "error": dest.get("error"), "code": dest.get("code")}), 400
        sent = send_from_user_site_pays_fee(user_id, dest["deposit_address"], amount, kind="user_transfer")
        if sent.get("success"):
            sent["to_user"] = recipient
            sent["mode"] = "on_chain"
            sent["explorer_tx_url"] = _explorer_tx_url(sent.get("txid") or "")
            return jsonify(sent), 200
        status = 501 if sent.get("code") == "per_address_send_unsupported" else 400
        return jsonify(sent), status

    payload = {
        "address": target,
        "amount": amount,
        "verification_token": data.get("verification_token") or data.get("verify_token"),
        "totp_code": data.get("totp_code") or data.get("otp"),
    }
    request.get_json = lambda *args, **kwargs: payload
    return mn2_withdraw()


@mn2_bp.route("/api/mn2/transactions", methods=["GET"])
def mn2_transactions():
    """Return ledger entries for the current user with explorer links."""
    # Server-resolved identity only: a caller can't read another account's ledger by
    # passing ?user_id= (privacy; matches the §9.2 hardening). Falls back to identification.
    user_id = resolve_user_id(from_body=False, from_query=False, use_session=True, use_identification=True)
    limit = min(100, max(1, int(request.args.get("limit", 50))))
    entries = get_entries_by_user(user_id, limit=limit)
    base = _explorer_base_url().rstrip("/")
    out = []
    for e in entries:
        item = dict(e)
        if (e.get("txid") or "").strip():
            item["explorer_tx_url"] = _explorer_tx_url(e["txid"])
        else:
            item["explorer_tx_url"] = None
        addr = (e.get("address") or "").strip()
        if addr:
            item["explorer_address_url"] = f"{base}/address.dws?addr={addr}"
        else:
            item["explorer_address_url"] = None
        out.append(item)
    return jsonify({"success": True, "user_id": user_id, "transactions": out}), 200


@mn2_bp.route("/api/mn2/statement", methods=["GET"])
def mn2_statement():
    """
    Personal MN2 audit log + tax export (Top-10 #4). Server-resolved identity ONLY.
    Lists every ledger event with a signed balance delta and a derived running balance,
    plus per-type and per-year summaries. ?year=YYYY filters the rows (summaries cover all);
    ?format=csv returns a tax/accounting export.
    """
    user_id = resolve_user_id(from_body=False, from_query=False, use_session=True, use_identification=True)
    if not user_id or user_id == "default_user":
        return jsonify({"success": False, "error": "Sign in to view your statement.", "code": "auth_required"}), 401

    # Convention for the derived balance view (mn2_balance perspective):
    _INFLOW = {"deposit", "staking_reward", "onramp_purchase", "unstake", "p2p_buy", "p2p_escrow_return"}
    _OUTFLOW = {"withdrawal", "shop_payment", "onramp_clawback", "stake", "p2p_sell_escrow"}

    entries = get_entries_by_user(user_id, limit=100000)  # newest-first
    chrono = list(reversed(entries))
    running = 0.0
    all_rows = []
    for e in chrono:
        t = (e.get("type") or "").strip()
        try:
            amt = float(e.get("amount") or 0)
        except (TypeError, ValueError):
            amt = 0.0
        delta = amt if t in _INFLOW else (-amt if t in _OUTFLOW else 0.0)
        running = round(running + delta, 8)
        meta = e.get("metadata") or {}
        txid = (e.get("txid") or "").strip()
        all_rows.append({
            "created_at": e.get("created_at"),
            "type": t,
            "amount_mn2": round(amt, 8),
            "delta_mn2": round(delta, 8),
            "running_balance_mn2": running,
            "fee": meta.get("fee"),
            "txid": txid or None,
            "address": (e.get("address") or "") or None,
            "explorer_tx_url": _explorer_tx_url(txid) if txid else None,
        })

    year = (request.args.get("year") or "").strip()
    view_rows = [r for r in all_rows if (r.get("created_at") or "").startswith(year)] if year else all_rows

    by_type = {}
    by_year = {}
    for r in all_rows:
        bt = by_type.setdefault(r["type"], {"count": 0, "total_mn2": 0.0})
        bt["count"] += 1
        bt["total_mn2"] = round(bt["total_mn2"] + r["amount_mn2"], 8)
        y = (r.get("created_at") or "")[:4]
        if y:
            yr = by_year.setdefault(y, {"inflow_mn2": 0.0, "outflow_mn2": 0.0, "net_mn2": 0.0, "events": 0})
            yr["events"] += 1
            if r["delta_mn2"] >= 0:
                yr["inflow_mn2"] = round(yr["inflow_mn2"] + r["delta_mn2"], 8)
            else:
                yr["outflow_mn2"] = round(yr["outflow_mn2"] - r["delta_mn2"], 8)
            yr["net_mn2"] = round(yr["inflow_mn2"] - yr["outflow_mn2"], 8)

    if (request.args.get("format") or "").lower() == "csv":
        import csv
        import io
        from flask import Response
        cols = ["created_at", "type", "amount_mn2", "delta_mn2", "running_balance_mn2", "fee", "txid", "address"]
        buf = io.StringIO()
        writer = csv.DictWriter(buf, fieldnames=cols, extrasaction="ignore")
        writer.writeheader()
        for row in reversed(view_rows):  # chronological for accounting
            writer.writerow(row)
        fname = f"mn2_statement_{year or 'all'}.csv"
        return Response(buf.getvalue(), mimetype="text/csv",
                        headers={"Content-Disposition": f"attachment; filename={fname}"})

    return jsonify({
        "success": True,
        "user_id": user_id,
        "year": year or None,
        "rows": view_rows[::-1],  # newest-first for display
        "current_balance_mn2": running,
        "summary": {
            "events": len(all_rows),
            "by_type": by_type,
            "by_year": by_year,
        },
        "disclaimer": ("Informational record derived from your in-app MN2 ledger. Not tax advice — "
                       "consult a professional. Balance is a derived view and may differ from on-chain."),
    }), 200


@mn2_bp.route("/api/mn2/wallet-activity", methods=["GET"])
def mn2_wallet_activity():
    """Last N UTC days of MN2 ledger aggregates (deposits, outflows, net) for profile monitor."""
    user_id = resolve_user_id(from_body=False, from_query=True)
    try:
        days = int(request.args.get("days", 5))
    except (TypeError, ValueError):
        days = 5
    days = max(1, min(days, 31))
    try:
        from backend.services.mn2_ledger import get_wallet_activity_days

        buckets = get_wallet_activity_days(user_id, days=days)
        return jsonify({"success": True, "user_id": user_id, "days": days, "buckets": buckets}), 200
    except Exception as e:
        _log.exception("mn2_wallet_activity failed user_id=%s", user_id)
        return jsonify({"success": False, "error": str(e), "user_id": user_id, "days": days, "buckets": []}), 500


@mn2_bp.route("/api/mn2/order-payment", methods=["POST"])
def mn2_create_order_payment():
    """Create an on-chain order payment (Phase 8). Body: item_id, quantity. Returns address, amount_mn2, payment_ref, expires_at."""
    user_id = resolve_user_id(from_body=True, from_query=True)
    try:
        data = request.get_json() or {}
        item_id = (data.get("item_id") or request.args.get("item_id") or "").strip()
        quantity = max(1, int(data.get("quantity", 1)))
    except Exception:
        return jsonify({"success": False, "error": "Invalid request"}), 400
    if not item_id:
        return jsonify({"success": False, "error": "item_id required"}), 400
    from backend.routes.shop_routes import _get_shop_items
    items = _get_shop_items() or []
    item = next((i for i in items if (i.get("id") or "") == item_id), None)
    if not item:
        return jsonify({"success": False, "error": "Item not found"}), 404
    price = item.get("price", 0)
    if isinstance(price, dict):
        return jsonify({"success": False, "error": "On-chain MN2 payment only for coin-priced items"}), 400
    total_coins = int(price) * quantity
    config = _load_mn2_config()
    coins_per_mn2 = float(config.get("coins_per_mn2") or 100)
    if coins_per_mn2 <= 0:
        return jsonify({"success": False, "error": "MN2 price not configured"}), 400
    price_mn2 = total_coins / coins_per_mn2
    try:
        generated = generate_daemon_address()
        if not generated.get("success"):
            return jsonify({
                "success": False,
                "error": _user_facing_rpc_error(generated.get("error") or "Could not get address"),
                "code": generated.get("code"),
            }), 200
        address = (generated.get("deposit_address") or "").strip()
        if not address:
            return jsonify({"success": False, "error": "RPC did not return address", "code": "no_address"}), 200
    except Exception as e:
        return jsonify({"success": False, "error": str(e), "code": "rpc_error"}), 200
    from backend.services.mn2_order_payment_service import create_order_payment
    order = create_order_payment(
        user_id=user_id,
        item_id=item_id,
        item_name=item.get("name", ""),
        quantity=quantity,
        price_coins=total_coins,
        price_mn2=price_mn2,
        address=address,
    )
    base = _explorer_base_url().rstrip("/")
    explorer_address_url = f"{base}/address.dws?addr={address}" if address else ""
    return jsonify({
        "success": True,
        "payment_ref": order["payment_ref"],
        "address": address,
        "amount_mn2": order["amount_mn2"],
        "expires_at": order["expires_at"],
        "item_id": item_id,
        "item_name": order["item_name"],
        "quantity": quantity,
        "explorer_address_url": explorer_address_url,
    }), 200


@mn2_bp.route("/api/mn2/order-payment/status", methods=["GET"])
def mn2_order_payment_status():
    """Get status of an on-chain order payment. Query: payment_ref."""
    payment_ref = (request.args.get("payment_ref") or (request.get_json() or {}).get("payment_ref") or "").strip()
    if not payment_ref:
        return jsonify({"success": False, "error": "payment_ref required"}), 400
    from backend.services.mn2_order_payment_service import get_order
    from datetime import datetime
    order = get_order(payment_ref)
    if not order:
        return jsonify({"success": False, "error": "Order not found"}), 404
    status = order.get("status", "pending")
    # A "confirming" order has a seen tx and must not be shown as expired.
    if status == "pending" and (order.get("expires_at") or "") < datetime.utcnow().isoformat() + "Z":
        status = "expired"
    config = _load_mn2_config()
    out = {
        "success": True,
        "payment_ref": order["payment_ref"],
        "status": status,
        "address": order.get("address"),
        "amount_mn2": order.get("amount_mn2"),
        "amount_received": order.get("amount_received"),
        "confirmations": int(order.get("confirmations") or 0),
        "confirmations_required": int(config.get("confirmations") or 6),
        "item_id": order.get("item_id"),
        "quantity": order.get("quantity"),
        "txid": order.get("txid"),
        "fulfilled_at": order.get("fulfilled_at"),
    }
    if order.get("txid"):
        out["explorer_tx_url"] = _explorer_tx_url(order["txid"])
    return jsonify(out), 200


def _scan_deposits_authorized() -> bool:
    """Require MN2_SCAN_SECRET via X-Scanner-Token or ?token=. Fail closed in production when unset."""
    from backend.services.ops_auth import secret_ok

    return secret_ok(
        (request.headers.get("X-Scanner-Token"), request.args.get("token")),
        ("MN2_SCAN_SECRET",),
    )


def _ops_authorized() -> bool:
    """Require MN2_OPS_SECRET (or MN2_SCAN_SECRET). Fail closed in production when neither is set."""
    from backend.services.ops_auth import secret_ok

    return secret_ok(
        (
            request.headers.get("X-Scanner-Token"),
            request.headers.get("X-Ops-Token"),
            request.args.get("token"),
        ),
        ("MN2_OPS_SECRET", "MN2_SCAN_SECRET"),
    )


@mn2_bp.route("/api/mn2/ops/backfill-addresses", methods=["POST"])
def mn2_ops_backfill_addresses():
    """Idempotent address backfill. Default dry-run. Body apply=true creates the next batch."""
    if not _ops_authorized():
        return jsonify({"success": False, "error": "Unauthorized"}), 403
    data = request.get_json(silent=True) or {}
    try:
        batch_size = int(data.get("batch_size") or request.args.get("batch_size") or 100)
    except (TypeError, ValueError):
        batch_size = 100
    apply = data.get("apply") is True or str(request.args.get("apply") or "").lower() in ("1", "true", "yes")
    from backend.services.mn2_onchain_wallet import apply_address_backfill, plan_address_backfill
    if apply:
        result = apply_address_backfill(batch_size=batch_size)
    else:
        result = plan_address_backfill(batch_size=batch_size)
    return jsonify(result), 200


@mn2_bp.route("/api/mn2/ops/create-addresses", methods=["POST", "GET"])
def mn2_ops_create_addresses():
    """Ask the daemon to create N deposit addresses and store as pool_1, pool_2, ... (max 100). Requires MN2_OPS_SECRET or MN2_SCAN_SECRET if set."""
    if not _ops_authorized():
        return jsonify({"success": False, "error": "Unauthorized"}), 403
    try:
        count = 1
        if request.method == "POST" and request.get_json():
            count = int(request.get_json().get("count", 1))
        else:
            count = int(request.args.get("count", 1))
    except (TypeError, ValueError):
        count = 1
    count = max(1, min(count, 100))
    from backend.services.mn2_wallet_service import create_deposit_addresses
    try:
        result = create_deposit_addresses(count)
    except Exception as e:
        return jsonify({
            "success": False,
            "error": str(e),
            "created": [],
            "count": 0,
        }), 200
    if not result.get("success"):
        return jsonify({
            "success": False,
            "error": result.get("error", "Failed to create addresses"),
            "created": result.get("created", []),
            "count": len(result.get("created", [])),
        }), 200
    return jsonify({
        "success": True,
        "created": result["created"],
        "count": result["count"],
        "message": f"Created {result['count']} deposit address(es); assigned as pool_1, pool_2, ... (used when users request deposit-address).",
    }), 200


@mn2_bp.route("/api/mn2/ops/verified-users", methods=["GET"])
def mn2_ops_list_verified():
    """List verified user_ids (Phase 10). Requires MN2_OPS_SECRET or MN2_SCAN_SECRET if set."""
    if not _ops_authorized():
        return jsonify({"success": False, "error": "Unauthorized"}), 403
    try:
        from backend.services.mn2_verification import list_verified
        return jsonify({"success": True, "user_ids": list_verified()}), 200
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@mn2_bp.route("/api/mn2/ops/withdrawal-risk", methods=["GET"])
def mn2_ops_withdrawal_risk():
    """Recent withdrawal risk assessments (Top-10 #3). Query: ?limit=N&min_level=elevated|high. Ops-secret gated."""
    if not _ops_authorized():
        return jsonify({"success": False, "error": "Unauthorized"}), 403
    try:
        base = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        path = os.path.join(base, "logs", "mn2_withdrawal_risk.jsonl")
        limit = int(request.args.get("limit", 100))
        min_level = (request.args.get("min_level") or "").strip().lower()
        rank = {"low": 0, "elevated": 1, "high": 2}
        rows = []
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        row = json.loads(line)
                    except Exception:
                        continue
                    if min_level and rank.get((row.get("level") or "low"), 0) < rank.get(min_level, 0):
                        continue
                    rows.append(row)
        rows = rows[-limit:][::-1]
        return jsonify({"success": True, "count": len(rows), "events": rows}), 200
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@mn2_bp.route("/api/mn2/ops/treasury-address", methods=["POST", "GET"])
def mn2_ops_treasury_address():
    """
    Generate a daemon-wallet address for **funding reserves** (proof-of-reserves backing).
    Unlike deposit pool addresses, this is NOT added to the deposit-scanner address map, so
    coins sent here raise on-chain assets WITHOUT being credited as a user liability — exactly
    what's needed to back existing in-app balances. Tracked in data/mn2_treasury_addresses.json.
    Requires ops secret.
    """
    if not _ops_authorized():
        return jsonify({"success": False, "error": "Unauthorized"}), 403
    try:
        from datetime import datetime, timezone
        generated = generate_daemon_address()
        addr = generated.get("deposit_address") if generated.get("success") else None
        if not addr:
            err = generated.get("error") or "getnewaddress returned no address"
            return jsonify({"success": False, "error": str(err), "code": generated.get("code")}), 502
        base = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        path = os.path.join(base, "data", "mn2_treasury_addresses.json")
        try:
            with open(path, "r", encoding="utf-8") as f:
                store = json.load(f)
        except Exception:
            store = {}
        if not isinstance(store, dict):
            store = {}
        addrs = store.get("addresses") or []
        addrs.append({"address": addr, "created_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")})
        store["addresses"] = addrs
        with open(path, "w", encoding="utf-8") as f:
            json.dump(store, f, indent=2)
        return jsonify({
            "success": True,
            "treasury_address": addr,
            "note": ("Send reserve-backing MN2 here. This address belongs to the staking daemon "
                     "wallet (counts toward proof-of-reserves) but is NOT a user deposit address, "
                     "so the deposit scanner will not credit it to any account."),
        }), 200
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@mn2_bp.route("/api/mn2/ops/holders", methods=["GET"])
def mn2_ops_holders():
    """
    Index of MN2 users to pick from when managing the withdrawal allowlist.
    Returns user_id, deposit_address, mn2_balance, mn2_staked, verified — sorted by
    holdings desc. Query: ?with_balance=1 (only non-zero holders), ?limit=N. Ops-secret gated.
    """
    if not _ops_authorized():
        return jsonify({"success": False, "error": "Unauthorized"}), 403
    try:
        from backend.services.mn2_wallet_service import get_address_to_user_map
        from backend.services.mn2_verification import list_verified
        from backend.services.unified_points_database import unified_points_db

        user_to_addr = {uid: addr for addr, uid in get_address_to_user_map().items()}
        verified = set(list_verified())

        # Read MN2 balances straight from the file-backed points store (logs/unified_points/*.json)
        # — pure file IO, no per-user SQL (the SQL path stalls across many users).
        uids = set(user_to_addr.keys())
        try:
            uids |= {fn[:-5] for fn in os.listdir(unified_points_db.points_dir) if fn.endswith(".json") and fn[:-5]}
        except Exception:
            pass

        only_holders = (request.args.get("with_balance") or "").lower() in ("1", "true", "yes")
        limit = int(request.args.get("limit", 500))
        rows = []
        for uid in uids:
            systems = {}
            try:
                raw = unified_points_db._load_file_store(uid)
                systems = raw.get("systems") if isinstance(raw.get("systems"), dict) else {}
            except Exception:
                systems = {}
            bal = float(systems.get("mn2_balance", 0) or 0)
            staked = float(systems.get("mn2_staked", 0) or 0)
            if only_holders and bal <= 0 and staked <= 0:
                continue
            rows.append({
                "user_id": uid,
                "deposit_address": user_to_addr.get(uid),
                "mn2_balance": round(bal, 8),
                "mn2_staked": round(staked, 8),
                "verified": uid in verified,
            })
        rows.sort(key=lambda r: (r["mn2_balance"] + r["mn2_staked"]), reverse=True)
        return jsonify({
            "success": True,
            "count": len(rows),
            "verified_count": len(verified),
            "users": rows[:limit],
        }), 200
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@mn2_bp.route("/api/mn2/ops/verify-user", methods=["POST"])
def mn2_ops_verify_user():
    """
    Add or remove a user from the withdrawal allowlist (Phase 10).
    Body: { user_id | address, action: add|remove }. `address` is resolved to its
    owning user_id via the deposit-address map, so you can verify by wallet address.
    Requires ops secret.
    """
    if not _ops_authorized():
        return jsonify({"success": False, "error": "Unauthorized"}), 403
    try:
        data = request.get_json() or {}
        uid = (data.get("user_id") or request.args.get("user_id") or "").strip()
        addr = (data.get("address") or request.args.get("address") or "").strip()
        action = (data.get("action") or request.args.get("action") or "add").strip().lower()
        if not uid and addr:
            from backend.services.mn2_wallet_service import get_address_to_user_map
            uid = (get_address_to_user_map().get(addr) or "").strip()
            if not uid:
                return jsonify({"success": False, "error": "No user found for that deposit address"}), 404
        if not uid:
            return jsonify({"success": False, "error": "user_id or address required"}), 400
        from backend.services.mn2_verification import add_verified, remove_verified
        if action == "remove":
            ok = remove_verified(uid)
            return jsonify({"success": True, "action": "remove", "user_id": uid, "removed": ok}), 200
        ok = add_verified(uid)
        return jsonify({"success": True, "action": "add", "user_id": uid, "added": ok}), 200
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@mn2_bp.route("/api/mn2/ops/webhook-outbox", methods=["GET"])
def mn2_ops_webhook_outbox():
    if not _ops_authorized():
        return jsonify({"success": False, "error": "Unauthorized"}), 403
    try:
        from backend.services.webhook_outbox import stats
        return jsonify(stats()), 200
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@mn2_bp.route("/api/mn2/ops/webhook-outbox/process", methods=["POST"])
def mn2_ops_webhook_outbox_process():
    if not _ops_authorized():
        return jsonify({"success": False, "error": "Unauthorized"}), 403
    try:
        from backend.services.webhook_outbox import process_pending
        data = request.get_json(silent=True) or {}
        limit = int(data.get("limit") or request.args.get("limit") or 50)
        return jsonify(process_pending(limit=limit)), 200
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@mn2_bp.route("/api/mn2/ops/sybil-clusters", methods=["GET"])
def mn2_ops_sybil_clusters():
    if not _ops_authorized():
        return jsonify({"success": False, "error": "Unauthorized"}), 403
    try:
        from backend.services.mn2_sybil_graph import ops_clusters
        return jsonify(ops_clusters(
            min_score=float(request.args.get("min_score", 0.6)),
            limit=int(request.args.get("limit", 50)),
        )), 200
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@mn2_bp.route("/api/mn2/ops/float-gate", methods=["GET"])
def mn2_ops_float_gate():
    if not _ops_authorized():
        return jsonify({"success": False, "error": "Unauthorized"}), 403
    try:
        from backend.services.mn2_float_gate import assess
        amt = float(request.args.get("amount_mn2") or 0)
        return jsonify(assess(amt)), 200
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@mn2_bp.route("/api/mn2/swap/quote", methods=["GET", "POST"])
def mn2_swap_quote():
    data = request.get_json(silent=True) or {}
    side = (data.get("side") or request.args.get("side") or "sell").strip().lower()
    try:
        amt = float(data.get("mn2_amount") or request.args.get("mn2_amount") or 0)
    except (TypeError, ValueError):
        amt = 0
    try:
        from backend.services.mn2_internal_amm import quote
        return jsonify(quote(side, amt)), 200
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@mn2_bp.route("/api/mn2/swap/execute", methods=["POST"])
def mn2_swap_execute():
    user_id = resolve_user_id(from_body=True, from_query=True)
    data = request.get_json(silent=True) or {}
    try:
        from backend.services.mn2_internal_amm import execute as swap_exec
        r = swap_exec(
            user_id,
            (data.get("quote_id") or "").strip(),
            (data.get("side") or "sell").strip().lower(),
            float(data.get("mn2_amount") or 0),
        )
        return jsonify(r), 200 if r.get("success") else 400
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@mn2_bp.route("/api/mn2/ops/conservation-gate", methods=["GET"])
def mn2_ops_conservation_gate():
    """Unified money conservation gate (staking + casino tournaments + arena + generation health)."""
    if not _ops_authorized():
        return jsonify({"success": False, "error": "Unauthorized"}), 403
    try:
        from backend.services.mn2_conservation_gate import conservation_gate
        return jsonify(conservation_gate()), 200
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@mn2_bp.route("/api/mn2/ops/points-drift", methods=["GET"])
def mn2_ops_points_drift():
    """File vs SQL unified points drift scan."""
    if not _ops_authorized():
        return jsonify({"success": False, "error": "Unauthorized"}), 403
    try:
        from backend.services.points_drift_service import scan_all
        limit = min(2000, max(1, int(request.args.get("limit", 500))))
        return jsonify(scan_all(limit=limit)), 200
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@mn2_bp.route("/api/mn2/ops/agent-kill-switch", methods=["GET", "POST"])
def mn2_ops_agent_kill_switch():
    """Read or set agent automation kill switches."""
    if not _ops_authorized():
        return jsonify({"success": False, "error": "Unauthorized"}), 403
    try:
        from backend.services.agent_kill_switch import get_status, set_switch
        if request.method == "GET":
            return jsonify(get_status()), 200
        data = request.get_json(silent=True) or {}
        return jsonify(set_switch(
            global_halt=data.get("global_halt") if "global_halt" in data else None,
            halted_agents=data.get("halted_agents"),
            halted_verbs=data.get("halted_verbs"),
            reason=str(data.get("reason") or ""),
            set_by="ops",
        )), 200
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@mn2_bp.route("/api/mn2/ops/stats", methods=["GET"])
def mn2_ops_stats():
    """Return last N scanner runs and recent RPC call stats (from logs). Requires MN2_SCAN_SECRET or MN2_OPS_SECRET if set."""
    if not _ops_authorized():
        return jsonify({"success": False, "error": "Unauthorized"}), 403
    base = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    log_dir = os.path.join(base, "logs")
    scanner_log = os.path.join(log_dir, "mn2_deposit_scanner.jsonl")
    rpc_log = os.path.join(log_dir, "mn2_rpc.jsonl")
    out = {"scanner_runs": [], "rpc_calls_summary": None}
    if os.path.exists(scanner_log):
        try:
            with open(scanner_log, "r", encoding="utf-8") as f:
                lines = f.readlines()
            last_n = 50
            for line in lines[-last_n:]:
                line = line.strip()
                if not line:
                    continue
                try:
                    out["scanner_runs"].append(json.loads(line))
                except Exception:
                    pass
            out["scanner_runs"].reverse()
        except Exception as e:
            out["scanner_error"] = str(e)
    if os.path.exists(rpc_log):
        try:
            with open(rpc_log, "r", encoding="utf-8") as f:
                lines = f.readlines()
            last_100 = lines[-100:]
            ok_count = sum(1 for L in last_100 if '"ok":true' in L or '"ok": True' in L)
            out["rpc_calls_summary"] = {"last_100_ok": ok_count, "last_100_total": len(last_100)}
        except Exception as e:
            out["rpc_error"] = str(e)
    # Daemon staking health (plan sec.9): is the pool actually minting blocks?
    try:
        from backend.services.mn2_rpc_client import staking_health
        out["staking_health"] = staking_health()
    except Exception as e:
        out["staking_health"] = {"status": "unsupported", "error": str(e)}
    # In-app pool snapshot (independent of daemon RPC)
    try:
        from backend.services import mn2_staking_service as _stk
        out["pool"] = {
            "total_staked_mn2": _stk.total_staked(),
            "dynamic_apr_percent": _stk.dynamic_apr(),
        }
    except Exception:
        out["pool"] = None
    return jsonify({"success": True, **out}), 200


@mn2_bp.route("/api/mn2/scan-deposits", methods=["POST"])
def mn2_scan_deposits():
    """Run the deposit scanner once (e.g. from cron). If MN2_SCAN_SECRET is set, require X-Scanner-Token or ?token=."""
    if not _scan_deposits_authorized():
        return jsonify({"success": False, "error": "Unauthorized"}), 403
    from backend.services.mn2_deposit_scanner import run_scanner
    result = run_scanner()
    status = 200 if result.get("success") else 500
    return jsonify(result), status


# Default max withdrawals per user per 24h when not in config
MN2_WITHDRAWAL_RATE_LIMIT_PER_DAY_DEFAULT = 10


@mn2_bp.route("/api/mn2/withdraw", methods=["POST"])
def mn2_withdraw():
    """
    Withdraw MN2 to an external address. Body: { "address": "...", "amount": 1.5 }.
    Deducts full amount from balance; sends (amount - fee) to address. Returns txid and explorer_tx_url.
    """
    from datetime import datetime, timedelta
    from backend.services.mn2_rpc_client import validateaddress, sendtoaddress
    from backend.services.unified_points_database import unified_points_db

    # Identity for on-chain withdrawals comes from the signed-in session ONLY.
    # A caller-supplied user_id is never trusted, and neither is IP/browser-fingerprint
    # identification: a fingerprint can be guessed or shared, which would let one
    # visitor withdraw another account's MN2. (Security fix 2026-12-13.)
    user_id = resolve_user_id(from_body=False, from_query=False, use_session=True, use_identification=False)
    if not user_id or user_id == "default_user":
        return jsonify({
            "success": False,
            "error": "You must be signed in to withdraw.",
            "code": "auth_required",
        }), 401
    try:
        data = request.get_json() or {}
        address = (data.get("address") or data.get("addr") or "").strip()
        try:
            amount = float(data.get("amount") or 0)
        except (TypeError, ValueError):
            amount = 0
    except Exception:
        return jsonify({"success": False, "error": "Invalid request body"}), 400

    if not address:
        return jsonify({"success": False, "error": "address is required"}), 400
    if amount <= 0:
        return jsonify({"success": False, "error": "amount must be positive"}), 400

    config = _load_mn2_config()
    if config.get("withdrawal_requires_verification"):
        try:
            from backend.services.mn2_verification import is_verified
            if not is_verified(user_id):
                return jsonify({
                    "success": False,
                    "error": "Withdrawal requires account verification. Please complete verification to withdraw.",
                    "code": "verification_required",
                }), 403
        except Exception:
            return jsonify({"success": False, "error": "Verification check failed"}), 500

    # Password gate: if the account has real-money protection on (default) and a password
    # set, require a fresh password-verification token (POST /api/user/security/verify).
    # Stops a hijacked session from withdrawing without re-proving the password.
    try:
        from backend.services.account_security_service import check_real_money_action
        _verify_token = (data.get("verification_token") or data.get("verify_token") or "").strip() or None
        _blocked = check_real_money_action(user_id, _verify_token)
        if _blocked:
            return jsonify({
                "success": False,
                "error": _blocked,
                "code": "password_verification_required",
            }), 403
    except ImportError:
        pass  # security service unavailable -> don't hard-fail withdrawals

    # Address whitelist (config and/or SPORK_121) + TOTP 2FA when enabled for this user.
    try:
        from backend.services.mn2_withdrawal_security import check_whitelist_gate, check_totp_gate
        from backend.services import mn2_spork_service as _spork

        _wl_required = bool(config.get("withdrawal_requires_whitelist")) or _spork.withdraw_whitelist_required()
        if _wl_required:
            wl = check_whitelist_gate(user_id, address, True)
            if not wl.get("allowed"):
                return jsonify({
                    "success": False,
                    "error": wl.get("error"),
                    "code": wl.get("code", "whitelist_required"),
                }), 403
        totp_code = (data.get("totp_code") or data.get("otp") or data.get("two_factor_code") or "").strip()
        totp_gate = check_totp_gate(user_id, totp_code)
        if not totp_gate.get("allowed"):
            return jsonify({
                "success": False,
                "error": totp_gate.get("error"),
                "code": totp_gate.get("code", "totp_required"),
            }), 403
    except ImportError:
        pass

    min_w = float(config.get("min_withdrawal") or 0)
    max_w = float(config.get("max_withdrawal") or 0)
    if min_w > 0 and amount < min_w:
        return jsonify({"success": False, "error": f"Minimum withdrawal is {min_w} MN2"}), 400
    if max_w > 0 and amount > max_w:
        return jsonify({"success": False, "error": f"Maximum withdrawal is {max_w} MN2"}), 400

    fee = float(config.get("withdrawal_fee") or 0.001)
    from backend.services.mn2_onchain_wallet import site_pays_external_withdrawal_fee
    site_pays_fee = site_pays_external_withdrawal_fee(config)
    if site_pays_fee:
        fee = 0.0
    amount_sent = amount - fee
    if amount_sent <= 0:
        return jsonify({"success": False, "error": f"Amount must be greater than withdrawal fee ({fee} MN2)"}), 400

    # Validate address (RPC)
    r = validateaddress(address)
    if r.get("error"):
        return jsonify({"success": False, "error": f"Address check failed: {r['error']}"}), 500
    res = r.get("result")
    is_valid = res is True if isinstance(res, bool) else (isinstance(res, dict) and res.get("isvalid") is True)
    if not is_valid:
        return jsonify({"success": False, "error": "Invalid MN2 address"}), 400

    # New-address cooling-off: a payout address this user has never used is held for
    # `withdrawal_new_address_cooldown_hours` before it can receive funds. Blunts the
    # "hijack session -> instantly drain to attacker address" path. Trusted (reused)
    # addresses pass immediately. Fail-open if the guard errors.
    cooldown_hours = float(config.get("withdrawal_new_address_cooldown_hours") or 0)
    if cooldown_hours > 0:
        try:
            from backend.services.mn2_withdrawal_guard import check_address
            gate = check_address(user_id, address, cooldown_hours)
            if not gate.get("allowed"):
                hrs = gate.get("seconds_remaining", 0) / 3600.0
                return jsonify({
                    "success": False,
                    "error": (f"This is a new withdrawal address. For your security it can be used "
                              f"after a {cooldown_hours:g}h review window (~{hrs:.1f}h remaining)."),
                    "code": "address_cooldown",
                    "seconds_remaining": gate.get("seconds_remaining"),
                    "first_seen": gate.get("first_seen"),
                }), 403
        except ImportError:
            pass

    # Rate limit: N withdrawals per 24h per user (Phase 9: configurable)
    since = (datetime.utcnow() - timedelta(hours=24)).isoformat() + "Z"
    max_per_day = int(config.get("max_withdrawal_per_day") or 0) or MN2_WITHDRAWAL_RATE_LIMIT_PER_DAY_DEFAULT
    if count_withdrawals_since(user_id, since) >= max_per_day:
        return jsonify({
            "success": False,
            "error": f"Withdrawal rate limit exceeded (max {max_per_day} per 24h)",
        }), 429
    max_amount_per_day = float(config.get("max_withdrawal_amount_per_day") or 0)
    if max_amount_per_day > 0:
        already_withdrawn = sum_withdrawals_since(user_id, since)
        if already_withdrawn + amount > max_amount_per_day:
            return jsonify({
                "success": False,
                "error": f"Daily withdrawal cap exceeded (max {max_amount_per_day} MN2 per 24h, already {already_withdrawn:.4f})",
            }), 429

    # Balance check
    bal = get_balance(user_id)
    if not bal.get("success"):
        return jsonify({"success": False, "error": bal.get("error", "Could not get balance")}), 500
    if (bal.get("mn2_balance") or 0) < amount:
        return jsonify({"success": False, "error": "Insufficient balance"}), 400

    # Risk-based step-up (anomaly detection): score this withdrawal (velocity, large amount,
    # new address, fraction of balance). Elevated/high risk re-imposes a password challenge
    # even if the user turned real-money protection off; high risk on a password-less account
    # is blocked with advice to set a password. Fail-open if the service errors.
    try:
        from backend.services.mn2_withdrawal_risk import assess as _risk_assess
        risk = _risk_assess(user_id, address, amount, bal.get("mn2_balance") or 0, config)
    except Exception:
        risk = {"require_step_up": False}
    if risk.get("require_step_up"):
        try:
            from backend.services.account_security_service import has_password, verify_action_token
            _token = (data.get("verification_token") or data.get("verify_token") or "").strip() or None
            if has_password(user_id):
                if not verify_action_token(user_id, _token):
                    return jsonify({
                        "success": False,
                        "error": ("This withdrawal looks unusual (" + ", ".join(risk.get("reasons") or []) +
                                  "). For your security, re-verify your password to continue."),
                        "code": "step_up_required",
                        "risk_level": risk.get("level"),
                        "risk_reasons": risk.get("reasons"),
                    }), 403
            elif risk.get("hard_block_if_no_password"):
                return jsonify({
                    "success": False,
                    "error": ("This withdrawal was flagged as high-risk (" + ", ".join(risk.get("reasons") or []) +
                              "). Set a password on your profile to authorize it."),
                    "code": "risk_blocked",
                    "risk_level": risk.get("level"),
                    "risk_reasons": risk.get("reasons"),
                }), 403
        except ImportError:
            pass

    # Float gate for large withdrawals
    try:
        from backend.services.mn2_float_gate import assess as float_assess
        fg = float_assess(amount)
        if not fg.get("allowed") and fg.get("code") in (
            "float_insufficient",
            "external_coverage_insufficient",
            "float_oracle_unavailable",
        ):
            return jsonify({
                "success": False,
                "error": "Hot wallet float is below safety threshold for this withdrawal. Try again later or contact support.",
                "code": fg.get("code") or "float_insufficient",
                "float_gate": fg,
            }), 503
    except ImportError:
        pass

    # Hold gate via unified hold registry (on-ramp, P2P, pending commits).
    try:
        from backend.services.mn2_hold_registry import assert_withdrawable
        hold_gate = assert_withdrawable(user_id, amount)
        if not hold_gate.get("allowed"):
            return jsonify({
                "success": False,
                "error": hold_gate.get("error"),
                "code": hold_gate.get("code", "hold_blocked"),
                "held_mn2": hold_gate.get("held_mn2"),
                "withdrawable_mn2": hold_gate.get("withdrawable_mn2"),
                "holds": hold_gate.get("holds"),
            }), 400
    except ImportError:
        pass

    # Reserve balance before RPC send (two-phase commit).
    commit_id = None
    try:
        from backend.services.mn2_balance_commit import begin_withdrawal, finalize_withdrawal, abort as abort_commit
        reserve = begin_withdrawal(
            user_id, amount, metadata={"address": address, "fee": fee, "amount_sent": amount_sent},
        )
        if not reserve.get("success"):
            return jsonify({"success": False, "error": reserve.get("error", "Could not reserve balance")}), 400
        commit_id = reserve.get("commit_id")
    except ImportError:
        if (bal.get("mn2_balance") or 0) < amount:
            return jsonify({"success": False, "error": "Insufficient balance"}), 400

    import time
    t0 = time.perf_counter()
    if site_pays_fee:
        from backend.services.mn2_onchain_wallet import send_from_user_site_pays_fee
        sent = send_from_user_site_pays_fee(user_id, address, amount_sent, kind="external_withdrawal")
        send_r = {
            "result": sent.get("txid"),
            "error": None if sent.get("success") else (sent.get("error") or sent.get("code")),
        }
    else:
        send_r = sendtoaddress(address, amount_sent)
    duration_ms = round((time.perf_counter() - t0) * 1000, 2)
    if send_r.get("error"):
        if commit_id:
            try:
                from backend.services.mn2_balance_commit import abort as abort_commit
                abort_commit(commit_id, reason=send_r.get("error", "send failed"))
            except Exception:
                pass
        return jsonify({"success": False, "error": send_r.get("error", "Send failed")}), 500
    txid = send_r.get("result")
    if not txid or not isinstance(txid, str):
        if commit_id:
            try:
                from backend.services.mn2_balance_commit import abort as abort_commit
                abort_commit(commit_id, reason="missing txid")
            except Exception:
                pass
        return jsonify({"success": False, "error": "RPC did not return txid"}), 500

    if commit_id:
        try:
            from backend.services.mn2_balance_commit import finalize_withdrawal
            fin = finalize_withdrawal(
                commit_id,
                txid=txid.strip(),
                address=address,
                fee=fee,
                amount_sent=amount_sent,
                extra_metadata={"withdrawal_duration_ms": duration_ms},
            )
            if not fin.get("success"):
                _log.error("Withdraw finalize failed after RPC send: %s", fin)
        except ImportError:
            commit_id = None

    if not commit_id:
        unified_points_db.add_points(
            user_id,
            "mn2_balance",
            -amount,
            source="mn2_withdrawal",
            metadata={"txid": txid, "address": address, "fee": fee, "amount_sent": amount_sent},
        )
        append_entry(
            user_id=user_id,
            entry_type="withdrawal",
            amount=amount,
            txid=txid.strip(),
            address=address,
            metadata={"fee": fee, "amount_sent": amount_sent, "withdrawal_duration_ms": duration_ms},
        )
    try:
        from backend.services.mn2_withdrawal_guard import record_success
        record_success(user_id, address)
    except Exception:
        pass

    return jsonify({
        "success": True,
        "txid": txid.strip(),
        "explorer_tx_url": _explorer_tx_url(txid),
        "amount_sent": amount_sent,
        "fee": fee,
    }), 200


@mn2_bp.route("/api/mn2/withdraw/security", methods=["GET"])
def mn2_withdraw_security_status():
    """GET — whitelist + TOTP status for the signed-in user."""
    user_id = resolve_user_id(from_body=False, from_query=False, use_session=True, use_identification=True)
    if not user_id or user_id == "default_user":
        return jsonify({"success": False, "error": "auth_required", "code": "auth_required"}), 401
    try:
        from backend.services.mn2_withdrawal_security import get_security_status
        cfg = _load_mn2_config()
        status = get_security_status(user_id)
        status["withdrawal_requires_whitelist"] = bool(cfg.get("withdrawal_requires_whitelist"))
        status["withdrawal_new_address_cooldown_hours"] = float(cfg.get("withdrawal_new_address_cooldown_hours") or 0)
        return jsonify(status), 200
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@mn2_bp.route("/api/mn2/withdraw/whitelist", methods=["POST"])
def mn2_withdraw_whitelist_mutate():
    """POST { action: add|remove, address } — manage withdrawal address whitelist."""
    user_id = resolve_user_id(from_body=True, from_query=False, use_session=True, use_identification=True)
    if not user_id or user_id == "default_user":
        return jsonify({"success": False, "error": "auth_required"}), 401
    data = request.get_json(silent=True) or {}
    action = (data.get("action") or "add").strip().lower()
    address = (data.get("address") or "").strip()
    try:
        from backend.services.mn2_withdrawal_security import add_whitelist_address, remove_whitelist_address
        if action == "remove":
            result = remove_whitelist_address(user_id, address)
        else:
            result = add_whitelist_address(user_id, address)
        return jsonify(result), 200 if result.get("success") else 400
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@mn2_bp.route("/api/mn2/withdraw/2fa/setup", methods=["POST"])
def mn2_withdraw_2fa_setup():
    user_id = resolve_user_id(from_body=False, from_query=False, use_session=True, use_identification=True)
    if not user_id or user_id == "default_user":
        return jsonify({"success": False, "error": "auth_required"}), 401
    try:
        from backend.services.mn2_withdrawal_security import setup_totp
        return jsonify(setup_totp(user_id)), 200
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@mn2_bp.route("/api/mn2/withdraw/2fa/enable", methods=["POST"])
def mn2_withdraw_2fa_enable():
    user_id = resolve_user_id(from_body=True, from_query=False, use_session=True, use_identification=True)
    if not user_id or user_id == "default_user":
        return jsonify({"success": False, "error": "auth_required"}), 401
    data = request.get_json(silent=True) or {}
    code = (data.get("code") or data.get("totp_code") or "").strip()
    try:
        from backend.services.mn2_withdrawal_security import enable_totp
        result = enable_totp(user_id, code)
        return jsonify(result), 200 if result.get("success") else 400
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@mn2_bp.route("/api/mn2/withdraw/2fa/disable", methods=["POST"])
def mn2_withdraw_2fa_disable():
    user_id = resolve_user_id(from_body=True, from_query=False, use_session=True, use_identification=True)
    if not user_id or user_id == "default_user":
        return jsonify({"success": False, "error": "auth_required"}), 401
    data = request.get_json(silent=True) or {}
    code = (data.get("code") or data.get("totp_code") or "").strip() or None
    try:
        from backend.services.mn2_withdrawal_security import disable_totp
        result = disable_totp(user_id, code)
        return jsonify(result), 200 if result.get("success") else 400
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


# --- Train A core rail (v1.4.0.0 draft) ---


@mn2_bp.route("/api/mn2/train-a", methods=["GET"])
def mn2_train_a_manifest():
    from backend.services import wallet_train_a_service as train_a

    return jsonify(train_a.train_a_manifest())


@mn2_bp.route("/api/mn2/train-a/version", methods=["GET"])
def mn2_train_a_version():
    from backend.services import wallet_train_a_service as train_a

    return jsonify(train_a.train_a_version())


@mn2_bp.route("/api/mn2/train-a/run", methods=["GET", "POST"])
def mn2_train_a_run():
    from backend.services import wallet_train_a_service as train_a

    uid = resolve_user_id(
        from_body=request.method == "POST",
        from_query=True,
        use_session=True,
        use_identification=True,
    ) or "proto_user"
    return jsonify(train_a.run_train_a(user_id=uid))


@mn2_bp.route("/api/mn2/train-a/acceptance", methods=["GET", "POST"])
def mn2_train_a_acceptance():
    from backend.services import wallet_train_a_service as train_a

    uid = resolve_user_id(
        from_body=request.method == "POST",
        from_query=True,
        use_session=True,
        use_identification=True,
    ) or "proto_user"
    return jsonify(train_a.train_a_acceptance(user_id=uid))


@mn2_bp.route("/api/mn2/train-a/<deliverable_id>", methods=["GET", "POST"])
def mn2_train_a_one(deliverable_id: str):
    from backend.services import wallet_train_a_service as train_a

    data = request.get_json(silent=True) or {} if request.method == "POST" else {}
    uid = resolve_user_id(
        from_body=request.method == "POST",
        from_query=True,
        use_session=True,
        use_identification=True,
    ) or "proto_user"
    return jsonify(
        train_a.run_deliverable(
            deliverable_id,
            user_id=uid,
            conf_target=int(data.get("conf_target") or request.args.get("conf_target") or 6),
            limit=int(data.get("limit") or request.args.get("limit") or 20),
        )
    )


# --- Train B tools & debuggers (v1.5.0.0 draft slice) ---


@mn2_bp.route("/api/mn2/train-b", methods=["GET"])
def mn2_train_b_manifest():
    from backend.services import wallet_train_b_service as train_b

    return jsonify(train_b.train_b_manifest())


@mn2_bp.route("/api/mn2/train-b/version", methods=["GET"])
def mn2_train_b_version():
    from backend.services import wallet_train_b_service as train_b

    return jsonify(train_b.train_b_version())


@mn2_bp.route("/api/mn2/train-b/run", methods=["GET", "POST"])
def mn2_train_b_run():
    from backend.services import wallet_train_b_service as train_b

    return jsonify(train_b.run_train_b())


@mn2_bp.route("/api/mn2/train-b/acceptance", methods=["GET", "POST"])
def mn2_train_b_acceptance():
    from backend.services import wallet_train_b_service as train_b

    return jsonify(train_b.train_b_acceptance())


@mn2_bp.route("/api/mn2/train-b/<deliverable_id>", methods=["GET", "POST"])
def mn2_train_b_one(deliverable_id: str):
    from backend.services import wallet_train_b_service as train_b

    return jsonify(train_b.run_deliverable(deliverable_id))


# --- Train C trackers & scanners (v1.5.0.0 draft finish) ---


@mn2_bp.route("/api/mn2/train-c", methods=["GET"])
def mn2_train_c_manifest():
    from backend.services import wallet_train_c_service as train_c

    return jsonify(train_c.train_c_manifest())


@mn2_bp.route("/api/mn2/train-c/version", methods=["GET"])
def mn2_train_c_version():
    from backend.services import wallet_train_c_service as train_c

    return jsonify(train_c.train_c_version())


@mn2_bp.route("/api/mn2/train-c/run", methods=["GET", "POST"])
def mn2_train_c_run():
    from backend.services import wallet_train_c_service as train_c

    uid = resolve_user_id(
        from_body=request.method == "POST",
        from_query=True,
        use_session=True,
        use_identification=True,
    ) or "proto_user"
    return jsonify(train_c.run_train_c(user_id=uid))


@mn2_bp.route("/api/mn2/train-c/acceptance", methods=["GET", "POST"])
def mn2_train_c_acceptance():
    from backend.services import wallet_train_c_service as train_c

    uid = resolve_user_id(
        from_body=request.method == "POST",
        from_query=True,
        use_session=True,
        use_identification=True,
    ) or "proto_user"
    return jsonify(train_c.train_c_acceptance(user_id=uid))


@mn2_bp.route("/api/mn2/train-c/<deliverable_id>", methods=["GET", "POST"])
def mn2_train_c_one(deliverable_id: str):
    from backend.services import wallet_train_c_service as train_c

    data = request.get_json(silent=True) or {} if request.method == "POST" else {}
    uid = resolve_user_id(
        from_body=request.method == "POST",
        from_query=True,
        use_session=True,
        use_identification=True,
    ) or "proto_user"
    return jsonify(
        train_c.run_deliverable(
            deliverable_id,
            user_id=uid,
            limit=int(data.get("limit") or request.args.get("limit") or 20),
        )
    )


# --- Train D monitors & navigation (v1.6.0.0 draft) ---


@mn2_bp.route("/api/mn2/train-d", methods=["GET"])
def mn2_train_d_manifest():
    from backend.services import wallet_train_d_service as train_d

    return jsonify(train_d.train_d_manifest())


@mn2_bp.route("/api/mn2/train-d/version", methods=["GET"])
def mn2_train_d_version():
    from backend.services import wallet_train_d_service as train_d

    return jsonify(train_d.train_d_version())


@mn2_bp.route("/api/mn2/train-d/run", methods=["GET", "POST"])
def mn2_train_d_run():
    from backend.services import wallet_train_d_service as train_d

    uid = resolve_user_id(
        from_body=request.method == "POST",
        from_query=True,
        use_session=True,
        use_identification=True,
    ) or "proto_user"
    return jsonify(train_d.run_train_d(user_id=uid))


@mn2_bp.route("/api/mn2/train-d/acceptance", methods=["GET", "POST"])
def mn2_train_d_acceptance():
    from backend.services import wallet_train_d_service as train_d

    uid = resolve_user_id(
        from_body=request.method == "POST",
        from_query=True,
        use_session=True,
        use_identification=True,
    ) or "proto_user"
    return jsonify(train_d.train_d_acceptance(user_id=uid))


@mn2_bp.route("/api/mn2/train-d/<deliverable_id>", methods=["GET", "POST"])
def mn2_train_d_one(deliverable_id: str):
    from backend.services import wallet_train_d_service as train_d

    data = request.get_json(silent=True) or {} if request.method == "POST" else {}
    uid = resolve_user_id(
        from_body=request.method == "POST",
        from_query=True,
        use_session=True,
        use_identification=True,
    ) or "proto_user"
    return jsonify(
        train_d.run_deliverable(
            deliverable_id,
            user_id=uid,
            conf_target=int(data.get("conf_target") or request.args.get("conf_target") or 6),
            step=str(data.get("step") or request.args.get("step") or "status"),
        )
    )


# --- Train E advanced intelligence (v1.6.6.0 giga draft) ---


@mn2_bp.route("/api/mn2/train-e", methods=["GET"])
def mn2_train_e_manifest():
    from backend.services import wallet_train_e_service as train_e

    return jsonify(train_e.train_e_manifest())


@mn2_bp.route("/api/mn2/train-e/version", methods=["GET"])
def mn2_train_e_version():
    from backend.services import wallet_train_e_service as train_e

    return jsonify(train_e.train_e_version())


@mn2_bp.route("/api/mn2/train-e/run", methods=["GET", "POST"])
def mn2_train_e_run():
    from backend.services import wallet_train_e_service as train_e

    uid = resolve_user_id(
        from_body=request.method == "POST",
        from_query=True,
        use_session=True,
        use_identification=True,
    ) or "proto_user"
    return jsonify(train_e.run_train_e(user_id=uid))


@mn2_bp.route("/api/mn2/train-e/acceptance", methods=["GET", "POST"])
def mn2_train_e_acceptance():
    from backend.services import wallet_train_e_service as train_e

    uid = resolve_user_id(
        from_body=request.method == "POST",
        from_query=True,
        use_session=True,
        use_identification=True,
    ) or "proto_user"
    return jsonify(train_e.train_e_acceptance(user_id=uid))


@mn2_bp.route("/api/mn2/train-e/<deliverable_id>", methods=["GET", "POST"])
def mn2_train_e_one(deliverable_id: str):
    from backend.services import wallet_train_e_service as train_e

    data = request.get_json(silent=True) or {} if request.method == "POST" else {}
    uid = resolve_user_id(
        from_body=request.method == "POST",
        from_query=True,
        use_session=True,
        use_identification=True,
    ) or "proto_user"
    return jsonify(
        train_e.run_deliverable(
            deliverable_id,
            user_id=uid,
            conf_target=int(data.get("conf_target") or request.args.get("conf_target") or 6),
            step=str(data.get("step") or request.args.get("step") or "status"),
            amount=float(data.get("amount") or request.args.get("amount") or 0),
            balance=float(data.get("balance") or request.args.get("balance") or 0),
            address=str(data.get("address") or request.args.get("address") or ""),
            dry_run=str(data.get("dry_run", request.args.get("dry_run", "1"))).lower()
            not in ("0", "false", "no"),
            append_heartbeat=str(
                data.get("append_heartbeat", request.args.get("append_heartbeat", ""))
            ).lower()
            in ("1", "true", "yes"),
        )
    )
