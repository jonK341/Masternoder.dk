"""Signed private REST clients for major crypto exchange venues.

Public market data lives in ``external_exchange_connector_service``; this module handles
account reads and market-order placement when live gates pass. Paper mode (default) returns
deterministic simulated responses so the AI trading loop can exercise the full API surface
without moving real funds.

Live gate: ``EXCHANGE_ARBITRAGE_LIVE=1`` + per-venue ``{venue_id}_api_key`` / ``_api_secret``
(and ``_api_passphrase`` for OKX/KuCoin) in the encrypted vault.
"""
from __future__ import annotations

import hashlib
import os
import hmac
import json
import time
import urllib.parse
from datetime import datetime, timezone
from decimal import Decimal, ROUND_DOWN, ROUND_UP
from typing import Any, Dict, List, Optional, Tuple

from backend.services import crypto_exchange_service as ex
from backend.services import external_exchange_connector_service as conn
from backend.services.exchange_http_util import force_ipv4_outbound_if_configured

_API_CFG_PATH = ex._BASE + "/data/exchange_venue_api_config.json"


def _iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def load_api_config() -> Dict[str, Any]:
    cfg = ex._read_json(_API_CFG_PATH, {})
    return cfg if isinstance(cfg, dict) else {}


def live_allowed() -> bool:
    from backend.services.exchange_arbitrage_service import live_enabled
    return live_enabled()


def rotation_live_allowed() -> bool:
    try:
        from backend.services.exchange_swap_rotation_service import rotation_live_enabled
        return rotation_live_enabled()
    except Exception:
        return False


def live_gate_ok(*, rotation: bool = False) -> bool:
    """Arb live gate, or rotation-only live when ``rotation=True``."""
    if live_allowed():
        return True
    return bool(rotation and rotation_live_allowed())


def extract_order_error(res: Dict[str, Any]) -> str:
    """Human-readable error from a venue order/account response."""
    if not isinstance(res, dict):
        return ""
    if res.get("error"):
        return str(res["error"])
    body = res.get("body")
    if isinstance(body, dict):
        err = body.get("error")
        if isinstance(err, dict):
            return str(
                err.get("description")
                or err.get("message")
                or err.get("errorType")
                or err.get("code")
                or ""
            )
        if isinstance(err, str):
            return err
        for key in ("message", "msg", "description"):
            if body.get(key):
                return str(body[key])
    if res.get("status_code") and not res.get("success"):
        return f"http_{res.get('status_code')}"
    return ""


def _venue_api_cfg(venue_id: str) -> Optional[Dict[str, Any]]:
    return (load_api_config().get("venues") or {}).get(venue_id)


def _secret_names(venue_id: str) -> Tuple[str, str, str]:
    cfg = load_api_config()
    key_pat = str(cfg.get("secret_key_pattern") or "{venue_id}_api_key")
    sec_pat = str(cfg.get("secret_secret_pattern") or "{venue_id}_api_secret")
    pass_pat = str(cfg.get("secret_passphrase_pattern") or "{venue_id}_api_passphrase")
    return (
        key_pat.format(venue_id=venue_id),
        sec_pat.format(venue_id=venue_id),
        pass_pat.format(venue_id=venue_id),
    )


def venue_has_credentials(venue_id: str) -> bool:
    creds = venue_credentials(venue_id)
    return bool(creds.get("api_key") and creds.get("api_secret"))


def venue_execution_eligible(venue_id: str) -> bool:
    """Venue has vault creds and a private API config entry (live execution)."""
    vid = str(venue_id or "").lower()
    if not vid:
        return False
    if not venue_has_credentials(vid):
        return False
    entry = (load_api_config().get("venues") or {}).get(vid)
    return isinstance(entry, dict)


def venue_credentials(venue_id: str) -> Dict[str, Optional[str]]:
    """Resolve venue API creds from the vault, then ``{VENUE}_API_KEY`` env vars."""
    from backend.services import exchange_secrets_vault_service as vault
    key_name, sec_name, pass_name = _secret_names(venue_id)
    vu = str(venue_id or "").upper()

    def _env(suffix: str) -> Optional[str]:
        return (os.environ.get(f"{vu}_{suffix}") or "").strip() or None

    return {
        "api_key": vault.get_secret(key_name) or _env("API_KEY"),
        "api_secret": vault.get_secret(sec_name) or _env("API_SECRET"),
        "passphrase": vault.get_secret(pass_name) or _env("API_PASSPHRASE"),
    }


def _http_request(method: str, url: str, *, headers: Optional[Dict[str, str]] = None,
                  data: Optional[str] = None, timeout: float = 8.0) -> Dict[str, Any]:
    try:
        import requests
    except Exception:
        return {"success": False, "error": "requests_unavailable"}
    force_ipv4_outbound_if_configured()
    try:
        resp = requests.request(method.upper(), url, headers=headers or {}, data=data, timeout=timeout)
        body: Any
        try:
            body = resp.json()
        except Exception:
            body = resp.text[:500]
        return {
            "success": 200 <= resp.status_code < 300,
            "status_code": resp.status_code,
            "body": body,
        }
    except Exception as exc:
        return {"success": False, "error": str(exc)}


def _sign_binance(params: Dict[str, Any], secret: str) -> str:
    query = urllib.parse.urlencode(params)
    return hmac.new(secret.encode("utf-8"), query.encode("utf-8"), hashlib.sha256).hexdigest()


def _sign_okx(timestamp: str, method: str, path: str, body: str, secret: str) -> str:
    msg = f"{timestamp}{method.upper()}{path}{body}"
    return hmac.new(secret.encode("utf-8"), msg.encode("utf-8"), hashlib.sha256).digest().hex()


def _sign_bybit(timestamp: str, api_key: str, recv_window: str, payload: str, secret: str) -> str:
    msg = f"{timestamp}{api_key}{recv_window}{payload}"
    return hmac.new(secret.encode("utf-8"), msg.encode("utf-8"), hashlib.sha256).hexdigest()


def _sign_nonkyc(api_key: str, request_url: str, body: str, nonce: str, secret: str) -> str:
    payload = f"{api_key}{request_url}{body}{nonce}"
    return hmac.new(secret.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256).hexdigest()


def _sign_xeggex(api_key: str, request_url: str, body: str, nonce: str, secret: str) -> str:
    """XeggeX official: HMAC-SHA256(secret, access_key + url + [body] + nonce)."""
    payload = f"{api_key}{request_url}{nonce}" if not body else f"{api_key}{request_url}{body}{nonce}"
    return hmac.new(secret.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256).hexdigest()


def _sign_kraken(path: str, postdata: str, secret: str) -> str:
    import base64
    sha = hashlib.sha256(postdata.encode("utf-8")).digest()
    mac = hmac.new(base64.b64decode(secret), path.encode("utf-8") + sha, hashlib.sha512)
    return base64.b64encode(mac.digest()).decode("utf-8")


def _simulate_response(venue_id: str, endpoint_key: str, params: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "success": True,
        "mode": "paper",
        "simulated": True,
        "venue_id": venue_id,
        "endpoint": endpoint_key,
        "params": params,
        "order_id": f"paper-{venue_id}-{int(time.time())}",
        "executed_at": _iso(),
    }


def venue_api_request(
    venue_id: str,
    endpoint_key: str,
    params: Optional[Dict[str, Any]] = None,
    *,
    dry_run: Optional[bool] = None,
    rotation: bool = False,
) -> Dict[str, Any]:
    """Signed private API call for a venue endpoint (account, order_market, …)."""
    params = dict(params or {})
    vcfg = _venue_api_cfg(venue_id)
    if not vcfg:
        return {"success": False, "error": "unknown_venue", "venue_id": venue_id}

    endpoint = (vcfg.get("endpoints") or {}).get(endpoint_key)
    if not endpoint:
        return {"success": False, "error": "unknown_endpoint", "endpoint": endpoint_key}

    creds = venue_credentials(venue_id)
    has_creds = bool(creds.get("api_key") and creds.get("api_secret"))
    gate_ok = live_gate_ok(rotation=rotation)
    use_paper = dry_run if dry_run is not None else (not gate_ok or not has_creds)

    if use_paper or not vcfg.get("live_supported", True):
        return _simulate_response(venue_id, endpoint_key, params)

    # dry_run=False is an explicit live read and is not blocked by the arb gate.
    if dry_run is not False and not gate_ok:
        hint = "Set EXCHANGE_ROTATION_LIVE=1" if rotation else "Set EXCHANGE_ARBITRAGE_LIVE=1"
        return {"success": False, "error": "live_gated", "hint": hint}

    auth = str(vcfg.get("auth") or "")
    api_base = str(vcfg.get("api_base") or "").rstrip("/")
    method = str(endpoint.get("method") or "GET").upper()
    path = str(endpoint.get("path") or "")
    # Support `/getdepositaddress/{ticker}` style paths; consumed keys are removed from query/body.
    if "{" in path and "}" in path:
        try:
            path = path.format(**{k: params[k] for k in params if f"{{{k}}}" in path})
            for k in list(params.keys()):
                if f"{{{k}}}" in str(endpoint.get("path") or ""):
                    params.pop(k, None)
        except (KeyError, ValueError) as exc:
            return {"success": False, "error": "path_format_error", "detail": str(exc), "path": path}

    api_key = creds["api_key"] or ""
    api_secret = creds["api_secret"] or ""
    passphrase = creds.get("passphrase") or ""

    timeout = float((conn.load_connectors_config().get("request_timeout_sec") or 8))

    if auth == "binance_hmac":
        from backend.services.exchange_binance_time_service import binance_timestamp_ms, recv_window_ms
        params.setdefault("timestamp", binance_timestamp_ms())
        params.setdefault("recvWindow", recv_window_ms())
        params["signature"] = _sign_binance(params, api_secret)
        query = urllib.parse.urlencode(params)
        url = f"{api_base}{path}?{query}"
        headers = {"X-MBX-APIKEY": api_key}
        # Binance spot signs query-string for GET/POST/DELETE (cancel_order is DELETE).
        # Previously non-POST fell through to GET, so cancels queried the order (status NEW)
        # instead of cancelling it — resting grid sells kept filling.
        if method not in ("GET", "POST", "DELETE", "PUT"):
            method = "GET"
        return _http_request(method, url, headers=headers, timeout=timeout)

    if auth == "okx_hmac":
        ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
        body = json.dumps(params) if method != "GET" else ""
        sign_path = path + ("?" + urllib.parse.urlencode(params) if method == "GET" and params else "")
        sig = _sign_okx(ts, method, sign_path, body, api_secret)
        headers = {
            "OK-ACCESS-KEY": api_key,
            "OK-ACCESS-SIGN": sig,
            "OK-ACCESS-TIMESTAMP": ts,
            "OK-ACCESS-PASSPHRASE": passphrase,
            "Content-Type": "application/json",
        }
        url = f"{api_base}{sign_path}" if method == "GET" else f"{api_base}{path}"
        return _http_request(method, url, headers=headers, data=body or None, timeout=timeout)

    if auth == "bybit_hmac":
        ts = str(int(time.time() * 1000))
        recv = "5000"
        body = json.dumps(params)
        sig = _sign_bybit(ts, api_key, recv, body, api_secret)
        headers = {
            "X-BAPI-API-KEY": api_key,
            "X-BAPI-SIGN": sig,
            "X-BAPI-TIMESTAMP": ts,
            "X-BAPI-RECV-WINDOW": recv,
            "Content-Type": "application/json",
        }
        return _http_request(method, f"{api_base}{path}", headers=headers, data=body, timeout=timeout)

    if auth in ("nonkyc_hmac", "xeggex_hmac"):
        sign_fn = _sign_xeggex if auth == "xeggex_hmac" else _sign_nonkyc
        nonce = str(int(time.time() * 1000))
        if method == "GET":
            query = ("?" + urllib.parse.urlencode(params)) if params else ""
            path_with_query = path + query
            full_url = f"{api_base}{path_with_query}"
            sig = sign_fn(api_key, full_url, "", nonce, api_secret)
            headers = {
                "X-API-KEY": api_key,
                "X-API-NONCE": nonce,
                "X-API-SIGN": sig,
                "Content-Type": "application/json",
            }
            return _http_request("GET", full_url, headers=headers, timeout=timeout)
        body = json.dumps(params, separators=(",", ":"))
        full_url = f"{api_base}{path}"
        sig = sign_fn(api_key, full_url, body, nonce, api_secret)
        headers = {
            "X-API-KEY": api_key,
            "X-API-NONCE": nonce,
            "X-API-SIGN": sig,
            "Content-Type": "application/json",
        }
        return _http_request("POST", full_url, headers=headers, data=body, timeout=timeout)

    if auth == "kraken_hmac":
        nonce = str(int(time.time() * 1000))
        postdata = urllib.parse.urlencode({**params, "nonce": nonce})
        sig_path = path
        signature = _sign_kraken(sig_path, postdata, api_secret)
        headers = {"API-Key": api_key, "API-Sign": signature}
        return _http_request("POST", f"{api_base}{path}", headers=headers, data=postdata, timeout=timeout)

    if auth == "kucoin_hmac":
        ts = str(int(time.time() * 1000))
        body = json.dumps(params)
        str_to_sign = ts + method + path + body
        sig = base64_encode(hmac.new(api_secret.encode(), str_to_sign.encode(), hashlib.sha256).digest())
        passphrase_sig = base64_encode(
            hmac.new(api_secret.encode(), passphrase.encode(), hashlib.sha256).digest()
        ) if passphrase else ""
        headers = {
            "KC-API-KEY": api_key,
            "KC-API-SIGN": sig,
            "KC-API-TIMESTAMP": ts,
            "KC-API-PASSPHRASE": passphrase_sig or passphrase,
            "KC-API-KEY-VERSION": "2",
            "Content-Type": "application/json",
        }
        return _http_request(method, f"{api_base}{path}", headers=headers, data=body, timeout=timeout)

    return {"success": False, "error": "auth_stub", "auth": auth, "venue_id": venue_id}


def base64_encode(raw: bytes) -> str:
    import base64
    return base64.b64encode(raw).decode("utf-8")


_STABLE_QUOTES = frozenset({"USDT", "USDC", "BUSD", "DAI", "TUSD", "USDD", "USD", "EUR"})


def resolve_market(venue_id: str, base: str, quote: Optional[str] = None) -> Dict[str, Any]:
    """Resolve venue-specific market id / pair string for base vs quote."""
    base_u = str(base or "").upper()
    if not base_u:
        return {"ok": False, "error": "missing_base", "venue_id": venue_id}
    vmap = conn._venue_map()
    venue = vmap.get(venue_id)
    if not venue:
        return {"ok": False, "error": "unknown_venue", "venue_id": venue_id}
    quote_u = str(quote or venue_quote_asset(venue_id)).upper()
    venue_cfg = dict(venue)
    venue_cfg["quote"] = quote_u
    market = conn.build_pair(venue_cfg, base_u)
    return {
        "ok": True,
        "venue_id": venue_id,
        "base": base_u,
        "quote": quote_u,
        "market": market,
    }


def venue_supports_symbol(venue_id: str, symbol: str, *, quote: Optional[str] = None) -> bool:
    """True when venue lists a tradable market for base/quote."""
    sym = str(symbol or "").upper()
    if not sym:
        return False
    if sym in _STABLE_QUOTES:
        return True
    resolved = resolve_market(venue_id, sym, quote)
    if not resolved.get("ok"):
        return False
    cfg = conn.load_connectors_config()
    supported = [str(s).upper() for s in (cfg.get("supported_symbols") or [])]
    if supported and sym not in supported:
        return False
    tick = conn.fetch_ticker(venue_id, sym, timeout=4.0)
    return tick is not None


_BINANCE_FILTER_TTL_SEC = 3600.0
try:
    from cachetools import TTLCache

    _BINANCE_FILTER_CACHE: Any = TTLCache(maxsize=256, ttl=int(_BINANCE_FILTER_TTL_SEC))
    _BINANCE_FILTER_USE_TTL = True
except Exception:
    _BINANCE_FILTER_CACHE = {}
    _BINANCE_FILTER_CACHE_TS: Dict[str, float] = {}
    _BINANCE_FILTER_USE_TTL = False


def _quantize_down(value: float, step: float) -> float:
    if step <= 0:
        return float(value)
    d_val = Decimal(str(value))
    d_step = Decimal(str(step))
    return float((d_val / d_step).to_integral_value(rounding=ROUND_DOWN) * d_step)


def _quantize_up(value: float, step: float) -> float:
    if step <= 0:
        return float(value)
    d_val = Decimal(str(value))
    d_step = Decimal(str(step))
    return float((d_val / d_step).to_integral_value(rounding=ROUND_UP) * d_step)


def fetch_binance_symbol_filters(market: str, *, force_refresh: bool = False) -> Dict[str, Any]:
    """Return LOT_SIZE / MIN_NOTIONAL / PRICE_FILTER filters for a Binance spot symbol (cached)."""
    pair = str(market or "").upper()
    if not pair:
        return {"ok": False, "error": "missing_market"}
    now = time.time()
    cached = _BINANCE_FILTER_CACHE.get(pair)
    if cached and not force_refresh:
        if _BINANCE_FILTER_USE_TTL:
            return cached
        if (now - _BINANCE_FILTER_CACHE_TS.get(pair, 0)) < _BINANCE_FILTER_TTL_SEC:
            return cached

    vcfg = _venue_api_cfg("binance") or {}
    api_base = str(vcfg.get("api_base") or "https://api.binance.com").rstrip("/")
    url = f"{api_base}/api/v3/exchangeInfo?symbol={pair}"
    res = _http_request("GET", url, timeout=6.0)
    if not res.get("success"):
        if cached:
            return cached
        return {"ok": False, "error": extract_order_error(res) or "exchange_info_failed", "market": pair}

    body = res.get("body")
    symbols = (body or {}).get("symbols") if isinstance(body, dict) else None
    row = symbols[0] if isinstance(symbols, list) and symbols else None
    if not isinstance(row, dict):
        if cached:
            return cached
        return {"ok": False, "error": "symbol_not_found", "market": pair}

    filters: Dict[str, float] = {
        "step_size": 0.0,
        "min_qty": 0.0,
        "max_qty": 0.0,
        "min_notional": 0.0,
        "tick_size": 0.0,
        "min_price": 0.0,
        "max_price": 0.0,
    }
    for filt in row.get("filters") or []:
        if not isinstance(filt, dict):
            continue
        ftype = str(filt.get("filterType") or "")
        if ftype == "LOT_SIZE":
            filters["step_size"] = float(filt.get("stepSize") or 0)
            filters["min_qty"] = float(filt.get("minQty") or 0)
            filters["max_qty"] = float(filt.get("maxQty") or 0)
        elif ftype in ("MIN_NOTIONAL", "NOTIONAL"):
            filters["min_notional"] = float(filt.get("minNotional") or filt.get("notional") or 0)
        elif ftype == "PRICE_FILTER":
            # Without tick_size, limit prices like bid*0.997 round to 8dp and Binance
            # rejects with "Filter failure: PRICE_FILTER" — starving USDC top-ups.
            filters["tick_size"] = float(filt.get("tickSize") or 0)
            filters["min_price"] = float(filt.get("minPrice") or 0)
            filters["max_price"] = float(filt.get("maxPrice") or 0)

    out = {"ok": True, "market": pair, **filters}
    _BINANCE_FILTER_CACHE[pair] = out
    if not _BINANCE_FILTER_USE_TTL:
        _BINANCE_FILTER_CACHE_TS[pair] = now
    return out


def normalize_order_qty(
    venue_id: str,
    symbol: str,
    side: str,
    qty: float,
    *,
    price: Optional[float] = None,
    market: Optional[str] = None,
    quote: Optional[str] = None,
) -> Dict[str, Any]:
    """Round quantity to venue filters; bump to min notional when affordable."""
    venue = str(venue_id or "").lower()
    side_l = str(side or "buy").lower()
    raw_qty = max(0.0, float(qty or 0))
    if raw_qty <= 0:
        return {"ok": False, "error": "invalid_quantity", "venue_id": venue, "quantity": 0.0}

    if venue != "binance":
        return {"ok": True, "venue_id": venue, "quantity": round(raw_qty, 8), "adjusted": False}

    resolved = resolve_market(venue, str(symbol or "").upper(), quote)
    pair = str(market or (resolved.get("market") if resolved.get("ok") else "") or "").upper()
    if not pair:
        return {"ok": False, "error": "missing_market", "venue_id": venue}

    filt = fetch_binance_symbol_filters(pair)
    if not filt.get("ok"):
        # Exchange info is optional for sizing. A geo-block or timeout must not
        # reject paper ticks; live orders still fail later if the venue rejects qty.
        return {
            "ok": True,
            "venue_id": venue,
            "market": pair,
            "quantity": round(raw_qty, 8),
            "adjusted": False,
            "filters_unavailable": True,
            "filter_error": filt.get("error"),
        }

    step = float(filt.get("step_size") or 0)
    min_qty = float(filt.get("min_qty") or 0)
    max_qty = float(filt.get("max_qty") or 0)
    min_notional = float(filt.get("min_notional") or 0)

    px = float(price or 0)
    if px <= 0:
        base = str(symbol or "").upper()
        tick = conn.fetch_ticker(venue, base, timeout=4.0)
        if tick:
            px = float(tick.get("ask") if side_l == "buy" else tick.get("bid") or tick.get("last") or 0)
        if px <= 0:
            px = float(ex._price_usd(base) or 0)

    norm_qty = _quantize_down(raw_qty, step) if step > 0 else round(raw_qty, 8)
    if min_qty > 0 and norm_qty < min_qty:
        norm_qty = min_qty
    if max_qty > 0 and norm_qty > max_qty:
        norm_qty = _quantize_down(max_qty, step) if step > 0 else max_qty

    adjusted = abs(norm_qty - raw_qty) > 1e-12
    if px > 0 and min_notional > 0 and norm_qty * px < min_notional:
        needed_qty = min_notional / px
        bumped = _quantize_up(needed_qty, step) if step > 0 else needed_qty
        if max_qty > 0 and bumped > max_qty:
            return {
                "ok": False,
                "error": "below_min_notional",
                "venue_id": venue,
                "market": pair,
                "quantity": norm_qty,
                "price": round(px, 8),
                "min_notional": min_notional,
                "notional_usd": round(norm_qty * px, 4),
            }
        if bumped * px >= min_notional:
            norm_qty = bumped
            adjusted = True
        else:
            return {
                "ok": False,
                "error": "below_min_notional",
                "venue_id": venue,
                "market": pair,
                "quantity": norm_qty,
                "price": round(px, 8),
                "min_notional": min_notional,
                "notional_usd": round(norm_qty * px, 4),
            }

    if norm_qty <= 0:
        return {"ok": False, "error": "quantity_zero_after_filters", "venue_id": venue, "market": pair}

    return {
        "ok": True,
        "venue_id": venue,
        "market": pair,
        "quantity": norm_qty,
        "price": round(px, 8) if px > 0 else None,
        "notional_usd": round(norm_qty * px, 4) if px > 0 else None,
        "adjusted": adjusted,
        "filters": filt,
    }


def market_order_for_leg(
    venue_id: str,
    leg: str,
    symbol: str,
    notional_usd: float,
    *,
    quote: Optional[str] = None,
    quantity: Optional[float] = None,
) -> Dict[str, Any]:
    """Build side, qty, and market for one spot leg with pair validation."""
    base = str(symbol or "").upper()
    side = str(leg or "").lower()
    if side not in ("buy", "sell"):
        return {"ok": False, "error": "invalid_leg", "venue_id": venue_id}
    resolved = resolve_market(venue_id, base, quote)
    if not resolved.get("ok"):
        return {"ok": False, **resolved}
    if not venue_supports_symbol(venue_id, base, quote=resolved.get("quote")):
        return {
            "ok": False,
            "error": f"pair_not_supported:{base} on {venue_id}",
            "venue_id": venue_id,
            "base": base,
            "quote": resolved.get("quote"),
            "market": resolved.get("market"),
        }
    px = 0.0
    if quantity is not None and float(quantity) > 0:
        qty = round(float(quantity), 8)
        if px <= 0:
            tick = conn.fetch_ticker(venue_id, base, timeout=4.0)
            if tick:
                px = float(tick.get("ask") if side == "buy" else tick.get("bid") or tick.get("last") or 0)
            if px <= 0:
                px = float(ex._price_usd(base) or 0)
    else:
        tick = conn.fetch_ticker(venue_id, base, timeout=4.0)
        if tick:
            px = float(tick.get("ask") if side == "buy" else tick.get("bid") or tick.get("last") or 0)
        if px <= 0:
            px = float(ex._price_usd(base) or 0)
        if px <= 0:
            return {"ok": False, "error": "no_price", "symbol": base, "venue_id": venue_id}
        qty = round(float(notional_usd) / px, 8)
    if qty <= 0:
        return {"ok": False, "error": "invalid_quantity", "venue_id": venue_id}
    norm = normalize_order_qty(
        venue_id, base, side, qty,
        price=px, market=resolved.get("market"), quote=resolved.get("quote"),
    )
    if not norm.get("ok"):
        return {"ok": False, **norm, "venue_id": venue_id, "base": base}
    qty = float(norm["quantity"])
    eff_notional = float(norm.get("notional_usd") or (qty * px if px > 0 else notional_usd))
    return {
        "ok": True,
        "venue_id": venue_id,
        "base": base,
        "quote": resolved["quote"],
        "market": resolved["market"],
        "side": side,
        "quantity": qty,
        "notional_usd": round(eff_notional, 2),
        "price_usd": round(px, 8) if px > 0 else None,
        "qty_normalized": bool(norm.get("adjusted")),
    }


def place_market_order(
    venue_id: str,
    symbol: str,
    side: str,
    quantity: float,
    *,
    dry_run: Optional[bool] = None,
    rotation: bool = False,
    quote: Optional[str] = None,
    market: Optional[str] = None,
) -> Dict[str, Any]:
    """Place a spot market order on a venue (paper-simulated unless live + credentialed)."""
    resolved = resolve_market(venue_id, symbol.upper(), quote)
    if not resolved.get("ok"):
        return {"success": False, "error": resolved.get("error"), "venue_id": venue_id}
    pair = str(market or resolved.get("market") or "")
    if not pair:
        vmap = conn._venue_map()
        venue = vmap.get(venue_id) or {}
        pair = conn.build_pair(venue, symbol.upper())
    side_u = str(side or "buy").upper()
    side_l = side_u.lower()
    qty = round(max(0.0, float(quantity or 0)), 8)
    if qty <= 0:
        return {"success": False, "error": "invalid_quantity"}

    norm = normalize_order_qty(
        venue_id, symbol.upper(), side_l, qty,
        market=pair, quote=resolved.get("quote"),
    )
    if not norm.get("ok"):
        return {
            "success": False,
            "error": norm.get("error"),
            "venue_id": venue_id,
            "symbol": symbol.upper(),
            "pair": pair,
            "quantity": qty,
            "normalize": norm,
        }
    qty = float(norm["quantity"])

    params: Dict[str, Any]
    if venue_id == "binance":
        params = {"symbol": pair, "side": side_u, "type": "MARKET", "quantity": qty}
    elif venue_id == "okx":
        params = {"instId": pair, "tdMode": "cash", "side": side_u.lower(), "ordType": "market",
                  "sz": str(qty), "tgtCcy": "base_ccy"}
    elif venue_id == "bybit":
        params = {"category": "spot", "symbol": pair, "side": side_u.capitalize(), "orderType": "Market",
                  "qty": str(qty)}
    elif venue_id == "nonkyc":
        params = {
            "symbol": pair,
            "side": side_u.lower(),
            "type": "market",
            "quantity": str(qty),
            "strictValidate": False,
        }
    elif venue_id == "xeggex":
        params = {
            "symbol": pair,
            "side": side_u.lower(),
            "type": "market",
            "quantity": str(qty),
            "price": "0",
            "strictValidate": False,
        }
    elif venue_id == "kraken":
        params = {"pair": pair, "type": side_u.lower(), "ordertype": "market", "volume": str(qty)}
    elif venue_id == "kucoin":
        params = {"clientOid": f"mn2-{int(time.time())}", "side": side_u.lower(), "symbol": pair,
                  "type": "market", "size": str(qty)}
    else:
        params = {"symbol": pair, "side": side_u, "quantity": qty, "type": "market"}

    res = venue_api_request(venue_id, "order_market", params, dry_run=dry_run, rotation=rotation)
    res.setdefault("symbol", symbol.upper())
    res.setdefault("side", side_u.lower())
    res.setdefault("quantity", qty)
    res.setdefault("pair", pair)
    res.setdefault("market", pair)
    if res.get("success") and not res.get("simulated"):
        res.setdefault("mode", "live")
    if resolved.get("quote"):
        res.setdefault("quote", resolved["quote"])
    if not res.get("success") and not res.get("error"):
        err = extract_order_error(res)
        if err:
            res["error"] = err
    return res


def get_account_balance(venue_id: str, asset: str = "", *, dry_run: Optional[bool] = None) -> Dict[str, Any]:
    params: Dict[str, Any] = {}
    if venue_id == "bybit":
        params = {"accountType": "UNIFIED"}
    elif venue_id == "okx" and asset:
        params = {"ccy": asset.upper()}
    res = venue_api_request(venue_id, "account", params, dry_run=dry_run)
    res.setdefault("venue_id", venue_id)
    return res


def venue_quote_asset(venue_id: str) -> str:
    return conn.venue_quote(venue_id)


_BALANCE_CACHE: Dict[str, Dict[str, float]] = {}
_BALANCE_CACHE_TS: Dict[str, float] = {}
_BALANCE_CACHE_TTL_SEC = 45.0


def invalidate_venue_balance_cache(venue_id: Optional[str] = None) -> None:
    if venue_id:
        vid = str(venue_id).lower()
        _BALANCE_CACHE.pop(vid, None)
        _BALANCE_CACHE_TS.pop(vid, None)
        return
    _BALANCE_CACHE.clear()
    _BALANCE_CACHE_TS.clear()


def balance_cache_age_sec(venue_id: str) -> Optional[float]:
    vid = str(venue_id or "").lower()
    ts = _BALANCE_CACHE_TS.get(vid)
    if ts is None:
        return None
    return round(max(0.0, time.time() - ts), 3)


def refresh_venue_balances(venue_ids: List[str], *, force: bool = False) -> Dict[str, Any]:
    """Prefetch spot balances for credentialed venues before a live tick."""
    refreshed: List[str] = []
    for raw in venue_ids or []:
        vid = str(raw or "").lower()
        if not vid or vid == "internal" or not venue_has_credentials(vid):
            continue
        if force:
            invalidate_venue_balance_cache(vid)
        parse_spot_balances(vid, dry_run=False, force_refresh=force)
        refreshed.append(vid)
    return {"success": True, "refreshed": refreshed}


def parse_spot_balances(
    venue_id: str,
    *,
    dry_run: Optional[bool] = None,
    force_refresh: bool = False,
) -> Dict[str, float]:
    """Return asset -> free spot balance for a credentialed venue."""
    vid = str(venue_id or "").lower()
    if not venue_has_credentials(vid):
        return {}
    if dry_run is False and not force_refresh:
        cached = _BALANCE_CACHE.get(vid)
        ts = _BALANCE_CACHE_TS.get(vid)
        if cached is not None and ts is not None and (time.time() - ts) < _BALANCE_CACHE_TTL_SEC:
            return dict(cached)
    res = get_account_balance(vid, dry_run=dry_run)
    if not res.get("success"):
        return {}
    body = res.get("body")
    out: Dict[str, float] = {}
    if venue_id == "binance" and isinstance(body, dict):
        for row in body.get("balances") or []:
            if not isinstance(row, dict):
                continue
            sym = str(row.get("asset") or "").upper()
            try:
                free = float(row.get("free") or 0)
            except (TypeError, ValueError):
                free = 0.0
            if sym and free > 0:
                out[sym] = free
        if dry_run is False:
            _BALANCE_CACHE[vid] = dict(out)
            _BALANCE_CACHE_TS[vid] = time.time()
        return out
    items: List[Any] = []
    if isinstance(body, list):
        items = body
    elif isinstance(body, dict):
        for key in ("balances", "data", "result", "assets"):
            if isinstance(body.get(key), list):
                items = body[key]
                break
    for row in items:
        if not isinstance(row, dict):
            continue
        sym = str(row.get("symbol") or row.get("asset") or row.get("currency") or "").upper()
        try:
            free = float(row.get("available") or row.get("free") or row.get("balance") or 0)
        except (TypeError, ValueError):
            free = 0.0
        if sym and free > 0:
            out[sym] = free
    if dry_run is False:
        _BALANCE_CACHE[vid] = dict(out)
        _BALANCE_CACHE_TS[vid] = time.time()
    return out


def can_fund_arb_leg(
    venue_id: str,
    symbol: str,
    side: str,
    *,
    qty: float,
    notional_usd: float,
    buffer_pct: float = 0.03,
) -> Dict[str, Any]:
    """Check live spot balance for one arb leg (buy needs quote, sell needs base coin)."""
    if venue_id == "internal":
        return {"ok": True, "venue_id": venue_id, "side": side}
    side_l = str(side or "").lower()
    bals = parse_spot_balances(venue_id, dry_run=False)
    if side_l == "buy":
        quote = venue_quote_asset(venue_id)
        need = round(float(notional_usd) * (1.0 + buffer_pct), 4)
        free = float(bals.get(quote) or 0)
        return {
            "ok": free >= need,
            "venue_id": venue_id,
            "side": "buy",
            "asset": quote,
            "free": round(free, 8),
            "need": need,
        }
    sym = str(symbol or "").upper()
    need = round(float(qty), 8)
    free = float(bals.get(sym) or 0)
    return {
        "ok": free >= need * (1.0 - buffer_pct),
        "venue_id": venue_id,
        "side": "sell",
        "asset": sym,
        "free": round(free, 8),
        "need": need,
    }


def max_funded_notional_usd(
    symbol: str,
    buy_venue: str,
    sell_venue: str,
    buy_ask: float,
    *,
    configured_usd: float,
    buffer_pct: float = 0.03,
) -> float:
    """Max USD notional both arb legs can fund at ``buy_ask`` (live spot balances)."""
    if buy_ask <= 0 or configured_usd <= 0:
        return 0.0
    if buy_venue == "internal" and sell_venue == "internal":
        return configured_usd
    buy_cap = configured_usd
    if buy_venue != "internal":
        quote = venue_quote_asset(buy_venue)
        free_quote = float(parse_spot_balances(buy_venue, dry_run=False).get(quote) or 0)
        buy_cap = free_quote / (1.0 + buffer_pct)
    sell_cap = configured_usd
    if sell_venue != "internal":
        sym = str(symbol or "").upper()
        free_coin = float(parse_spot_balances(sell_venue, dry_run=False).get(sym) or 0)
        sell_cap = free_coin * buy_ask * (1.0 - buffer_pct)
    return max(0.0, min(float(configured_usd), buy_cap, sell_cap))


def opportunity_funded(opp: Dict[str, Any], *, buffer_pct: float = 0.03) -> Dict[str, Any]:
    """True when both external legs have enough spot inventory for a live arb."""
    symbol = str(opp.get("symbol") or "").upper()
    notional = float(opp.get("notional_usd") or 0)
    buy_price = float(opp.get("buy_ask") or 0)
    qty = round(notional / buy_price, 8) if buy_price > 0 else 0.0
    buy_v = str(opp.get("buy_venue") or "")
    sell_v = str(opp.get("sell_venue") or "")
    buy_chk = can_fund_arb_leg(buy_v, symbol, "buy", qty=qty, notional_usd=notional, buffer_pct=buffer_pct)
    sell_chk = can_fund_arb_leg(sell_v, symbol, "sell", qty=qty, notional_usd=notional, buffer_pct=buffer_pct)
    ok = bool(buy_chk.get("ok")) and bool(sell_chk.get("ok"))
    return {"ok": ok, "qty": qty, "buy": buy_chk, "sell": sell_chk}


def probe_all_venues() -> Dict[str, Any]:
    """Ping public tickers + private account endpoints (paper if no keys) across all venues."""
    cfg = conn.load_connectors_config()
    api_cfg = load_api_config()
    venue_ids = [v["id"] for v in (cfg.get("venues") or []) if isinstance(v, dict) and v.get("id")]
    rows: List[Dict[str, Any]] = []
    for vid in venue_ids:
        pub = conn.fetch_ticker(vid, "BTC", timeout=4.0)
        vapi = (api_cfg.get("venues") or {}).get(vid) or {}
        priv = get_account_balance(vid, dry_run=not (live_allowed() and venue_has_credentials(vid)))
        rows.append({
            "venue_id": vid,
            "public_ticker_ok": pub is not None,
            "live_supported": bool(vapi.get("live_supported", False)),
            "credentials_configured": venue_has_credentials(vid),
            "private_mode": priv.get("mode") or ("live" if priv.get("success") else "error"),
            "private_ok": bool(priv.get("success")),
        })
    return {
        "success": True,
        "probed_at": _iso(),
        "live_allowed": live_allowed(),
        "venue_count": len(rows),
        "public_ok_count": sum(1 for r in rows if r["public_ticker_ok"]),
        "credentials_count": sum(1 for r in rows if r["credentials_configured"]),
        "venues": rows,
    }


def onboard_venue_credentials(
    venue_id: str,
    *,
    api_key: Optional[str] = None,
    api_secret: Optional[str] = None,
    passphrase: Optional[str] = None,
) -> Dict[str, Any]:
    """Store per-venue API credentials in the encrypted vault (admin onboarding)."""
    from backend.services import exchange_secrets_vault_service as vault

    vid = str(venue_id or "").strip().lower()
    if not vid:
        return {"success": False, "error": "missing_venue_id"}
    vcfg = _venue_api_cfg(vid)
    if not vcfg:
        return {"success": False, "error": "unknown_venue", "venue_id": vid}
    key_name, sec_name, pass_name = _secret_names(vid)
    results: Dict[str, Any] = {}
    if api_key is not None and str(api_key).strip():
        results["api_key"] = vault.set_secret(key_name, str(api_key).strip())
    if api_secret is not None and str(api_secret).strip():
        results["api_secret"] = vault.set_secret(sec_name, str(api_secret).strip())
    if passphrase is not None and str(passphrase).strip():
        results["passphrase"] = vault.set_secret(pass_name, str(passphrase).strip())
    if not results:
        return {"success": False, "error": "no_credentials_provided", "venue_id": vid}
    failed = [k for k, v in results.items() if not v.get("success")]
    probe = probe_all_venues()
    row = next((r for r in (probe.get("venues") or []) if r.get("venue_id") == vid), {})
    return {
        "success": not failed,
        "venue_id": vid,
        "stored": list(results.keys()),
        "failed": failed,
        "credentials_configured": bool(row.get("credentials_configured")),
        "private_ok": bool(row.get("private_ok")),
    }


def list_venue_capabilities() -> Dict[str, Any]:
    api_cfg = load_api_config()
    venues = []
    for vid, v in (api_cfg.get("venues") or {}).items():
        if not isinstance(v, dict):
            continue
        venues.append({
            "venue_id": vid,
            "live_supported": bool(v.get("live_supported")),
            "auth": v.get("auth"),
            "endpoints": list((v.get("endpoints") or {}).keys()),
            "credentials_configured": venue_has_credentials(vid),
        })
    return {"success": True, "live_allowed": live_allowed(), "venues": venues}


# Restored from pre-merge branch so both APIs stay callable.
def place_limit_order(
    venue_id: str,
    symbol: str,
    side: str,
    quantity: float,
    price: float,
    *,
    dry_run: Optional[bool] = None,
    quote: Optional[str] = None,
    market: Optional[str] = None,
    client_order_id: Optional[str] = None,
    time_in_force: str = "GTC",
) -> Dict[str, Any]:
    """Place a spot LIMIT (maker) order on a venue (paper-simulated unless live + credentialed)."""
    resolved = resolve_market(venue_id, symbol.upper(), quote)
    if not resolved.get("ok"):
        return {"success": False, "error": resolved.get("error"), "venue_id": venue_id}
    pair = str(market or resolved.get("market") or "")
    side_u = str(side or "buy").upper()
    side_l = side_u.lower()
    qty = round(max(0.0, float(quantity or 0)), 8)
    px = round(max(0.0, float(price or 0)), 8)
    if qty <= 0 or px <= 0:
        return {"success": False, "error": "invalid_quantity_or_price"}
    coid = client_order_id or f"grid-{int(time.time()*1000)}"

    if venue_id == "binance":
        norm = normalize_order_qty(
            venue_id, symbol.upper(), side_l, qty,
            price=px, market=pair, quote=resolved.get("quote"),
        )
        if not norm.get("ok"):
            return {
                "success": False,
                "error": norm.get("error"),
                "venue_id": venue_id,
                "symbol": symbol.upper(),
                "pair": pair,
                "normalize": norm,
            }
        qty = float(norm["quantity"])
        tick = float((norm.get("filters") or {}).get("tick_size") or 0)
        if tick > 0:
            # Floor to tick so PRICE_FILTER accepts; maker bids stay at/below intent.
            px = _quantize_down(px, tick)
            min_px = float((norm.get("filters") or {}).get("min_price") or 0)
            max_px = float((norm.get("filters") or {}).get("max_price") or 0)
            if min_px > 0 and px < min_px:
                px = min_px
            if max_px > 0 and px > max_px:
                px = _quantize_down(max_px, tick)
        tif = str(time_in_force or "GTC").upper()
        if tif not in ("GTC", "IOC", "FOK"):
            tif = "GTC"
        # Binance rejects long float reprs; emit tick-aligned decimals as strings.
        px_s = format(Decimal(str(px)).normalize(), "f") if tick > 0 else str(px)
        qty_s = format(Decimal(str(qty)).normalize(), "f")
        params = {
            "symbol": pair, "side": side_u, "type": "LIMIT", "timeInForce": tif,
            "quantity": qty_s, "price": px_s, "newClientOrderId": coid,
        }
    elif venue_id in ("nonkyc", "xeggex"):
        params = {
            "symbol": pair, "side": side_u.lower(), "type": "limit",
            "quantity": str(qty), "price": str(px), "userProvidedId": coid, "strictValidate": False,
        }
    else:
        params = {"symbol": pair, "side": side_u.lower(), "type": "limit",
                  "quantity": str(qty), "price": str(px)}

    res = venue_api_request(venue_id, "order_limit", params, dry_run=dry_run)
    res.setdefault("venue_id", venue_id)
    res.setdefault("symbol", symbol.upper())
    res.setdefault("side", side_u.lower())
    res.setdefault("quantity", qty)
    res.setdefault("price", px)
    res.setdefault("pair", pair)
    res.setdefault("client_order_id", coid)
    if res.get("simulated"):
        res.setdefault("order_id", f"paper-{venue_id}-{coid}")
    else:
        body = res.get("body")
        if isinstance(body, dict):
            res["order_id"] = body.get("orderId") or body.get("id") or body.get("_id")
        if res.get("success"):
            res.setdefault("mode", "live")
        elif not res.get("error"):
            res["error"] = extract_order_error(res) or "limit_order_failed"
    return res


def cancel_order(venue_id: str, symbol: str, order_id: str, *,
                 dry_run: Optional[bool] = None, market: Optional[str] = None,
                 quote: Optional[str] = None) -> Dict[str, Any]:
    """Cancel an open order by id."""
    pair = str(market or "")
    if not pair:
        resolved = resolve_market(venue_id, symbol.upper(), quote)
        pair = str(resolved.get("market") or "") if resolved.get("ok") else ""
    if venue_id == "binance":
        params: Dict[str, Any] = {"symbol": pair, "orderId": order_id}
    else:
        params = {"symbol": pair, "id": order_id}
    res = venue_api_request(venue_id, "cancel_order", params, dry_run=dry_run)
    res.setdefault("venue_id", venue_id)
    res.setdefault("order_id", order_id)
    return res


def get_open_orders(venue_id: str, symbol: str = "", *,
                    dry_run: Optional[bool] = None, market: Optional[str] = None,
                    quote: Optional[str] = None) -> Dict[str, Any]:
    """List open orders for a venue/symbol."""
    pair = str(market or "")
    if not pair and symbol:
        resolved = resolve_market(venue_id, symbol.upper(), quote)
        pair = str(resolved.get("market") or "") if resolved.get("ok") else ""
    params: Dict[str, Any] = {}
    if pair:
        params["symbol"] = pair
    res = venue_api_request(venue_id, "open_orders", params, dry_run=dry_run)
    res.setdefault("venue_id", venue_id)
    if res.get("simulated"):
        res.setdefault("orders", [])
    return res


def get_order_status(venue_id: str, symbol: str, order_id: Any, *,
                     dry_run: Optional[bool] = None, market: Optional[str] = None,
                     quote: Optional[str] = None) -> Dict[str, Any]:
    """Look up a single order and normalize its state."""
    pair = str(market or "")
    if not pair and symbol:
        resolved = resolve_market(venue_id, symbol.upper(), quote)
        pair = str(resolved.get("market") or "") if resolved.get("ok") else ""
    if venue_id == "binance":
        params: Dict[str, Any] = {"symbol": pair, "orderId": order_id}
    else:
        params = {"id": order_id}
        if pair:
            params["symbol"] = pair
    res = venue_api_request(venue_id, "order_status", params, dry_run=dry_run)
    res.setdefault("venue_id", venue_id)
    res.setdefault("order_id", order_id)
    body = res.get("body") if isinstance(res.get("body"), dict) else {}
    status = str(body.get("status") or body.get("state") or "").upper()
    try:
        exec_qty = float(body.get("executedQty") or body.get("executedQuantity")
                         or body.get("cumQty") or body.get("filledQuantity") or 0)
    except (TypeError, ValueError):
        exec_qty = 0.0
    try:
        orig_qty = float(body.get("origQty") or body.get("quantity")
                         or body.get("origQuantity") or 0)
    except (TypeError, ValueError):
        orig_qty = 0.0
    is_filled = status in ("FILLED",) or (orig_qty > 0 and exec_qty >= orig_qty * 0.999)
    is_resting = status in ("NEW", "OPEN", "ACTIVE", "PARTIALLY_FILLED", "PARTIALLYFILLED", "PENDING")
    ok = bool(res.get("success"))
    res["order_status"] = status
    res["executed_qty"] = exec_qty
    res["filled"] = ok and is_filled
    res["resting"] = ok and is_resting
    return res

