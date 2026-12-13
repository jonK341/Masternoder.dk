"""MasterNoder custodial crypto exchange — 25 assets, fees, tax records, lawful bonuses."""
from __future__ import annotations

import hashlib
import hmac
import json
import math
import os
import threading
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone, timedelta
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR
from typing import Any, Dict, List, Optional, Tuple

_LOCK = threading.RLock()
_BASE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_CONFIG_PATH = os.path.join(_BASE, "data", "crypto_exchange_config.json")
_DATA_DIR = os.path.join(_BASE, "data", "crypto_exchange")
if os.environ.get("EXCHANGE_DEV_PAPER", "").strip().lower() in ("1", "true", "yes"):
    _DATA_DIR = _DATA_DIR + "_PAPER"
    os.makedirs(_DATA_DIR, exist_ok=True)
_WALLETS_DIR = os.path.join(_DATA_DIR, "wallets")
_ORDERS_PATH = os.path.join(_DATA_DIR, "orders.json")
_TRADES_PATH = os.path.join(_DATA_DIR, "trades.jsonl")
_TAX_PATH = os.path.join(_DATA_DIR, "tax_ledger.jsonl")
_BONUS_PATH = os.path.join(_DATA_DIR, "bonus_claims.json")
_TREASURY_PATH = os.path.join(_DATA_DIR, "fee_treasury.json")
_PRICE_CACHE_PATH = os.path.join(_DATA_DIR, "price_cache.json")
_PAYPAL_CRYPTO_ORDERS_PATH = os.path.join(_DATA_DIR, "paypal_crypto_orders.json")
_PAYPAL_MN2_ORDERS_PATH = os.path.join(_DATA_DIR, "paypal_mn2_orders.json")
_AUDIT_PATH = os.path.join(_DATA_DIR, "audit_log.jsonl")
_STABLE_QUOTES = frozenset({"USDC", "USDT"})


def _iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _read_json(path: str, default: Any) -> Any:
    if not os.path.isfile(path):
        return default
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def _write_json(path: str, data: Any, *, retries: int = 8) -> None:
    """Atomic JSON write with retry — avoids WinError 5 when multiple processes touch wallets."""
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    payload = json.dumps(data, indent=2)
    # Unique temp name per write: a shared "<path>.tmp" let two processes truncate each other's file.
    tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.{uuid.uuid4().hex[:8]}.tmp"
    last_err: Optional[BaseException] = None
    for attempt in range(max(1, retries)):
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(payload)
            os.replace(tmp, path)
            return
        except OSError as exc:
            last_err = exc
            if attempt + 1 >= retries:
                break
            time.sleep(min(0.25, 0.02 * (2 ** attempt)))
            try:
                if os.path.isfile(tmp):
                    os.remove(tmp)
            except OSError:
                pass
    if last_err is not None:
        raise last_err


def _append_jsonl(path: str, row: dict) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(row, default=str) + "\n")


def load_config() -> Dict[str, Any]:
    cfg = _read_json(_CONFIG_PATH, {})
    return cfg if isinstance(cfg, dict) else {}


def _asset_map(cfg: Optional[Dict] = None) -> Dict[str, dict]:
    cfg = cfg or load_config()
    return {a["symbol"]: a for a in (cfg.get("assets") or []) if a.get("symbol")}


def _quote_currencies(cfg: Optional[Dict] = None) -> List[str]:
    cfg = cfg or load_config()
    quotes = [str(q).strip().upper() for q in (cfg.get("quote_currencies") or ["MN2", "COINS"])]
    return [q for q in quotes if q] or ["MN2", "COINS"]


def _mn2_usd() -> float:
    try:
        from backend.services.mn2_chainz import chainz_ticker_usd
        t = chainz_ticker_usd()
        if t and float(t) > 0:
            return float(t)
    except Exception:
        pass
    return float(_asset_map().get("MN2", {}).get("base_price_usd") or 0.05)


def _price_usd(symbol: str, cfg: Optional[Dict] = None) -> float:
    cfg = cfg or load_config()
    assets = _asset_map(cfg)
    asset = assets.get(symbol)
    if not asset:
        return 0.0
    base = float(asset.get("base_price_usd") or 0)
    cache = _read_json(_PRICE_CACHE_PATH, {})
    drift = float(cache.get(symbol, 1.0) or 1.0)
    return round(base * drift, 12)


def _stable_cross_rate(symbol: str, quote: str, cfg: Optional[Dict] = None) -> float:
    """USDC↔USDT and other stable-quoted prices via USD peg (with cache drift)."""
    sym_usd = _price_usd(symbol, cfg)
    quote_usd = _price_usd(quote, cfg)
    if sym_usd <= 0 or quote_usd <= 0:
        return 0.0
    return sym_usd / quote_usd


def _price_in_quote(symbol: str, quote: str, cfg: Optional[Dict] = None) -> float:
    usd = _price_usd(symbol, cfg)
    if quote == "MN2":
        mn2 = _mn2_usd()
        return usd / mn2 if mn2 > 0 else 0.0
    if quote == "COINS":
        mn2_cfg = _read_json(os.path.join(_BASE, "data", "mn2_config.json"), {})
        cpm = float(mn2_cfg.get("coins_per_mn2") or 100)
        return _price_in_quote(symbol, "MN2", cfg) * cpm
    if quote in _STABLE_QUOTES:
        return _stable_cross_rate(symbol, quote, cfg)
    return 0.0


def _wallet_path(user_id: str) -> str:
    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in str(user_id))
    return os.path.join(_WALLETS_DIR, f"{safe}.json")


def _ensure_catalog_asset_slots(assets: Dict[str, Any], cfg: Optional[Dict] = None) -> Tuple[Dict[str, float], bool]:
    """Guarantee every tradeable catalog coin exists in the custodial wallet map."""
    cfg = cfg or load_config()
    out: Dict[str, float] = {}
    changed = False
    for raw_sym, raw_amt in (assets or {}).items():
        sym = str(raw_sym or "").strip().upper()
        if not sym:
            continue
        try:
            out[sym] = round(float(raw_amt or 0), 12)
        except (TypeError, ValueError):
            out[sym] = 0.0
            changed = True
    for sym in _asset_map(cfg):
        if sym == "MN2":
            continue
        if sym not in out:
            out[sym] = 0.0
            changed = True
    for stable in _STABLE_QUOTES:
        if stable not in out:
            out[stable] = 0.0
            changed = True
    return out, changed


def _wallet_rows(assets: Dict[str, float], mn2_balance: float, cfg: Optional[Dict] = None) -> List[Dict[str, Any]]:
    """Ordered per-coin wallet rows for profiles, agents, and exchange UI."""
    cfg = cfg or load_config()
    rows: List[Dict[str, Any]] = []
    for a in cfg.get("assets") or []:
        if not isinstance(a, dict):
            continue
        sym = str(a.get("symbol") or "").strip().upper()
        if not sym:
            continue
        bal = float(mn2_balance or 0) if sym == "MN2" else float(assets.get(sym) or 0)
        price = float(_price_usd(sym, cfg) or 0)
        rows.append({
            "symbol": sym,
            "name": a.get("name") or sym,
            "type": a.get("type") or "crypto",
            "category": a.get("category") or "",
            "decimals": int(a.get("decimals") or 8),
            "balance": round(bal, 12),
            "price_usd": round(price, 8),
            "usd_value": round(bal * price, 4),
        })
    return rows


# ---- concurrency primitives -----------------------------------------------------------------
# Gunicorn runs several worker processes (two units, 7 workers), so a threading lock alone does
# not stop two workers from interleaving a read-modify-write. Everything that moves a balance
# takes a cross-process flock (re-entrant per thread, shared with the points store).

_NUM_EPS = 1e-12

@contextmanager
def _xlock(name: str):
    from backend.services.unified_points_database import _cross_process_lock

    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in str(name))
    with _cross_process_lock(os.path.join(_DATA_DIR, "locks", safe + ".lock")):
        yield

@contextmanager
def _exchange_txn():
    """Global exchange lock: swaps, limit-order create/match/cancel, bonus claims."""
    with _LOCK:
        with _xlock("exchange"):
            yield

@contextmanager
def _wallet_txn(user_id: str):
    """Lock one custodial wallet file; yields its path. Leaf lock: never take another lock inside."""
    path = _wallet_path(user_id)
    with _LOCK:
        with _xlock("wallet_" + os.path.basename(path)[:-5]):
            yield path

def _as_number(value: Any) -> Optional[float]:
    """float(value) when it is a finite number, else None (NaN/inf/garbage never reach money math)."""
    if isinstance(value, bool):
        return None
    try:
        x = float(value)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None

def _ceil_dp(x: float, dp: int = 8) -> float:
    q = Decimal(1).scaleb(-dp)
    return float(Decimal(repr(float(x))).quantize(q, rounding=ROUND_CEILING))

def _floor_dp(x: float, dp: int = 8) -> float:
    q = Decimal(1).scaleb(-dp)
    return float(Decimal(repr(float(x))).quantize(q, rounding=ROUND_FLOOR))

def _wallet_default() -> Dict[str, Any]:
    return {"assets": {}, "staking": {}, "bonus": {}, "volume_usd_30d": 0}

def _read_wallet_strict(path: str) -> Dict[str, Any]:
    """Wallet file for a read-modify-write. A missing file is a new wallet; an unreadable one raises.

    _read_json() returns its default on any parse error, which would turn a damaged wallet into an
    empty one and then overwrite it. Writers must never do that with someone's balance.
    """
    if not os.path.isfile(path):
        return _wallet_default()
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception as exc:
        raise RuntimeError("wallet_unreadable") from exc
    if not isinstance(data, dict):
        raise RuntimeError("wallet_unreadable")
    for key in ("assets", "staking", "bonus"):
        if not isinstance(data.get(key), dict):
            data[key] = {}
    data.setdefault("volume_usd_30d", 0)
    return data

_VOLUME_WINDOW_SEC = 30 * 86400

def _volume_30d(data: Dict[str, Any]) -> float:
    events = data.get("volume_events")
    if isinstance(events, list):
        now = time.time()
        total = 0.0
        for ev in events:
            try:
                if now - float(ev[0]) <= _VOLUME_WINDOW_SEC:
                    total += float(ev[1])
            except (TypeError, ValueError, IndexError):
                continue
        return round(total, 4)
    return float(data.get("volume_usd_30d") or 0)

def _wallet_volume_30d(user_id: str) -> float:
    return _volume_30d(_read_json(_wallet_path(user_id), {}) or {})

def _debit_quote_balance(user_id: str, quote: str, amount: float, source: str, meta: dict) -> Optional[str]:
    """Atomically take amount (> 0) of a quote currency. Returns None on success, else an error code.

    MN2/COINS go through unified_points_db.spend_points (balance check and write under one lock, durable
    idempotency by reference); USDC/USDT use the custodial wallet under its own lock.
    """
    amt = _as_number(amount)
    if amt is None or amt <= 0:
        return "invalid_amount"
    if _is_wallet_quote(quote):
        try:
            _adjust_balance(user_id, quote, -amt)
            return None
        except ValueError as exc:
            return f"insufficient_{quote.lower()}" if str(exc).startswith("insufficient_") else str(exc)
    field = _quote_balance_field(quote)
    if not field:
        return "invalid_quote"
    from backend.services.unified_points_database import unified_points_db

    res = unified_points_db.spend_points(user_id, field, amt, source=source, metadata=meta)
    if res.get("success"):
        return None
    if res.get("error") == "insufficient_funds":
        return f"insufficient_{quote.lower()}"
    return str(res.get("error") or "debit_failed")

def _debit_symbol_balance(user_id: str, symbol: str, amount: float, source: str, meta: dict) -> Optional[str]:
    """Atomic debit of an exchange coin (MN2 lives in the points store, the rest in the custodial wallet)."""
    if _is_mn2_symbol(symbol):
        return _debit_quote_balance(user_id, "MN2", amount, source, meta)
    amt = _as_number(amount)
    if amt is None or amt <= 0:
        return "invalid_amount"
    try:
        _adjust_balance(user_id, symbol, -amt)
        return None
    except ValueError as exc:
        return f"insufficient_{str(symbol).lower()}" if str(exc).startswith("insufficient_") else str(exc)

# ---- price feed health ----------------------------------------------------------------------

_DEFAULT_PRICE_MAX_AGE_SEC = 6 * 3600

def price_feed_status(cfg: Optional[Dict] = None) -> Dict[str, Any]:
    """Age of the live price drift cache (price_cache.json) and whether swaps should be refused.

    The cache is only rewritten by the live-price / treasury sync daemons. If they stop, internal prices
    freeze at an old market level and anyone can trade against the stale quote, so quote_swap refuses
    non-stable assets once the cache is older than price_guard.max_age_sec (default 6 h).
    """
    cfg = cfg or load_config()
    guard = cfg.get("price_guard") if isinstance(cfg.get("price_guard"), dict) else {}
    max_age = _as_number(guard.get("max_age_sec"))
    max_age = float(max_age) if max_age and max_age > 0 else float(_DEFAULT_PRICE_MAX_AGE_SEC)
    enforce = bool(guard.get("enforce", True))
    try:
        age: Optional[float] = max(0.0, time.time() - os.path.getmtime(_PRICE_CACHE_PATH))
    except OSError:
        age = None
    return {
        "source": "live_cache" if age is not None else "config_base",
        "age_sec": round(age, 1) if age is not None else None,
        "max_age_sec": max_age,
        "stale": bool(age is not None and age > max_age),
        "enforced": enforce,
    }

def _stale_price_error(sym: str, cfg: Dict) -> Optional[Dict[str, Any]]:
    if sym in _STABLE_QUOTES or sym == "MN2":
        return None
    st = price_feed_status(cfg)
    if st["stale"] and st["enforced"]:
        return {"success": False, "error": "price_feed_stale", "price_age_sec": st["age_sec"], "max_age_sec": st["max_age_sec"]}
    return None

def _volume_24h_by_symbol(limit_lines: int = 3000) -> Dict[str, float]:
    """USD volume per symbol over the last 24 h, from the tail of trades.jsonl."""
    out: Dict[str, float] = {}
    if not os.path.isfile(_TRADES_PATH):
        return out
    cutoff = datetime.now(timezone.utc) - timedelta(hours=24)
    try:
        with open(_TRADES_PATH, "r", encoding="utf-8") as f:
            lines = f.readlines()[-limit_lines:]
    except OSError:
        return out
    for line in lines:
        try:
            t = json.loads(line)
        except Exception:
            continue
        ts = _parse_iso(t.get("ts"))
        if not ts or ts < cutoff:
            continue
        usd = t.get("usd_value")
        if usd is None:
            try:
                usd = float(t.get("amount") or 0) * _price_usd(str(t.get("symbol") or ""))
            except (TypeError, ValueError):
                usd = 0
        try:
            out[t.get("symbol")] = out.get(t.get("symbol"), 0.0) + float(usd or 0)
        except (TypeError, ValueError):
            continue
    return out

_SWAP_IDS_MAX = 3000

def _swap_ids_path() -> str:
    return os.path.join(_DATA_DIR, "swap_ids.json")

def _swap_seen(uid: str, quote_id: str) -> Optional[Dict[str, Any]]:
    rows = _read_json(_swap_ids_path(), {})
    hit = rows.get(f"{uid}:{quote_id}") if isinstance(rows, dict) else None
    return hit if isinstance(hit, dict) else None

def _swap_remember(uid: str, quote_id: str, trade: Dict[str, Any]) -> None:
    rows = _read_json(_swap_ids_path(), {})
    if not isinstance(rows, dict):
        rows = {}
    rows[f"{uid}:{quote_id}"] = trade
    if len(rows) > _SWAP_IDS_MAX:
        for old in list(rows)[: len(rows) - _SWAP_IDS_MAX]:
            rows.pop(old, None)
    _write_json(_swap_ids_path(), rows)

_MAX_OPEN_ORDERS_PER_USER = 50

def _credit_symbol_balance(user_id: str, symbol: str, amount: float, source: str, meta: dict) -> None:
    """Credit an exchange coin; MN2 goes to the points store like every other MN2 movement."""
    _adjust_symbol_balance(user_id, symbol, amount, source, meta)

def _alias(user_id: Any) -> str:
    """Stable short alias for a user id, so public feeds do not hand out account ids."""
    key = (os.environ.get("SECRET_KEY") or "mn-exchange-public-alias").encode()
    return "u_" + hmac.new(key, str(user_id or "").encode(), hashlib.sha256).hexdigest()[:8]


def get_wallet(user_id: str) -> Dict[str, Any]:
    uid = str(user_id or "").strip()
    if not uid:
        return {"success": False, "error": "user_id required"}
    cfg = load_config()
    path = _wallet_path(uid)
    try:
        data = _read_wallet_strict(path)
        raw_assets = data.get("assets") if isinstance(data.get("assets"), dict) else {}
        assets, changed = _ensure_catalog_asset_slots(raw_assets, cfg)
        if changed or not os.path.isfile(path):
            # Persist the coin slots under the wallet lock and re-read, so a concurrent balance
            # change is never overwritten by this (possibly stale) copy.
            with _wallet_txn(uid):
                data = _read_wallet_strict(path)
                assets, _changed = _ensure_catalog_asset_slots(data.get("assets") or {}, cfg)
                data["assets"] = assets
                _write_json(path, data)
    except RuntimeError as exc:
        return {"success": False, "error": str(exc)}
    try:
        mn2_balance = _get_quote_balance(uid, "MN2")
    except Exception:
        mn2_balance = 0.0
    try:
        coins_balance = _get_quote_balance(uid, "COINS")
    except Exception:
        coins_balance = 0.0
    wallets = _wallet_rows(assets, mn2_balance, cfg)
    total_usd = round(sum(float(r.get("usd_value") or 0) for r in wallets), 4)
    return {
        "success": True,
        "user_id": uid,
        "assets": assets,
        "wallets": wallets,
        "wallet_count": len(wallets),
        "total_usd": total_usd,
        "mn2_balance": round(mn2_balance, 8),
        "coins_balance": round(coins_balance, 8),
        "staking": data.get("staking") or {},
        "bonus": data.get("bonus") or {},
        "volume_usd_30d": _volume_30d(data),
    }


def ensure_agent_wallets() -> Dict[str, Any]:
    """Create/refresh custodial wallets for every exchange agent with all catalog coins."""
    cfg = load_config()
    agents_cfg = cfg.get("agent_trading") if isinstance(cfg.get("agent_trading"), dict) else {}
    ensured: List[str] = []
    for row in agents_cfg.get("agents") or []:
        if not isinstance(row, dict):
            continue
        aid = str(row.get("id") or "").strip()
        if not aid:
            continue
        get_wallet(aid)
        ensured.append(aid)
    # Sales / pool liquidity accounts also need full coin slots.
    for extra in ("exchange_sales_pool", "platform_treasury", "exchange_mn2_pool_reserve"):
        get_wallet(extra)
        if extra not in ensured:
            ensured.append(extra)
    return {"success": True, "ensured": ensured, "count": len(ensured)}


def _save_wallet(user_id: str, data: dict) -> None:
    """Whole-file save. Callers must hold _wallet_txn(user_id) and have read the file inside it."""
    _write_json(_wallet_path(user_id), data)


def _get_balance(user_id: str, symbol: str) -> float:
    data = _read_json(_wallet_path(user_id), {}) or {}
    assets = data.get("assets") if isinstance(data.get("assets"), dict) else {}
    try:
        return float(assets.get(str(symbol).strip().upper()) or 0)
    except (TypeError, ValueError):
        return 0.0


def _set_balance(user_id: str, symbol: str, amount: float) -> None:
    with _wallet_txn(user_id) as path:
        data = _read_wallet_strict(path)
        data["assets"][symbol] = round(float(amount), 12)
        _write_json(path, data)


def _adjust_balance(user_id: str, symbol: str, delta: float) -> float:
    """Atomic add/subtract on one custodial coin balance; raises ValueError("insufficient_<SYM>") on overdraw."""
    sym = str(symbol or "").strip().upper()
    d = _as_number(delta)
    if d is None or not sym:
        raise ValueError("invalid_amount")
    with _wallet_txn(user_id) as path:
        data = _read_wallet_strict(path)
        assets, _changed = _ensure_catalog_asset_slots(data.get("assets") or {})
        new = round(float(assets.get(sym) or 0) + d, 12)
        if new < -_NUM_EPS:
            raise ValueError(f"insufficient_{sym}")
        assets[sym] = max(0.0, new)
        data["assets"] = assets
        _write_json(path, data)
        return assets[sym]


def _is_wallet_quote(quote: str) -> bool:
    return quote in _STABLE_QUOTES


def _quote_balance_field(quote: str) -> Optional[str]:
    if quote == "MN2":
        return "mn2_balance"
    if quote == "COINS":
        return "coins"
    return None


def _get_quote_balance(user_id: str, quote: str) -> float:
    if _is_wallet_quote(quote):
        return _get_balance(user_id, quote)
    field = _quote_balance_field(quote)
    if not field:
        return 0.0
    from backend.services.unified_points_database import unified_points_db
    bal = unified_points_db.get_all_points(user_id).get("points") or {}
    return float(bal.get(field) or 0)


def _adjust_quote_balance(user_id: str, quote: str, delta: float, source: str, meta: dict) -> None:
    d = _as_number(delta)
    if d is None:
        raise ValueError("invalid_amount")
    if d == 0:
        return
    if d < 0:
        err = _debit_quote_balance(user_id, quote, -d, source, meta)
        if err:
            raise ValueError(err)
        return
    if _is_wallet_quote(quote):
        _adjust_balance(user_id, quote, d)
        return
    field = _quote_balance_field(quote)
    if not field:
        raise ValueError("invalid_quote")
    from backend.services.unified_points_database import unified_points_db

    res = unified_points_db.add_points(user_id, field, d, source=source, metadata=meta)
    if isinstance(res, dict) and res.get("success") is False:
        raise ValueError(str(res.get("error") or "credit_failed"))


def _is_mn2_symbol(symbol: str) -> bool:
    return (symbol or "").strip().upper() == "MN2"


def _get_symbol_balance(user_id: str, symbol: str) -> float:
    if _is_mn2_symbol(symbol):
        return _get_quote_balance(user_id, "MN2")
    return _get_balance(user_id, symbol)


def _adjust_symbol_balance(user_id: str, symbol: str, delta: float, source: str, meta: dict) -> None:
    if _is_mn2_symbol(symbol):
        _adjust_quote_balance(user_id, "MN2", delta, source, meta)
        return
    _adjust_balance(user_id, symbol, delta)


def _fee_quote_to_mn2(fee_quote: float, quote: str, cfg: Optional[Dict] = None) -> float:
    if quote == "MN2":
        return fee_quote
    if quote == "COINS":
        cpm = float(_read_json(os.path.join(_BASE, "data", "mn2_config.json"), {}).get("coins_per_mn2") or 100)
        return fee_quote / max(cpm, 1)
    if quote in _STABLE_QUOTES:
        return fee_quote * _price_usd(quote, cfg) / max(_mn2_usd(), 1e-12)
    return 0.0


def _fee_quote_to_usd(fee_quote: float, quote: str, cfg: Optional[Dict] = None) -> float:
    if quote == "MN2":
        return fee_quote * _mn2_usd()
    if quote in _STABLE_QUOTES:
        return fee_quote * _price_usd(quote, cfg)
    return 0.0


def _fee_bps(side: str, is_maker: bool, cfg: dict, user_id: str) -> int:
    fees = cfg.get("platform_fees") or {}
    base = int(fees.get("maker_fee_bps" if is_maker else "taker_fee_bps") or 10)
    vol = _wallet_volume_30d(user_id)
    rebate = 0
    for tier in sorted((cfg.get("rewards") or {}).get("volume_tiers") or [], key=lambda t: t.get("min_volume_usd", 0), reverse=True):
        if vol >= float(tier.get("min_volume_usd") or 0):
            rebate = int(tier.get("fee_rebate_bps") or 0)
            break
    if is_maker:
        rebate += int((cfg.get("rewards") or {}).get("maker_rebate_bps") or 0)
    return max(0, base - rebate)


def _record_tax(user_id: str, symbol: str, side: str, amount: float, usd_value: float, fee_usd: float) -> None:
    cfg = load_config()
    tax_cfg = cfg.get("tax") or {}
    if not tax_cfg.get("enabled"):
        return
    rate_bps = int(tax_cfg.get("capital_gains_rate_bps") or 0)
    taxable = usd_value if side == "sell" else 0.0
    record = {
        "ts": _iso(),
        "user_id": user_id,
        "symbol": symbol,
        "side": side,
        "amount": amount,
        "usd_value": round(usd_value, 4),
        "fee_usd": round(fee_usd, 4),
        "taxable_gain_usd": round(taxable, 4),
        "reference_rate_bps": rate_bps,
        "jurisdiction": tax_cfg.get("jurisdiction_label") or cfg.get("jurisdiction"),
    }
    _append_jsonl(_TAX_PATH, record)


def _collect_fee(fee_mn2: float) -> None:
    fee = _as_number(fee_mn2)
    if fee is None or fee <= 0:
        return
    with _LOCK:
        with _xlock("treasury"):
            tre = _read_json(_TREASURY_PATH, {"total_fees_mn2": 0, "updated_at": None})
            tre["total_fees_mn2"] = round(float(tre.get("total_fees_mn2") or 0) + fee, 8)
            tre["updated_at"] = _iso()
            _write_json(_TREASURY_PATH, tre)


def _add_volume(user_id: str, usd: float) -> None:
    """Add traded volume to a rolling 30-day window (the old counter never decayed)."""
    usd = _as_number(usd)
    if usd is None or usd <= 0:
        return
    with _wallet_txn(user_id) as path:
        data = _read_wallet_strict(path)
        now = time.time()
        events = data.get("volume_events")
        if not isinstance(events, list):
            legacy = float(data.get("volume_usd_30d") or 0)
            events = [[now, legacy]] if legacy > 0 else []
        events = [e for e in events if isinstance(e, list) and len(e) == 2 and now - float(e[0]) <= _VOLUME_WINDOW_SEC]
        events.append([now, round(usd, 4)])
        if len(events) > 400:
            head, tail = events[:100], events[100:]
            events = [[head[-1][0], round(sum(float(e[1]) for e in head), 4)]] + tail
        data["volume_events"] = events
        data["volume_usd_30d"] = round(sum(float(e[1]) for e in events), 4)
        _write_json(path, data)


def _emit(event: str, **kwargs) -> None:
    try:
        from backend.services.activity_events_service import emit
        emit(event, **kwargs)
    except Exception:
        pass


def _last_audit_hash() -> str:
    if not os.path.isfile(_AUDIT_PATH):
        return "genesis"
    last = None
    try:
        with open(_AUDIT_PATH, "rb") as f:
            for raw in f:
                raw = raw.strip()
                if raw:
                    last = raw
    except OSError:
        return "genesis"
    if not last:
        return "genesis"
    try:
        return json.loads(last).get("hash") or "genesis"
    except Exception:
        return "genesis"


def _audit(action: str, *, user_id: str = "", amount_usd: float = 0.0, **fields: Any) -> None:
    """Append a hash-chained audit record. Best-effort, never raises."""
    cfg = load_config()
    if not (cfg.get("audit") or {}).get("enabled", True):
        return
    try:
        with _LOCK:
            prev_hash = _last_audit_hash()
            record = {
                "ts": _iso(),
                "action": action,
                "user_id": str(user_id or ""),
                "amount_usd": round(float(amount_usd or 0), 6),
                "data": fields,
                "prev_hash": prev_hash,
            }
            digest_src = json.dumps(
                {k: record[k] for k in ("ts", "action", "user_id", "amount_usd", "data", "prev_hash")},
                sort_keys=True,
                default=str,
            )
            record["hash"] = hashlib.sha256(digest_src.encode("utf-8")).hexdigest()
            _append_jsonl(_AUDIT_PATH, record)
    except Exception:
        pass


def get_audit_tail(limit: int = 50) -> Dict[str, Any]:
    limit = max(1, min(int(limit or 50), 500))
    if not os.path.isfile(_AUDIT_PATH):
        return {"success": True, "records": [], "count": 0}
    rows: List[Dict[str, Any]] = []
    with open(_AUDIT_PATH, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except Exception:
                pass
    return {"success": True, "records": rows[-limit:][::-1], "count": len(rows)}


def verify_audit_chain() -> Dict[str, Any]:
    """Recompute the hash chain to confirm the audit log was not tampered with."""
    if not os.path.isfile(_AUDIT_PATH):
        return {"success": True, "valid": True, "count": 0}
    prev = "genesis"
    count = 0
    with open(_AUDIT_PATH, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                record = json.loads(line)
            except Exception:
                return {"success": True, "valid": False, "count": count, "error": "corrupt_record"}
            count += 1
            if record.get("prev_hash") != prev:
                return {"success": True, "valid": False, "count": count, "error": "broken_chain"}
            digest_src = json.dumps(
                {k: record.get(k) for k in ("ts", "action", "user_id", "amount_usd", "data", "prev_hash")},
                sort_keys=True,
                default=str,
            )
            expected = hashlib.sha256(digest_src.encode("utf-8")).hexdigest()
            if expected != record.get("hash"):
                return {"success": True, "valid": False, "count": count, "error": "hash_mismatch"}
            prev = record.get("hash")
    return {"success": True, "valid": True, "count": count}


def _parse_iso(ts: str) -> Optional[datetime]:
    try:
        return datetime.fromisoformat(str(ts or "").replace("Z", "+00:00"))
    except Exception:
        return None


def _validate_paypal_capture(capture: Dict[str, Any], expected_usd: float, *, expected_currency: str = "USD") -> Optional[str]:
    if not capture.get("success"):
        return capture.get("error") or "PayPal capture failed"
    try:
        paid = round(float(capture.get("amount") or 0), 2)
    except (TypeError, ValueError):
        return "invalid_capture_amount"
    expected = round(float(expected_usd or 0), 2)
    currency = str(capture.get("currency") or expected_currency).upper()
    if currency != expected_currency.upper():
        return "capture_currency_mismatch"
    if paid + 0.01 < expected:
        return "capture_amount_mismatch"
    return None


def list_casino_stake_assets() -> List[Dict[str, Any]]:
    """Public catalog of exchange coins that can be used as casino stake currencies."""
    cfg = load_config()
    out: List[Dict[str, Any]] = []
    for a in cfg.get("assets") or []:
        if not isinstance(a, dict):
            continue
        sym = str(a.get("symbol") or "").strip().upper()
        if not sym:
            continue
        decimals = int(a.get("decimals") or 8)
        min_trade = float(a.get("min_trade") or 0.001)
        price = float(_price_usd(sym, cfg) or 0)
        # Cap single bet around ~$50 USD equivalent (floor at 100× min_trade).
        max_by_usd = (50.0 / price) if price > 0 else min_trade * 100
        max_bet = max(min_trade * 100, max_by_usd)
        out.append({
            "symbol": sym.lower(),
            "label": sym,
            "name": a.get("name") or sym,
            "decimals": decimals,
            "min_bet": round(min_trade, 12),
            "max_bet": round(max_bet, 12),
            "price_usd": round(price, 8),
            "category": a.get("category") or "",
        })
    return out


def get_symbol_balance(user_id: str, symbol: str) -> float:
    """Public balance lookup (MN2 via points; other coins via custodial wallet)."""
    return float(_get_symbol_balance(user_id, (symbol or "").strip().upper()) or 0)


def adjust_symbol_balance(
    user_id: str,
    symbol: str,
    delta: float,
    *,
    source: str = "casino_exchange",
    meta: Optional[Dict[str, Any]] = None,
) -> float:
    """Public wallet adjustment for casino stakes/payouts on exchange assets."""
    sym = (symbol or "").strip().upper()
    _adjust_symbol_balance(user_id, sym, float(delta), source, meta or {})
    return get_symbol_balance(user_id, sym)


def get_catalog() -> Dict[str, Any]:
    cfg = load_config()
    assets = []
    for a in cfg.get("assets") or []:
        sym = a.get("symbol")
        assets.append({
            **a,
            "price_usd": _price_usd(sym, cfg),
            "price_mn2": _price_in_quote(sym, "MN2", cfg),
            "price_coins": _price_in_quote(sym, "COINS", cfg),
            "price_usdt": _price_in_quote(sym, "USDT", cfg),
            "price_usdc": _price_in_quote(sym, "USDC", cfg),
        })
    quotes = _quote_currencies(cfg)
    stable_markets = None
    try:
        from backend.services.exchange_stable_markets_service import stable_markets_status
        stable_markets = stable_markets_status()
    except Exception:
        stable_markets = cfg.get("stable_markets")
    return {
        "success": True,
        "enabled": bool(cfg.get("enabled", True)),
        "name": cfg.get("name"),
        "jurisdiction": cfg.get("jurisdiction"),
        "legal_notice": cfg.get("legal_notice"),
        "quote_currencies": quotes,
        "default_quote": cfg.get("default_quote") or "MN2",
        "fees": cfg.get("platform_fees"),
        "tax": cfg.get("tax"),
        "lawful_bonus": cfg.get("lawful_bonus"),
        "rewards": cfg.get("rewards"),
        "assets": assets,
        "asset_count": len(assets),
        "mn2_usd": _mn2_usd(),
        "stable_markets": stable_markets,
        "price_feed": price_feed_status(cfg),
    }


def get_ticker(symbol: str, _volumes: Optional[Dict[str, float]] = None) -> Dict[str, Any]:
    sym = (symbol or "").strip().upper()
    assets = _asset_map()
    if sym not in assets:
        return {"success": False, "error": "unknown_asset"}
    cfg = load_config()
    vols = _volumes if _volumes is not None else _volume_24h_by_symbol()
    return {
        "success": True,
        "symbol": sym,
        "price_usd": _price_usd(sym, cfg),
        "price_mn2": _price_in_quote(sym, "MN2", cfg),
        "price_coins": _price_in_quote(sym, "COINS", cfg),
        "price_usdt": _price_in_quote(sym, "USDT", cfg),
        "price_usdc": _price_in_quote(sym, "USDC", cfg),
        "change_24h_pct": 0.0,
        "volume_24h_usd": round(float(vols.get(sym) or 0), 4),
    }


def get_all_tickers() -> Dict[str, Any]:
    cfg = load_config()
    vols = _volume_24h_by_symbol()
    tickers = []
    for a in cfg.get("assets") or []:
        sym = a.get("symbol")
        tickers.append(get_ticker(sym, _volumes=vols))
    return {"success": True, "tickers": [t for t in tickers if t.get("success")], "price_feed": price_feed_status(cfg)}


def quote_paypal_crypto(symbol: str, usd_amount: float, user_id: str = "") -> Dict[str, Any]:
    """Quote a direct PayPal USD -> exchange asset purchase."""
    cfg = load_config()
    sym = (symbol or "").strip().upper()
    assets = _asset_map(cfg)
    if sym not in assets:
        return {"success": False, "error": "unknown_asset"}
    usd = float(usd_amount or 0)
    limits = cfg.get("paypal_crypto_buy") or {}
    if not limits.get("enabled", True):
        return {"success": False, "error": "paypal_crypto_buy_disabled"}
    min_usd = float(limits.get("min_usd") or 5.0)
    max_usd = float(limits.get("max_usd") or 500.0)
    if usd < min_usd:
        return {"success": False, "error": "below_min_usd", "min_usd": min_usd}
    if usd > max_usd:
        return {"success": False, "error": "above_max_usd", "max_usd": max_usd}

    uid = (user_id or "").strip()
    if uid and uid.lower() != "default_user":
        try:
            from backend.services.crypto_exchange_risk_service import check_fiat_buy

            risk = check_fiat_buy(uid, usd)
            if not risk.get("ok"):
                _audit("risk_denied", user_id=uid, amount_usd=usd, kind="crypto", reason=risk.get("error"))
                return {"success": False, "error": risk.get("error", "risk_blocked"), "risk": risk}
        except Exception:
            pass

    price = _price_usd(sym, cfg)
    if price <= 0:
        return {"success": False, "error": "no_price"}
    fee_bps = int(limits.get("fee_bps") or (cfg.get("platform_fees") or {}).get("taker_fee_bps") or 25)
    fee_usd = round(usd * fee_bps / 10000, 4)
    net_usd = max(0.0, usd - fee_usd)
    amount = round(net_usd / price, 12)
    asset = assets[sym]
    if amount < float(asset.get("min_trade") or 0):
        return {"success": False, "error": "below_min_trade", "min_trade": asset.get("min_trade")}
    return {
        "success": True,
        "quote_id": uuid.uuid4().hex[:16],
        "symbol": sym,
        "usd_amount": round(usd, 2),
        "price_usd": price,
        "fee_bps": fee_bps,
        "fee_usd": fee_usd,
        "net_usd": round(net_usd, 4),
        "asset_amount": amount,
        "user_id": (user_id or "").strip(),
        "expires_at": (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat().replace("+00:00", "Z"),
    }


def record_paypal_crypto_order(order_id: str, quote: Dict[str, Any], *, approve_url: str = "") -> Dict[str, Any]:
    order_id = (order_id or "").strip()
    if not order_id:
        return {"success": False, "error": "order_id required"}
    if not quote.get("success"):
        return {"success": False, "error": quote.get("error", "invalid_quote")}
    with _LOCK:
        rows = _read_json(_PAYPAL_CRYPTO_ORDERS_PATH, {"pending": {}, "captured": {}})
        rows.setdefault("pending", {})[order_id] = {
            "order_id": order_id,
            "quote": quote,
            "approve_url": approve_url,
            "created_at": _iso(),
        }
        _write_json(_PAYPAL_CRYPTO_ORDERS_PATH, rows)
    return {"success": True, "order_id": order_id}


def fulfill_paypal_crypto_order(user_id: str, order_id: str, capture: Dict[str, Any]) -> Dict[str, Any]:
    uid = (user_id or "").strip()
    order_id = (order_id or "").strip()
    if not uid:
        return {"success": False, "error": "user_id required"}
    if not order_id:
        return {"success": False, "error": "order_id required"}
    if not capture.get("success"):
        return {"success": False, "error": capture.get("error", "PayPal capture failed")}

    with _LOCK:
        rows = _read_json(_PAYPAL_CRYPTO_ORDERS_PATH, {"pending": {}, "captured": {}})
        if order_id in rows.get("captured", {}):
            prior = rows["captured"][order_id]
            return {"success": True, "duplicate": True, **prior}
        pending = (rows.get("pending") or {}).get(order_id)
        if not pending:
            return {"success": False, "error": "pending_order_not_found"}
        quote = pending.get("quote") or {}
        sym = quote.get("symbol")
        amount = float(quote.get("asset_amount") or 0)
        usd_value = float(quote.get("usd_amount") or 0)
        fee_usd = float(quote.get("fee_usd") or 0)
        quote_user = str(quote.get("user_id") or "").strip()
        if quote_user and quote_user != uid:
            return {"success": False, "error": "order_user_mismatch"}
        expires = _parse_iso(quote.get("expires_at"))
        if expires and expires < datetime.now(timezone.utc):
            return {"success": False, "error": "quote_expired"}
        capture_error = _validate_paypal_capture(capture, usd_value)
        if capture_error:
            return {"success": False, "error": capture_error}
        if sym not in _asset_map() or amount <= 0:
            return {"success": False, "error": "invalid_pending_quote"}

        ref = f"paypal-crypto:{capture.get('capture_id') or order_id}:{sym}"
        _adjust_balance(uid, sym, amount)
        _collect_fee(fee_usd / max(_mn2_usd(), 0.00000001))
        _add_volume(uid, usd_value)
        _record_tax(uid, sym, "buy", amount, usd_value, fee_usd)
        try:
            from backend.services.monetization_ledger_service import append_payment_event

            append_payment_event(
                provider="paypal",
                user_id=uid,
                order_id=order_id,
                capture_id=capture.get("capture_id"),
                amount_usd=usd_value,
                currency=capture.get("currency") or "USD",
                item_id=f"crypto:{sym}",
                item_name=f"Exchange buy {sym}",
                extra={"source": "exchange_paypal_crypto", "asset_amount": amount, "fee_usd": fee_usd},
            )
        except Exception:
            pass
        trade = {
            "ts": _iso(),
            "trade_id": ref,
            "user_id": uid,
            "type": "paypal_buy",
            "symbol": sym,
            "side": "buy",
            "amount": amount,
            "usd_value": usd_value,
            "fee_usd": fee_usd,
            "order_id": order_id,
            "capture_id": capture.get("capture_id"),
        }
        _append_jsonl(_TRADES_PATH, trade)
        captured = {
            "user_id": uid,
            "symbol": sym,
            "asset_amount": amount,
            "usd_amount": usd_value,
            "fee_usd": fee_usd,
            "capture_id": capture.get("capture_id"),
            "captured_at": _iso(),
        }
        rows.setdefault("captured", {})[order_id] = captured
        rows.get("pending", {}).pop(order_id, None)
        _write_json(_PAYPAL_CRYPTO_ORDERS_PATH, rows)

    _emit("exchange_paypal_crypto_buy", channel="exchange", user_id=uid, payload=trade)
    _audit("paypal_crypto_capture", user_id=uid, amount_usd=usd_value, symbol=sym, asset_amount=amount, order_id=order_id, capture_id=capture.get("capture_id"))
    try:
        from backend.services import exchange_leveling_service as _lvl
        _lvl.record_crypto_buy(uid, usd_value)
    except Exception:
        pass
    return {"success": True, "trade": trade, "wallet": get_wallet(uid), **captured}


def record_paypal_mn2_order(order_id: str, user_id: str, pack: Dict[str, Any], *, approve_url: str = "") -> Dict[str, Any]:
    order_id = (order_id or "").strip()
    uid = (user_id or "").strip()
    if not order_id or not uid:
        return {"success": False, "error": "order_id and user_id required"}
    pack_id = (pack.get("id") or "").strip()
    if not pack_id:
        return {"success": False, "error": "pack_id required"}
    pending = {
        "order_id": order_id,
        "user_id": uid,
        "pack": {
            "id": pack_id,
            "name": pack.get("name") or pack.get("label") or pack_id,
            "price_usd": float(pack.get("price_usd") or 0),
            "mn2_granted": float(pack.get("mn2_granted") or 0),
            "payment_rails": pack.get("payment_rails") or pack.get("rails") or ["paypal"],
        },
        "approve_url": approve_url,
        "created_at": _iso(),
        "expires_at": (datetime.now(timezone.utc) + timedelta(minutes=20)).isoformat().replace("+00:00", "Z"),
    }
    with _LOCK:
        rows = _read_json(_PAYPAL_MN2_ORDERS_PATH, {"pending": {}, "captured": {}})
        rows.setdefault("pending", {})[order_id] = pending
        _write_json(_PAYPAL_MN2_ORDERS_PATH, rows)
    return {"success": True, "order_id": order_id}


def fulfill_paypal_mn2_order(user_id: str, order_id: str, capture: Dict[str, Any]) -> Dict[str, Any]:
    uid = (user_id or "").strip()
    order_id = (order_id or "").strip()
    if not uid:
        return {"success": False, "error": "user_id required"}
    if not order_id:
        return {"success": False, "error": "order_id required"}
    with _LOCK:
        rows = _read_json(_PAYPAL_MN2_ORDERS_PATH, {"pending": {}, "captured": {}})
        if order_id in rows.get("captured", {}):
            prior = rows["captured"][order_id]
            return {"success": True, "duplicate": True, **prior}
        pending = (rows.get("pending") or {}).get(order_id)
        if not pending:
            return {"success": False, "error": "pending_order_not_found"}
        pending_uid = str(pending.get("user_id") or "").strip()
        if not uid or uid.lower() == "default_user":
            uid = pending_uid
        if pending_uid != uid:
            return {"success": False, "error": "order_user_mismatch"}
        expires = _parse_iso(pending.get("expires_at"))
        if expires and expires < datetime.now(timezone.utc):
            return {"success": False, "error": "order_expired"}
        pack = pending.get("pack") or {}
        capture_error = _validate_paypal_capture(capture, float(pack.get("price_usd") or 0))
        if capture_error:
            return {"success": False, "error": capture_error}

        from backend.services.shop_mn2_fulfillment_service import fulfill_mn2_purchase

        capture_id = capture.get("capture_id") or order_id
        pack_id = pack.get("id")
        grant = fulfill_mn2_purchase(
            uid,
            pack_id,
            1,
            source="exchange_paypal_mn2",
            reference=f"exchange_paypal_mn2:{capture_id}:{pack_id}",
            metadata={
                "order_id": order_id,
                "capture_id": capture_id,
                "amount_usd": capture.get("amount"),
                "currency": capture.get("currency") or "USD",
                "destination": "exchange_wallet",
            },
            item=pack,
        )
        if not grant.get("success"):
            return {"success": False, "error": grant.get("error", "MN2 fulfillment failed")}

        try:
            from backend.services.monetization_ledger_service import append_payment_event

            append_payment_event(
                provider="paypal",
                user_id=uid,
                order_id=order_id,
                capture_id=capture_id,
                amount_usd=float(capture.get("amount") or pack.get("price_usd") or 0),
                currency=capture.get("currency") or "USD",
                item_id=pack_id,
                item_name=pack.get("name") or pack_id,
                extra={"source": "exchange_paypal_mn2", "mn2_granted": grant.get("mn2_granted")},
            )
        except Exception:
            pass
        captured = {
            "user_id": uid,
            "pack_id": pack_id,
            "mn2_granted": float(grant.get("mn2_granted") or 0),
            "amount_usd": float(capture.get("amount") or pack.get("price_usd") or 0),
            "capture_id": capture_id,
            "captured_at": _iso(),
        }
        rows.setdefault("captured", {})[order_id] = captured
        rows.get("pending", {}).pop(order_id, None)
        _write_json(_PAYPAL_MN2_ORDERS_PATH, rows)
    _audit("paypal_mn2_capture", user_id=uid, amount_usd=float(capture.get("amount") or pack.get("price_usd") or 0), pack_id=pack_id, mn2_granted=float(grant.get("mn2_granted") or 0), order_id=order_id, capture_id=capture_id)
    return {"success": True, "order_id": order_id, **captured}


def quote_swap(user_id: str, symbol: str, side: str, amount: float, quote: str = "MN2") -> Dict[str, Any]:
    """side=buy: spend quote to receive symbol. side=sell: spend symbol to receive quote.

    The buyer's cost is rounded up and the seller's proceeds rounded down at 8 decimals, so rounding can
    never favour the trader (a tiny buy used to round its cost to 0 and mint coins for free).
    """
    cfg = load_config()
    if not cfg.get("enabled", True):
        return {"success": False, "error": "exchange_disabled"}
    sym = (symbol or "").strip().upper()
    side = (side or "").strip().lower()
    quote = (quote or "MN2").strip().upper()
    if sym not in _asset_map(cfg):
        return {"success": False, "error": "unknown_asset"}
    if side not in ("buy", "sell"):
        return {"success": False, "error": "invalid_side"}
    if quote not in _quote_currencies(cfg):
        return {"success": False, "error": "invalid_quote"}
    if sym == quote:
        return {"success": False, "error": "same_asset"}
    amt = _as_number(amount)
    if amt is None or amt <= 0:
        return {"success": False, "error": "invalid_amount"}
    asset = _asset_map(cfg)[sym]
    if amt < float(asset.get("min_trade") or 0):
        return {"success": False, "error": "below_min_trade", "min_trade": asset.get("min_trade")}
    stale = _stale_price_error(sym, cfg)
    if stale:
        return stale

    price_q = _price_in_quote(sym, quote, cfg)
    if price_q <= 0:
        return {"success": False, "error": "no_price"}

    spread_bps = int((cfg.get("platform_fees") or {}).get("swap_spread_bps") or 50)
    fee_bps = _fee_bps(side, False, cfg, user_id or "anon")
    total_bps = spread_bps + fee_bps

    gross = amt * price_q
    fee_quote = gross * (total_bps / 10000)
    if side == "buy":
        quote_cost = _ceil_dp(gross + fee_quote)
        quote_out = 0.0
        if quote_cost <= 0:
            return {"success": False, "error": "amount_too_small"}
    else:
        quote_cost = 0.0
        quote_out = _floor_dp(gross - fee_quote)
        if quote_out <= 0:
            return {"success": False, "error": "amount_too_small"}

    usd_val = amt * _price_usd(sym, cfg)
    qid = uuid.uuid4().hex[:16]
    payload = {
        "success": True,
        "quote_id": qid,
        "symbol": sym,
        "side": side,
        "amount": amt,
        "quote_currency": quote,
        "price_quote": round(price_q, 8),
        "fee_quote": round(fee_quote, 8),
        "fee_bps": total_bps,
        "usd_value": round(usd_val, 4),
        "expires_at": (datetime.now(timezone.utc) + timedelta(minutes=2)).isoformat().replace("+00:00", "Z"),
    }
    if side == "buy":
        payload["quote_cost"] = quote_cost
    else:
        payload["quote_received"] = quote_out

    try:
        from backend.services.exchange_mn2_pool_service import (
            apply_pool_reserve_to_quote,
            check_pool_liquidity,
            is_pool_swap,
        )

        if is_pool_swap(sym, quote):
            payload["pool_backed"] = True
            payload = apply_pool_reserve_to_quote(payload)
            pool_err = check_pool_liquidity(sym, side, quote, payload)
            if pool_err:
                return {"success": False, "error": pool_err, "pool_backed": True}
    except Exception:
        pass
    return payload


def execute_swap(user_id: str, quote_id: str, symbol: str, side: str, amount: float, quote: str = "MN2") -> Dict[str, Any]:
    """Run a swap at the server-side price (the client never supplies a price).

    - One exchange-wide lock (thread + flock) around check, debit, credit, pool legs and bookkeeping.
    - Debits are atomic (spend_points / wallet lock): two concurrent swaps cannot both pass the balance check.
    - Any failure after the first leg moves money rolls the earlier legs back.
    - quote_id doubles as an idempotency key per user: replaying a swap returns the original trade.
    """
    from backend.services.mn2_earn_auth import require_earn_user
    ok, uid = require_earn_user(user_id)
    if not ok:
        return {"success": False, "error": uid}

    qid = str(quote_id or "").strip()[:64]
    undo: List[Any] = []
    trade: Dict[str, Any] = {}
    q: Dict[str, Any] = {}

    try:
        with _exchange_txn():
            if qid:
                prior = _swap_seen(uid, qid)
                if prior:
                    return {"success": True, "duplicate": True, "trade": prior, "wallet": get_wallet(uid)}

            q = quote_swap(uid, symbol, side, amount, quote)
            if not q.get("success"):
                return q

            sym = q["symbol"]
            side = q["side"]
            amt = float(q["amount"])
            quote_cur = q["quote_currency"]
            ref = f"ex-swap:{qid or uuid.uuid4().hex[:12]}:{uuid.uuid4().hex[:8]}"
            meta = {"reference": ref, "quote_id": qid, "symbol": sym, "side": side}

            try:
                from backend.services.exchange_mn2_pool_service import (
                    check_pool_liquidity,
                    is_pool_swap,
                    pool_user_id,
                )

                if uid != pool_user_id() and is_pool_swap(sym, quote_cur):
                    pool_err = check_pool_liquidity(sym, side, quote_cur, q)
                    if pool_err:
                        return {"success": False, "error": pool_err, "pool_backed": True}
            except ImportError:
                pass

            def _credit_symbol(amount_: float, source: str, rb_ref: str) -> None:
                _adjust_symbol_balance(uid, sym, amount_, source, {**meta, "reference": rb_ref})

            def _credit_quote(amount_: float, source: str, rb_ref: str) -> None:
                _adjust_quote_balance(uid, quote_cur, amount_, source, {**meta, "reference": rb_ref})

            if side == "buy":
                cost = float(q.get("quote_cost") or 0)
                err = _debit_quote_balance(uid, quote_cur, cost, "exchange_buy", {**meta, "reference": ref + ":q"})
                if err:
                    return {"success": False, "error": err}
                undo.append(lambda c=cost: _credit_quote(c, "exchange_swap_rollback", ref + ":q:rb"))
                _adjust_symbol_balance(uid, sym, amt, "exchange_buy", {**meta, "reference": ref + ":s"})
                undo.append(lambda a=amt: _debit_symbol_balance(uid, sym, a, "exchange_swap_rollback", {**meta, "reference": ref + ":s:rb"}))
            else:
                received = float(q.get("quote_received") or 0)
                err = _debit_symbol_balance(uid, sym, amt, "exchange_sell", {**meta, "reference": ref + ":s"})
                if err:
                    return {"success": False, "error": err}
                undo.append(lambda a=amt: _credit_symbol(a, "exchange_swap_rollback", ref + ":s:rb"))
                _adjust_quote_balance(uid, quote_cur, received, "exchange_sell", {**meta, "reference": ref + ":q"})
                undo.append(lambda r_=received: _debit_quote_balance(uid, quote_cur, r_, "exchange_swap_rollback", {**meta, "reference": ref + ":q:rb"}))

            try:
                from backend.services.exchange_mn2_pool_service import apply_pool_leg, pool_user_id

                if uid != pool_user_id():
                    pool_res = apply_pool_leg(sym, side, quote_cur, q)
                    if not pool_res.get("success") and not pool_res.get("skipped"):
                        raise ValueError(pool_res.get("error") or "pool_leg_failed")
            except ImportError:
                pass

            try:
                from backend.services.exchange_mn2_pool_service import pool_user_id, stash_swap_reserve

                if uid != pool_user_id() and float(q.get("pool_reserve_quote") or 0) > 0:
                    reserve_res = stash_swap_reserve(q, ref)
                    if not reserve_res.get("success") and not reserve_res.get("skipped"):
                        raise ValueError(reserve_res.get("error") or "pool_reserve_failed")
            except ImportError:
                pass

            trade = {
                "ts": _iso(), "trade_id": ref, "user_id": uid, "type": "swap",
                "symbol": sym, "side": side, "amount": amt, "quote": quote_cur,
                "usd_value": q.get("usd_value"), "fee_bps": q.get("fee_bps"),
                "pool_reserve_quote": q.get("pool_reserve_quote"),
                "pool_reserve_bps": q.get("pool_reserve_bps"),
            }
            undo.clear()  # money is settled; bookkeeping below is best-effort and never undoes it
            try:
                cfg_now = load_config()
                fee_q = float(q.get("fee_quote") or 0)
                _collect_fee(_fee_quote_to_mn2(fee_q, quote_cur, cfg_now))
                _add_volume(uid, float(q.get("usd_value") or 0))
                _record_tax(uid, sym, side, amt, float(q.get("usd_value") or 0), _fee_quote_to_usd(fee_q, quote_cur, cfg_now))
                _append_jsonl(_TRADES_PATH, trade)
                if qid:
                    _swap_remember(uid, qid, trade)
            except Exception as exc:
                _audit("swap_bookkeeping_failed", user_id=uid, trade_id=ref, error=str(exc)[:200])
    except Exception as e:
        with _exchange_txn():
            for fn in reversed(undo):
                try:
                    fn()
                except Exception as rb_exc:
                    _audit("swap_rollback_failed", user_id=uid, error=str(rb_exc)[:200])
        return {"success": False, "error": str(e)}

    _emit("exchange_swap", channel="exchange", user_id=uid, payload=trade)
    _audit("swap", user_id=uid, amount_usd=float(q.get("usd_value") or 0), symbol=trade["symbol"], side=trade["side"], amount=trade["amount"], quote=trade["quote"], trade_id=trade["trade_id"])
    try:
        from backend.services.unified_points_database import unified_points_db
        pts = float(q.get("usd_value") or 0) * float((load_config().get("rewards") or {}).get("trade_activity_points_per_usd") or 0.5)
        if pts > 0:
            unified_points_db.add_points(uid, "activity_points", pts, source="exchange_trade", metadata={"reference": trade["trade_id"]})
    except Exception:
        pass

    return {"success": True, "trade": trade, "wallet": get_wallet(uid)}


def _read_orders() -> List[dict]:
    rows = _read_json(_ORDERS_PATH, [])
    return rows if isinstance(rows, list) else []


def _write_orders(rows: List[dict]) -> None:
    _write_json(_ORDERS_PATH, rows)


def create_limit_order(user_id: str, symbol: str, side: str, amount: float, limit_price: float, quote: str = "MN2") -> Dict[str, Any]:
    from backend.services.mn2_earn_auth import require_earn_user
    ok, uid = require_earn_user(user_id)
    if not ok:
        return {"success": False, "error": uid}

    cfg = load_config()
    sym = (symbol or "").strip().upper()
    side = (side or "").strip().lower()
    quote = (quote or "MN2").strip().upper()
    amt = _as_number(amount)
    price = _as_number(limit_price)
    if quote not in _quote_currencies(cfg) or sym == quote:
        return {"success": False, "error": "invalid_order"}
    if sym not in _asset_map(cfg) or side not in ("buy", "sell"):
        return {"success": False, "error": "invalid_order"}
    if amt is None or price is None or amt <= 0 or price <= 0:
        return {"success": False, "error": "invalid_order"}
    min_trade = float(_asset_map(cfg)[sym].get("min_trade") or 0)
    if amt < min_trade:
        return {"success": False, "error": "below_min_trade", "min_trade": min_trade}
    amt = round(amt, 12)
    cost = _ceil_dp(amt * price, 12)
    if side == "buy" and cost <= 0:
        return {"success": False, "error": "amount_too_small"}

    with _exchange_txn():
        rows = _read_orders()
        mine = sum(1 for o in rows if o.get("status") == "open" and o.get("user_id") == uid)
        if mine >= _MAX_OPEN_ORDERS_PER_USER:
            return {"success": False, "error": "too_many_open_orders", "max_open_orders": _MAX_OPEN_ORDERS_PER_USER}

        ref = f"ex-order:{uuid.uuid4().hex[:12]}"
        if side == "sell":
            err = _debit_symbol_balance(uid, sym, amt, "exchange_order_lock", {"reference": ref})
        else:
            err = _debit_quote_balance(uid, quote, cost, "exchange_order_lock", {"reference": ref})
        if err:
            return {"success": False, "error": err}

        order = {
            "order_id": uuid.uuid4().hex[:16],
            "user_id": uid,
            "symbol": sym,
            "side": side,
            "amount": amt,
            "remaining": amt,
            "limit_price": price,
            "quote": quote,
            "status": "open",
            "created_at": _iso(),
            "lock_ref": ref,
        }
        rows.append(order)
        try:
            _write_orders(rows)
        except Exception:
            # The order never reached the book: give the locked funds back.
            if side == "sell":
                _credit_symbol_balance(uid, sym, amt, "exchange_order_unlock", {"reference": ref + ":rb"})
            else:
                _adjust_quote_balance(uid, quote, cost, "exchange_order_unlock", {"reference": ref + ":rb"})
            raise
        _try_match(order)
    return {"success": True, "order": order}


def _try_match(new_order: dict) -> None:
    """Price-time matching of a new (taker) order against the resting (maker) orders on the other side.

    Caller holds _exchange_txn(). An order never trades with the same user's own orders.
    """
    sym = new_order.get("symbol")
    quote = new_order.get("quote")
    side = new_order.get("side")
    opp = "sell" if side == "buy" else "buy"
    rows = _read_orders()
    candidates = [
        o for o in rows
        if o.get("status") == "open" and o.get("symbol") == sym and o.get("quote") == quote and o.get("side") == opp
        and o.get("user_id") != new_order.get("user_id")
    ]
    if side == "buy":
        candidates.sort(key=lambda o: (float(o.get("limit_price") or 0), str(o.get("created_at") or "")))
    else:
        candidates.sort(key=lambda o: (-float(o.get("limit_price") or 0), str(o.get("created_at") or "")))

    for c in candidates:
        if new_order.get("status") != "open" or float(new_order.get("remaining") or 0) <= 0:
            break
        if side == "buy" and float(c.get("limit_price") or 0) > float(new_order.get("limit_price") or 0):
            break
        if side == "sell" and float(c.get("limit_price") or 0) < float(new_order.get("limit_price") or 0):
            break
        _fill_between(new_order, c)


def _fill_between(taker: dict, maker: dict) -> None:
    """Settle one fill at the maker's (resting) price.

    The buyer locked quote at their own limit price, so any price improvement is refunded to the buyer.
    Coins are credited through the symbol helper so an MN2 leg lands in the points store.
    """
    buy_order, sell_order = (taker, maker) if taker.get("side") == "buy" else (maker, taker)
    fill = round(min(float(buy_order.get("remaining") or 0), float(sell_order.get("remaining") or 0)), 12)
    if fill <= 0:
        return
    price = float(maker.get("limit_price") or 0)
    quote_total = round(fill * price, 12)
    cfg = load_config()
    buyer = buy_order.get("user_id")
    seller = sell_order.get("user_id")
    sym = buy_order.get("symbol")
    quote = buy_order.get("quote")
    fee_bps = _fee_bps("buy", True, cfg, buyer)
    fee = round(quote_total * fee_bps / 10000, 12)
    seller_receives = _floor_dp(quote_total - fee, 12)
    improvement = round(fill * (float(buy_order.get("limit_price") or 0) - price), 12)

    ref = f"ex-match:{uuid.uuid4().hex[:10]}"
    meta = {"reference": ref, "buy_order": buy_order.get("order_id"), "sell_order": sell_order.get("order_id")}

    _credit_symbol_balance(buyer, sym, fill, "exchange_fill", {**meta, "reference": ref + ":b"})
    if seller_receives > 0:
        _adjust_quote_balance(seller, quote, seller_receives, "exchange_fill", {**meta, "reference": ref + ":s"})
    if improvement > 1e-12:
        _adjust_quote_balance(buyer, quote, improvement, "exchange_fill_refund", {**meta, "reference": ref + ":r"})
    _collect_fee(_fee_quote_to_mn2(fee, quote, cfg))

    usd = fill * _price_usd(sym, cfg)
    _add_volume(buyer, usd)
    _add_volume(seller, usd)
    fee_usd = _fee_quote_to_usd(fee, quote, cfg)
    _record_tax(buyer, sym, "buy", fill, usd, fee_usd)
    _record_tax(seller, sym, "sell", fill, usd, fee_usd)

    buy_order["remaining"] = round(float(buy_order.get("remaining") or 0) - fill, 12)
    sell_order["remaining"] = round(float(sell_order.get("remaining") or 0) - fill, 12)
    if buy_order["remaining"] <= 0:
        buy_order["status"] = "filled"
    if sell_order["remaining"] <= 0:
        sell_order["status"] = "filled"

    trade = {"ts": _iso(), "trade_id": ref, "symbol": sym, "amount": fill, "price": price, "quote": quote,
             "buyer": buyer, "seller": seller, "fee": fee, "type": "limit",
             "usd_value": round(usd, 4), "taker_side": taker.get("side")}
    _append_jsonl(_TRADES_PATH, trade)
    rows = _read_orders()
    for i, o in enumerate(rows):
        if o.get("order_id") == buy_order.get("order_id"):
            rows[i] = buy_order
        elif o.get("order_id") == sell_order.get("order_id"):
            rows[i] = sell_order
    _write_orders(rows)


def list_orders(symbol: Optional[str] = None, side: Optional[str] = None, limit: int = 50, *,
                public: bool = False, viewer: str = "", mine_only: bool = False) -> Dict[str, Any]:
    """Open orders, best price first (asks ascending, bids descending), oldest first within a price.

    public=True is for the HTTP API: account ids and lock references are removed, and orders owned by
    viewer carry mine=True. Internal callers keep the raw rows.
    """
    try:
        limit = max(1, min(int(limit or 50), 500))
    except (TypeError, ValueError):
        limit = 50
    rows = [o for o in _read_orders() if o.get("status") == "open"]
    if symbol:
        rows = [o for o in rows if o.get("symbol") == str(symbol).upper()]
    if side:
        rows = [o for o in rows if o.get("side") == str(side).lower()]
    if mine_only:
        rows = [o for o in rows if viewer and o.get("user_id") == viewer]

    def _key(o: dict):
        p = float(o.get("limit_price") or 0)
        return (0 if o.get("side") == "sell" else 1, p if o.get("side") == "sell" else -p, str(o.get("created_at") or ""))

    rows.sort(key=_key)
    rows = rows[:limit]
    if public:
        out = []
        for o in rows:
            row = {k: v for k, v in o.items() if k not in ("user_id", "lock_ref")}
            row["mine"] = bool(viewer and o.get("user_id") == viewer)
            out.append(row)
        rows = out
    return {"success": True, "orders": rows}


def cancel_order(user_id: str, order_id: str) -> Dict[str, Any]:
    from backend.services.mn2_earn_auth import require_earn_user
    ok, uid = require_earn_user(user_id)
    if not ok:
        return {"success": False, "error": uid}

    with _exchange_txn():
        rows = _read_orders()
        order = next((o for o in rows if o.get("order_id") == order_id and o.get("status") == "open"), None)
        if not order:
            return {"success": False, "error": "order_not_found"}
        if order.get("user_id") != uid:
            return {"success": False, "error": "not_owner"}
        rem = float(order.get("remaining") or 0)
        sym = order.get("symbol")
        quote = order.get("quote")
        # Mark it cancelled first and persist, then refund: a crash in between can only leave a refund
        # unpaid (visible in the audit log), never an order that is both open and refunded.
        order["status"] = "cancelled"
        order["cancelled_at"] = _iso()
        _write_orders(rows)
        ref = f"ex-cancel:{order.get('order_id')}"
        if rem > 0:
            try:
                if order.get("side") == "sell":
                    _credit_symbol_balance(uid, sym, rem, "exchange_order_unlock", {"reference": ref})
                else:
                    _adjust_quote_balance(uid, quote, _floor_dp(rem * float(order.get("limit_price") or 0), 12),
                                          "exchange_order_unlock", {"reference": ref})
            except Exception:
                order["status"] = "open"
                order.pop("cancelled_at", None)
                _write_orders(rows)
                raise
    return {"success": True, "order": order}


def list_trades(limit: int = 30, *, public: bool = False, viewer: str = "") -> Dict[str, Any]:
    try:
        limit = max(1, min(int(limit or 30), 200))
    except (TypeError, ValueError):
        limit = 30
    if not os.path.isfile(_TRADES_PATH):
        return {"success": True, "trades": []}
    rows = []
    with open(_TRADES_PATH, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                try:
                    rows.append(json.loads(line))
                except Exception:
                    pass
    out = rows[-limit:][::-1]
    if public:
        pub = []
        for t in out:
            row = dict(t)
            mine = bool(viewer and viewer in (t.get("user_id"), t.get("buyer"), t.get("seller")))
            for k in ("user_id", "buyer", "seller"):
                if row.get(k):
                    row[k] = _alias(row[k])
            row["mine"] = mine
            pub.append(row)
        out = pub
    return {"success": True, "trades": out}


def claim_welcome_bonus(user_id: str, terms_version: str, accepted: bool) -> Dict[str, Any]:
    from backend.services.mn2_earn_auth import require_earn_user
    ok, uid = require_earn_user(user_id)
    if not ok:
        return {"success": False, "error": uid}

    cfg = load_config()
    bonus = cfg.get("lawful_bonus") or {}
    if not bonus.get("enabled"):
        return {"success": False, "error": "bonus_disabled"}
    if not accepted:
        return {"success": False, "error": "terms_required"}
    if terms_version != bonus.get("terms_version"):
        return {"success": False, "error": "terms_version_mismatch", "expected": bonus.get("terms_version")}

    mn2_amt = _as_number(bonus.get("mn2_amount")) or 0.0
    hold_until = (datetime.now(timezone.utc) + timedelta(days=int(bonus.get("hold_days_before_withdraw") or 7))).isoformat().replace("+00:00", "Z")

    # The claim check and the credit share one lock, and the credit carries a reference that is stable per
    # (bonus, user, claim number) - two parallel requests used to both pass the check and both be paid.
    with _exchange_txn():
        claims = _read_json(_BONUS_PATH, {})
        user_claims = claims.get(uid) or []
        if len(user_claims) >= int(bonus.get("max_claims_per_user") or 1):
            return {"success": False, "error": "already_claimed"}
        ref = f"ex-bonus:{bonus.get('id')}:{uid}:{len(user_claims)}"
        from backend.services.unified_points_database import unified_points_db
        res = unified_points_db.add_points(uid, "mn2_balance", mn2_amt, source="exchange_welcome_bonus", metadata={"reference": ref, "hold_until": hold_until, "terms_version": terms_version})
        if isinstance(res, dict) and res.get("success") is False:
            return {"success": False, "error": str(res.get("error") or "credit_failed")}
        with _wallet_txn(uid) as path:
            w = _read_wallet_strict(path)
            w.setdefault("bonus", {})["welcome"] = {"claimed_at": _iso(), "mn2_amount": mn2_amt, "hold_until": hold_until, "terms_version": terms_version}
            _write_json(path, w)
        user_claims.append({"claimed_at": _iso(), "mn2_amount": mn2_amt, "ref": ref})
        claims[uid] = user_claims
        _write_json(_BONUS_PATH, claims)

    return {"success": True, "bonus_mn2": mn2_amt, "hold_until": hold_until, "terms_version": terms_version}


def claim_staking_rewards(user_id: str, symbol: str) -> Dict[str, Any]:
    from backend.services.mn2_earn_auth import require_earn_user
    ok, uid = require_earn_user(user_id)
    if not ok:
        return {"success": False, "error": uid}

    sym = (symbol or "").strip().upper()
    asset = _asset_map().get(sym)
    if not asset:
        return {"success": False, "error": "unknown_asset"}
    apy_bps = int(asset.get("staking_apy_bps") or 0)
    if apy_bps <= 0:
        return {"success": False, "error": "not_stakeable"}
    if sym == "MN2":
        return {"success": False, "error": "not_stakeable"}

    # Read, check, credit and stamp the claim in one wallet transaction. The old code re-saved a copy of the
    # wallet it had read before crediting, which wrote the pre-credit balance back (reward lost, day burned).
    with _wallet_txn(uid) as path:
        try:
            w = _read_wallet_strict(path)
        except RuntimeError as exc:
            return {"success": False, "error": str(exc)}
        assets, _changed = _ensure_catalog_asset_slots(w.get("assets") or {})
        bal = float(assets.get(sym) or 0)
        if bal <= 0:
            return {"success": False, "error": "no_balance_to_stake"}
        staking = w.setdefault("staking", {})
        last = staking.get(sym)
        now = datetime.now(timezone.utc)
        if last:
            last_dt = _parse_iso(last)
            if last_dt and (now - last_dt).total_seconds() < 86400:
                return {"success": False, "error": "claim_once_per_day"}

        daily_rate = apy_bps / 10000 / 365
        reward = round(bal * daily_rate, 12)
        if reward <= 0:
            return {"success": False, "error": "reward_too_small"}

        assets[sym] = round(bal + reward, 12)
        w["assets"] = assets
        staking[sym] = _iso()
        _write_json(path, w)
    return {"success": True, "symbol": sym, "reward": reward, "apy_bps": apy_bps}


def get_tax_report(user_id: str, year: Optional[int] = None) -> Dict[str, Any]:
    uid = str(user_id or "").strip()
    year = year or datetime.now(timezone.utc).year
    rows = []
    if os.path.isfile(_TAX_PATH):
        with open(_TAX_PATH, "r", encoding="utf-8") as f:
            for line in f:
                try:
                    r = json.loads(line)
                    if r.get("user_id") == uid and str(r.get("ts", "")).startswith(str(year)):
                        rows.append(r)
                except Exception:
                    pass
    total_taxable = sum(float(r.get("taxable_gain_usd") or 0) for r in rows)
    total_fees = sum(float(r.get("fee_usd") or 0) for r in rows)
    cfg = load_config()
    rate_bps = int((cfg.get("tax") or {}).get("capital_gains_rate_bps") or 0)
    return {
        "success": True,
        "user_id": uid,
        "year": year,
        "jurisdiction": (cfg.get("tax") or {}).get("jurisdiction_label"),
        "disclaimer": (cfg.get("tax") or {}).get("disclaimer"),
        "trade_count": len(rows),
        "total_taxable_gain_usd": round(total_taxable, 2),
        "total_fees_usd": round(total_fees, 2),
        "reference_rate_bps": rate_bps,
        "estimated_tax_usd": round(total_taxable * rate_bps / 10000, 2),
        "records": rows,
    }


def get_rewards_status(user_id: str) -> Dict[str, Any]:
    w = get_wallet(user_id)
    if not w.get("success"):
        return w
    cfg = load_config()
    vol = float(w.get("volume_usd_30d") or 0)
    tier = {"label": "Bronze", "fee_rebate_bps": 0}
    for t in sorted((cfg.get("rewards") or {}).get("volume_tiers") or [], key=lambda x: x.get("min_volume_usd", 0), reverse=True):
        if vol >= float(t.get("min_volume_usd") or 0):
            tier = t
            break
    bonus_cfg = cfg.get("lawful_bonus") or {}
    claims = _read_json(_BONUS_PATH, {})
    claimed = user_id in claims and len(claims[user_id]) >= int(bonus_cfg.get("max_claims_per_user") or 1)
    return {
        "success": True,
        "volume_usd_30d": vol,
        "tier": tier,
        "welcome_bonus_claimed": claimed,
        "welcome_bonus_available": bonus_cfg.get("enabled") and not claimed,
        "maker_rebate_bps": (cfg.get("rewards") or {}).get("maker_rebate_bps"),
    }


def _portfolio_value_usd(assets: Dict[str, Any], cfg: Optional[Dict] = None) -> float:
    cfg = cfg or load_config()
    total = 0.0
    for sym, raw in (assets or {}).items():
        try:
            total += float(raw or 0) * _price_usd(str(sym).upper(), cfg)
        except (TypeError, ValueError):
            continue
    return round(total, 4)


def _wallet_rankings(user_id: str, cfg: Optional[Dict] = None) -> Dict[str, Any]:
    cfg = cfg or load_config()
    rows = []
    if os.path.isdir(_WALLETS_DIR):
        for name in os.listdir(_WALLETS_DIR):
            if not name.endswith(".json"):
                continue
            uid = name[:-5]
            data = _read_json(os.path.join(_WALLETS_DIR, name), {})
            assets = data.get("assets") if isinstance(data.get("assets"), dict) else {}
            rows.append({
                "user_id": uid,
                "portfolio_value_usd": _portfolio_value_usd(assets, cfg),
                "volume_usd_30d": float(data.get("volume_usd_30d") or 0),
                "asset_count": len([v for v in assets.values() if float(v or 0) > 0]),
            })
    if not rows:
        return {
            "portfolio_rank": None,
            "volume_rank": None,
            "portfolio_leaderboard": [],
            "volume_leaderboard": [],
        }

    by_portfolio = sorted(rows, key=lambda r: r["portfolio_value_usd"], reverse=True)
    by_volume = sorted(rows, key=lambda r: r["volume_usd_30d"], reverse=True)

    def rank(rows_: List[dict]) -> Optional[int]:
        for i, row in enumerate(rows_, 1):
            if row.get("user_id") == user_id:
                return i
        return None

    return {
        "portfolio_rank": rank(by_portfolio),
        "volume_rank": rank(by_volume),
        "portfolio_leaderboard": by_portfolio[:10],
        "volume_leaderboard": by_volume[:10],
    }


def get_user_progress_report(user_id: str) -> Dict[str, Any]:
    uid = str(user_id or "").strip()
    if not uid:
        return {"success": False, "error": "user_id required"}
    cfg = load_config()
    wallet = get_wallet(uid)
    assets = wallet.get("assets") or {}
    portfolio_value = _portfolio_value_usd(assets, cfg)
    volume = float(wallet.get("volume_usd_30d") or 0)
    rewards = get_rewards_status(uid)
    rankings = _wallet_rankings(uid, cfg)
    orders = list_orders(limit=200).get("orders") or []
    user_orders = [o for o in orders if o.get("user_id") == uid]
    trades = list_trades(limit=200).get("trades") or []
    user_trades = [
        t for t in trades
        if t.get("user_id") == uid or t.get("buyer") == uid or t.get("seller") == uid
    ]

    tier = rewards.get("tier") if isinstance(rewards.get("tier"), dict) else {"label": "Bronze", "min_volume_usd": 0}
    tiers = sorted((cfg.get("rewards") or {}).get("volume_tiers") or [], key=lambda t: float(t.get("min_volume_usd") or 0))
    next_tier = None
    for row in tiers:
        if float(row.get("min_volume_usd") or 0) > volume:
            next_tier = row
            break
    next_goal = float((next_tier or {}).get("min_volume_usd") or volume or 1)
    tier_progress = 100.0 if not next_tier else max(0.0, min(100.0, (volume / next_goal) * 100.0))

    status_items = []
    if not assets:
        status_items.append({"level": "info", "text": "No exchange assets yet. Use PayPal buy or instant swap to start."})
    if user_orders:
        status_items.append({"level": "active", "text": f"{len(user_orders)} open limit order(s) on the book."})
    if rewards.get("welcome_bonus_available"):
        status_items.append({"level": "bonus", "text": "Welcome bonus is still available."})
    if next_tier:
        status_items.append({
            "level": "progress",
            "text": f"${max(0.0, next_goal - volume):.2f} volume until {next_tier.get('label')} tier.",
        })
    else:
        status_items.append({"level": "max", "text": "Top fee tier reached for current config."})

    return {
        "success": True,
        "user_id": uid,
        "portfolio_value_usd": portfolio_value,
        "asset_count": len([v for v in assets.values() if float(v or 0) > 0]),
        "volume_usd_30d": volume,
        "tier": tier,
        "next_tier": next_tier,
        "tier_progress_pct": round(tier_progress, 2),
        "trade_count": len(user_trades),
        "open_order_count": len(user_orders),
        "high_scores": {
            "portfolio_rank": rankings.get("portfolio_rank"),
            "volume_rank": rankings.get("volume_rank"),
            "portfolio_leaderboard": rankings.get("portfolio_leaderboard") or [],
            "volume_leaderboard": rankings.get("volume_leaderboard") or [],
        },
        "status_items": status_items,
        "recent_trades": user_trades[:10],
        "generated_at": _iso(),
    }


def deposit_from_mn2(user_id: str, symbol: str, mn2_amount: float) -> Dict[str, Any]:
    """Convert MN2 platform balance into exchange asset (instant at market price)."""
    price = max(_price_in_quote(symbol, "MN2"), 1e-12)
    asset_amt = float(mn2_amount) / price
    return execute_swap(user_id, uuid.uuid4().hex[:16], symbol, "buy", asset_amt, "MN2")


def health() -> Dict[str, Any]:
    cfg = load_config()
    tre = _read_json(_TREASURY_PATH, {})
    pool_summary = None
    try:
        from backend.services.exchange_mn2_pool_service import mn2_pool_status

        pool_summary = mn2_pool_status()
    except Exception:
        pass
    stable_markets = None
    try:
        from backend.services.exchange_stable_markets_service import stable_markets_status
        stable_markets = stable_markets_status()
    except Exception:
        pass
    return {
        "success": True,
        "service": "crypto_exchange",
        "status": "healthy" if cfg.get("enabled", True) else "disabled",
        "asset_count": len(cfg.get("assets") or []),
        "quote_currencies": _quote_currencies(cfg),
        "treasury_fees_mn2": tre.get("total_fees_mn2"),
        "mn2_pool": pool_summary,
        "stable_markets": stable_markets,
        "paper_mode": bool((stable_markets or {}).get("paper_mode")) if isinstance(stable_markets, dict) else None,
        "timestamp": _iso(),
    }


# Restored from pre-merge branch so both APIs stay callable.
def paypal_buyer_id(requested: str, pending_user: str) -> Tuple[str, str]:
    """Resolve the paying user. Empty/default_user falls back to the stored buyer."""
    req = str(requested or "").strip()
    pending = str(pending_user or "").strip()
    if not req or req.lower() == "default_user":
        uid = pending or req
        if not uid or uid.lower() == "default_user":
            return "", "user_id required"
        return uid, ""
    if pending and pending != req:
        return "", "user_mismatch"
    return req, ""


def _paypal_event_order_id(event: Dict[str, Any]) -> str:
    resource = event.get("resource") if isinstance(event.get("resource"), dict) else {}
    related = ((resource.get("supplementary_data") or {}).get("related_ids") or {})
    if not isinstance(related, dict):
        related = {}
    event_type = str(event.get("event_type") or "")
    for candidate in (
        related.get("order_id"),
        resource.get("id") if event_type.upper().startswith("CHECKOUT.ORDER.") else None,
        resource.get("custom_id"),
    ):
        val = str(candidate or "").strip()
        if val:
            return val
    return ""


def list_pending_paypal_payments() -> List[Dict[str, Any]]:
    """Pending exchange MN2 packs and crypto buys that still need capture/fulfill."""
    out: List[Dict[str, Any]] = []
    mn2 = _read_json(_PAYPAL_MN2_ORDERS_PATH, {"pending": {}, "captured": {}})
    for oid, row in (mn2.get("pending") or {}).items():
        if not isinstance(row, dict):
            continue
        out.append({
            "rail": "exchange_mn2",
            "local_id": oid,
            "paypal_order_id": str(row.get("order_id") or oid),
            "user_id": row.get("user_id"),
            "item_id": ((row.get("pack") or {}).get("id") or ""),
        })
    crypto = _read_json(_PAYPAL_CRYPTO_ORDERS_PATH, {"pending": {}, "captured": {}})
    for oid, row in (crypto.get("pending") or {}).items():
        if not isinstance(row, dict):
            continue
        quote = row.get("quote") if isinstance(row.get("quote"), dict) else {}
        out.append({
            "rail": "exchange_crypto",
            "local_id": oid,
            "paypal_order_id": str(row.get("order_id") or oid),
            "user_id": quote.get("user_id") or row.get("user_id"),
            "item_id": f"crypto:{quote.get('symbol') or ''}",
        })
    return out


def handle_webhook(event: Dict[str, Any], signature_ok: bool) -> Dict[str, Any]:
    """Capture APPROVED exchange checkouts without browser return or pack_id."""
    if not signature_ok:
        return {"success": False, "error": "Webhook signature not verified"}
    event_type = str((event or {}).get("event_type") or "").upper()
    if event_type not in (
        "CHECKOUT.ORDER.APPROVED",
        "CHECKOUT.ORDER.COMPLETED",
        "PAYMENT.CAPTURE.COMPLETED",
    ):
        return {"success": True, "ignored": True, "event_type": event_type}
    oid = _paypal_event_order_id(event or {})
    if not oid:
        return {"success": True, "ignored": True, "reason": "no_order_id"}
    mn2 = _read_json(_PAYPAL_MN2_ORDERS_PATH, {"pending": {}, "captured": {}})
    crypto = _read_json(_PAYPAL_CRYPTO_ORDERS_PATH, {"pending": {}, "captured": {}})
    if oid in (mn2.get("captured") or {}) or oid in (crypto.get("captured") or {}):
        return {"success": True, "already_fulfilled": True, "order_id": oid}
    rail = None
    pending_user = ""
    if isinstance((mn2.get("pending") or {}).get(oid), dict):
        rail = "exchange_mn2"
        pending_user = str(((mn2["pending"][oid] or {}).get("user_id") or ""))
    elif isinstance((crypto.get("pending") or {}).get(oid), dict):
        rail = "exchange_crypto"
        quote = (crypto["pending"][oid] or {}).get("quote") or {}
        pending_user = str(quote.get("user_id") or "")
    if not rail:
        return {"success": True, "ignored": True, "reason": "no matching exchange order"}
    from backend.services.paypal_service import finish_checkout_order

    cap = finish_checkout_order(oid)
    if rail == "exchange_mn2":
        return fulfill_paypal_mn2_order(pending_user, oid, cap)
    return fulfill_paypal_crypto_order(pending_user, oid, cap)

