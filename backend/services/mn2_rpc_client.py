"""
MasterNoder2 (MN2) JSON-RPC client for deposit/withdraw and chain queries.
Bitcoin-style HTTP JSON-RPC. Credentials from env:
  MN2_RPC_URL      - e.g. http://127.0.0.1:9332 (mainnet) or :19332 (testnet)
  MN2_RPC_USER     - must match the wallet node's rpcuser (required if wallet requires auth)
  MN2_RPC_PASSWORD - must match the wallet node's rpcpassword
If you get HTTP 401: set MN2_RPC_USER and MN2_RPC_PASSWORD in the app environment (e.g. systemd/uwsgi) to the same values as in the MN2 wallet config.
Optional: MN2_PROFILE_LOG=1 to log each call to logs/mn2_rpc.jsonl.
Optional: MN2_RPC_MAX_RETRIES (default 2) — connection attempts before giving up.
Optional: MN2_RPC_TIMEOUT (default 15, max 15) — per-attempt socket timeout in seconds.
"""
import os
import json
import time
import base64
import re
import threading
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional, Tuple

try:
    import requests
    from requests.adapters import HTTPAdapter
    from urllib3.util.retry import Retry
except ImportError:
    requests = None
    HTTPAdapter = None  # type: ignore[misc, assignment]
    Retry = None  # type: ignore[misc, assignment]

_SESSION: Optional["requests.Session"] = None
_DOTENV_LOADED = False

# Default ports: mainnet 9332, testnet 19332 (common convention; confirm in MasterNoder2 repo)
_DEFAULT_URL_MAINNET = "http://127.0.0.1:17645"
_DEFAULT_URL_TESTNET = "http://127.0.0.1:19332"


def _ensure_dotenv_loaded() -> None:
    """CLI/cron scripts often run without systemd EnvironmentFile — load repo .env once."""
    global _DOTENV_LOADED
    if _DOTENV_LOADED:
        return
    _DOTENV_LOADED = True
    try:
        from scripts.daemon_env import load_dotenv
        load_dotenv()
    except Exception:
        pass


def _rpc_url() -> str:
    """Resolve the wallet RPC URL.

    Returns an empty string when unset so callers fail fast with
    ``rpc_unconfigured`` instead of hanging on a guessed mainnet endpoint.
    Explicit ``MN2_RPC_URL`` / failover / ``MN2_ALLOW_DEFAULT_RPC_URL=1`` still
    enable a concrete URL (defaults are opt-in only).
    """
    _ensure_dotenv_loaded()
    try:
        from backend.services.mn2_rpc_failover import resolve_active_endpoint
        ep = resolve_active_endpoint()
        if ep and ep.get("url"):
            return str(ep["url"]).strip()
    except Exception:
        pass
    url = (os.environ.get("MN2_RPC_URL") or "").strip()
    if url:
        return url
    allow_default = (os.environ.get("MN2_ALLOW_DEFAULT_RPC_URL") or "").strip().lower() in (
        "1", "true", "yes", "on",
    )
    if not allow_default:
        return ""
    network = (os.environ.get("MN2_NETWORK") or "").strip().lower()
    return _DEFAULT_URL_TESTNET if network == "testnet" else _DEFAULT_URL_MAINNET


def _rpc_auth() -> tuple:
    try:
        from backend.services.mn2_rpc_failover import resolve_active_endpoint
        ep = resolve_active_endpoint()
        if ep:
            return (ep.get("user") or "").strip(), (ep.get("password") or "").strip()
    except Exception:
        pass
    return (
        (os.environ.get("MN2_RPC_USER") or "").strip(),
        (os.environ.get("MN2_RPC_PASSWORD") or "").strip(),
    )


def _rpc_max_retries(default: int = 2) -> int:
    try:
        retries = int((os.environ.get("MN2_RPC_MAX_RETRIES") or str(default)).strip() or default)
    except (TypeError, ValueError):
        retries = default
    return max(0, min(retries, 10))


def _rpc_timeout(default: float = 15.0, *, cap: float = 15.0) -> float:
    try:
        timeout_sec = float((os.environ.get("MN2_RPC_TIMEOUT") or str(default)).strip() or default)
    except (TypeError, ValueError):
        timeout_sec = default
    return max(1.0, min(timeout_sec, cap))


def _resolve_timeout(timeout_sec: Optional[float]) -> float:
    cap = _rpc_timeout()
    if timeout_sec is None:
        return cap
    return max(1.0, min(float(timeout_sec), cap))


_CAUSED_BY_RE = re.compile(r"Caused by \((.+)\)\s*$", re.DOTALL)
_NEW_CONN_RE = re.compile(r"NewConnectionError\(['\"](.+?)['\"]\)", re.DOTALL)


def _normalize_connection_error(err: Any) -> str:
    """Surface the underlying connection error instead of urllib3 retry wrapper text."""
    msg = str(err).strip()
    if "max retries exceeded" in msg.lower():
        match = _CAUSED_BY_RE.search(msg)
        if match:
            msg = match.group(1).strip()
    inner = _NEW_CONN_RE.search(msg)
    if inner:
        msg = inner.group(1).strip()
    elif "failed to establish" in msg.lower():
        idx = msg.lower().index("failed to establish")
        msg = msg[idx:].rstrip(")'\" ")
    return msg.rstrip(")'\" ")


def _get_requests_session() -> "requests.Session":
    global _SESSION
    if _SESSION is not None:
        return _SESSION
    if requests is None or HTTPAdapter is None or Retry is None:
        raise RuntimeError("requests is required for MN2 RPC")
    max_retries = _rpc_max_retries()
    retry = Retry(
        total=max_retries,
        connect=max_retries,
        read=0,
        redirect=0,
        status=0,
        backoff_factor=0.1,
        allowed_methods=frozenset(["POST"]),
        raise_on_status=False,
    )
    sess = requests.Session()
    adapter = HTTPAdapter(max_retries=retry)
    sess.mount("http://", adapter)
    sess.mount("https://", adapter)
    _SESSION = sess
    return _SESSION


def _parse_rpc_response(status_code: int, body: str) -> Tuple[Optional[Any], Optional[str]]:
    if status_code != 200:
        raw = f"HTTP {status_code}: {body[:200]}" if body else f"HTTP {status_code}"
        if status_code == 401:
            raw = "Wallet RPC authentication failed. Set MN2_RPC_USER and MN2_RPC_PASSWORD to match the wallet node."
        elif status_code == 403:
            raw = "Wallet RPC access forbidden. Check MN2_RPC_USER and MN2_RPC_PASSWORD."
        return None, raw
    try:
        data = json.loads(body) if body else {}
    except json.JSONDecodeError as exc:
        return None, f"invalid_json: {exc}"
    err = data.get("error")
    if err:
        msg = err if isinstance(err, str) else (err.get("message") or str(err))
        return None, msg
    return data.get("result"), None


def _post_json_rpc(
    url: str,
    payload: Dict[str, Any],
    *,
    user: str = "",
    password: str = "",
    timeout_sec: float = 30.0,
) -> Tuple[int, str]:
    """POST JSON-RPC; returns (status_code, response_body_text)."""
    if requests is not None:
        try:
            r = _get_requests_session().post(
                url,
                json=payload,
                auth=(user, password) if user or password else None,
                headers={"Content-Type": "application/json"},
                timeout=timeout_sec,
            )
            return r.status_code, r.text or ""
        except requests.exceptions.RequestException as exc:
            return 0, _normalize_connection_error(exc)

    body = json.dumps(payload).encode("utf-8")
    headers = {"Content-Type": "application/json", "Connection": "close"}
    if user or password:
        cred = base64.b64encode(f"{user}:{password}".encode()).decode("ascii")
        headers["Authorization"] = f"Basic {cred}"
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            return resp.status, resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", errors="replace")
    except Exception as exc:
        return 0, _normalize_connection_error(exc)


def probe_endpoint(
    url: str,
    user: str = "",
    password: str = "",
    timeout_sec: Optional[float] = None,
) -> Dict[str, Any]:
    """Health probe for an arbitrary RPC endpoint (failover checks)."""
    if timeout_sec is None:
        try:
            timeout_sec = float((os.environ.get("MN2_RPC_HEALTH_TIMEOUT") or "5").strip() or 5)
        except (TypeError, ValueError):
            timeout_sec = 5.0
    timeout_sec = max(1.0, min(timeout_sec, 25.0))
    t0 = time.perf_counter()
    payload = {"jsonrpc": "1.0", "id": "probe", "method": "getblockcount", "params": []}
    out: Dict[str, Any] = {"status": "unknown", "block_height": None, "latency_ms": None, "error": None, "url": url}
    try:
        status, body = _post_json_rpc(
            url, payload, user=user, password=password, timeout_sec=timeout_sec,
        )
        out["latency_ms"] = round((time.perf_counter() - t0) * 1000, 2)
        if status != 200:
            out["status"] = "auth_failed" if status in (401, 403) else "unreachable"
            out["error"] = f"HTTP {status}"
            return out
        result, err = _parse_rpc_response(status, body)
        if err:
            out["status"] = "unreachable"
            out["error"] = err
            return out
        out["block_height"] = int(result)
        out["status"] = "healthy"
        return out
    except Exception as e:
        out["latency_ms"] = round((time.perf_counter() - t0) * 1000, 2)
        out["status"] = "unreachable"
        out["error"] = str(e)
        return out


def _profile_log_enabled() -> bool:
    return (os.environ.get("MN2_PROFILE_LOG") or "").strip() in ("1", "true", "yes")


def _write_profile_log(method: str, duration_ms: float, ok: bool, error: Optional[str] = None) -> None:
    if not _profile_log_enabled():
        return
    try:
        base = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        log_dir = os.path.join(base, "logs")
        os.makedirs(log_dir, exist_ok=True)
        log_file = os.path.join(log_dir, "mn2_rpc.jsonl")
        line = json.dumps({
            "method": method,
            "duration_ms": round(duration_ms, 2),
            "ok": ok,
            "error": error,
        }) + "\n"
        with open(log_file, "a", encoding="utf-8") as f:
            f.write(line)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Daemon warmup guard
#
# masternoder2d (v1.3.1.0-61caddb-dirty) starts its RPC HTTP server before the
# chain is loaded: getblockcount answers -1, getinfo says "Blockchain information
# not yet available", and several chain/wallet RPC handlers dereference a null
# chain-tip pointer and SEGV the whole daemon (bitcoin-httpworker thread). A
# restart then re-enters that window while this client keeps polling, so the
# daemon crash-loops. Until the daemon is rebuilt, every call except the
# getblockcount readiness probe is held back until getblockcount returns an
# integer >= 0.
#
# Env: MN2_RPC_WARMUP_GUARD=0 disables the guard; MN2_RPC_READY_TTL (default 15 s,
# 2-120) caches "ready"; MN2_RPC_NOT_READY_BACKOFF (default 3 s, 1-60) caches
# "not ready" so waiting callers do not hammer a starting daemon.
# ---------------------------------------------------------------------------
_WARMUP_EXEMPT_METHODS = frozenset(("getblockcount",))
DAEMON_STARTING_ERROR = "daemon_starting"
_READY_LOCK = threading.Lock()
_READY_UNTIL = 0.0       # time.monotonic() until which "ready" is trusted
_NOT_READY_UNTIL = 0.0   # time.monotonic() until which "not ready" is trusted
_NOT_READY_REASON = ""


def _warmup_guard_enabled() -> bool:
    return (os.environ.get("MN2_RPC_WARMUP_GUARD") or "1").strip().lower() not in ("0", "false", "no", "off")


def _env_seconds(name: str, default: float, lo: float, hi: float) -> float:
    try:
        v = float((os.environ.get(name) or str(default)).strip() or default)
    except (TypeError, ValueError):
        v = default
    return max(lo, min(v, hi))


def reset_daemon_readiness() -> None:
    """Forget cached readiness (next guarded call probes again). Used by tests."""
    global _READY_UNTIL, _NOT_READY_UNTIL, _NOT_READY_REASON
    with _READY_LOCK:
        _READY_UNTIL = 0.0
        _NOT_READY_UNTIL = 0.0
        _NOT_READY_REASON = ""


def _mark_daemon_not_ready() -> None:
    """Drop the cached ready state (connection error / reset): the next guarded call re-probes."""
    global _READY_UNTIL
    _READY_UNTIL = 0.0


def _mark_daemon_ready() -> None:
    global _READY_UNTIL, _NOT_READY_UNTIL
    _READY_UNTIL = time.monotonic() + _env_seconds("MN2_RPC_READY_TTL", 15.0, 2.0, 120.0)
    _NOT_READY_UNTIL = 0.0


def _is_chain_height(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _note_blockcount(result: Any) -> None:
    """A real getblockcount result is itself a readiness probe: keep the cache honest."""
    if _is_chain_height(result):
        _mark_daemon_ready()
    else:
        _mark_daemon_not_ready()


def _daemon_not_ready_error(url: str, user: str, password: str) -> Optional[str]:
    """None when the daemon may be called; otherwise a clean 'daemon_starting: ...' error string."""
    if not _warmup_guard_enabled():
        return None
    now = time.monotonic()
    if now < _READY_UNTIL:
        return None
    if now < _NOT_READY_UNTIL:
        return _NOT_READY_REASON
    with _READY_LOCK:  # one probe at a time; waiters reuse its verdict
        now = time.monotonic()
        if now < _READY_UNTIL:
            return None
        if now < _NOT_READY_UNTIL:
            return _NOT_READY_REASON
        payload = {"jsonrpc": "1.0", "id": "mn2-ready", "method": "getblockcount", "params": []}
        status, body = _post_json_rpc(
            url, payload, user=user, password=password,
            timeout_sec=_env_seconds("MN2_RPC_READY_PROBE_TIMEOUT", 5.0, 1.0, 15.0),
        )
        reason = ""
        if status in (401, 403):
            # Daemon is up and rejecting credentials before any handler runs: let the real call report it.
            return None
        if status == 0:
            reason = "connection error: " + _normalize_connection_error(body)
        elif status != 200:
            reason = "not accepting calls yet (HTTP %s)" % status
            low = (body or "").lower()
            if "-28" in low or "loading" in low or "warm" in low:
                reason = "loading (%s)" % (body or "").strip()[:80]
        else:
            result, err = _parse_rpc_response(status, body)
            if err:
                reason = str(err)[:100]
            elif not _is_chain_height(result):
                reason = "chain not loaded yet (getblockcount=%r)" % (result,)
        if not reason:
            _mark_daemon_ready()
            return None
        _set_not_ready(reason)
        return _NOT_READY_REASON


def _set_not_ready(reason: str) -> None:
    global _READY_UNTIL, _NOT_READY_UNTIL, _NOT_READY_REASON
    _READY_UNTIL = 0.0
    _NOT_READY_REASON = "%s: MN2 daemon is not ready (%s)" % (DAEMON_STARTING_ERROR, reason)
    _NOT_READY_UNTIL = time.monotonic() + _env_seconds("MN2_RPC_NOT_READY_BACKOFF", 3.0, 1.0, 60.0)


def _call(
    method: str,
    params: Optional[List[Any]] = None,
    *,
    timeout_sec: Optional[float] = None,
) -> Dict[str, Any]:
    """
    Send a single JSON-RPC request. Returns {"result": ...} on success or {"error": "...", "result": None}.
    """
    url = _rpc_url()
    if not url:
        return {
            "error": "rpc_unconfigured: set MN2_RPC_URL to your MasterNoder2 wallet node",
            "result": None,
            "code": "rpc_unconfigured",
        }
    user, password = _rpc_auth()
    params = params if params is not None else []
    timeout = _resolve_timeout(timeout_sec)
    payload = {"jsonrpc": "1.0", "id": "mn2", "method": method, "params": params}
    if method not in _WARMUP_EXEMPT_METHODS:
        not_ready = _daemon_not_ready_error(url, user, password)
        if not_ready:
            return {"error": not_ready, "result": None, "daemon_starting": True}
    t0 = time.perf_counter()
    try:
        status, body = _post_json_rpc(
            url, payload, user=user, password=password, timeout_sec=timeout,
        )
        duration_ms = (time.perf_counter() - t0) * 1000
        if _profile_log_enabled():
            _write_profile_log(method, duration_ms, status == 200)
        if status == 0:
            err = _normalize_connection_error(body)
            _mark_daemon_not_ready()
            if _profile_log_enabled():
                _write_profile_log(method, duration_ms, False, err)
            return {"error": err, "result": None}
        result, err = _parse_rpc_response(status, body)
        if err:
            return {"error": err, "result": None}
        if method == "getblockcount":
            _note_blockcount(result)
        return {"result": result, "error": None}
    except Exception as e:
        duration_ms = (time.perf_counter() - t0) * 1000
        err = _normalize_connection_error(e)
        _mark_daemon_not_ready()
        if _profile_log_enabled():
            _write_profile_log(method, duration_ms, False, err)
        return {"error": err, "result": None}


def getblockcount(timeout_sec: Optional[float] = None) -> Dict[str, Any]:
    """Current block height. Use for health check and sync status."""
    if timeout_sec is not None:
        return _call("getblockcount", timeout_sec=timeout_sec)
    return _call("getblockcount")


def getbalance() -> Dict[str, Any]:
    """Wallet total balance (all addresses in the daemon wallet)."""
    return _call("getbalance")


def listunspent(minconf: int = 1, maxconf: int = 9999999, *, timeout_sec: Optional[float] = None) -> Dict[str, Any]:
    """List spendable wallet UTXOs. Used to find 10k MN2 masternode collateral outputs."""
    if timeout_sec is None:
        try:
            timeout_sec = float((os.environ.get("MN2_RPC_LISTUNSPENT_TIMEOUT") or "120").strip() or 120)
        except (TypeError, ValueError):
            timeout_sec = 120.0
    return _call("listunspent", [int(minconf), int(maxconf)], timeout_sec=timeout_sec)


def getnewaddress(*, timeout_sec: Optional[float] = None) -> Dict[str, Any]:
    """Generate a new receive address in the daemon wallet."""
    if timeout_sec is not None:
        return _call("getnewaddress", timeout_sec=timeout_sec)
    return _call("getnewaddress")


def sendtoaddress(address: str, amount: float) -> Dict[str, Any]:
    """Send MN2 to an address. amount in MN2 (e.g. 1.5). Spends any wallet UTXO."""
    return _call("sendtoaddress", [address, amount])


def rpc_help(command: str = "") -> Dict[str, Any]:
    """Daemon help text. Used to see which optional RPCs this build actually exposes."""
    if command:
        return _call("help", [command])
    return _call("help")


def getreceivedbyaddress(address: str, minconf: int = 1) -> Dict[str, Any]:
    return _call("getreceivedbyaddress", [address, int(minconf)])


def setaccount(address: str, account: str) -> Dict[str, Any]:
    return _call("setaccount", [address, account])


def setlabel(address: str, label: str) -> Dict[str, Any]:
    return _call("setlabel", [address, label])


def sendfrom(account: str, address: str, amount: float) -> Dict[str, Any]:
    return _call("sendfrom", [account, address, float(amount)])


def createrawtransaction(inputs: List[Any], outputs: Dict[str, Any]) -> Dict[str, Any]:
    return _call("createrawtransaction", [inputs, outputs])


def signrawtransactionwithwallet(hex_tx: str) -> Dict[str, Any]:
    return _call("signrawtransactionwithwallet", [hex_tx])


def signrawtransaction(hex_tx: str) -> Dict[str, Any]:
    return _call("signrawtransaction", [hex_tx])


def sendrawtransaction(hex_tx: str) -> Dict[str, Any]:
    return _call("sendrawtransaction", [hex_tx])


def lockunspent(unlock: bool, outputs: list) -> Dict[str, Any]:
    """Lock or unlock UTXOs. unlock=False locks outputs (prevents coin selection from spending them)."""
    return _call("lockunspent", [bool(unlock), outputs])


def listlockunspent() -> Dict[str, Any]:
    """List currently locked UTXOs."""
    return _call("listlockunspent")


def gettxout(txid: str, vout: int, include_mempool: bool = True) -> Dict[str, Any]:
    """Return details about an unspent tx output."""
    return _call("gettxout", [txid, int(vout), include_mempool])


def listtransactions(count: int = 100, skip: int = 0) -> Dict[str, Any]:
    """List recent wallet transactions."""
    return _call("listtransactions", ["*", count, skip])


def gettransaction(txid: str) -> Dict[str, Any]:
    """Get transaction details by txid."""
    return _call("gettransaction", [txid])


def validateaddress(address: str) -> Dict[str, Any]:
    """Validate an MN2 address. Not all chains implement this; may return unimplemented."""
    return _call("validateaddress", [address])


def getstakinginfo(timeout_sec: Optional[float] = None) -> Dict[str, Any]:
    """PoS staking info (weight, expected time, enabled). May be unimplemented on some chains."""
    if timeout_sec is not None:
        return _call("getstakinginfo", timeout_sec=timeout_sec)
    return _call("getstakinginfo")


def getmininginfo(timeout_sec: Optional[float] = None) -> Dict[str, Any]:
    """Mining/network info incl. difficulty and networkhashps. Used as a network-weight proxy on PoS forks that lack getstakinginfo."""
    if timeout_sec is not None:
        return _call("getmininginfo", timeout_sec=timeout_sec)
    return _call("getmininginfo")


def getstakingstatus(timeout_sec: Optional[float] = None) -> Dict[str, Any]:
    """PIVX-style staking status (staking_status, mintablecoins, walletunlocked, ...).
    This MN2 build implements getstakingstatus rather than getstakinginfo."""
    if timeout_sec is not None:
        return _call("getstakingstatus", timeout_sec=timeout_sec)
    return _call("getstakingstatus")


def getwalletinfo(timeout_sec: Optional[float] = None) -> Dict[str, Any]:
    """Wallet info incl. balance, unconfirmed_balance, immature_balance. May be unimplemented on some chains."""
    if timeout_sec is not None:
        return _call("getwalletinfo", timeout_sec=timeout_sec)
    return _call("getwalletinfo")


_STAKING_HEALTH_CACHE: Dict[str, Any] = {}
_STAKING_HEALTH_TTL = 30


def staking_health() -> Dict[str, Any]:
    """
    Daemon staking health for ops (plan sec.9): is the pool actually minting?
    Reads getstakinginfo + getwalletinfo and normalizes PIVX/Bitcoin-style field names.
    Never raises; returns status='unsupported' if the chain lacks these RPCs.

    status: active | inactive | unsupported | unreachable
    """
    now = time.time()
    cached = _STAKING_HEALTH_CACHE.get("value")
    if cached is not None and (now - _STAKING_HEALTH_CACHE.get("ts", 0)) < _STAKING_HEALTH_TTL:
        return cached

    out: Dict[str, Any] = {
        "status": "unsupported",
        "staking_active": None,
        "staking_weight": None,
        "net_stake_weight": None,
        "expected_time_to_reward_sec": None,
        "mature_balance": None,
        "immature_balance": None,
        "unconfirmed_balance": None,
        "errors": None,
    }
    _CONN = ("connection refused", "timed out", "timeout", "unreachable", "failed to establish")

    def _apply_stakingstatus(r: Dict[str, Any]) -> None:
        # PIVX / MasterNoder2: "staking status" is the authoritative minting flag.
        # Values may be bool True or the getinfo string "Staking Active".
        raw = r.get("staking_status", r.get("staking status"))
        if isinstance(raw, str):
            active = "active" in raw.lower()
        elif raw is None:
            # Some builds only expose the boolean component flags.
            active = all(
                bool(r.get(k))
                for k in ("walletunlocked", "mintablecoins", "enoughcoins", "mnsync")
                if k in r
            ) and bool(r.get("haveconnections", True))
            if not any(k in r for k in ("walletunlocked", "mintablecoins", "enoughcoins")):
                active = False
        else:
            active = bool(raw)
        out["staking_active"] = active
        out["mnsync"] = r.get("mnsync")
        out["mintable_coins"] = r.get("mintablecoins")
        out["wallet_unlocked"] = r.get("walletunlocked")
        out["have_connections"] = r.get("haveconnections")
        out["walletunlocked"] = r.get("walletunlocked")
        out["enough_coins"] = r.get("enoughcoins")
        out["status"] = "active" if active else "inactive"
        out["staking_status_detail"] = {
            "validtime": r.get("validtime"),
            "haveconnections": r.get("haveconnections"),
            "walletunlocked": r.get("walletunlocked"),
            "mintablecoins": r.get("mintablecoins"),
            "enoughcoins": r.get("enoughcoins"),
            "mnsync": r.get("mnsync"),
            "staking status": r.get("staking status", r.get("staking_status")),
        }

    si = getstakinginfo(timeout_sec=4)
    if si.get("error"):
        el = str(si["error"]).lower()
        if any(x in el for x in _CONN):
            out["status"] = "unreachable"
            out["errors"] = si["error"]
            return out
        out["errors"] = si["error"]
    else:
        r = si.get("result") or {}
        if isinstance(r, dict):
            # Some MN2 builds return the PIVX getstakingstatus shape from getstakinginfo.
            if "staking status" in r or "staking_status" in r or "mintablecoins" in r:
                _apply_stakingstatus(r)
            else:
                enabled = r.get("enabled")
                staking = r.get("staking")
                active = bool(staking) if staking is not None else bool(enabled)
                out["staking_active"] = active
                out["staking_weight"] = r.get("weight")
                out["net_stake_weight"] = r.get("netstakeweight") or r.get("netstakewight")
                out["expected_time_to_reward_sec"] = r.get("expectedtime")
                out["errors"] = r.get("errors") or out["errors"]
                out["status"] = "active" if active else "inactive"

    # Always prefer getstakingstatus when present — MN2 getstakinginfo can report
    # inactive/empty while the PIVX-style status object is actively minting.
    ss = getstakingstatus(timeout_sec=4)
    if ss.get("error"):
        sl = str(ss["error"]).lower()
        if any(x in sl for x in _CONN) and out["status"] == "unsupported":
            out["status"] = "unreachable"
            out["errors"] = ss["error"]
            return out
        if out["status"] == "unsupported":
            out["errors"] = ss.get("error") or out.get("errors")
    elif isinstance(ss.get("result"), dict):
        _apply_stakingstatus(ss["result"])

    # Last resort: getinfo "staking status": "Staking Active"
    if out.get("staking_active") is not True:
        gi = getinfo()
        if not gi.get("error") and isinstance(gi.get("result"), dict):
            raw = (gi["result"] or {}).get("staking status") or (gi["result"] or {}).get("staking_status")
            if isinstance(raw, str) and "active" in raw.lower():
                out["staking_active"] = True
                out["status"] = "active"
                out["staking_status_detail"] = {
                    **(out.get("staking_status_detail") or {}),
                    "getinfo_staking_status": raw,
                }
            elif raw is True:
                out["staking_active"] = True
                out["status"] = "active"

    wi = getwalletinfo(timeout_sec=4)
    if not wi.get("error"):
        w = wi.get("result") or {}
        if isinstance(w, dict):
            out["mature_balance"] = w.get("balance")
            out["immature_balance"] = w.get("immature_balance")
            out["unconfirmed_balance"] = w.get("unconfirmed_balance")
    _STAKING_HEALTH_CACHE["value"] = out
    _STAKING_HEALTH_CACHE["ts"] = time.time()
    return out


def getmasternodecount(timeout_sec: Optional[float] = None) -> Dict[str, Any]:
    """Masternode count. May be unimplemented on some chains."""
    if timeout_sec is not None:
        return _call("getmasternodecount", timeout_sec=timeout_sec)
    return _call("getmasternodecount")


def listmasternodes(timeout_sec: Optional[float] = None) -> Dict[str, Any]:
    """Full masternode list (PIVX-style): rank, addr, status, lastpaid, activetime, version."""
    if timeout_sec is not None:
        return _call("listmasternodes", timeout_sec=timeout_sec)
    return _call("listmasternodes")


def masternode_command(*args: Any) -> Dict[str, Any]:
    """Legacy PIVX-style masternode subcommands — not exposed on MasterNoder2 v1.2.3+ RPC."""
    return _call("masternode", list(args))


def createmasternodekey() -> Dict[str, Any]:
    """Create a new masternode private key (replaces legacy ``masternode genkey``)."""
    return _call("createmasternodekey")


def startmasternode(
    set_type: str,
    lock_wallet: bool = False,
    alias: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Start masternode(s). set_type: local|all|many|missing|disabled|alias.

    Examples (MasterNoder2 RPC):
      startmasternode alias false platformmn2   # named entry in masternode.conf
      startmasternode local false               # ping via masternodeprivkey in masternoder2.conf
    Invalid: startmasternode local false platformmn2  (local does not take an alias)
    """
    # MasterNoder2 RPC parses lockwallet via params[1].get_str() — must be "true"/"false", not JSON bool.
    lock_str = "true" if lock_wallet else "false"
    params: List[Any] = [set_type, lock_str]
    if alias is not None:
        params.append(alias)
    if set_type == "all":
        try:
            long_to = float((os.environ.get("MN2_RPC_STARTMN_ALL_TIMEOUT") or "1800").strip() or 1800)
        except (TypeError, ValueError):
            long_to = 1800.0
        return _call("startmasternode", params, timeout_sec=long_to)
    return _call("startmasternode", params)


def walletpassphrase(passphrase: str, timeout_sec: int = 120, staking_only: bool = True) -> Dict[str, Any]:
    return _call("walletpassphrase", [passphrase, int(timeout_sec), bool(staking_only)])


def getbestblockhash() -> Dict[str, Any]:
    """Hash of the current chain tip."""
    return _call("getbestblockhash")


def getblockhash(height: int) -> Dict[str, Any]:
    """Block hash at a given height."""
    return _call("getblockhash", [int(height)])


def getblock(block_hash: str, verbosity: int = 1) -> Dict[str, Any]:
    """Block details. verbosity=1 returns tx ids only (light); pass the hash from getblockhash."""
    return _call("getblock", [str(block_hash), int(verbosity)])


def gettxoutsetinfo() -> Dict[str, Any]:
    """UTXO set summary incl. `total_amount` (circulating supply) and `height`. Can be slow on big chains."""
    return _call("gettxoutsetinfo")


def getdifficulty(timeout_sec: Optional[float] = None) -> Dict[str, Any]:
    """Network difficulty (may return a dict with PoW/PoS on hybrid chains)."""
    if timeout_sec is not None:
        return _call("getdifficulty", timeout_sec=timeout_sec)
    return _call("getdifficulty")


def getconnectioncount(timeout_sec: Optional[float] = None) -> Dict[str, Any]:
    """Number of peers the daemon is connected to. Cheap network-health signal."""
    return _call("getconnectioncount", timeout_sec=timeout_sec)


def getnetworkinfo() -> Dict[str, Any]:
    """Daemon network info: version, subversion, protocolversion, connections."""
    return _call("getnetworkinfo")


def getmempoolinfo() -> Dict[str, Any]:
    """Mempool summary: size (tx count), bytes, usage. May be unimplemented on some forks."""
    return _call("getmempoolinfo")


def getblockchaininfo() -> Dict[str, Any]:
    """Chain summary: chain, blocks, headers, verificationprogress, mediantime, size_on_disk."""
    return _call("getblockchaininfo")


def getinfo() -> Dict[str, Any]:
    """Legacy/PIVX getinfo: version, protocolversion, connections, moneysupply, difficulty."""
    return _call("getinfo")


def health_check(timeout_sec: Optional[float] = None) -> Dict[str, Any]:
    """
    Lightweight health check: call getblockcount and return status, block_height, latency_ms.
    For use in /api/health/system. Does not raise; returns dict with status and optional error.

    status values:
      healthy — RPC returned a block height
      auth_failed — HTTP 401/403 or message indicates bad MN2_RPC_USER / MN2_RPC_PASSWORD
      unreachable — connection error, timeout, or other RPC failure
    """
    t0 = time.perf_counter()
    user_set = bool((os.environ.get("MN2_RPC_USER") or "").strip())
    password_set = bool((os.environ.get("MN2_RPC_PASSWORD") or "").strip())
    out: Dict[str, Any] = {
        "status": "unknown",
        "block_height": None,
        "latency_ms": None,
        "error": None,
        "credentials": {"user_set": user_set, "password_set": password_set},
    }
    if timeout_sec is not None:
        try:
            hc_to = float(timeout_sec)
        except (TypeError, ValueError):
            hc_to = 3.0
    else:
        try:
            hc_to = float((os.environ.get("MN2_RPC_HEALTH_TIMEOUT") or "5").strip() or 5)
        except (TypeError, ValueError):
            hc_to = 5.0
    hc_to = max(1.0, min(hc_to, 60.0))
    r = getblockcount(timeout_sec=hc_to)
    out["latency_ms"] = round((time.perf_counter() - t0) * 1000, 2)
    if r.get("error"):
        err = str(r["error"])
        out["error"] = err
        el = err.lower()
        if (
            "authentication failed" in el
            or "access forbidden" in el
            or "http 401" in el
            or "http 403" in el
        ):
            out["status"] = "auth_failed"
        elif "work queue" in el or "queue depth" in el:
            out["status"] = "work_queue_saturated"
        elif any(x in el for x in ("connection refused", "connection aborted", "timed out", "timeout", "name or service not known", "failed to establish")):
            out["status"] = "unreachable"
        else:
            out["status"] = "unreachable"
        return out
    try:
        out["block_height"] = int(r["result"])
        out["status"] = "healthy"
    except (TypeError, ValueError):
        out["block_height"] = r.get("result")
        out["status"] = "healthy"
    return out
