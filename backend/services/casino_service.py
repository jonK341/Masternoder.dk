"""
Virtual-coins casino with optional MN2 real-money rail.
"""
from __future__ import annotations

import json
import os
import random
import re
import uuid
from datetime import datetime, timedelta, timezone
from collections import defaultdict
from typing import Any, Dict, List, Optional, Tuple

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_CONFIG_PATH = os.path.join(_ROOT, "data", "casino_config.json")
_RPS_MOVES = ("rock", "paper", "scissors")
_RPS_BEATS = {"rock": "scissors", "paper": "rock", "scissors": "paper"}
_BATTLE_V2_PATH = os.path.join(_ROOT, "data", "battle_v2_state.json")
_SOCIAL_DATA_PATH = os.path.join(_ROOT, "data", "social_structure.json")
_MN2_CONFIG_PATH = os.path.join(_ROOT, "data", "mn2_config.json")


def _log_dir() -> str:
    return os.environ.get("MASTERNODER_LOG_DIR") or os.path.join(_ROOT, "logs")


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: Optional[datetime] = None) -> str:
    return (dt or _utcnow()).isoformat()


def _today_key() -> str:
    return _utcnow().strftime("%Y-%m-%d")


def _load_config() -> Dict[str, Any]:
    try:
        with open(_CONFIG_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _ledger_path() -> str:
    log_dir = _log_dir()
    os.makedirs(log_dir, exist_ok=True)
    return os.path.join(log_dir, "casino_bets.jsonl")


def _append_ledger(row: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    path = _ledger_path()
    try:
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    except OSError:
        # Do not fail bets when log dir is not writable on the server.
        pass
    # Best-effort mirror into the indexed DB (powers the live activity feed).
    try:
        from backend.services import casino_ledger
        casino_ledger.record(row)
    except Exception:
        pass
    # Tournament scoring: add this bet's net to any running tournament the user
    # has joined in this currency. Best-effort; never fails the bet.
    try:
        from backend.services import casino_tournaments
        casino_tournaments.record_bet(row)
    except Exception:
        pass
    # Progressive jackpot: contribute from this wager and maybe drop the pool.
    # Returns an award dict when the jackpot hits, which callers attach to the
    # play result. Never fails the bet.
    # Progressive jackpot: contribute from this wager and maybe drop the pool.
    # Progression XP / achievements — best-effort, before jackpot return.
    try:
        from backend.services import casino_progression
        casino_progression.on_bet(row)
    except Exception:
        pass
    try:
        from backend.services import casino_jackpot
        return casino_jackpot.on_bet(row)
    except Exception:
        return None


def _read_ledger(user_id: str, limit: int = 25) -> List[Dict[str, Any]]:
    path = _ledger_path()
    if not os.path.isfile(path):
        return []
    rows: List[Dict[str, Any]] = []
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(row, dict) and row.get("user_id") == user_id:
                    rows.append(row)
    except OSError:
        return []
    return list(reversed(rows[-limit:]))


def _count_bets_today(user_id: str) -> int:
    path = _ledger_path()
    if not os.path.isfile(path):
        return 0
    today = _today_key()
    count = 0
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if row.get("user_id") == user_id and str(row.get("created_at") or "").startswith(today):
                    count += 1
    except OSError:
        return 0
    return count


def _payment_config() -> Dict[str, Any]:
    cfg = _load_config()
    rm = cfg.get("real_money") if isinstance(cfg.get("real_money"), dict) else {}
    packs = rm.get("paypal_deposit_packs") if isinstance(rm.get("paypal_deposit_packs"), list) else []
    mn2_packs = rm.get("mn2_buyin_packs") if isinstance(rm.get("mn2_buyin_packs"), list) else []
    return {
        "enabled": bool(rm.get("enabled")),
        "rails": [str(r).lower() for r in (rm.get("rails") or ["mn2"])],
        "mn2_min_bet": float(rm.get("mn2_min_bet") or 0.05),
        "mn2_max_bet": float(rm.get("mn2_max_bet") or 5.0),
        "paypal_min_bet": float(rm.get("paypal_min_bet") or 0.5),
        "paypal_max_bet": float(rm.get("paypal_max_bet") or 25.0),
        "paypal_currency": str(rm.get("paypal_currency") or "USD"),
        "paypal_deposit_packs": packs,
        "mn2_buyin_packs": mn2_packs,
        "withdraw_enabled": bool(rm.get("withdraw_enabled")),
        "withdraw_min_usd": float(rm.get("withdraw_min_usd") or 5.0),
        "withdraw_max_usd": float(rm.get("withdraw_max_usd") or 500.0),
        "withdraw_daily_cap_usd": float(rm.get("withdraw_daily_cap_usd") or 1000.0),
        "disclaimer_coins": rm.get("disclaimer_coins") or cfg.get("disclaimer") or "",
        "disclaimer_mn2": rm.get("disclaimer_mn2") or (
            "MN2 bets use your on-chain wallet balance. Virtual coin bets remain separate."
        ),
        "disclaimer_paypal": rm.get("disclaimer_paypal") or (
            "USD bets use your PayPal-funded casino balance. Deposit first, then stake in USD."
        ),
    }


def _paypal_enabled() -> bool:
    pay = _payment_config()
    return pay["enabled"] and "paypal" in pay["rails"]


def _exchange_stake_map() -> Dict[str, Dict[str, Any]]:
    """symbol(lower) -> stake meta from exchange catalog."""
    try:
        from backend.services.crypto_exchange_service import list_casino_stake_assets

        return {
            str(a.get("symbol") or "").strip().lower(): a
            for a in (list_casino_stake_assets() or [])
            if str(a.get("symbol") or "").strip()
        }
    except Exception:
        return {"mn2": {"symbol": "mn2", "label": "MN2", "min_bet": 0.05, "max_bet": 5.0, "decimals": 8}}


def _normalize_currency(currency: Optional[str]) -> str:
    c = (currency or "coins").strip().lower()
    pay = _payment_config()
    if c in ("usd", "paypal", "fiat"):
        if pay["enabled"] and "paypal" in pay["rails"]:
            return "usd"
        return "coins"
    if c == "coins":
        return "coins"
    if not pay["enabled"]:
        return "coins"
    # Exchange catalog coins (mn2, btc, eth, usdt, …) as stake rails
    if c in _exchange_stake_map():
        if c == "mn2" and "mn2" not in (pay.get("rails") or []):
            # Keep MN2 gated on the classic rail when listed
            return "coins"
        return c
    return "coins"


def _user_fiat_balance(user_id: str) -> float:
    from backend.services.unified_points_database import unified_points_db

    result = unified_points_db.get_all_points(user_id)
    points = result.get("points") if isinstance(result, dict) else {}
    if not isinstance(points, dict):
        return 0.0
    bal = float(points.get("casino_fiat_balance") or 0)
    if bal == 0 and isinstance(points.get("systems"), dict):
        bal = float(points["systems"].get("casino_fiat_balance") or 0)
    return bal


def _user_balance(user_id: str, currency: str) -> float:
    if currency == "coins":
        return _user_coins(user_id)
    if currency == "usd":
        return _user_fiat_balance(user_id)
    if currency == "mn2":
        return _user_mn2_balance(user_id)
    try:
        from backend.services.crypto_exchange_service import get_symbol_balance

        return float(get_symbol_balance(user_id, currency.upper()) or 0)
    except Exception:
        return 0.0


def _asset_decimals(currency: str) -> int:
    if currency == "usd":
        return 2
    if currency == "coins":
        return 0
    meta = _exchange_stake_map().get(currency) or {}
    try:
        return max(0, min(12, int(meta.get("decimals") or 8)))
    except (TypeError, ValueError):
        return 8


def _parse_bet_amount(bet: Any, currency: str) -> Optional[float]:
    try:
        amount = float(bet)
    except (TypeError, ValueError):
        return None
    if currency == "coins":
        return float(int(amount))
    return round(amount, _asset_decimals(currency))


def _round_payout(amount: float, currency: str) -> float:
    if currency == "coins":
        return float(int(round(amount)))
    return round(amount, _asset_decimals(currency))


def _currency_label(currency: str) -> str:
    if currency == "coins":
        return "coins"
    if currency == "usd":
        return "USD"
    meta = _exchange_stake_map().get(currency)
    if meta and meta.get("label"):
        return str(meta["label"])
    return (currency or "").upper() or "coins"


def _mn2_config() -> Dict[str, Any]:
    try:
        with open(_MN2_CONFIG_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _user_mn2_balance(user_id: str) -> float:
    from backend.services.unified_points_database import unified_points_db

    result = unified_points_db.get_all_points(user_id)
    points = result.get("points") if isinstance(result, dict) else {}
    if not isinstance(points, dict):
        return 0.0
    bal = float(points.get("mn2_balance") or 0)
    if bal == 0 and isinstance(points.get("systems"), dict):
        bal = float(points["systems"].get("mn2_balance") or 0)
    return bal


def get_public_config() -> Dict[str, Any]:
    cfg = _load_config()
    games = cfg.get("games") if isinstance(cfg.get("games"), dict) else {}
    public_games = {}
    for key, game in games.items():
        if not isinstance(game, dict):
            continue
        row = {
            "label": game.get("label") or key,
            "payout_multiplier": float(game.get("payout_multiplier") or 0),
            "choices": game.get("choices") or [],
        }
        sides = game.get("sides")
        if sides is not None:
            row["sides"] = int(sides)
        if game.get("min_multiplier") is not None:
            row["min_multiplier"] = float(game.get("min_multiplier"))
        if game.get("max_multiplier") is not None:
            row["max_multiplier"] = float(game.get("max_multiplier"))
        if game.get("symbols"):
            row["symbols"] = list(game.get("symbols"))
        if game.get("match_2_multiplier") is not None:
            row["match_2_multiplier"] = float(game.get("match_2_multiplier"))
        if game.get("match_3_multiplier") is not None:
            row["match_3_multiplier"] = float(game.get("match_3_multiplier"))
        if isinstance(game.get("payout_multipliers"), dict):
            row["payout_multipliers"] = game.get("payout_multipliers")
        if str(key).startswith("slot_"):
            for field in (
                "icon", "volatility", "rtp_estimate", "reels", "rows", "symbol_display",
                "wild_symbols", "scatter_symbol", "scatter_min", "scatter_multiplier",
                "jackpot_symbol", "jackpot_multiplier", "paytable", "weights",
                "theme_color", "accent", "glow_color", "version", "math_id", "math_mode",
                "free_spins", "paylines", "bonus_game", "mult_symbols", "strips",
                "expanding_wilds", "mystery", "cascades", "hold_spin", "collect_meter",
                "buy_bonus", "jackpot_ladder", "clip_replay", "duel_race",
            ):
                if game.get(field) is not None:
                    row[field] = game.get(field)
            row["art_pack"] = _slot_art_pack(
                key,
                symbols=list(game.get("symbols") or []),
                symbol_display=game.get("symbol_display") if isinstance(game.get("symbol_display"), dict) else {},
            )
            row["has_wild"] = bool(game.get("wild_symbols"))
            row["has_scatter"] = bool(game.get("scatter_symbol"))
            row["has_free_spins"] = bool(game.get("free_spins"))
            row["has_bonus_game"] = bool(
                (game.get("bonus_game") or {}).get("enabled")
                if isinstance(game.get("bonus_game"), dict)
                else False
            )
            row["has_mult"] = bool(game.get("mult_symbols"))
            row["has_hold_spin"] = bool((game.get("hold_spin") or {}).get("enabled")) if isinstance(game.get("hold_spin"), dict) else False
            row["has_cascades"] = bool((game.get("cascades") or {}).get("enabled")) if isinstance(game.get("cascades"), dict) else False
            row["has_expanding_wilds"] = bool((game.get("expanding_wilds") or {}).get("enabled")) if isinstance(game.get("expanding_wilds"), dict) else False
            row["has_mystery"] = bool((game.get("mystery") or {}).get("enabled")) if isinstance(game.get("mystery"), dict) else False
            row["has_buy_bonus"] = bool((game.get("buy_bonus") or {}).get("enabled")) if isinstance(game.get("buy_bonus"), dict) else False
            row["has_collect_meter"] = bool((game.get("collect_meter") or {}).get("enabled")) if isinstance(game.get("collect_meter"), dict) else False
            row["has_jackpot_ladder"] = bool((game.get("jackpot_ladder") or {}).get("enabled")) if isinstance(game.get("jackpot_ladder"), dict) else False
            row["buy_bonus_cost_mult"] = float((game.get("buy_bonus") or {}).get("cost_mult") or 50) if isinstance(game.get("buy_bonus"), dict) else None
            row["platform"] = "v2" if str(game.get("version") or "").startswith("2") or str(key).endswith("_v2") else "v1"
        if key == "crash":
            for field in (
                "icon", "rtp_estimate", "house_edge", "growth_per_second",
                "max_round_seconds", "max_auto_cashout",
            ):
                if game.get(field) is not None:
                    row[field] = game.get(field)
        if key == "plinko":
            for field in ("icon", "rtp_estimate", "rows", "risk_tables"):
                if game.get(field) is not None:
                    row[field] = game.get(field)
        if key == "mines":
            for field in (
                "icon", "rtp_estimate", "tiles", "default_mines",
                "min_mines", "max_mines", "house_edge",
            ):
                if game.get(field) is not None:
                    row[field] = game.get(field)
        if key == "wheel":
            for field in ("icon", "rtp_estimate", "risk_tables"):
                if game.get(field) is not None:
                    row[field] = game.get(field)
        if key == "keno":
            for field in ("icon", "rtp_estimate", "pool", "draw", "max_spots", "pay_table"):
                if game.get(field) is not None:
                    row[field] = game.get(field)
        if key == "hilo":
            for field in ("icon", "rtp_estimate", "ranks", "house_edge"):
                if game.get(field) is not None:
                    row[field] = game.get(field)
        if key == "roulette":
            for field in ("icon", "rtp_estimate", "pockets"):
                if game.get(field) is not None:
                    row[field] = game.get(field)
        for card_key in ("blackjack", "baccarat", "video_poker"):
            if key == card_key:
                for field in ("icon", "rtp_estimate", "house_edge", "blackjack_payout", "banker_commission", "paytable"):
                    if game.get(field) is not None:
                        row[field] = game.get(field)
        public_games[key] = row
    pay = _payment_config()
    mn2_cfg = _mn2_config()
    featured = cfg.get("featured_games") if isinstance(cfg.get("featured_games"), list) else []
    social_links = cfg.get("social_links") if isinstance(cfg.get("social_links"), list) else []
    stake_currencies = _stake_currency_catalog(pay)
    return {
        "currency": cfg.get("currency") or "coins",
        "disclaimer": pay["disclaimer_coins"] if not pay["enabled"] else pay["disclaimer_mn2"],
        "min_bet": int(cfg.get("min_bet") or 1),
        "max_bet": int(cfg.get("max_bet") or 500),
        "max_bets_per_day": int(cfg.get("max_bets_per_day") or 200),
        "featured_games": featured,
        "social_links": social_links,
        "games": public_games,
        "stake_currencies": stake_currencies,
        "real_money": {
            "enabled": pay["enabled"],
            "rails": pay["rails"],
            "mn2_min_bet": pay["mn2_min_bet"],
            "mn2_max_bet": pay["mn2_max_bet"],
            "paypal_min_bet": pay["paypal_min_bet"],
            "paypal_max_bet": pay["paypal_max_bet"],
            "paypal_currency": pay["paypal_currency"],
            "paypal_deposit_packs": pay["paypal_deposit_packs"],
            "withdraw_enabled": pay["withdraw_enabled"],
            "withdraw_min_usd": pay["withdraw_min_usd"],
            "withdraw_max_usd": pay["withdraw_max_usd"],
            "withdraw_daily_cap_usd": pay["withdraw_daily_cap_usd"],
            "ticker": mn2_cfg.get("ticker") or "MN2",
            "coins_per_mn2": float(mn2_cfg.get("coins_per_mn2") or 100),
            "stake_currencies": stake_currencies,
        },
    }


def _stake_currency_catalog(pay: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    """Coins + USD + every exchange catalog coin for the casino stake bar."""
    pay = pay or _payment_config()
    raw = _load_config()
    rows: List[Dict[str, Any]] = [
        {
            "id": "coins",
            "label": "Coins",
            "name": "Virtual coins",
            "kind": "virtual",
            "min_bet": float(raw.get("min_bet") or 1),
            "max_bet": float(raw.get("max_bet") or 500),
            "decimals": 0,
            "enabled": True,
        }
    ]
    if pay.get("enabled") and "paypal" in (pay.get("rails") or []):
        rows.append({
            "id": "usd",
            "label": "USD",
            "name": "PayPal USD balance",
            "kind": "fiat",
            "min_bet": float(pay.get("paypal_min_bet") or 0.5),
            "max_bet": float(pay.get("paypal_max_bet") or 25),
            "decimals": 2,
            "enabled": True,
        })
    if pay.get("enabled"):
        for asset in _exchange_stake_map().values():
            sym = str(asset.get("symbol") or "").strip().lower()
            if not sym or sym == "coins":
                continue
            if sym == "mn2" and "mn2" not in (pay.get("rails") or []):
                continue
            rows.append({
                "id": sym,
                "label": asset.get("label") or sym.upper(),
                "name": asset.get("name") or sym.upper(),
                "kind": "exchange",
                "min_bet": float(asset.get("min_bet") or 0.001),
                "max_bet": float(asset.get("max_bet") or 1),
                "decimals": int(asset.get("decimals") or 8),
                "price_usd": asset.get("price_usd"),
                "category": asset.get("category") or "",
                "enabled": True,
            })
    return rows


def _user_coins(user_id: str) -> float:
    from backend.services.unified_points_database import unified_points_db

    result = unified_points_db.get_all_points(user_id)
    points = result.get("points") if isinstance(result, dict) else {}
    if not isinstance(points, dict):
        return 0.0
    return float(points.get("coins") or 0)


def get_balance(user_id: str) -> Dict[str, Any]:
    try:
        cfg = get_public_config()
        pay = _payment_config()
        stake_currencies = cfg.get("stake_currencies") or _stake_currency_catalog(pay)
        exchange_balances: Dict[str, float] = {}
        for row in stake_currencies:
            rid = str(row.get("id") or "").strip().lower()
            if not rid or rid in ("coins", "usd"):
                continue
            exchange_balances[rid] = round(_user_balance(user_id, rid), 12)
        return {
            "success": True,
            "user_id": user_id,
            "currency": cfg["currency"],
            "balance": _user_coins(user_id),
            "mn2_balance": _user_mn2_balance(user_id),
            "fiat_balance": _user_fiat_balance(user_id),
            "exchange_balances": exchange_balances,
            "stake_currencies": stake_currencies,
            "real_money": {
                "enabled": pay["enabled"],
                "rails": pay["rails"],
                "mn2_min_bet": pay["mn2_min_bet"],
                "mn2_max_bet": pay["mn2_max_bet"],
                "paypal_min_bet": pay["paypal_min_bet"],
                "paypal_max_bet": pay["paypal_max_bet"],
                "paypal_deposit_packs": pay["paypal_deposit_packs"],
                "withdraw_enabled": pay["withdraw_enabled"],
                "withdraw_min_usd": pay["withdraw_min_usd"],
                "withdraw_max_usd": pay["withdraw_max_usd"],
                "withdraw_daily_cap_usd": pay["withdraw_daily_cap_usd"],
                "disclaimer_mn2": pay["disclaimer_mn2"],
                "disclaimer_paypal": pay["disclaimer_paypal"],
                "disclaimer_coins": pay["disclaimer_coins"],
                "stake_currencies": stake_currencies,
            },
            "active_currency": "coins",
            "bets_today": _count_bets_today(user_id),
            "max_bets_per_day": cfg["max_bets_per_day"],
            "min_bet": cfg["min_bet"],
            "max_bet": cfg["max_bet"],
            "mn2_min_bet": pay["mn2_min_bet"],
            "mn2_max_bet": pay["mn2_max_bet"],
            "paypal_min_bet": pay["paypal_min_bet"],
            "paypal_max_bet": pay["paypal_max_bet"],
            "paypal_deposit_packs": pay["paypal_deposit_packs"],
            "disclaimer": pay["disclaimer_coins"],
            "games": cfg.get("games") or {},
            "featured_games": cfg.get("featured_games") or [],
            "social_links": cfg.get("social_links") or [],
        }
    except Exception as exc:
        return {
            "success": False,
            "user_id": user_id,
            "error": str(exc),
            "currency": "coins",
            "balance": 0,
            "mn2_balance": 0,
            "fiat_balance": 0,
            "bets_today": 0,
            "max_bets_per_day": 200,
            "min_bet": 5,
            "max_bet": 500,
            "disclaimer": "",
            "games": {},
        }


def _validate_bet(user_id: str, bet: float, currency: str = "coins") -> Optional[str]:
    currency = _normalize_currency(currency)
    amount = _parse_bet_amount(bet, currency)
    if amount is None or amount <= 0:
        return "Invalid bet amount"
    if currency in ("mn2", "usd"):
        try:
            from backend.services import mn2_spork_service as spork
            ok, reason = spork.casino_real_money_spork_ok()
            if not ok:
                return f"Casino real-money bets paused ({reason.replace('_', ' ')})"
        except Exception:
            # Fail closed: pause real-money bets when the spork check itself errors.
            return "Casino real-money bets paused (spork check unavailable)"
        try:
            from flask import has_request_context, request
            from backend.services.account_security_service import check_real_money_action

            token = None
            if has_request_context():
                data = request.get_json(silent=True) or {}
                token = data.get("verification_token") or data.get("security_token")
            sec_err = check_real_money_action(user_id, verification_token=token)
            if sec_err:
                return sec_err
        except Exception:
            # Fail closed: a broken security check must not let real-money bets through.
            return "Security verification unavailable; real-money bets are paused. Try again shortly."
    cfg = get_public_config()
    pay = _payment_config()
    if currency in ("mn2", "usd"):
        try:
            tiers = (cfg.get("bet_tiers") or []) if isinstance(cfg.get("bet_tiers"), list) else []
            if tiers:
                from backend.services.unified_points_database import unified_points_db
                pts = unified_points_db.get_all_points(str(user_id))
                xp = float((pts.get("points") or {}).get("xp_total") or (pts.get("systems") or {}).get("xp_total") or 0)
                tier = None
                for t in sorted(tiers, key=lambda x: int(x.get("min_xp") or 0), reverse=True):
                    if xp >= float(t.get("min_xp") or 0):
                        tier = t
                        break
                if tier:
                    cap_key = "max_bet_mn2" if currency == "mn2" else "max_bet_usd"
                    cap = tier.get(cap_key)
                    if cap is not None and amount > float(cap):
                        return f"Bet exceeds tier cap ({cap} {currency}) — earn more XP to unlock higher limits"
        except Exception:
            pass
    if currency == "mn2":
        if amount < pay["mn2_min_bet"]:
            return f"Minimum bet is {pay['mn2_min_bet']} MN2"
        if amount > pay["mn2_max_bet"]:
            return f"Maximum bet is {pay['mn2_max_bet']} MN2"
    elif currency == "usd":
        if amount < pay["paypal_min_bet"]:
            return f"Minimum bet is ${pay['paypal_min_bet']:.2f} USD"
        if amount > pay["paypal_max_bet"]:
            return f"Maximum bet is ${pay['paypal_max_bet']:.2f} USD"
    elif currency == "coins":
        if amount < cfg["min_bet"]:
            return f"Minimum bet is {cfg['min_bet']} coins"
        if amount > cfg["max_bet"]:
            return f"Maximum bet is {cfg['max_bet']} coins"
    else:
        meta = _exchange_stake_map().get(currency) or {}
        min_bet = float(meta.get("min_bet") or 0.001)
        max_bet = float(meta.get("max_bet") or (min_bet * 100))
        label = _currency_label(currency)
        if amount < min_bet:
            return f"Minimum bet is {min_bet} {label}"
        if amount > max_bet:
            return f"Maximum bet is {max_bet} {label}"
    daily_cap = int(cfg["max_bets_per_day"])
    try:
        from backend.services.casino_responsible_gaming import profit_agent_daily_cap
        agent_cap = profit_agent_daily_cap(user_id)
        if agent_cap is not None:
            daily_cap = agent_cap
    except Exception:
        pass
    if _count_bets_today(user_id) >= daily_cap:
        return "Daily bet limit reached"
    if _user_balance(user_id, currency) < amount:
        return f"Insufficient {_currency_label(currency)}"
    try:
        from backend.services.casino_responsible_gaming import check_before_bet
        rg_err = check_before_bet(user_id, amount, currency)
        if rg_err:
            return rg_err
    except ImportError:
        pass
    return None


def _apply_balance_delta(
    user_id: str,
    delta: float,
    currency: str,
    game: str,
    meta: Dict[str, Any],
) -> Optional[Dict[str, Any]]:
    """Apply a balance change; returns the ledger result so reward paths can fail closed."""
    from backend.services.unified_points_database import unified_points_db

    if delta == 0:
        return None
    if currency == "mn2":
        point_type = "mn2_balance"
        source = "casino_mn2"
    elif currency == "usd":
        point_type = "casino_fiat_balance"
        source = "casino_paypal"
    elif currency == "coins":
        point_type = "coins"
        source = "casino"
    else:
        from backend.services.crypto_exchange_service import adjust_symbol_balance

        adjust_symbol_balance(
            user_id,
            currency.upper(),
            float(delta),
            source="casino_exchange",
            meta={"game": game, "currency": currency, **meta},
        )
        return None
    return unified_points_db.add_points(
        user_id=user_id,
        point_type=point_type,
        amount=float(delta),
        source=source,
        metadata={"game": game, "currency": currency, **meta},
    )


def _apply_coin_delta(user_id: str, delta: int, game: str, meta: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    return _apply_balance_delta(user_id, float(delta), "coins", game, meta)


def _finalize_bet(
    user_id: str,
    game: str,
    bet: float,
    outcome: str,
    payout: float,
    details: Dict[str, Any],
    *,
    skip_stake: bool = False,
    exclude_leaderboard: bool = False,
    parent_bet_id: Optional[str] = None,
    double_step: int = 0,
    currency: str = "coins",
) -> Dict[str, Any]:
    currency = _normalize_currency(currency)
    bet = _parse_bet_amount(bet, currency) or 0
    payout = _round_payout(payout, currency)
    net = _round_payout(payout - (0 if skip_stake else bet), currency)
    if not skip_stake and bet > 0:
        _apply_balance_delta(user_id, -bet, currency, game, {"phase": "stake", **details})
    if payout > 0:
        _apply_balance_delta(user_id, payout, currency, game, {"phase": "payout", **details})

    row = {
        "bet_id": str(uuid.uuid4()),
        "user_id": user_id,
        "game": game,
        "bet": bet,
        "currency": currency,
        "outcome": outcome,
        "payout": payout,
        "net": net,
        "details": details,
        "created_at": _iso(),
        "exclude_leaderboard": exclude_leaderboard,
        "parent_bet_id": parent_bet_id,
        "double_step": double_step,
    }
    jackpot_award = _append_ledger(row)
    if currency == "mn2":
        try:
            from backend.services.activity_events_service import emit
            emit(
                "casino_mn2_bet",
                channel="casino",
                user_id=user_id,
                payload={"game": game, "bet": bet, "payout": payout, "net": net, "outcome": outcome, "bet_id": row["bet_id"]},
            )
        except Exception:
            pass
        try:
            from backend.services.exchange_casino_leaderboard_service import record_highroller_net

            record_highroller_net(user_id, net)
        except Exception:
            pass
        try:
            from backend.services.mn2_limb_head_bridge import notify_battle_outcome

            notify_battle_outcome(
                player_id=user_id,
                game=game,
                bet_mn2=bet,
                outcome=outcome,
                payout_mn2=payout,
                bet_id=row["bet_id"],
                details=details if isinstance(details, dict) else {},
                txid=f"ledger:casino:{row['bet_id']}",
                route="sinks",
            )
        except Exception:
            pass
        if net > 0 and outcome in ("win", "jackpot", "payout"):
            try:
                from backend.services.exchange_casino_quest_service import record_bridge_action, emit_bridge_market_event

                record_bridge_action(user_id, "casino_mn2_win")
                min_net = float(os.environ.get("BRIDGE_MARKET_MIN_MN2_WIN", "0.5"))
                if net >= min_net:
                    emit_bridge_market_event("casino_mn2_big_win", user_id, {
                        "game": game, "net": net, "bet": bet, "payout": payout, "outcome": outcome,
                    })
            except Exception:
                pass
    if net > 0 and outcome in ("win", "jackpot", "payout"):
        try:
            from backend.services.casino_social_service import on_big_win
            on_big_win(
                user_id=user_id,
                game=game,
                currency=currency,
                net=net,
                payout=payout,
                bet_id=row["bet_id"],
            )
        except Exception:
            pass
    try:
        from backend.services.casino_responsible_gaming import record_after_bet
        record_after_bet(user_id, net, currency)
    except ImportError:
        pass
    try:
        from backend.services.casino_social_service import track_referral_casino_play, track_referral_bet
        track_referral_casino_play(user_id)
        track_referral_bet(user_id)
    except Exception:
        pass
    if not skip_stake and bet > 0:
        try:
            from backend.services.battle_pass_service import record_battle_pass_action, record_casino_bet_volume

            record_battle_pass_action(user_id, "casino_bet")
            if currency == "coins":
                record_casino_bet_volume(user_id, bet)
        except Exception:
            pass
    trophy_rebate = None
    try:
        from backend.services.casino_trophy_rake_rebate import apply_rebate
        trophy_rebate = apply_rebate(user_id, bet, net, currency, game)
    except ImportError:
        pass
    podcast_bonus = None
    try:
        podcast_active = bool(details.get("podcast_active"))
        if not podcast_active:
            from flask import has_request_context, request
            if has_request_context():
                body = request.get_json(silent=True) or {}
                podcast_active = bool(body.get("podcast_active"))
        from backend.services.casino_podcast_bonus_service import maybe_award_podcast_bonus
        podcast_bonus = maybe_award_podcast_bonus(user_id, podcast_active=podcast_active, currency=currency)
    except Exception:
        pass
    result = {
        "success": True,
        "bet_id": row["bet_id"],
        "game": game,
        "bet": bet,
        "currency": currency,
        "outcome": outcome,
        "payout": payout,
        "net": net,
        "balance": _user_balance(user_id, currency),
        "details": details,
    }
    if jackpot_award:
        result["jackpot"] = jackpot_award
        try:
            from backend.services.casino_social_service import on_jackpot_win
            on_jackpot_win(
                user_id=user_id,
                currency=jackpot_award.get("currency") or currency,
                amount=float(jackpot_award.get("amount") or 0),
                reason=str((details or {}).get("jackpot_reason") or "jackpot"),
                bet_id=row["bet_id"],
            )
        except Exception:
            pass
    if trophy_rebate:
        result["trophy_rebate"] = trophy_rebate
        result["balance"] = _user_balance(user_id, currency)
    if podcast_bonus:
        result["podcast_bonus"] = podcast_bonus
        result["balance"] = _user_balance(user_id, currency)
    if currency == "coins":
        result["coins_balance"] = _user_coins(user_id)
        result["mn2_balance"] = _user_mn2_balance(user_id)
        result["fiat_balance"] = _user_fiat_balance(user_id)
    else:
        result["mn2_balance"] = _user_mn2_balance(user_id)
        result["fiat_balance"] = _user_fiat_balance(user_id)
        result["coins_balance"] = _user_coins(user_id)
    result.update(_double_offer(row))
    return result


def play_coin_flip(user_id: str, bet: float, choice: str, currency: str = "coins") -> Dict[str, Any]:
    currency = _normalize_currency(currency)
    cfg = get_public_config()
    game_cfg = (cfg.get("games") or {}).get("coin_flip") or {}
    allowed = [c.lower() for c in (game_cfg.get("choices") or ["heads", "tails"])]
    pick = (choice or "").strip().lower()
    if pick not in allowed:
        return {"success": False, "error": f"choice must be one of {allowed}"}
    err = _validate_bet(user_id, bet, currency)
    if err:
        return {"success": False, "error": err}
    amount = _parse_bet_amount(bet, currency) or 0
    result = random.choice(allowed)
    multiplier = float(game_cfg.get("payout_multiplier") or 1.9)
    payout = _round_payout(amount * multiplier, currency) if result == pick else 0
    outcome = "win" if payout > 0 else "loss"
    return _finalize_bet(
        user_id,
        "coin_flip",
        amount,
        outcome,
        payout,
        {"choice": pick, "result": result, "multiplier": multiplier},
        currency=currency,
    )


def play_dice(user_id: str, bet: float, guess: int, currency: str = "coins") -> Dict[str, Any]:
    currency = _normalize_currency(currency)
    cfg = get_public_config()
    game_cfg = (cfg.get("games") or {}).get("dice") or {}
    sides = int(game_cfg.get("sides") or 6)
    try:
        pick = int(guess)
    except (TypeError, ValueError):
        return {"success": False, "error": "guess must be an integer"}
    if pick < 1 or pick > sides:
        return {"success": False, "error": f"guess must be between 1 and {sides}"}
    err = _validate_bet(user_id, bet, currency)
    if err:
        return {"success": False, "error": err}
    amount = _parse_bet_amount(bet, currency) or 0
    roll = random.randint(1, sides)
    multiplier = float(game_cfg.get("payout_multiplier") or 4.0)
    payout = _round_payout(amount * multiplier, currency) if roll == pick else 0
    outcome = "win" if payout > 0 else "loss"
    return _finalize_bet(
        user_id,
        "dice",
        amount,
        outcome,
        payout,
        {"guess": pick, "roll": roll, "sides": sides, "multiplier": multiplier},
        currency=currency,
    )


def play_rps_bet(user_id: str, bet: float, choice: str, currency: str = "coins") -> Dict[str, Any]:
    currency = _normalize_currency(currency)
    cfg = get_public_config()
    game_cfg = (cfg.get("games") or {}).get("rps_bet") or {}
    allowed = [c.lower() for c in (game_cfg.get("choices") or ["rock", "paper", "scissors"])]
    pick = (choice or "").strip().lower()
    if pick not in allowed:
        return {"success": False, "error": f"choice must be one of {allowed}"}
    err = _validate_bet(user_id, bet, currency)
    if err:
        return {"success": False, "error": err}
    amount = _parse_bet_amount(bet, currency) or 0
    opponent = random.choice(allowed)
    if pick == opponent:
        outcome = "draw"
        payout = amount
    elif _RPS_BEATS.get(pick) == opponent:
        outcome = "win"
        multiplier = float(game_cfg.get("payout_multiplier") or 2.0)
        payout = _round_payout(amount * multiplier, currency)
    else:
        outcome = "loss"
        payout = 0
    return _finalize_bet(
        user_id,
        "rps_bet",
        amount,
        outcome,
        payout,
        {"choice": pick, "opponent": opponent, "multiplier": float(game_cfg.get("payout_multiplier") or 2.0)},
        currency=currency,
    )


def get_history(user_id: str, limit: int = 25) -> Dict[str, Any]:
    safe_limit = max(1, min(int(limit or 25), 100))
    return {"success": True, "user_id": user_id, "history": _read_ledger(user_id, safe_limit)}


# ---------------------------------------------------------------------------
# Crash — live multiplier game (provably fair, stateful: start then cash out)
# ---------------------------------------------------------------------------

def _crash_config() -> Dict[str, Any]:
    cfg = _load_config()
    game = (cfg.get("games") or {}).get("crash") if isinstance(cfg.get("games"), dict) else {}
    game = game if isinstance(game, dict) else {}
    return {
        "label": game.get("label") or "Crash",
        "icon": game.get("icon") or "🚀",
        "house_edge": float(game.get("house_edge") if game.get("house_edge") is not None else 0.03),
        "growth_per_second": float(game.get("growth_per_second") or 0.13863),
        "max_round_seconds": float(game.get("max_round_seconds") or 60),
        "max_auto_cashout": float(game.get("max_auto_cashout") or 100.0),
        "rtp_estimate": float(game.get("rtp_estimate") or 97.0),
    }


def _crash_rounds_path() -> str:
    log_dir = _log_dir()
    os.makedirs(log_dir, exist_ok=True)
    return os.path.join(log_dir, "casino_crash_rounds.json")


def _load_crash_rounds() -> Dict[str, Any]:
    path = _crash_rounds_path()
    if not os.path.isfile(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_crash_rounds(data: Dict[str, Any]) -> None:
    try:
        with open(_crash_rounds_path(), "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except OSError:
        pass


def _crash_elapsed_seconds(round_state: Dict[str, Any]) -> float:
    try:
        started = datetime.fromisoformat(round_state.get("started_at"))
    except Exception:
        return 0.0
    return max(0.0, (_utcnow() - started).total_seconds())


def _settle_crash_round(round_state: Dict[str, Any], payout: float, outcome: str) -> Dict[str, Any]:
    """Credit payout for a pre-staked crash round and write a correct ledger row."""
    user_id = round_state["user_id"]
    currency = _normalize_currency(round_state.get("currency"))
    bet = _parse_bet_amount(round_state.get("bet"), currency) or 0
    payout = _round_payout(payout, currency)
    net = _round_payout(payout - bet, currency)
    if payout > 0:
        _apply_balance_delta(user_id, payout, currency, "crash", {"phase": "payout"})
    details = {
        "bust": round_state.get("bust"),
        "cashout": round_state.get("cashout"),
        "growth_per_second": round_state.get("growth_per_second"),
        "fairness": round_state.get("fairness"),
        "auto_cashout": round_state.get("auto_cashout"),
    }
    row = {
        "bet_id": round_state.get("round_id") or str(uuid.uuid4()),
        "user_id": user_id,
        "game": round_state.get("game") or "crash",
        "bet": bet,
        "currency": currency,
        "outcome": outcome,
        "payout": payout,
        "net": net,
        "details": details,
        "created_at": _iso(),
        "exclude_leaderboard": False,
        "parent_bet_id": None,
        "double_step": 0,
    }
    jackpot_award = _append_ledger(row)
    result = {
        "success": True,
        "bet_id": row["bet_id"],
        "round_id": round_state.get("round_id"),
        "game": "crash",
        "bet": bet,
        "currency": currency,
        "outcome": outcome,
        "payout": payout,
        "net": net,
        "cashout": round_state.get("cashout"),
        "bust": round_state.get("bust"),
        "balance": _user_balance(user_id, currency),
        "coins_balance": _user_coins(user_id),
        "mn2_balance": _user_mn2_balance(user_id),
        "fiat_balance": _user_fiat_balance(user_id),
        "details": details,
    }
    if jackpot_award:
        result["jackpot"] = jackpot_award
    return result


def _expire_stale_crash_rounds() -> None:
    """Treat abandoned rounds (never cashed out) as a bust loss and ledger them."""
    rounds = _load_crash_rounds()
    conf = _crash_config()
    grace = conf["max_round_seconds"] + 5.0
    changed = False
    for rid in list(rounds.keys()):
        state = rounds.get(rid)
        if not isinstance(state, dict) or state.get("settled"):
            rounds.pop(rid, None)
            changed = True
            continue
        if _crash_elapsed_seconds(state) > grace:
            state["cashout"] = 0.0
            _settle_crash_round(state, payout=0.0, outcome="loss")
            rounds.pop(rid, None)
            changed = True
    if changed:
        _save_crash_rounds(rounds)


def start_crash_round(
    user_id: str,
    bet: float,
    currency: str = "coins",
    auto_cashout: Optional[float] = None,
) -> Dict[str, Any]:
    from backend.services import casino_rng
    from backend.services.engines import crash as crash_engine

    currency = _normalize_currency(currency)
    _expire_stale_crash_rounds()
    rounds = _load_crash_rounds()
    for rid, state in rounds.items():
        if isinstance(state, dict) and state.get("user_id") == user_id and not state.get("settled"):
            return {
                "success": False,
                "error": "Finish your active crash round first",
                "code": "CRASH_ROUND_ACTIVE",
                "round_id": rid,
            }

    err = _validate_bet(user_id, bet, currency)
    if err:
        return {"success": False, "error": err}
    amount = _parse_bet_amount(bet, currency) or 0

    conf = _crash_config()
    auto = None
    if auto_cashout is not None:
        try:
            auto = max(1.01, min(float(auto_cashout), conf["max_auto_cashout"]))
        except (TypeError, ValueError):
            auto = None

    proof = casino_rng.draw(user_id)
    bust = crash_engine.crash_point(proof["float"], conf["house_edge"])

    # Stake is committed up front (matches the other games' immediate debit).
    _apply_balance_delta(user_id, -amount, currency, "crash", {"phase": "stake"})

    round_id = str(uuid.uuid4())
    round_state = {
        "round_id": round_id,
        "user_id": user_id,
        "bet": amount,
        "currency": currency,
        "bust": bust,
        "auto_cashout": auto,
        "growth_per_second": conf["growth_per_second"],
        "started_at": _iso(),
        "settled": False,
        "fairness": {
            "server_seed_hash": proof["server_seed_hash"],
            "client_seed": proof["client_seed"],
            "nonce": proof["nonce"],
        },
    }
    rounds[round_id] = round_state
    _save_crash_rounds(rounds)

    return {
        "success": True,
        "round_id": round_id,
        "bet": amount,
        "currency": currency,
        "auto_cashout": auto,
        "growth_per_second": conf["growth_per_second"],
        "max_round_seconds": conf["max_round_seconds"],
        "started_at": round_state["started_at"],
        "fairness": round_state["fairness"],
        "balance": _user_balance(user_id, currency),
        "coins_balance": _user_coins(user_id),
        "mn2_balance": _user_mn2_balance(user_id),
        "fiat_balance": _user_fiat_balance(user_id),
    }


def cashout_crash_round(
    user_id: str,
    round_id: str,
    multiplier: Optional[float] = None,
) -> Dict[str, Any]:
    from backend.services.engines import crash as crash_engine

    rounds = _load_crash_rounds()
    state = rounds.get(round_id)
    if not isinstance(state, dict):
        return {"success": False, "error": "Round not found", "code": "CRASH_ROUND_NOT_FOUND"}
    if state.get("user_id") != user_id:
        return {"success": False, "error": "Round does not belong to this user"}
    if state.get("settled"):
        return {"success": False, "error": "Round already settled", "code": "CRASH_ALREADY_SETTLED"}

    elapsed = _crash_elapsed_seconds(state)
    outcome_calc = crash_engine.settle(
        bust=float(state.get("bust") or 1.0),
        elapsed_seconds=elapsed,
        requested_multiplier=multiplier,
        auto_cashout=state.get("auto_cashout"),
        growth_per_second=float(state.get("growth_per_second") or 0.13863),
    )

    bet_currency = _normalize_currency(state.get("currency"))
    bet_amount = _parse_bet_amount(state.get("bet"), bet_currency) or 0
    if outcome_calc["won"]:
        state["cashout"] = outcome_calc["cashout"]
        payout = bet_amount * outcome_calc["multiplier"]
        outcome = "win"
    else:
        state["cashout"] = 0.0
        payout = 0.0
        outcome = "loss"

    state["settled"] = True
    result = _settle_crash_round(state, payout=payout, outcome=outcome)
    rounds.pop(round_id, None)
    _save_crash_rounds(rounds)
    result["multiplier"] = outcome_calc["multiplier"]
    return result


def record_crash_crew_settlement(
    user_id: str,
    *,
    bet: float,
    currency: str,
    bust: float,
    cashout: float,
    payout: float,
    outcome: str,
    fairness: Dict[str, Any],
    growth_per_second: float,
    crew_room_id: str,
) -> Dict[str, Any]:
    """Ledger a crash crew member result (individual stake already debited on launch)."""
    round_state = {
        "round_id": str(uuid.uuid4()),
        "user_id": user_id,
        "game": "crash_crew",
        "bet": bet,
        "currency": _normalize_currency(currency),
        "bust": bust,
        "cashout": cashout,
        "growth_per_second": growth_per_second,
        "fairness": {**(fairness or {}), "crew_room_id": crew_room_id},
        "auto_cashout": None,
    }
    result = _settle_crash_round(round_state, payout=payout, outcome=outcome)
    result["game"] = "crash_crew"
    result["crew_room_id"] = crew_room_id
    return result


# ---------------------------------------------------------------------------
# Provably-fair seed management + live activity feed
# ---------------------------------------------------------------------------

def get_fairness_state(user_id: str) -> Dict[str, Any]:
    from backend.services import casino_rng
    return casino_rng.public_state(user_id)


def set_fairness_client_seed(user_id: str, client_seed: str) -> Dict[str, Any]:
    from backend.services import casino_rng
    return casino_rng.set_client_seed(user_id, client_seed)


def rotate_fairness(user_id: str, new_client_seed: Optional[str] = None) -> Dict[str, Any]:
    from backend.services import casino_rng
    return casino_rng.rotate(user_id, new_client_seed)


def verify_fairness(server_seed: str, client_seed: str, nonce: int) -> Dict[str, Any]:
    from backend.services import casino_rng
    from backend.services.engines import crash as crash_engine

    if not server_seed or not client_seed:
        return {"success": False, "error": "server_seed, client_seed and nonce are required"}
    try:
        nonce_int = int(nonce)
    except (TypeError, ValueError):
        return {"success": False, "error": "nonce must be an integer"}
    proof = casino_rng.verify(server_seed, client_seed, nonce_int)
    proof["success"] = True
    proof["crash_bust"] = crash_engine.crash_point(proof["float"], _crash_config()["house_edge"])
    return proof


def get_activity_feed(limit: int = 12, currency: Optional[str] = None) -> Dict[str, Any]:
    from backend.services import casino_ledger

    safe_limit = max(1, min(int(limit or 12), 50))
    cur = _normalize_currency(currency) if currency else None
    wins = casino_ledger.recent_wins(limit=safe_limit, currency=cur)
    feed = []
    for row in wins:
        feed.append({
            "bet_id": row.get("bet_id"),
            "user_id": row.get("user_id"),
            "game": row.get("game"),
            "currency": row.get("currency"),
            "bet": row.get("bet"),
            "payout": row.get("payout"),
            "net": row.get("net"),
            "created_at": row.get("created_at"),
            "multiplier": (row.get("details") or {}).get("cashout"),
        })
    return {"success": True, "feed": feed}


def get_activity_stats(days: int = 5, currency: Optional[str] = None) -> Dict[str, Any]:
    from backend.services import casino_ledger

    cur = _normalize_currency(currency) if currency else None
    safe_days = max(1, min(int(days or 5), 30))
    daily = casino_ledger.daily_stats(days=safe_days, currency=cur)
    tournament_joins = 0
    try:
        tpath = os.path.join(_ROOT, "logs", "casino_tournament_ledger.jsonl")
        if os.path.isfile(tpath):
            from datetime import datetime, timedelta, timezone
            cutoff = (datetime.now(timezone.utc) - timedelta(days=safe_days - 1)).strftime("%Y-%m-%d")
            with open(tpath, "r", encoding="utf-8", errors="replace") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        row = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if str(row.get("type") or "") != "buyin":
                        continue
                    created = str(row.get("created_at") or "")[:10]
                    if created >= cutoff:
                        tournament_joins += 1
    except OSError:
        pass
    return {
        "success": True,
        "days": safe_days,
        "currency": cur or "all",
        "daily": daily,
        "tournament_joins": tournament_joins,
    }


def get_casino_social_preferences(user_id: str) -> Dict[str, Any]:
    from backend.services import casino_social_service

    prefs = casino_social_service.get_preferences(user_id)
    links = casino_social_service.get_social_links()
    discord = links.get("discord") or {}
    return {
        "success": True,
        "preferences": prefs,
        "share_ok": casino_social_service.may_share_win(user_id),
        "discord_earn_href": discord.get("discord_play_path") or "/discord-play/",
        "discord_invite_url": discord.get("invite_url"),
        "discord_earn_coins": discord.get("earn_coins_join") or 0,
    }


def set_casino_social_preferences(
    user_id: str,
    *,
    share_wins: Optional[bool] = None,
    country_code: Optional[str] = None,
    email_win_digest: Optional[bool] = None,
    digest_email: Optional[str] = None,
    push_free_daily: Optional[bool] = None,
    push_jackpot: Optional[bool] = None,
) -> Dict[str, Any]:
    from backend.services import casino_social_service

    return casino_social_service.set_preferences(
        user_id,
        share_wins=share_wins,
        country_code=country_code,
        email_win_digest=email_win_digest,
        digest_email=digest_email,
        push_free_daily=push_free_daily,
        push_jackpot=push_jackpot,
    )


def get_jackpots() -> Dict[str, Any]:
    from backend.services import casino_jackpot
    return casino_jackpot.public_pools()


def reconcile_jackpots() -> Dict[str, Any]:
    from backend.services import casino_jackpot
    return casino_jackpot.reconcile()


# ---------------------------------------------------------------------------
# Plinko — single-call drop (provably fair, config-driven payout table)
# ---------------------------------------------------------------------------

def _plinko_config() -> Dict[str, Any]:
    cfg = _load_config()
    game = (cfg.get("games") or {}).get("plinko") if isinstance(cfg.get("games"), dict) else {}
    game = game if isinstance(game, dict) else {}
    tables = game.get("risk_tables") if isinstance(game.get("risk_tables"), dict) else {}
    clean_tables: Dict[str, List[float]] = {}
    for risk, table in tables.items():
        if isinstance(table, list):
            clean_tables[str(risk).lower()] = [float(x) for x in table]
    return {
        "label": game.get("label") or "Plinko",
        "icon": game.get("icon") or "🟡",
        "rows": int(game.get("rows") or 12),
        "rtp_estimate": float(game.get("rtp_estimate") or 99.0),
        "risk_tables": clean_tables,
    }


def play_plinko(user_id: str, bet: float, risk: str = "medium", currency: str = "coins") -> Dict[str, Any]:
    from backend.services import casino_rng
    from backend.services.engines import plinko as plinko_engine

    currency = _normalize_currency(currency)
    conf = _plinko_config()
    risk = (risk or "medium").strip().lower()
    table = conf["risk_tables"].get(risk)
    if not table:
        return {"success": False, "error": f"risk must be one of {sorted(conf['risk_tables'].keys())}"}
    if len(table) != conf["rows"] + 1:
        return {"success": False, "error": "Plinko risk table is misconfigured"}

    err = _validate_bet(user_id, bet, currency)
    if err:
        return {"success": False, "error": err}
    amount = _parse_bet_amount(bet, currency) or 0

    proof = casino_rng.draw(user_id)
    res = plinko_engine.play(proof["float"], conf["rows"], table)
    multiplier = float(res["multiplier"])
    payout = _round_payout(amount * multiplier, currency)
    if payout > amount:
        outcome = "win"
    elif payout == amount:
        outcome = "draw"
    else:
        outcome = "loss"

    return _finalize_bet(
        user_id,
        "plinko",
        amount,
        outcome,
        payout,
        {
            "risk": risk,
            "rows": conf["rows"],
            "bin": res["bin"],
            "path": res["path"],
            "multiplier": multiplier,
            "fairness": {
                "server_seed_hash": proof["server_seed_hash"],
                "client_seed": proof["client_seed"],
                "nonce": proof["nonce"],
            },
        },
        currency=currency,
    )


def _quests_claims_path() -> str:
    log_dir = _log_dir()
    os.makedirs(log_dir, exist_ok=True)
    return os.path.join(log_dir, "casino_quest_claims.json")


def _load_quest_claims() -> Dict[str, Any]:
    path = _quests_claims_path()
    if not os.path.isfile(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_quest_claims(data: Dict[str, Any]) -> None:
    try:
        with open(_quests_claims_path(), "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except OSError:
        pass


def _battle_meta_config() -> Dict[str, Any]:
    cfg = _load_config()
    meta = cfg.get("battle_meta") if isinstance(cfg.get("battle_meta"), dict) else {}
    return {
        "window_hours": int(meta.get("window_hours") or 24),
        "max_events": int(meta.get("max_events") or 50),
        "rarity_base_multiplier": float(meta.get("rarity_base_multiplier") or 2.0),
        "rarity_min_multiplier": float(meta.get("rarity_min_multiplier") or 1.8),
        "rarity_max_multiplier": float(meta.get("rarity_max_multiplier") or 3.5),
        "difficulty_lanes": meta.get("difficulty_lanes") or ["easy", "balanced", "hard"],
    }


def _quest_streak_config() -> Dict[str, int]:
    cfg = _load_config()
    streaks = cfg.get("quest_streaks") if isinstance(cfg.get("quest_streaks"), dict) else {}
    return {
        "daily_all_claimed_bonus": int(streaks.get("daily_all_claimed_bonus") or 10),
        "streak_3_day_bonus": int(streaks.get("streak_3_day_bonus") or 25),
        "streak_days_required": int(streaks.get("streak_days_required") or 3),
    }


def _parse_iso(ts: str) -> Optional[datetime]:
    if not ts:
        return None
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except Exception:
        return None


def _collect_battle_telemetry(
    *,
    battle_modes: Optional[List[str]] = None,
    difficulty: Optional[str] = None,
    player_move: Optional[str] = None,
    require_opponent_move: bool = False,
    require_result: bool = False,
) -> List[Dict[str, Any]]:
    events: List[Dict[str, Any]] = []
    allowed_modes = {m.lower() for m in battle_modes} if battle_modes else None
    lane = (difficulty or "").strip().lower() or None
    if lane and lane not in ("easy", "balanced", "hard"):
        lane = None
    ctx_move = (player_move or "").strip().lower() or None
    if ctx_move and ctx_move not in _RPS_MOVES:
        ctx_move = None
    try:
        if not os.path.isfile(_BATTLE_V2_PATH):
            return events
        with open(_BATTLE_V2_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        for user_state in (data.get("users") or {}).values():
            if not isinstance(user_state, dict):
                continue
            for row in user_state.get("telemetry") or []:
                if not isinstance(row, dict):
                    continue
                mode = str(row.get("battle_mode") or "").strip().lower()
                if allowed_modes and mode not in allowed_modes:
                    continue
                if lane and str(row.get("difficulty") or "").strip().lower() != lane:
                    continue
                if ctx_move and str(row.get("player_move") or "").strip().lower() != ctx_move:
                    continue
                if require_opponent_move:
                    move = str(row.get("opponent_move") or "").strip().lower()
                    if move not in _RPS_MOVES:
                        continue
                if require_result:
                    result = str(row.get("result") or "").strip().lower()
                    if result not in ("win", "draw", "loss"):
                        continue
                events.append(row)
    except Exception:
        return events
    events.sort(key=lambda row: str(row.get("created_at") or ""), reverse=True)
    return events


def _collect_battle_rps_events() -> List[Dict[str, Any]]:
    return _collect_battle_telemetry(battle_modes=["rps"], require_opponent_move=True)


def _select_battle_window(events: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    meta = _battle_meta_config()
    cutoff = _utcnow() - timedelta(hours=meta["window_hours"])
    selected: List[Dict[str, Any]] = []
    for row in events:
        created = _parse_iso(str(row.get("created_at") or ""))
        if created and created.tzinfo is None:
            created = created.replace(tzinfo=timezone.utc)
        if created and created < cutoff:
            continue
        selected.append(row)
        if len(selected) >= meta["max_events"]:
            break
    return selected


def _rarity_multipliers(percentages: Dict[str, float]) -> Dict[str, float]:
    meta = _battle_meta_config()
    mults: Dict[str, float] = {}
    for move in _RPS_MOVES:
        pct = max(float(percentages.get(move) or 0), 0.01)
        raw = meta["rarity_base_multiplier"] / pct
        mults[move] = round(
            min(max(raw, meta["rarity_min_multiplier"]), meta["rarity_max_multiplier"]),
            2,
        )
    return mults


def _claimed_quest_ids(user_id: str) -> set:
    today = _today_key()
    data = _load_quest_claims()
    user_day = (data.get(user_id) or {}).get(today) or []
    return set(user_day) if isinstance(user_day, list) else set()


def _bonus_claimed_today(user_id: str, bonus_id: str) -> bool:
    data = _load_quest_claims()
    bonus_day = ((data.get(user_id) or {}).get("_bonus") or {}).get(_today_key()) or []
    return bonus_id in bonus_day if isinstance(bonus_day, list) else False


def _mark_bonus_claimed(user_id: str, bonus_id: str) -> None:
    data = _load_quest_claims()
    user_map = data.setdefault(user_id, {})
    bonus_map = user_map.setdefault("_bonus", {})
    today_bonus = bonus_map.setdefault(_today_key(), [])
    if bonus_id not in today_bonus:
        today_bonus.append(bonus_id)
    _save_quest_claims(data)


def _all_daily_quests_claimed(user_id: str) -> bool:
    defs = [q for q in _daily_quest_defs() if isinstance(q, dict) and q.get("id")]
    if not defs:
        return False
    claimed = _claimed_quest_ids(user_id)
    return all(str(q["id"]) in claimed for q in defs)


def _consecutive_all_claimed_days(user_id: str) -> int:
    data = _load_quest_claims()
    user_map = data.get(user_id) or {}
    required = len([q for q in _daily_quest_defs() if isinstance(q, dict) and q.get("id")])
    if required <= 0:
        return 0
    streak = 0
    day = _utcnow().date()
    for offset in range(30):
        key = (day - timedelta(days=offset)).strftime("%Y-%m-%d")
        claimed = user_map.get(key) or []
        if isinstance(claimed, list) and len(claimed) >= required:
            streak += 1
        else:
            break
    return streak


def _streak_bonus_eligible(user_id: str) -> bool:
    cfg = _quest_streak_config()
    streak = _consecutive_all_claimed_days(user_id)
    if streak < cfg["streak_days_required"]:
        return False
    data = _load_quest_claims()
    meta = (data.get(user_id) or {}).get("_meta") or {}
    last_at = int(meta.get("streak_bonus_at") or 0)
    return streak > last_at


def _mark_streak_bonus_claimed(user_id: str) -> None:
    data = _load_quest_claims()
    user_map = data.setdefault(user_id, {})
    meta = user_map.setdefault("_meta", {})
    meta["streak_bonus_at"] = _consecutive_all_claimed_days(user_id)
    _save_quest_claims(data)


def _quest_bonuses(user_id: str) -> List[Dict[str, Any]]:
    cfg = _quest_streak_config()
    streak = _consecutive_all_claimed_days(user_id)
    all_claimed = _all_daily_quests_claimed(user_id)
    return [
        {
            "id": "bonus_daily_all",
            "title": "Daily sweep",
            "description": "Claim all daily quests today",
            "reward_coins": cfg["daily_all_claimed_bonus"],
            "eligible": all_claimed,
            "claimed": _bonus_claimed_today(user_id, "bonus_daily_all"),
            "streak_days": streak,
        },
        {
            "id": "bonus_streak_3",
            "title": "Quest streak",
            "description": f"Claim all dailies {cfg['streak_days_required']} days in a row",
            "reward_coins": cfg["streak_3_day_bonus"],
            "eligible": _streak_bonus_eligible(user_id),
            "claimed": _bonus_claimed_today(user_id, "bonus_streak_3"),
            "streak_days": streak,
            "streak_required": cfg["streak_days_required"],
        },
    ]


def _mark_quest_claimed(user_id: str, quest_id: str) -> None:
    today = _today_key()
    data = _load_quest_claims()
    user_map = data.setdefault(user_id, {})
    claimed = user_map.setdefault(today, [])
    if quest_id not in claimed:
        claimed.append(quest_id)
    _save_quest_claims(data)


def _read_today_rows(user_id: str) -> List[Dict[str, Any]]:
    path = _ledger_path()
    if not os.path.isfile(path):
        return []
    today = _today_key()
    rows: List[Dict[str, Any]] = []
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if (
                    isinstance(row, dict)
                    and row.get("user_id") == user_id
                    and str(row.get("created_at") or "").startswith(today)
                ):
                    rows.append(row)
    except OSError:
        return []
    return rows


def _today_quest_metrics(user_id: str) -> Dict[str, int]:
    rows = _read_today_rows(user_id)
    wins = sum(1 for r in rows if r.get("outcome") == "win")
    net = sum(float(r.get("net") or 0) for r in rows)
    return {
        "bets": len(rows),
        "wins": wins,
        "net": int(net),
        "rps_distribution_bets": sum(1 for r in rows if r.get("game") == "rps_distribution"),
        "coin_flip_bets": sum(1 for r in rows if r.get("game") == "coin_flip"),
        "dice_wins": sum(1 for r in rows if r.get("game") == "dice" and r.get("outcome") == "win"),
        "scratch_bets": sum(1 for r in rows if r.get("game") == "scratch_card"),
        "rps_counter_bets": sum(1 for r in rows if r.get("game") == "rps_counter_pick"),
    }


def _rotating_quest_defs() -> List[Dict[str, Any]]:
    cfg = _load_config()
    pool = cfg.get("rotating_daily_quests")
    if not isinstance(pool, list) or not pool:
        return []
    day_index = _utcnow().weekday() % len(pool)
    entry = pool[day_index]
    if isinstance(entry, dict) and isinstance(entry.get("quests"), list):
        return [q for q in entry["quests"] if isinstance(q, dict) and q.get("id")]
    if isinstance(entry, dict) and entry.get("id"):
        return [entry]
    return []


def _all_quest_defs_for_user(user_id: str) -> List[Dict[str, Any]]:
    return _daily_quest_defs() + _rotating_quest_defs()


def _daily_quest_defs() -> List[Dict[str, Any]]:
    cfg = _load_config()
    quests = cfg.get("daily_quests")
    return quests if isinstance(quests, list) else []


def get_daily_quests(user_id: str) -> Dict[str, Any]:
    metrics = _today_quest_metrics(user_id)
    claimed = _claimed_quest_ids(user_id)
    quests_out = []
    for quest in _all_quest_defs_for_user(user_id):
        if not isinstance(quest, dict) or not quest.get("id"):
            continue
        metric = str(quest.get("metric") or "bets")
        target = int(quest.get("target") or 1)
        progress = int(metrics.get(metric, 0))
        completed = progress >= target
        quests_out.append({
            "id": quest["id"],
            "title": quest.get("title") or quest["id"],
            "description": quest.get("description") or "",
            "metric": metric,
            "target": target,
            "progress": min(progress, target),
            "reward_coins": int(quest.get("reward_coins") or 0),
            "completed": completed,
            "claimed": quest["id"] in claimed,
            "rotating": bool(quest.get("rotating")),
        })
    return {
        "success": True,
        "user_id": user_id,
        "date": _today_key(),
        "quests": quests_out,
        "rotating_quests": [q for q in quests_out if q.get("rotating")],
        "bonuses": _quest_bonuses(user_id),
        "streak_days": _consecutive_all_claimed_days(user_id),
        "weekly": get_weekly_challenge(user_id),
        "free_daily_bet": get_free_daily_bet_status(user_id),
    }


def _claim_quest_bonus(user_id: str, bonus_id: str) -> Dict[str, Any]:
    bonus_id = (bonus_id or "").strip()
    bonuses = {b["id"]: b for b in _quest_bonuses(user_id)}
    bonus = bonuses.get(bonus_id)
    if not bonus:
        return {"success": False, "error": "Unknown bonus"}
    if bonus.get("claimed"):
        return {"success": False, "error": "Bonus already claimed"}
    if not bonus.get("eligible"):
        return {"success": False, "error": "Bonus not eligible yet"}
    reward = int(bonus.get("reward_coins") or 0)
    if reward > 0:
        _apply_coin_delta(user_id, reward, "quest_bonus", {"bonus_id": bonus_id, "date": _today_key()})
    _mark_bonus_claimed(user_id, bonus_id)
    if bonus_id == "bonus_streak_3":
        _mark_streak_bonus_claimed(user_id)
    return {
        "success": True,
        "user_id": user_id,
        "bonus_id": bonus_id,
        "reward_coins": reward,
        "balance": _user_coins(user_id),
        "streak_days": _consecutive_all_claimed_days(user_id),
    }


def claim_daily_quest(user_id: str, quest_id: str) -> Dict[str, Any]:
    quest_id = (quest_id or "").strip()
    if not quest_id:
        return {"success": False, "error": "quest_id required"}
    if quest_id.startswith("bonus_"):
        return _claim_quest_bonus(user_id, quest_id)
    if quest_id == "weekly_wins" or quest_id == (_weekly_challenge_config().get("id") or "weekly_wins"):
        return claim_weekly_challenge(user_id)
    status = get_daily_quests(user_id)
    quest = next((q for q in status.get("quests", []) if q.get("id") == quest_id), None)
    if not quest:
        return {"success": False, "error": "Unknown quest"}
    if not quest.get("completed"):
        return {"success": False, "error": "Quest not completed yet"}
    if quest.get("claimed"):
        return {"success": False, "error": "Quest already claimed"}
    reward = int(quest.get("reward_coins") or 0)
    if reward > 0:
        _apply_coin_delta(user_id, reward, "quest_reward", {"quest_id": quest_id, "date": _today_key()})
    _mark_quest_claimed(user_id, quest_id)
    return {
        "success": True,
        "user_id": user_id,
        "quest_id": quest_id,
        "reward_coins": reward,
        "balance": _user_coins(user_id),
    }


def _period_start(period: str) -> Optional[str]:
    p = (period or "today").strip().lower()
    if p == "today":
        return _today_key()
    if p == "week":
        return (_utcnow() - timedelta(days=6)).strftime("%Y-%m-%d")
    return None


def _row_in_period(row: Dict[str, Any], period: str) -> bool:
    start = _period_start(period)
    if start is None:
        return True
    created = str(row.get("created_at") or "")
    if not created:
        return False
    return created[:10] >= start


def get_leaderboard(
    period: str = "today",
    limit: int = 10,
    user_id: Optional[str] = None,
    currency: str = "coins",
) -> Dict[str, Any]:
    safe_limit = max(1, min(int(limit or 10), 50))
    currency = _normalize_currency(currency)
    agg: Dict[str, Dict[str, float]] = defaultdict(lambda: {"net": 0.0, "bets": 0, "wins": 0, "wagered": 0.0})

    # Prefer indexed DB when available (ledger migration slice).
    try:
        from backend.services import casino_ledger
        db_rows = casino_ledger.leaderboard_aggregate(period=period, currency=currency)
        if db_rows:
            for uid, stats in db_rows.items():
                agg[uid] = stats
    except Exception:
        pass

    if not agg:
        path = _ledger_path()
        if os.path.isfile(path):
            try:
                with open(path, "r", encoding="utf-8", errors="replace") as f:
                    for line in f:
                        line = line.strip()
                        if not line:
                            continue
                        try:
                            row = json.loads(line)
                        except json.JSONDecodeError:
                            continue
                        if not isinstance(row, dict) or not row.get("user_id"):
                            continue
                        row_currency = _normalize_currency(row.get("currency") or "coins")
                        if row_currency != currency:
                            continue
                        if row.get("exclude_leaderboard"):
                            continue
                        if not _row_in_period(row, period):
                            continue
                        uid = str(row["user_id"])
                        agg[uid]["net"] += float(row.get("net") or 0)
                        agg[uid]["bets"] += 1
                        agg[uid]["wagered"] += float(row.get("bet") or 0)
                        if row.get("outcome") == "win":
                            agg[uid]["wins"] += 1
            except OSError:
                pass

    def _row_stats(uid: str, stats: Dict[str, float], rank: int) -> Dict[str, Any]:
        bets = int(stats["bets"])
        wins = int(stats["wins"])
        wagered = float(stats["wagered"])
        net = float(stats["net"])
        win_rate = round(100.0 * wins / bets, 1) if bets else 0.0
        roi = round(100.0 * net / wagered, 1) if wagered else 0.0
        return {
            "rank": rank,
            "user_id": uid,
            "net": round(net, 8) if currency == "mn2" else (round(net, 2) if currency == "usd" else int(net)),
            "bets": bets,
            "wins": wins,
            "wagered": round(wagered, 8) if currency == "mn2" else (round(wagered, 2) if currency == "usd" else int(wagered)),
            "win_rate": win_rate,
            "roi": roi,
            "currency": currency,
        }

    ranked = sorted(agg.items(), key=lambda item: (item[1]["net"], item[1]["wins"]), reverse=True)
    leaderboard = [_row_stats(uid, stats, rank) for rank, (uid, stats) in enumerate(ranked[:safe_limit], start=1)]

    your_rank = None
    if user_id:
        top_net = float(ranked[0][1]["net"]) if ranked else 0.0
        for rank, (uid, stats) in enumerate(ranked, start=1):
            if uid == user_id:
                row = _row_stats(uid, stats, rank)
                row["gap_to_first"] = max(0.0, top_net - float(row["net"]))
                your_rank = row
                break
        if your_rank is None and user_id in agg:
            stats = agg[user_id]
            row = _row_stats(user_id, stats, len(ranked) + 1)
            row["gap_to_first"] = max(0.0, top_net - float(row["net"]))
            your_rank = row

    return {
        "success": True,
        "period": (period or "today").strip().lower(),
        "currency": currency,
        "leaderboard": leaderboard,
        "your_rank": your_rank,
    }


def get_battle_rps_distribution(
    limit_events: Optional[int] = None,
    difficulty: Optional[str] = None,
    player_move: Optional[str] = None,
) -> Dict[str, Any]:
    meta = _battle_meta_config()
    events = _collect_battle_telemetry(
        battle_modes=["rps"],
        difficulty=difficulty,
        player_move=player_move,
        require_opponent_move=True,
    )
    if limit_events is not None:
        selected = events[: max(1, int(limit_events))]
    else:
        selected = _select_battle_window(events)
    counts = {move: 0 for move in _RPS_MOVES}
    total = 0
    for row in selected:
        move = str(row.get("opponent_move") or "").strip().lower()
        if move in counts:
            counts[move] += 1
            total += 1
    source = "battle_telemetry"
    lane = (difficulty or "").strip().lower() or None
    ctx = (player_move or "").strip().lower() or None
    if ctx and ctx in _RPS_MOVES:
        source = "dual_signal"
    if total == 0:
        counts = {move: 1 for move in _RPS_MOVES}
        total = 3
        source = "uniform_fallback"
    percentages = {move: round(counts[move] / total, 4) for move in _RPS_MOVES}
    payout_multipliers = _rarity_multipliers(percentages)
    lane_label = lane if lane in ("easy", "balanced", "hard") else "all lanes"
    signal_label = f"when players open {ctx}" if ctx in _RPS_MOVES else "all openers"
    return {
        "success": True,
        "total": total,
        "counts": counts,
        "percentages": percentages,
        "payout_multipliers": payout_multipliers,
        "source": source,
        "window_hours": meta["window_hours"],
        "max_events": meta["max_events"],
        "window_label": f"Last {meta['window_hours']}h · up to {meta['max_events']} battles",
        "difficulty": lane,
        "difficulty_label": lane_label,
        "player_move": ctx if ctx in _RPS_MOVES else None,
        "signal_label": signal_label,
        "difficulty_lanes": meta.get("difficulty_lanes") or ["easy", "balanced", "hard"],
    }


def _weighted_rps_move(counts: Dict[str, int]) -> str:
    total = sum(counts.get(move, 0) for move in _RPS_MOVES) or 1
    pick = random.uniform(0, total)
    cumulative = 0.0
    for move in _RPS_MOVES:
        cumulative += counts.get(move, 0)
        if pick <= cumulative:
            return move
    return random.choice(list(_RPS_MOVES))


def play_rps_distribution_bet(
    user_id: str,
    bet: float,
    prediction: str,
    difficulty: Optional[str] = None,
    player_move: Optional[str] = None,
    currency: str = "coins",
) -> Dict[str, Any]:
    currency = _normalize_currency(currency)
    cfg = get_public_config()
    game_cfg = (cfg.get("games") or {}).get("rps_distribution") or {}
    allowed = [c.lower() for c in (game_cfg.get("choices") or list(_RPS_MOVES))]
    pick = (prediction or "").strip().lower()
    if pick not in allowed:
        return {"success": False, "error": f"prediction must be one of {allowed}"}
    err = _validate_bet(user_id, bet, currency)
    if err:
        return {"success": False, "error": err}
    amount = _parse_bet_amount(bet, currency) or 0
    distribution = get_battle_rps_distribution(difficulty=difficulty, player_move=player_move)
    actual = _weighted_rps_move(distribution.get("counts") or {})
    mults = distribution.get("payout_multipliers") or {}
    base_mult = float(game_cfg.get("payout_multiplier") or 2.2)
    multiplier = float(mults.get(pick) or base_mult)
    if pick == actual:
        outcome = "win"
        payout = _round_payout(amount * multiplier, currency)
    else:
        outcome = "loss"
        payout = 0
    return _finalize_bet(
        user_id,
        "rps_distribution",
        amount,
        outcome,
        payout,
        {
            "prediction": pick,
            "actual": actual,
            "multiplier": multiplier,
            "distribution": distribution.get("percentages") or {},
            "payout_multipliers": mults,
            "distribution_source": distribution.get("source"),
            "window_label": distribution.get("window_label"),
            "difficulty": distribution.get("difficulty"),
            "player_move": distribution.get("player_move"),
            "signal_label": distribution.get("signal_label"),
        },
        currency=currency,
    )


def _week_key(dt: Optional[datetime] = None) -> str:
    dt = dt or _utcnow()
    iso = dt.isocalendar()
    return f"{iso.year}-W{iso.week:02d}"


def _weekly_challenge_config() -> Dict[str, Any]:
    cfg = _load_config()
    wc = cfg.get("weekly_challenge") if isinstance(cfg.get("weekly_challenge"), dict) else {}
    return {
        "id": str(wc.get("id") or "weekly_wins"),
        "title": wc.get("title") or "Weekly grinder",
        "description": wc.get("description") or "Win casino games this week",
        "metric": str(wc.get("metric") or "wins"),
        "target": int(wc.get("target") or 15),
        "reward_coins": int(wc.get("reward_coins") or 50),
        "badge": wc.get("badge") or "weekly_grinder",
    }


def _free_bet_config() -> Dict[str, Any]:
    cfg = _load_config()
    fb = cfg.get("free_daily_bet") if isinstance(cfg.get("free_daily_bet"), dict) else {}
    return {
        "coins": int(fb.get("coins") or 5),
        "payout_multiplier": float(fb.get("payout_multiplier") or 1.9),
    }


def _double_config() -> Dict[str, int]:
    cfg = _load_config()
    dbl = cfg.get("double_or_nothing") if isinstance(cfg.get("double_or_nothing"), dict) else {}
    return {"max_steps": int(dbl.get("max_steps") or 3)}


def _row_iso_week(row: Dict[str, Any]) -> Optional[str]:
    dt = _parse_iso(str(row.get("created_at") or ""))
    if not dt:
        return None
    return _week_key(dt)


def _read_user_ledger(user_id: str) -> List[Dict[str, Any]]:
    path = _ledger_path()
    if not os.path.isfile(path):
        return []
    rows: List[Dict[str, Any]] = []
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(row, dict) and row.get("user_id") == user_id:
                    rows.append(row)
    except OSError:
        return []
    return rows


def _ledger_row_by_id(bet_id: str) -> Optional[Dict[str, Any]]:
    if not bet_id:
        return None
    path = _ledger_path()
    if not os.path.isfile(path):
        return None
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(row, dict) and row.get("bet_id") == bet_id:
                    return row
    except OSError:
        return None
    return None


def _has_child_double(bet_id: str) -> bool:
    path = _ledger_path()
    if not os.path.isfile(path):
        return False
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    row = json.loads(line.strip())
                except json.JSONDecodeError:
                    continue
                if isinstance(row, dict) and row.get("parent_bet_id") == bet_id:
                    return True
    except OSError:
        return False
    return False


def _double_offer(row: Dict[str, Any]) -> Dict[str, Any]:
    max_steps = _double_config()["max_steps"]
    if row.get("outcome") != "win":
        return {"can_double": False, "double_step": int(row.get("double_step") or 0)}
    if row.get("exclude_leaderboard"):
        return {"can_double": False, "double_step": 0}
    if int(row.get("payout") or 0) <= 0:
        return {"can_double": False, "double_step": int(row.get("double_step") or 0)}
    if _has_child_double(row.get("bet_id") or ""):
        return {"can_double": False, "double_step": int(row.get("double_step") or 0)}
    step = int(row.get("double_step") or 0)
    if row.get("game") != "double_or_nothing":
        next_step = 1
    else:
        next_step = step + 1
    can = next_step <= max_steps
    return {
        "can_double": can,
        "double_step": step,
        "double_stake": int(row.get("payout") or 0) if can else 0,
        "double_steps_remaining": max(0, max_steps - step) if row.get("game") != "double_or_nothing" else max(0, max_steps - next_step + 1),
    }


def _weekly_claimed(user_id: str) -> bool:
    data = _load_quest_claims()
    week = _week_key()
    claimed = ((data.get(user_id) or {}).get("_weekly") or {}).get(week)
    return bool(claimed)


def _mark_weekly_claimed(user_id: str) -> None:
    data = _load_quest_claims()
    user_map = data.setdefault(user_id, {})
    weekly = user_map.setdefault("_weekly", {})
    weekly[_week_key()] = True
    _save_quest_claims(data)


def _free_bet_used_today(user_id: str) -> bool:
    data = _load_quest_claims()
    return bool(((data.get(user_id) or {}).get("_free_bet") or {}).get(_today_key()))


def _mark_free_bet_used(user_id: str) -> None:
    data = _load_quest_claims()
    user_map = data.setdefault(user_id, {})
    free = user_map.setdefault("_free_bet", {})
    free[_today_key()] = True
    _save_quest_claims(data)


def _week_metrics(user_id: str) -> Dict[str, int]:
    week = _week_key()
    rows = [r for r in _read_user_ledger(user_id) if _row_iso_week(r) == week]
    wins = sum(1 for r in rows if r.get("outcome") == "win")
    bets = len(rows)
    net = sum(int(r.get("net") or 0) for r in rows)
    return {"bets": bets, "wins": wins, "net": net}


def get_weekly_challenge(user_id: str) -> Dict[str, Any]:
    wc = _weekly_challenge_config()
    metrics = _week_metrics(user_id)
    metric = wc["metric"]
    progress = int(metrics.get(metric, 0))
    target = wc["target"]
    return {
        "id": wc["id"],
        "title": wc["title"],
        "description": wc["description"],
        "metric": metric,
        "target": target,
        "progress": min(progress, target),
        "reward_coins": wc["reward_coins"],
        "badge": wc["badge"],
        "week": _week_key(),
        "completed": progress >= target,
        "claimed": _weekly_claimed(user_id),
    }


def claim_weekly_challenge(user_id: str) -> Dict[str, Any]:
    status = get_weekly_challenge(user_id)
    if not status.get("completed"):
        return {"success": False, "error": "Weekly challenge not completed yet"}
    if status.get("claimed"):
        return {"success": False, "error": "Weekly challenge already claimed"}
    reward = int(status.get("reward_coins") or 0)
    if reward > 0:
        _apply_coin_delta(user_id, reward, "weekly_challenge", {"week": _week_key(), "badge": status.get("badge")})
    _mark_weekly_claimed(user_id)
    return {
        "success": True,
        "user_id": user_id,
        "quest_id": status["id"],
        "reward_coins": reward,
        "badge": status.get("badge"),
        "balance": _user_coins(user_id),
    }


def get_free_daily_bet_status(user_id: str) -> Dict[str, Any]:
    fb = _free_bet_config()
    used = _free_bet_used_today(user_id)
    return {
        "available": not used,
        "used_today": used,
        "coins": fb["coins"],
        "payout_multiplier": fb["payout_multiplier"],
    }


def play_free_daily_bet(user_id: str, choice: str) -> Dict[str, Any]:
    if _free_bet_used_today(user_id):
        return {"success": False, "error": "Free daily bet already used today"}
    fb = _free_bet_config()
    pick = (choice or "").strip().lower()
    if pick not in ("heads", "tails"):
        return {"success": False, "error": "choice must be heads or tails"}
    amount = fb["coins"]
    result = random.choice(["heads", "tails"])
    multiplier = fb["payout_multiplier"]
    payout = int(round(amount * multiplier)) if result == pick else 0
    outcome = "win" if payout > 0 else "loss"
    _mark_free_bet_used(user_id)
    return _finalize_bet(
        user_id,
        "free_daily_bet",
        amount,
        outcome,
        payout,
        {"choice": pick, "result": result, "multiplier": multiplier, "free_bet": True},
        skip_stake=True,
        exclude_leaderboard=True,
    )


def play_double_or_nothing(user_id: str, bet_id: str) -> Dict[str, Any]:
    bet_id = (bet_id or "").strip()
    parent = _ledger_row_by_id(bet_id)
    if not parent or parent.get("user_id") != user_id:
        return {"success": False, "error": "Bet not found"}
    if parent.get("outcome") != "win":
        return {"success": False, "error": "Only winning bets can be doubled"}
    if _has_child_double(bet_id):
        return {"success": False, "error": "Already doubled this win"}
    offer = _double_offer(parent)
    if not offer.get("can_double"):
        return {"success": False, "error": "Double-or-nothing not available"}
    currency = _normalize_currency(parent.get("currency") or "coins")
    stake = float(parent.get("payout") or 0)
    if stake <= 0 or _user_balance(user_id, currency) < stake:
        return {"success": False, "error": f"Insufficient {_currency_label(currency)} to double"}
    parent_step = int(parent.get("double_step") or 0)
    next_step = parent_step + 1 if parent.get("game") == "double_or_nothing" else 1
    win = random.random() < 0.5
    payout = _round_payout(stake * 2, currency) if win else 0
    outcome = "win" if win else "loss"
    return _finalize_bet(
        user_id,
        "double_or_nothing",
        stake,
        outcome,
        payout,
        {"parent_bet_id": bet_id, "step": next_step},
        parent_bet_id=bet_id,
        double_step=next_step,
        currency=currency,
    )


def get_personal_bests(user_id: str) -> Dict[str, Any]:
    rows = _read_user_ledger(user_id)
    if not rows:
        return {
            "success": True,
            "user_id": user_id,
            "best_day_net": 0,
            "longest_win_streak": 0,
            "biggest_single_win": 0,
            "total_bets": 0,
        }
    day_net: Dict[str, int] = defaultdict(int)
    biggest = 0
    for row in rows:
        day = str(row.get("created_at") or "")[:10]
        if day:
            day_net[day] += int(row.get("net") or 0)
        if row.get("outcome") == "win":
            biggest = max(biggest, int(row.get("payout") or 0))
    longest = 0
    current = 0
    for row in rows:
        if row.get("outcome") == "win":
            current += 1
            longest = max(longest, current)
        else:
            current = 0
    return {
        "success": True,
        "user_id": user_id,
        "best_day_net": max(day_net.values()) if day_net else 0,
        "best_day": max(day_net.items(), key=lambda x: x[1])[0] if day_net else None,
        "longest_win_streak": longest,
        "biggest_single_win": biggest,
        "total_bets": len(rows),
    }


def _hall_of_fame_path() -> str:
    log_dir = _log_dir()
    os.makedirs(log_dir, exist_ok=True)
    return os.path.join(log_dir, "casino_hall_of_fame.json")


def _load_hall_of_fame() -> Dict[str, Any]:
    path = _hall_of_fame_path()
    if not os.path.isfile(path):
        return {"weeks": {}}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            data.setdefault("weeks", {})
            return data
    except Exception:
        pass
    return {"weeks": {}}


def _save_hall_of_fame(data: Dict[str, Any]) -> None:
    try:
        with open(_hall_of_fame_path(), "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except OSError:
        pass


def _leaderboard_for_iso_week(week_key: str, limit: int = 10) -> List[Dict[str, Any]]:
    path = _ledger_path()
    agg: Dict[str, Dict[str, int]] = defaultdict(lambda: {"net": 0, "wins": 0, "bets": 0})
    if os.path.isfile(path):
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                for line in f:
                    try:
                        row = json.loads(line.strip())
                    except json.JSONDecodeError:
                        continue
                    if not isinstance(row, dict) or not row.get("user_id"):
                        continue
                    if row.get("exclude_leaderboard"):
                        continue
                    if _row_iso_week(row) != week_key:
                        continue
                    uid = str(row["user_id"])
                    agg[uid]["net"] += int(row.get("net") or 0)
                    agg[uid]["bets"] += 1
                    if row.get("outcome") == "win":
                        agg[uid]["wins"] += 1
        except OSError:
            pass
    ranked = sorted(agg.items(), key=lambda item: (item[1]["net"], item[1]["wins"]), reverse=True)
    out = []
    for rank, (uid, stats) in enumerate(ranked[:limit], start=1):
        out.append({"rank": rank, "user_id": uid, "net": stats["net"], "wins": stats["wins"], "bets": stats["bets"]})
    return out


def _maybe_snapshot_hall_of_fame() -> None:
    data = _load_hall_of_fame()
    weeks = data.setdefault("weeks", {})
    now = _utcnow()
    prev_week = _week_key(now - timedelta(days=7))
    if prev_week in weeks:
        return
    snapshot = _leaderboard_for_iso_week(prev_week, limit=10)
    if not snapshot:
        return
    weeks[prev_week] = {
        "snapshotted_at": _iso(),
        "leaderboard": snapshot,
    }
    _save_hall_of_fame(data)


def get_hall_of_fame(limit: int = 3) -> Dict[str, Any]:
    _maybe_snapshot_hall_of_fame()
    data = _load_hall_of_fame()
    weeks = data.get("weeks") or {}
    keys = sorted(weeks.keys(), reverse=True)[: max(1, min(int(limit or 3), 12))]
    entries = []
    for key in keys:
        block = weeks.get(key) or {}
        entries.append({
            "week": key,
            "snapshotted_at": block.get("snapshotted_at"),
            "leaderboard": block.get("leaderboard") or [],
        })
    return {"success": True, "weeks": entries}


def get_big_win_hall_of_fame(days: int = 7, limit: int = 15, currency: Optional[str] = None) -> Dict[str, Any]:
    """Top payout multipliers from the ledger mirror (last N days)."""
    from backend.services import casino_ledger

    rows = casino_ledger.top_big_wins(days=days, limit=limit, currency=currency)
    feed = []
    for idx, row in enumerate(rows, start=1):
        feed.append({
            "rank": idx,
            "user_id": row.get("user_id"),
            "game": row.get("game"),
            "currency": row.get("currency"),
            "bet": row.get("bet"),
            "payout": row.get("payout"),
            "net": row.get("net"),
            "multiplier": row.get("multiplier"),
            "created_at": row.get("created_at"),
        })
    return {
        "success": True,
        "days": max(1, min(int(days or 7), 30)),
        "wins": feed,
        "count": len(feed),
    }


def get_slot_of_the_day() -> Dict[str, Any]:
    """Featured rotating slot — deterministic daily pick from configured machines."""
    from datetime import datetime, timezone

    cfg = _load_config()
    sod = cfg.get("slot_of_the_day") if isinstance(cfg.get("slot_of_the_day"), dict) else {}
    if sod.get("enabled") is False:
        return {"success": True, "enabled": False, "slot": None}

    machines = list_slot_machines().get("slots") or []
    if not machines:
        return {"success": True, "enabled": True, "slot": None, "message": "No slots configured"}

    # Prefer v2 machines for Slot of the Day when present
    v2 = [m for m in machines if str(m.get("platform") or "") == "v2" or str(m.get("id") or "").endswith("_v2")]
    pool = v2 or machines

    override_id = (sod.get("slot_id") or "").strip()
    rotate = sod.get("rotate_daily", True)
    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    picked = None
    if override_id and not rotate:
        picked = next((m for m in machines if m.get("id") == override_id), None)
        if not picked:
            return {"success": True, "enabled": True, "slot": None, "error": "slot_id not found"}
    else:
        idx = sum(ord(c) for c in day) % len(pool)
        picked = pool[idx]

    games = (cfg.get("games") or {})
    game_cfg = games.get(picked["id"]) if isinstance(games, dict) else {}
    return {
        "success": True,
        "enabled": True,
        "day": day,
        "badge_label": sod.get("badge_label") or "Slot of the Day",
        "slot": {
            **picked,
            "blurb": (game_cfg or {}).get("blurb") or f"Today's featured machine — {picked.get('label')}",
        },
    }


def get_seasonal_slots() -> Dict[str, Any]:
    """Active seasonal slot overlays from casino_config — limited-time reskins only."""
    from datetime import datetime, timezone

    cfg = _load_config()
    seasonal = cfg.get("seasonal_overlays") if isinstance(cfg.get("seasonal_overlays"), dict) else {}
    if seasonal.get("enabled") is False:
        return {"success": True, "enabled": False, "active_windows": [], "slots": []}

    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    windows_cfg = seasonal.get("windows") if isinstance(seasonal.get("windows"), list) else []
    machines = {m["id"]: m for m in _base_slot_catalog() if m.get("id")}
    active_windows: List[Dict[str, Any]] = []
    merged_slots: Dict[str, Dict[str, Any]] = {}

    for win in windows_cfg:
        if not isinstance(win, dict):
            continue
        start = str(win.get("starts_at") or "")[:10]
        end = str(win.get("ends_at") or "")[:10]
        if start and today < start:
            continue
        if end and today > end:
            continue
        overlays = win.get("overlays") if isinstance(win.get("overlays"), dict) else {}
        if not overlays:
            continue
        active_windows.append({
            "id": win.get("id"),
            "label": win.get("label"),
            "starts_at": start,
            "ends_at": end,
        })
        for slot_id, overlay in overlays.items():
            if not isinstance(overlay, dict):
                continue
            # Skip broken refs that are not real machines (and not _v2 aliases)
            if slot_id not in machines and not str(slot_id).endswith("_v2"):
                continue
            base = machines.get(slot_id) or {"id": slot_id, "label": slot_id, "icon": "🎰"}
            existing = merged_slots.get(slot_id) or dict(base)
            label = (base.get("label") or slot_id) + str(overlay.get("label_suffix") or "")
            merged_slots[slot_id] = {
                **existing,
                "id": slot_id,
                "label": label.strip(),
                "icon": overlay.get("icon") or existing.get("icon") or "🎰",
                "theme_color": overlay.get("theme_color") or existing.get("theme_color"),
                "accent": overlay.get("accent") or existing.get("accent"),
                "glow_color": overlay.get("glow_color") or existing.get("glow_color"),
                "skin_pack": overlay.get("skin_pack") or existing.get("skin_pack"),
                "seasonal": True,
                "seasonal_window": win.get("id"),
                "seasonal_label": win.get("label"),
            }

    return {
        "success": True,
        "enabled": True,
        "badge_label": seasonal.get("badge_label") or "Seasonal",
        "day": today,
        "active_windows": active_windows,
        "slots": list(merged_slots.values()),
        "count": len(merged_slots),
    }


def get_vip_lounge(user_id: str) -> Dict[str, Any]:
    """VIP lounge state — gated by XP threshold; cosmetic frames + daily wheel link only."""
    from backend.services import casino_progression

    cfg = _load_config()
    lounge = cfg.get("vip_lounge") if isinstance(cfg.get("vip_lounge"), dict) else {}
    # Lounge disabled: cosmetics stay locked, but the XP gate is off so the daily wheel
    # remains available (see casino_progression._vip_lounge_gate / test_lounge_disabled_*).
    if lounge.get("enabled") is False:
        wheel = casino_progression.daily_wheel_eligibility(user_id)
        return {
            "success": True,
            "enabled": False,
            "unlocked": False,
            "user_id": user_id,
            "daily_wheel": {
                "href": lounge.get("daily_wheel_href") or "/casino/?tab=home",
                "available": bool(wheel["available"]),
                "spun_today": bool(wheel["spun_today"]),
                "note": "VIP lounge is disabled — daily wheel uses no XP gate.",
            },
        }

    frames = lounge.get("frame_previews") if isinstance(lounge.get("frame_previews"), list) else []
    profile = casino_progression.get_profile(user_id)
    wheel = casino_progression.daily_wheel_eligibility(user_id, profile=profile)
    unlocked = bool(wheel["unlocked"])
    xp_block = profile.get("xp") if isinstance(profile.get("xp"), dict) else {}

    return {
        "success": True,
        "enabled": True,
        "user_id": user_id,
        "unlocked": unlocked,
        "min_xp": wheel["min_xp"],
        "user_xp": wheel["user_xp"],
        "xp_to_unlock": wheel["xp_to_unlock"],
        "level": xp_block.get("level"),
        "level_title": xp_block.get("title"),
        "vip_tier": profile.get("vip"),
        "title": lounge.get("title") or "VIP Lounge",
        "subtitle": lounge.get("subtitle") or "Cosmetic perks only — house edge unchanged.",
        "frame_previews": frames if unlocked else [],
        "frame_previews_locked": [] if unlocked else frames[:2],
        "daily_wheel": {
            "href": lounge.get("daily_wheel_href") or "/casino/?tab=home",
            "available": bool(wheel["available"]),
            "spun_today": bool(wheel["spun_today"]),
            "note": "Same wheel odds for all players — VIP unlocks lounge access only.",
        },
        "shop_frames_href": lounge.get("shop_frames_href") or "/casino/?tab=compete",
        "note": "No RTP or house-edge perks from VIP lounge.",
    }


def export_fairness_audit(user_id: str, limit: int = 100) -> Dict[str, Any]:
    """Build provably-fair audit rows for CSV export."""
    from backend.services import casino_ledger

    uid = str(user_id or "").strip()
    if not uid:
        return {"success": False, "error": "user_id required"}
    safe_limit = max(1, min(int(limit or 100), 500))
    rows = casino_ledger.user_bets_for_export(uid, limit=safe_limit)
    audit_rows: List[Dict[str, Any]] = []
    for row in rows:
        details = row.get("details") if isinstance(row.get("details"), dict) else {}
        fairness = details.get("fairness") if isinstance(details.get("fairness"), dict) else {}
        if not fairness and isinstance(details, dict):
            fairness = {
                k: details[k]
                for k in ("server_seed_hash", "client_seed", "nonce", "server_seed")
                if k in details
            }
        audit_rows.append({
            "bet_id": row.get("bet_id"),
            "created_at": row.get("created_at"),
            "game": row.get("game"),
            "currency": row.get("currency"),
            "bet": row.get("bet"),
            "payout": row.get("payout"),
            "net": row.get("net"),
            "outcome": row.get("outcome"),
            "server_seed_hash": fairness.get("server_seed_hash") or "",
            "server_seed": fairness.get("server_seed") or "",
            "client_seed": fairness.get("client_seed") or "",
            "nonce": fairness.get("nonce"),
        })
    return {
        "success": True,
        "user_id": uid,
        "count": len(audit_rows),
        "rows": audit_rows,
    }


def fairness_audit_csv(user_id: str, limit: int = 100) -> str:
    """CSV string for provably-fair audit download."""
    import csv
    import io

    payload = export_fairness_audit(user_id, limit=limit)
    if not payload.get("success"):
        return "error,user_id required\n"
    buf = io.StringIO()
    fields = [
        "bet_id", "created_at", "game", "currency", "bet", "payout", "net", "outcome",
        "server_seed_hash", "server_seed", "client_seed", "nonce",
    ]
    writer = csv.DictWriter(buf, fieldnames=fields, extrasaction="ignore")
    writer.writeheader()
    for row in payload.get("rows") or []:
        writer.writerow(row)
    return buf.getvalue()


_BATTLE_OUTCOMES = ("win", "draw", "loss")


def _outcome_rarity_multipliers(percentages: Dict[str, float]) -> Dict[str, float]:
    meta = _battle_meta_config()
    mults: Dict[str, float] = {}
    for outcome in _BATTLE_OUTCOMES:
        pct = max(float(percentages.get(outcome) or 0), 0.01)
        raw = meta["rarity_base_multiplier"] / pct
        mults[outcome] = round(
            min(max(raw, meta["rarity_min_multiplier"]), meta["rarity_max_multiplier"]),
            2,
        )
    return mults


def get_battle_outcome_distribution(difficulty: Optional[str] = None) -> Dict[str, Any]:
    meta = _battle_meta_config()
    events = _collect_battle_telemetry(require_result=True, difficulty=difficulty)
    selected = _select_battle_window(events)
    counts = {outcome: 0 for outcome in _BATTLE_OUTCOMES}
    total = 0
    for row in selected:
        result = str(row.get("result") or "").strip().lower()
        if result in counts:
            counts[result] += 1
            total += 1
    source = "battle_telemetry"
    lane = (difficulty or "").strip().lower() or None
    if total == 0:
        counts = {outcome: 1 for outcome in _BATTLE_OUTCOMES}
        total = 3
        source = "uniform_fallback"
    percentages = {outcome: round(counts[outcome] / total, 4) for outcome in _BATTLE_OUTCOMES}
    cfg = _load_config()
    game_cfg = (cfg.get("games") or {}).get("battle_outcome") or {}
    base_mults = game_cfg.get("payout_multipliers") if isinstance(game_cfg.get("payout_multipliers"), dict) else {}
    rarity_mults = _outcome_rarity_multipliers(percentages)
    payout_multipliers = {}
    for outcome in _BATTLE_OUTCOMES:
        payout_multipliers[outcome] = float(base_mults.get(outcome) or rarity_mults[outcome])
    lane_label = lane if lane in ("easy", "balanced", "hard") else "all lanes"
    return {
        "success": True,
        "total": total,
        "counts": counts,
        "percentages": percentages,
        "payout_multipliers": payout_multipliers,
        "source": source,
        "window_hours": meta["window_hours"],
        "max_events": meta["max_events"],
        "window_label": f"Last {meta['window_hours']}h · up to {meta['max_events']} battles",
        "difficulty": lane,
        "difficulty_label": lane_label,
        "difficulty_lanes": meta.get("difficulty_lanes") or ["easy", "balanced", "hard"],
    }


def _weighted_outcome_pick(counts: Dict[str, int]) -> str:
    total = sum(counts.get(outcome, 0) for outcome in _BATTLE_OUTCOMES) or 1
    pick = random.uniform(0, total)
    cumulative = 0.0
    for outcome in _BATTLE_OUTCOMES:
        cumulative += counts.get(outcome, 0)
        if pick <= cumulative:
            return outcome
    return random.choice(list(_BATTLE_OUTCOMES))


def play_battle_outcome_bet(
    user_id: str,
    bet: float,
    prediction: str,
    difficulty: Optional[str] = None,
    currency: str = "coins",
) -> Dict[str, Any]:
    currency = _normalize_currency(currency)
    cfg = get_public_config()
    game_cfg = (cfg.get("games") or {}).get("battle_outcome") or {}
    allowed = [c.lower() for c in (game_cfg.get("choices") or list(_BATTLE_OUTCOMES))]
    pick = (prediction or "").strip().lower()
    if pick not in allowed:
        return {"success": False, "error": f"prediction must be one of {allowed}"}
    err = _validate_bet(user_id, bet, currency)
    if err:
        return {"success": False, "error": err}
    amount = _parse_bet_amount(bet, currency) or 0
    distribution = get_battle_outcome_distribution(difficulty=difficulty)
    actual = _weighted_outcome_pick(distribution.get("counts") or {})
    mults = distribution.get("payout_multipliers") or {}
    multiplier = float(mults.get(pick) or 2.0)
    if pick == actual:
        outcome = "win"
        payout = _round_payout(amount * multiplier, currency)
    else:
        outcome = "loss"
        payout = 0
    return _finalize_bet(
        user_id,
        "battle_outcome",
        amount,
        outcome,
        payout,
        {
            "prediction": pick,
            "actual": actual,
            "multiplier": multiplier,
            "distribution": distribution.get("percentages") or {},
            "difficulty": distribution.get("difficulty"),
            "window_label": distribution.get("window_label"),
        },
        currency=currency,
    )


def play_mystery_coin_flip(user_id: str, bet: float, choice: str, currency: str = "coins") -> Dict[str, Any]:
    currency = _normalize_currency(currency)
    cfg = get_public_config()
    game_cfg = (cfg.get("games") or {}).get("mystery_coin_flip") or {}
    allowed = [c.lower() for c in (game_cfg.get("choices") or ["heads", "tails"])]
    pick = (choice or "").strip().lower()
    if pick not in allowed:
        return {"success": False, "error": f"choice must be one of {allowed}"}
    err = _validate_bet(user_id, bet, currency)
    if err:
        return {"success": False, "error": err}
    amount = _parse_bet_amount(bet, currency) or 0
    min_mult = float(game_cfg.get("min_multiplier") or 1.5)
    max_mult = float(game_cfg.get("max_multiplier") or 3.0)
    if min_mult > max_mult:
        min_mult, max_mult = max_mult, min_mult
    multiplier = round(random.uniform(min_mult, max_mult), 1)
    result = random.choice(allowed)
    payout = _round_payout(amount * multiplier, currency) if result == pick else 0
    outcome = "win" if payout > 0 else "loss"
    return _finalize_bet(
        user_id,
        "mystery_coin_flip",
        amount,
        outcome,
        payout,
        {"choice": pick, "result": result, "multiplier": multiplier},
        currency=currency,
    )


def play_scratch_card(user_id: str, bet: float, currency: str = "coins") -> Dict[str, Any]:
    currency = _normalize_currency(currency)
    cfg = get_public_config()
    game_cfg = (cfg.get("games") or {}).get("scratch_card") or {}
    symbols = [str(s) for s in (game_cfg.get("symbols") or ["7", "star", "gem", "coin", "bell"])]
    if len(symbols) < 2:
        symbols = ["7", "star", "gem"]
    err = _validate_bet(user_id, bet, currency)
    if err:
        return {"success": False, "error": err}
    amount = _parse_bet_amount(bet, currency) or 0
    tiles = [random.choice(symbols) for _ in range(3)]
    match_2 = float(game_cfg.get("match_2_multiplier") or 1.5)
    match_3 = float(game_cfg.get("match_3_multiplier") or 8.0)
    counts: Dict[str, int] = defaultdict(int)
    for tile in tiles:
        counts[tile] += 1
    best_match = max(counts.values()) if counts else 0
    if best_match >= 3:
        payout = _round_payout(amount * match_3, currency)
        outcome = "win"
        match_label = "3-match"
    elif best_match >= 2:
        payout = _round_payout(amount * match_2, currency)
        outcome = "win"
        match_label = "2-match"
    else:
        payout = 0
        outcome = "loss"
        match_label = "no-match"
    return _finalize_bet(
        user_id,
        "scratch_card",
        amount,
        outcome,
        payout,
        {
            "tiles": tiles,
            "best_match": best_match,
            "match_label": match_label,
            "match_2_multiplier": match_2,
            "match_3_multiplier": match_3,
        },
        currency=currency,
    )


_RPS_COUNTERS = {"rock": "paper", "paper": "scissors", "scissors": "rock"}


def get_counter_pick_hint(
    difficulty: Optional[str] = None,
    player_move: Optional[str] = None,
) -> Dict[str, Any]:
    distribution = get_battle_rps_distribution(difficulty=difficulty, player_move=player_move)
    counts = distribution.get("counts") or {}
    common_move = max(_RPS_MOVES, key=lambda move: counts.get(move, 0))
    counter_move = _RPS_COUNTERS[common_move]
    total = max(int(distribution.get("total") or 0), 1)
    common_pct = round(100.0 * counts.get(common_move, 0) / total, 1)
    return {
        "success": True,
        "common_opener": common_move,
        "common_opener_pct": common_pct,
        "counter_pick": counter_move,
        "hint": f"Most common AI opener is {common_move} ({common_pct}%). {counter_move.title()} beats it.",
        "distribution": distribution,
    }


def play_rps_counter_pick(
    user_id: str,
    bet: float,
    choice: str,
    difficulty: Optional[str] = None,
    player_move: Optional[str] = None,
    currency: str = "coins",
) -> Dict[str, Any]:
    currency = _normalize_currency(currency)
    cfg = get_public_config()
    game_cfg = (cfg.get("games") or {}).get("rps_counter_pick") or {}
    allowed = [c.lower() for c in (game_cfg.get("choices") or list(_RPS_MOVES))]
    pick = (choice or "").strip().lower()
    if pick not in allowed:
        return {"success": False, "error": f"choice must be one of {allowed}"}
    err = _validate_bet(user_id, bet, currency)
    if err:
        return {"success": False, "error": err}
    amount = _parse_bet_amount(bet, currency) or 0
    distribution = get_battle_rps_distribution(difficulty=difficulty, player_move=player_move)
    house_move = _weighted_rps_move(distribution.get("counts") or {})
    multiplier = float(game_cfg.get("payout_multiplier") or 2.0)
    if pick == house_move:
        outcome = "draw"
        payout = amount
    elif _RPS_BEATS.get(pick) == house_move:
        outcome = "win"
        payout = _round_payout(amount * multiplier, currency)
    else:
        outcome = "loss"
        payout = 0
    hint = get_counter_pick_hint(difficulty=difficulty, player_move=player_move)
    return _finalize_bet(
        user_id,
        "rps_counter_pick",
        amount,
        outcome,
        payout,
        {
            "choice": pick,
            "house_move": house_move,
            "multiplier": multiplier,
            "common_opener": hint.get("common_opener"),
            "counter_pick": hint.get("counter_pick"),
            "mode": "counter_pick",
        },
        currency=currency,
    )


def _load_social_data() -> Dict[str, Any]:
    if not os.path.isfile(_SOCIAL_DATA_PATH):
        return {"friends": {}, "crews": [], "user_crews": {}}
    try:
        with open(_SOCIAL_DATA_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {"friends": {}, "crews": [], "user_crews": {}}
    except Exception:
        return {"friends": {}, "crews": [], "user_crews": {}}


def _social_peer_ids(user_id: str) -> List[str]:
    social = _load_social_data()
    peers = set((social.get("friends") or {}).get(user_id, []) or [])
    crew_id = (social.get("user_crews") or {}).get(user_id)
    if crew_id:
        for crew in social.get("crews") or []:
            if isinstance(crew, dict) and crew.get("id") == crew_id:
                for member in crew.get("members") or []:
                    if member:
                        peers.add(str(member))
                break
    peers.discard(user_id)
    return sorted(peers)


def get_social_mini_board(
    user_id: str,
    period: str = "today",
    limit: int = 5,
    currency: str = "coins",
) -> Dict[str, Any]:
    peers = _social_peer_ids(user_id)
    board = get_leaderboard(period=period, limit=50, currency=currency).get("leaderboard") or []
    filtered = [row for row in board if row.get("user_id") in peers][: max(1, min(int(limit or 5), 10))]
    return {
        "success": True,
        "user_id": user_id,
        "period": period,
        "currency": _normalize_currency(currency),
        "peer_count": len(peers),
        "leaderboard": filtered,
    }


def get_house_stats(user_id: str, currency: str = "coins") -> Dict[str, Any]:
    currency = _normalize_currency(currency)
    today = _today_key()
    path = _ledger_path()
    player_net = 0.0
    games = 0
    wagered = 0.0
    if os.path.isfile(path):
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                for line in f:
                    try:
                        row = json.loads(line.strip())
                    except json.JSONDecodeError:
                        continue
                    if not isinstance(row, dict):
                        continue
                    if _normalize_currency(row.get("currency") or "coins") != currency:
                        continue
                    if not str(row.get("created_at") or "").startswith(today):
                        continue
                    games += 1
                    player_net += float(row.get("net") or 0)
                    wagered += float(row.get("bet") or 0)
        except OSError:
            pass
    user_rows = _read_today_rows(user_id)
    your_net = sum(
        float(r.get("net") or 0)
        for r in user_rows
        if _normalize_currency(r.get("currency") or "coins") == currency
    )
    your_games = sum(
        1 for r in user_rows if _normalize_currency(r.get("currency") or "coins") == currency
    )
    house_net = -player_net
    return {
        "success": True,
        "date": today,
        "currency": currency,
        "your_net": round(your_net, 8) if currency == "mn2" else (round(your_net, 2) if currency == "usd" else int(your_net)),
        "your_games": your_games,
        "global_player_net": round(player_net, 8) if currency == "mn2" else (round(player_net, 2) if currency == "usd" else int(player_net)),
        "house_net": round(house_net, 8) if currency == "mn2" else (round(house_net, 2) if currency == "usd" else int(house_net)),
        "games_played": games,
        "total_wagered": round(wagered, 8) if currency == "mn2" else (round(wagered, 2) if currency == "usd" else int(wagered)),
    }


def _paypal_deposits_path() -> str:
    log_dir = _log_dir()
    os.makedirs(log_dir, exist_ok=True)
    return os.path.join(log_dir, "casino_paypal_deposits.json")


def _load_paypal_deposits() -> Dict[str, Any]:
    path = _paypal_deposits_path()
    if not os.path.isfile(path):
        return {"pending": {}, "captured": {}}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            data.setdefault("pending", {})
            data.setdefault("captured", {})
            return data
    except Exception:
        pass
    return {"pending": {}, "captured": {}}


def _save_paypal_deposits(data: Dict[str, Any]) -> None:
    try:
        with open(_paypal_deposits_path(), "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except OSError:
        pass


def list_pending_paypal_deposits() -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for oid, row in (_load_paypal_deposits().get("pending") or {}).items():
        if not isinstance(row, dict):
            continue
        out.append({
            "rail": "casino",
            "local_id": oid,
            "paypal_order_id": oid,
            "user_id": row.get("user_id"),
            "pack_id": row.get("pack_id"),
        })
    return out


def get_paypal_deposit_packs(user_id: str = "") -> Dict[str, Any]:
    try:
        from backend.services import casino_deposit_packs_service

        return casino_deposit_packs_service.list_deposit_packs(user_id)
    except Exception:
        pay = _payment_config()
        packs = []
        for row in pay.get("paypal_deposit_packs") or []:
            if not isinstance(row, dict) or not row.get("id"):
                continue
            packs.append({
                "id": str(row["id"]),
                "label": row.get("label") or row["id"],
                "amount_usd": float(row.get("amount_usd") or 0),
            })
        return {
            "success": True,
            "enabled": _paypal_enabled(),
            "currency": pay["paypal_currency"],
            "packs": packs,
        }


def get_deposit_packs(user_id: str = "") -> Dict[str, Any]:
    return get_paypal_deposit_packs(user_id)


def get_mn2_buyin_packs(user_id: str = "") -> Dict[str, Any]:
    """B6 — MN2-priced packs that credit casino USD play balance."""
    pay = _payment_config()
    uid = (user_id or "").strip()
    mn2_bal = _user_mn2_balance(uid) if uid else 0.0
    enabled = bool(pay.get("enabled")) and "mn2" in (pay.get("rails") or [])
    packs = []
    for row in pay.get("mn2_buyin_packs") or []:
        if not isinstance(row, dict) or not row.get("id"):
            continue
        price = float(row.get("price_mn2") or 0)
        credit = float(row.get("casino_usd_credit") or 0)
        can_afford = bool(uid) and mn2_bal + 1e-9 >= price and price > 0
        packs.append({
            "id": str(row["id"]),
            "label": row.get("label") or row["id"],
            "price_mn2": price,
            "casino_usd_credit": credit,
            "tag": row.get("tag"),
            "can_afford": can_afford,
            "available": price > 0 and credit > 0,
        })
    return {
        "success": True,
        "enabled": enabled,
        "packs": packs,
        "rail": "mn2",
        "mn2_balance": round(mn2_bal, 8),
        "fiat_balance": _user_fiat_balance(uid) if uid else 0.0,
    }


def _mn2_buyin_pack(pack_id: str) -> Optional[Dict[str, Any]]:
    for row in get_mn2_buyin_packs().get("packs") or []:
        if row.get("id") == pack_id:
            return row
    return None


def purchase_mn2_buyin_pack(user_id: str, pack_id: str) -> Dict[str, Any]:
    uid = (user_id or "").strip()
    pack = _mn2_buyin_pack((pack_id or "").strip())
    if not pack:
        return {"success": False, "error": "unknown_pack"}
    price = float(pack.get("price_mn2") or 0)
    credit = float(pack.get("casino_usd_credit") or 0)
    if price <= 0 or credit <= 0:
        return {"success": False, "error": "invalid_pack"}
    try:
        from backend.services.unified_points_database import unified_points_db

        snap = unified_points_db.get_all_points(uid) or {}
        bal = float((snap.get("points") or {}).get("mn2_balance") or 0)
        if bal < price:
            return {"success": False, "error": f"Insufficient MN2. Need {price:.4f}"}
        unified_points_db.add_points(
            uid, "mn2_balance", -price, source="casino_mn2_buyin", metadata={"pack_id": pack_id}
        )
        unified_points_db.add_points(
            uid,
            "casino_fiat_balance",
            credit,
            source="casino_mn2_buyin",
            metadata={"pack_id": pack_id, "price_mn2": price},
        )
    except Exception as e:
        return {"success": False, "error": str(e)}
    try:
        from backend.services.house_income_aggregator import append_cashflow_event

        append_cashflow_event({
            "type": "mn2_buyin",
            "user_id": uid,
            "pack_id": pack_id,
            "price_mn2": price,
            "casino_usd_credit": credit,
        })
    except Exception:
        pass
    limb_sink: Dict[str, Any] = {}
    limb_referral: Dict[str, Any] = {}
    try:
        from backend.services.mn2_limb_head_bridge import notify_spend_and_referral

        limb_sink, limb_referral = notify_spend_and_referral(
            user_id=uid,
            amount_mn2=price,
            source="casino",
            sku=pack_id,
            txid=f"ledger:casino_buyin:{uid}:{pack_id}",
            qualify_kind="casino_buyin",
        )
    except Exception as ex:  # noqa: BLE001
        limb_sink = {"ok": False, "error": str(ex)}
    return {
        "success": True,
        "pack_id": pack_id,
        "price_mn2": price,
        "casino_usd_credited": credit,
        "mn2_balance": _user_mn2_balance(uid),
        "fiat_balance": _user_fiat_balance(uid),
        "limb_sink": limb_sink,
        "limb_referral": limb_referral,
    }


def _deposit_pack(pack_id: str) -> Optional[Dict[str, Any]]:
    try:
        from backend.services import casino_deposit_packs_service

        return casino_deposit_packs_service.resolve_pack(pack_id)
    except Exception:
        pass
    for row in get_paypal_deposit_packs().get("packs") or []:
        if row.get("id") == pack_id:
            return row
    return None


def _withdrawals_path() -> str:
    log_dir = _log_dir()
    os.makedirs(log_dir, exist_ok=True)
    return os.path.join(log_dir, "casino_paypal_withdrawals.json")


def _load_withdrawals() -> Dict[str, Any]:
    path = _withdrawals_path()
    if not os.path.isfile(path):
        return {"pending": {}, "completed": {}, "failed": {}}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            return {"pending": {}, "completed": {}, "failed": {}}
        data.setdefault("pending", {})
        data.setdefault("completed", {})
        data.setdefault("failed", {})
        return data
    except Exception:
        return {"pending": {}, "completed": {}, "failed": {}}


def _save_withdrawals(data: Dict[str, Any]) -> None:
    try:
        with open(_withdrawals_path(), "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
    except Exception:
        pass


def _user_withdrawn_today(user_id: str) -> float:
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    total = 0.0
    data = _load_withdrawals()
    for row in (data.get("completed") or {}).values():
        if not isinstance(row, dict):
            continue
        if str(row.get("user_id") or "") != user_id:
            continue
        ts = str(row.get("completed_at") or row.get("created_at") or "")
        if ts.startswith(today):
            total += float(row.get("amount_usd") or 0)
    return round(total, 2)


def get_withdraw_config(user_id: str = "") -> Dict[str, Any]:
    pay = _payment_config()
    uid = (user_id or "").strip()
    bal = _user_fiat_balance(uid) if uid else 0.0
    withdrawn_today = _user_withdrawn_today(uid) if uid else 0.0
    daily_remaining = max(0.0, float(pay["withdraw_daily_cap_usd"]) - withdrawn_today)
    enabled = bool(pay.get("withdraw_enabled")) and _paypal_enabled()
    return {
        "success": True,
        "enabled": enabled,
        "min_usd": pay["withdraw_min_usd"],
        "max_usd": pay["withdraw_max_usd"],
        "daily_cap_usd": pay["withdraw_daily_cap_usd"],
        "withdrawn_today_usd": withdrawn_today,
        "daily_remaining_usd": round(daily_remaining, 2),
        "fiat_balance": round(bal, 2),
        "currency": pay.get("paypal_currency") or "USD",
    }


def request_fiat_withdraw(
    user_id: str,
    amount_usd: float,
    paypal_email: str,
    *,
    idempotency_key: Optional[str] = None,
) -> Dict[str, Any]:
    """Debit casino_fiat_balance and send PayPal payout. Fail-closed when disabled."""
    pay = _payment_config()
    if not _paypal_enabled() or not pay.get("withdraw_enabled"):
        return {"success": False, "error": "USD withdraw is not enabled", "code": "WITHDRAW_DISABLED"}
    uid = (user_id or "").strip()
    email = (paypal_email or "").strip()
    if not uid:
        return {"success": False, "error": "user_id required"}
    if not email or "@" not in email:
        return {"success": False, "error": "Valid PayPal email required", "code": "INVALID_EMAIL"}
    try:
        amount = round(float(amount_usd or 0), 2)
    except (TypeError, ValueError):
        return {"success": False, "error": "Invalid amount"}
    if amount < float(pay["withdraw_min_usd"]):
        return {
            "success": False,
            "error": f"Minimum withdraw is ${pay['withdraw_min_usd']:.2f}",
            "code": "BELOW_MIN",
        }
    if amount > float(pay["withdraw_max_usd"]):
        return {
            "success": False,
            "error": f"Maximum withdraw is ${pay['withdraw_max_usd']:.2f}",
            "code": "ABOVE_MAX",
        }
    try:
        from flask import has_request_context, request
        from backend.services.account_security_service import check_real_money_action

        token = None
        if has_request_context():
            data = request.get_json(silent=True) or {}
            token = data.get("verification_token") or data.get("security_token")
        sec_err = check_real_money_action(uid, verification_token=token)
        if sec_err:
            return {"success": False, "error": sec_err, "code": "SECURITY_VERIFICATION_REQUIRED"}
    except Exception:
        # Fail closed: never pay out when the security check itself errors.
        return {
            "success": False,
            "error": "Security verification unavailable; withdraw not processed.",
            "code": "SECURITY_CHECK_UNAVAILABLE",
        }

    withdrawn_today = _user_withdrawn_today(uid)
    if withdrawn_today + amount > float(pay["withdraw_daily_cap_usd"]) + 1e-9:
        return {
            "success": False,
            "error": "Daily withdraw cap exceeded",
            "code": "DAILY_CAP",
            "withdrawn_today_usd": withdrawn_today,
            "daily_cap_usd": pay["withdraw_daily_cap_usd"],
        }

    bal = _user_fiat_balance(uid)
    if bal + 1e-9 < amount:
        return {"success": False, "error": "Insufficient USD balance", "code": "INSUFFICIENT_FUNDS"}

    key = (idempotency_key or "").strip() or f"{uid}:{amount:.2f}:{email}:{datetime.now(timezone.utc).strftime('%Y%m%d%H')}"
    store = _load_withdrawals()
    if key in (store.get("completed") or {}):
        prev = store["completed"][key]
        return {
            "success": True,
            "already_processed": True,
            "withdraw_id": key,
            "amount_usd": prev.get("amount_usd"),
            "fiat_balance": _user_fiat_balance(uid),
            "payout_batch_id": prev.get("payout_batch_id"),
        }
    if key in (store.get("pending") or {}):
        return {"success": False, "error": "Withdraw already in progress", "code": "IN_FLIGHT", "withdraw_id": key}

    store.setdefault("pending", {})[key] = {
        "user_id": uid,
        "amount_usd": amount,
        "paypal_email": email,
        "created_at": _iso(),
    }
    _save_withdrawals(store)

    try:
        _apply_balance_delta(
            uid,
            -amount,
            "usd",
            "paypal_withdraw",
            {"withdraw_id": key, "paypal_email": email},
        )
    except Exception as exc:
        store["pending"].pop(key, None)
        store.setdefault("failed", {})[key] = {
            "user_id": uid,
            "amount_usd": amount,
            "error": str(exc),
            "phase": "debit",
            "failed_at": _iso(),
        }
        _save_withdrawals(store)
        return {"success": False, "error": f"Debit failed: {exc}", "code": "DEBIT_FAILED"}

    try:
        from backend.services.paypal_service import create_payout

        payout = create_payout(
            email,
            amount,
            currency=str(pay.get("paypal_currency") or "USD"),
            note="MasterNoder2 Casino USD withdraw",
            sender_batch_id=f"casino-wd-{key}"[:127],
        )
    except Exception as exc:
        payout = {"success": False, "error": str(exc)}

    if not payout.get("success"):
        try:
            _apply_balance_delta(
                uid,
                amount,
                "usd",
                "paypal_withdraw_refund",
                {"withdraw_id": key, "phase": "payout_failed_refund"},
            )
        except Exception:
            pass
        store["pending"].pop(key, None)
        store.setdefault("failed", {})[key] = {
            "user_id": uid,
            "amount_usd": amount,
            "paypal_email": email,
            "error": payout.get("error") or "payout_failed",
            "phase": "payout",
            "failed_at": _iso(),
        }
        _save_withdrawals(store)
        return {
            "success": False,
            "error": payout.get("error") or "PayPal payout failed",
            "code": "PAYOUT_FAILED",
            "fiat_balance": _user_fiat_balance(uid),
        }

    store["pending"].pop(key, None)
    store.setdefault("completed", {})[key] = {
        "user_id": uid,
        "amount_usd": amount,
        "paypal_email": email,
        "payout_batch_id": payout.get("payout_batch_id"),
        "sender_batch_id": payout.get("sender_batch_id"),
        "completed_at": _iso(),
    }
    _save_withdrawals(store)
    try:
        from backend.services.house_income_aggregator import append_cashflow_event

        append_cashflow_event({
            "type": "paypal_withdraw",
            "user_id": uid,
            "amount_usd": amount,
            "withdraw_id": key,
            "payout_batch_id": payout.get("payout_batch_id"),
        })
    except Exception:
        pass
    return {
        "success": True,
        "withdraw_id": key,
        "amount_usd": amount,
        "paypal_email": email,
        "payout_batch_id": payout.get("payout_batch_id"),
        "fiat_balance": _user_fiat_balance(uid),
    }


def create_paypal_deposit_order(user_id: str, pack_id: str, base_url: str) -> Dict[str, Any]:
    if not _paypal_enabled():
        return {"success": False, "error": "PayPal casino deposits are not enabled"}
    pack = _deposit_pack((pack_id or "").strip())
    if not pack:
        return {"success": False, "error": "Unknown deposit pack"}
    try:
        from backend.services import casino_deposit_packs_service

        listed = casino_deposit_packs_service.list_deposit_packs(user_id)
        match = next((p for p in listed.get("packs") or [] if p.get("id") == pack.get("id")), None)
        if match and not match.get("available", True):
            return {
                "success": False,
                "error": match.get("unavailable_reason") or "Pack not available",
                "code": "PACK_UNAVAILABLE",
            }
    except Exception:
        pass
    amount = float(pack.get("amount_usd") or 0)
    if amount <= 0:
        return {"success": False, "error": "Invalid pack amount"}
    try:
        from flask import has_request_context, request
        from backend.services.account_security_service import check_purchase_action

        token = None
        if has_request_context():
            data = request.get_json(silent=True) or {}
            token = data.get("verification_token") or data.get("security_token")
        sec_err = check_purchase_action(user_id, verification_token=token, price_usd=amount)
        if sec_err:
            return {"success": False, "error": sec_err, "code": "SECURITY_VERIFICATION_REQUIRED"}
    except Exception:
        pass
    try:
        from backend.services.paypal_service import create_order
        import urllib.parse

        return_url = (
            f"{base_url.rstrip('/')}/casino/?paypal=success"
            f"&pack_id={urllib.parse.quote(pack['id'])}"
            f"&user_id={urllib.parse.quote(user_id)}"
        )
        cancel_url = f"{base_url.rstrip('/')}/casino/?paypal=cancel"
        result = create_order(
            amount=amount,
            currency=_payment_config()["paypal_currency"],
            item_name=pack.get("label") or "Casino USD balance",
            return_url=return_url,
            cancel_url=cancel_url,
            metadata={"item_id": pack["id"], "user_id": user_id, "casino_deposit": True},
        )
    except Exception as exc:
        return {"success": False, "error": str(exc)}
    if not result.get("success"):
        return result
    order_id = result.get("order_id")
    if order_id:
        data = _load_paypal_deposits()
        data["pending"][order_id] = {
            "user_id": user_id,
            "pack_id": pack["id"],
            "amount_usd": amount,
            "created_at": _iso(),
        }
        _save_paypal_deposits(data)
    return {
        "success": True,
        "order_id": order_id,
        "approve_url": result.get("approve_url"),
        "pack_id": pack["id"],
        "amount_usd": amount,
    }


def _record_failed_paypal_deposit(
    deposits: Dict[str, Any],
    *,
    order_id: str,
    user_id: str,
    pack_id: str,
    reason: str,
    code: str,
    expected_usd: float,
    captured_usd: float = 0.0,
    capture_id: Optional[str] = None,
    refund: Optional[Dict[str, Any]] = None,
) -> None:
    deposits.setdefault("pending", {}).pop(order_id, None)
    deposits.setdefault("failed", {})[order_id] = {
        "user_id": user_id,
        "pack_id": pack_id,
        "reason": reason,
        "code": code,
        "expected_usd": expected_usd,
        "captured_usd": captured_usd,
        "capture_id": capture_id,
        "refund": refund or {},
        "failed_at": _iso(),
    }
    _save_paypal_deposits(deposits)


def capture_paypal_deposit(user_id: str, order_id: str, pack_id: Optional[str] = None) -> Dict[str, Any]:
    if not _paypal_enabled():
        return {"success": False, "error": "PayPal casino deposits are not enabled"}
    order_id = (order_id or "").strip()
    if not order_id:
        return {"success": False, "error": "order_id required"}
    deposits = _load_paypal_deposits()
    if order_id in deposits.get("captured", {}):
        captured = deposits["captured"][order_id]
        return {
            "success": True,
            "already_captured": True,
            "fiat_balance": _user_fiat_balance(user_id),
            "amount_usd": captured.get("amount_usd"),
        }
    pending = (deposits.get("pending") or {}).get(order_id)
    if not pending:
        return {"success": False, "error": "Unknown or expired deposit order"}
    pending_uid = str(pending.get("user_id") or "").strip()
    req = str(user_id or "").strip()
    if not req or req.lower() == "default_user":
        user_id = pending_uid or req
    elif pending_uid and pending_uid != req:
        return {"success": False, "error": "Order does not belong to this user"}
    pending_pack_id = str(pending.get("pack_id") or "").strip()
    req_pack = str(pack_id or "").strip()
    if req_pack and pending_pack_id and req_pack != pending_pack_id:
        return {"success": False, "error": "Pack does not match pending order"}
    resolved_pack_id = pending_pack_id or req_pack
    pack = _deposit_pack(resolved_pack_id)
    if not pack:
        return {"success": False, "error": "Unknown deposit pack"}
    expected_amount = round(float(pending.get("amount_usd") or pack.get("amount_usd") or 0), 2)
    if expected_amount <= 0:
        return {"success": False, "error": "Invalid pending deposit amount", "code": "INVALID_PENDING_AMOUNT"}
    expected_ccy = str(_payment_config().get("paypal_currency") or "USD").upper()

    # Prefetch order amount/currency BEFORE capture whenever PayPal exposes them.
    try:
        from backend.services.paypal_service import get_checkout_order, order_amount_currency

        preview = get_checkout_order(order_id)
        if preview.get("success"):
            pre_amt, pre_ccy = order_amount_currency(preview)
            if pre_amt > 0 and abs(pre_amt - expected_amount) > 0.01:
                return {
                    "success": False,
                    "error": "Order amount does not match deposit pack",
                    "code": "AMOUNT_MISMATCH",
                    "expected_usd": expected_amount,
                    "order_usd": round(pre_amt, 2),
                }
            if pre_ccy and expected_ccy and pre_ccy != expected_ccy:
                return {
                    "success": False,
                    "error": "Order currency does not match deposit pack",
                    "code": "CURRENCY_MISMATCH",
                    "expected_currency": expected_ccy,
                    "order_currency": pre_ccy,
                }
    except Exception:
        pass

    try:
        from backend.services.paypal_service import capture_order, refund_capture

        result = capture_order(order_id)
    except Exception as exc:
        return {"success": False, "error": str(exc)}
    if not result.get("success"):
        return {"success": False, "error": result.get("error", "Capture failed")}
    amount = round(float(result.get("amount") or 0), 2)
    currency = str(result.get("currency") or "USD").upper()
    capture_id = result.get("capture_id")
    mismatch_code = None
    mismatch_error = None
    if amount <= 0:
        mismatch_code, mismatch_error = "INVALID_CAPTURED_AMOUNT", "Invalid captured amount"
    elif abs(amount - expected_amount) > 0.01:
        mismatch_code, mismatch_error = "AMOUNT_MISMATCH", "Captured amount does not match deposit pack"
    elif currency and expected_ccy and currency != expected_ccy:
        mismatch_code, mismatch_error = "CURRENCY_MISMATCH", "Captured currency does not match deposit pack"
    if mismatch_code:
        refund_meta: Dict[str, Any] = {}
        if capture_id:
            try:
                refund_meta = refund_capture(
                    str(capture_id),
                    amount_usd=amount if amount > 0 else None,
                    currency=currency or expected_ccy,
                    note="Casino deposit validation failed — automatic refund",
                )
            except Exception as exc:
                refund_meta = {"success": False, "error": str(exc)}
        _record_failed_paypal_deposit(
            deposits,
            order_id=order_id,
            user_id=user_id,
            pack_id=str(pack["id"]),
            reason=mismatch_error or mismatch_code,
            code=mismatch_code,
            expected_usd=expected_amount,
            captured_usd=amount,
            capture_id=str(capture_id) if capture_id else None,
            refund=refund_meta,
        )
        return {
            "success": False,
            "error": mismatch_error,
            "code": mismatch_code,
            "expected_usd": expected_amount,
            "captured_usd": amount,
            "refund": refund_meta,
        }
    try:
        _apply_balance_delta(
            user_id,
            amount,
            "usd",
            "paypal_deposit",
            {
                "order_id": order_id,
                "capture_id": capture_id,
                "pack_id": pack["id"],
            },
        )
    except Exception as exc:
        refund_meta = {}
        if capture_id:
            try:
                refund_meta = refund_capture(
                    str(capture_id),
                    amount_usd=amount,
                    currency=currency or expected_ccy,
                    note="Casino deposit credit failed — automatic refund",
                )
            except Exception as refund_exc:
                refund_meta = {"success": False, "error": str(refund_exc)}
        _record_failed_paypal_deposit(
            deposits,
            order_id=order_id,
            user_id=user_id,
            pack_id=str(pack["id"]),
            reason=str(exc),
            code="CREDIT_FAILED",
            expected_usd=expected_amount,
            captured_usd=amount,
            capture_id=str(capture_id) if capture_id else None,
            refund=refund_meta,
        )
        return {
            "success": False,
            "error": f"Deposit credit failed: {exc}",
            "code": "CREDIT_FAILED",
            "refund": refund_meta,
        }
    bonus_meta: Dict[str, Any] = {"bonus_usd": 0.0, "bonus_coins": 0, "bonus_ok": True, "bonus_errors": []}
    try:
        from backend.services import casino_deposit_packs_service

        bonus_meta = casino_deposit_packs_service.apply_pack_bonuses(user_id, pack)
        casino_deposit_packs_service.record_pack_purchase(user_id, str(pack["id"]))
    except Exception as exc:
        bonus_meta = {
            "bonus_usd": 0.0,
            "bonus_coins": 0,
            "bonus_ok": False,
            "bonus_errors": [str(exc)],
        }
    deposits.setdefault("pending", {}).pop(order_id, None)
    deposits.setdefault("captured", {})[order_id] = {
        "user_id": user_id,
        "pack_id": pack["id"],
        "amount_usd": amount,
        "bonus_usd": bonus_meta.get("bonus_usd") or 0,
        "bonus_coins": bonus_meta.get("bonus_coins") or 0,
        "bonus_ok": bonus_meta.get("bonus_ok", True),
        "bonus_errors": bonus_meta.get("bonus_errors") or [],
        "capture_id": capture_id,
        "captured_at": _iso(),
    }
    _save_paypal_deposits(deposits)
    try:
        from backend.services.monetization_ledger_service import append_payment_event

        append_payment_event(
            provider="paypal",
            user_id=user_id,
            order_id=order_id,
            capture_id=capture_id,
            amount_usd=amount,
            currency=str(result.get("currency") or "USD"),
            item_id=pack["id"],
            item_name=pack.get("label") or pack["id"],
            coins_granted=0,
            generation_credits_granted=0.0,
        )
    except Exception:
        pass
    out = {
        "success": True,
        "order_id": order_id,
        "amount_usd": amount,
        "bonus_usd": bonus_meta.get("bonus_usd") or 0,
        "bonus_coins": bonus_meta.get("bonus_coins") or 0,
        "bonus_ok": bonus_meta.get("bonus_ok", True),
        "fiat_balance": _user_fiat_balance(user_id),
        "capture_id": capture_id,
    }
    if bonus_meta.get("bonus_errors"):
        out["bonus_errors"] = bonus_meta.get("bonus_errors")
        out["warning"] = "Deposit credited; one or more pack bonuses failed"
    return out


def handle_webhook(event: Dict[str, Any], signature_ok: bool) -> Dict[str, Any]:
    """Capture APPROVED casino deposits without depending on the return URL flag."""
    if not signature_ok:
        return {"success": False, "error": "Webhook signature not verified"}
    event_type = str((event or {}).get("event_type") or "").upper()
    if event_type not in (
        "CHECKOUT.ORDER.APPROVED",
        "CHECKOUT.ORDER.COMPLETED",
        "PAYMENT.CAPTURE.COMPLETED",
    ):
        return {"success": True, "ignored": True, "event_type": event_type}
    resource = event.get("resource") if isinstance((event or {}).get("resource"), dict) else {}
    related = ((resource.get("supplementary_data") or {}).get("related_ids") or {})
    if not isinstance(related, dict):
        related = {}
    pp_oid = str(
        related.get("order_id")
        or (resource.get("id") if event_type.startswith("CHECKOUT.ORDER.") else "")
        or ""
    ).strip()
    if not pp_oid:
        return {"success": True, "ignored": True, "reason": "no_order_id"}
    deposits = _load_paypal_deposits()
    if pp_oid in (deposits.get("captured") or {}):
        return {"success": True, "already_fulfilled": True, "order_id": pp_oid}
    pending = (deposits.get("pending") or {}).get(pp_oid)
    if not isinstance(pending, dict):
        return {"success": True, "ignored": True, "reason": "no matching casino deposit"}
    return capture_paypal_deposit(
        str(pending.get("user_id") or ""),
        pp_oid,
        pending.get("pack_id"),
    )


def _slot_fs_path() -> str:
    os.makedirs(_log_dir(), exist_ok=True)
    return os.path.join(_log_dir(), "casino_slot_freespins.json")


def _load_slot_fs() -> Dict[str, Any]:
    path = _slot_fs_path()
    if not os.path.isfile(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_slot_fs(data: Dict[str, Any]) -> None:
    try:
        with open(_slot_fs_path(), "w", encoding="utf-8") as f:
            json.dump(data, f)
    except Exception:
        pass


def _slot_fs_key(user_id: str, slot_id: str) -> str:
    return f"{user_id}::{slot_id}"


def _slot_bonus_path() -> str:
    os.makedirs(_log_dir(), exist_ok=True)
    return os.path.join(_log_dir(), "casino_slot_bonus.json")


def _load_slot_bonus() -> Dict[str, Any]:
    path = _slot_bonus_path()
    if not os.path.isfile(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_slot_bonus(data: Dict[str, Any]) -> None:
    try:
        with open(_slot_bonus_path(), "w", encoding="utf-8") as f:
            json.dump(data, f)
    except Exception:
        pass


def _slot_mult_map(game_cfg: Dict[str, Any]) -> Dict[str, float]:
    raw = game_cfg.get("mult_symbols") if isinstance(game_cfg.get("mult_symbols"), dict) else {}
    out: Dict[str, float] = {}
    for k, v in (raw or {}).items():
        try:
            out[str(k).lower()] = float(v)
        except (TypeError, ValueError):
            continue
    # Common strip tokens (parse without importing mid-function)
    defaults = {
        "2x": 2.0, "3x": 3.0, "5x": 5.0, "10x": 10.0,
        "mult_2": 2.0, "mult_3": 3.0, "mult_5": 5.0, "mult_10": 10.0,
    }
    for tok, val in defaults.items():
        out.setdefault(tok, val)
    return out


def _slot_feature_state_path(name: str) -> str:
    os.makedirs(_log_dir(), exist_ok=True)
    return os.path.join(_log_dir(), name)


def _load_json_state(name: str) -> Dict[str, Any]:
    path = _slot_feature_state_path(name)
    if not os.path.isfile(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_json_state(name: str, data: Dict[str, Any]) -> None:
    try:
        with open(_slot_feature_state_path(name), "w", encoding="utf-8") as f:
            json.dump(data, f)
    except Exception:
        pass


def play_slot(
    user_id: str,
    slot_id: str,
    bet: float,
    currency: str = "coins",
    *,
    buy_bonus: bool = False,
    hold_spin_continue: bool = False,
    race_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Unified slot engine — v1 weighted / v2 strips+paylines+free-spins + show features."""
    from backend.services import casino_rng
    from backend.services.engines import slot_features
    from backend.services.engines import slots as slots_engine

    currency = _normalize_currency(currency)
    slot_id = (slot_id or "").strip()
    # Prefer raw config (includes strips / version) over public subset
    raw_cfg = _load_config()
    raw_games = raw_cfg.get("games") if isinstance(raw_cfg.get("games"), dict) else {}
    public_games = get_public_config().get("games") or {}
    if slot_id not in raw_games and slot_id not in public_games:
        return {"success": False, "error": f"Unknown slot: {slot_id}"}
    game_cfg = dict(public_games.get(slot_id) or {})
    game_cfg.update(raw_games.get(slot_id) or {})

    symbols = [str(s) for s in (game_cfg.get("symbols") or ["7", "bar", "cherry"])]
    weights = game_cfg.get("weights") or {}
    paytable = game_cfg.get("paytable") or {}
    wild_symbols = [str(w) for w in (game_cfg.get("wild_symbols") or [])]
    reel_count = int(game_cfg.get("reels") or 3)
    symbol_display = game_cfg.get("symbol_display") or {}
    math_mode = str(game_cfg.get("math_mode") or ("strips" if game_cfg.get("strips") else "weighted")).lower()
    version = str(game_cfg.get("version") or ("2" if str(slot_id).endswith("_v2") else "1"))
    math_id = str(game_cfg.get("math_id") or f"{slot_id}-v{version}")
    strips = game_cfg.get("strips") if isinstance(game_cfg.get("strips"), list) else None
    paylines = game_cfg.get("paylines") if isinstance(game_cfg.get("paylines"), list) else None
    rows = int(game_cfg.get("rows") or 1)

    # Feature configs (v2 opt-in)
    expand_cfg = game_cfg.get("expanding_wilds") if isinstance(game_cfg.get("expanding_wilds"), dict) else {}
    mystery_cfg = game_cfg.get("mystery") if isinstance(game_cfg.get("mystery"), dict) else {}
    cascade_cfg = game_cfg.get("cascades") if isinstance(game_cfg.get("cascades"), dict) else {}
    hold_cfg = game_cfg.get("hold_spin") if isinstance(game_cfg.get("hold_spin"), dict) else {}
    meter_cfg = game_cfg.get("collect_meter") if isinstance(game_cfg.get("collect_meter"), dict) else {}
    ladder_cfg = game_cfg.get("jackpot_ladder") if isinstance(game_cfg.get("jackpot_ladder"), dict) else {}
    buy_cfg = game_cfg.get("buy_bonus") if isinstance(game_cfg.get("buy_bonus"), dict) else {}
    clip_cfg = game_cfg.get("clip_replay") if isinstance(game_cfg.get("clip_replay"), dict) else {}
    feature_fx: Dict[str, Any] = {}

    # Block spins while an unsettled pick-em bonus is open for this user+slot
    bonus_store = _load_slot_bonus()
    for _bid, _brow in bonus_store.items():
        if (
            isinstance(_brow, dict)
            and _brow.get("user_id") == user_id
            and _brow.get("slot_id") == slot_id
            and not _brow.get("settled")
        ):
            return {
                "success": False,
                "error": "Finish the bonus round before spinning",
                "code": "BONUS_ACTIVE",
                "bonus_round": {
                    "bonus_id": _bid,
                    "chests": int(_brow.get("chests") or 0),
                    "picks_remaining": int(_brow.get("picks_remaining") or 0),
                    "picks_total": int(_brow.get("picks_total") or 0),
                },
            }

    fs_store = _load_slot_fs()
    fs_key = _slot_fs_key(user_id, slot_id)
    fs_state = fs_store.get(fs_key) if isinstance(fs_store.get(fs_key), dict) else None
    is_free_spin = bool(fs_state and int(fs_state.get("remaining") or 0) > 0)
    is_hold_respin = False
    hold_key = _slot_fs_key(user_id, slot_id)

    if is_free_spin:
        amount = float(fs_state.get("bet") or 0)
        currency = _normalize_currency(str(fs_state.get("currency") or currency))
        if amount <= 0:
            fs_store.pop(fs_key, None)
            _save_slot_fs(fs_store)
            return {"success": False, "error": "Invalid free-spin state"}
        if buy_bonus:
            return {"success": False, "error": "Cannot buy bonus during free spins", "code": "BUY_DURING_FS"}
    else:
        base_bet = _parse_bet_amount(bet, currency) or 0
        if buy_bonus:
            if not buy_cfg.get("enabled"):
                return {"success": False, "error": "Buy bonus not available on this machine", "code": "BUY_DISABLED"}
            cost_mult = float(buy_cfg.get("cost_mult") or 50)
            amount = slot_features.buy_bonus_cost(base_bet, cost_mult)
            feature_fx["buy_bonus"] = {"cost_mult": cost_mult, "cost": amount, "base_bet": base_bet}
        else:
            amount = base_bet
        err = _validate_bet(user_id, amount, currency)
        if err:
            return {"success": False, "error": err}

    proof = casino_rng.draw(user_id)
    need_floats = max(reel_count, len(strips) if strips else reel_count) + 16
    floats = [proof["float"]]
    for _i in range(1, need_floats):
        floats.append(casino_rng.draw(user_id)["float"])

    grid: List[List[str]] = []
    stops: List[int] = []

    # Hold & Spin continue: respin unlocked cells only
    hold_store = _load_json_state("casino_slot_holdspin.json")
    hold_state = hold_store.get(hold_key) if isinstance(hold_store.get(hold_key), dict) else None
    if hold_spin_continue or (hold_state and int(hold_state.get("remaining") or 0) > 0 and hold_cfg.get("enabled")):
        if not hold_state or int(hold_state.get("remaining") or 0) <= 0:
            return {"success": False, "error": "No active Hold & Spin", "code": "HOLD_NONE"}
        amount = float(hold_state.get("bet") or amount)
        currency = _normalize_currency(str(hold_state.get("currency") or currency))
        locked = hold_state.get("locked") if isinstance(hold_state.get("locked"), list) else []
        base_grid = hold_state.get("grid") if isinstance(hold_state.get("grid"), list) else [[]]
        if math_mode == "strips" and strips:
            grid = slot_features.hold_spin_respin_grid(
                base_grid, locked, strips, rand_floats=floats, blank_symbol="blank",
            )
            stops = list(hold_state.get("stops") or [0] * reel_count)
        else:
            grid = slot_features.hold_spin_respin_grid(
                base_grid, locked, [symbols] * reel_count, rand_floats=floats,
            )
            stops = []
        # Refresh locks with any new hold symbols
        hold_syms = [str(s) for s in (hold_cfg.get("hold_symbols") or ["cash", "hold"])]
        locked = slot_features.hold_spin_positions(grid, hold_symbols=hold_syms)
        rem = max(0, int(hold_state.get("remaining") or 0) - 1)
        # Reset remaining when new lock lands
        if len(locked) > int(hold_state.get("lock_count") or 0):
            rem = int(hold_cfg.get("respins") or 3)
        hold_state = {
            **hold_state,
            "grid": grid,
            "locked": locked,
            "lock_count": len(locked),
            "remaining": rem,
            "stops": stops,
        }
        cells = rows * reel_count if rows > 1 else reel_count
        if rem <= 0 or len(locked) >= cells:
            # Settle: each hold symbol pays hold_pay_mult × bet
            pay_each = float(hold_cfg.get("pay_mult_per_symbol") or 1.0)
            hold_payout = _round_payout(amount * pay_each * len(locked), currency)
            hold_store.pop(hold_key, None)
            _save_json_state("casino_slot_holdspin.json", hold_store)
            feature_fx["hold_spin"] = {"settled": True, "locked": locked, "symbols": len(locked)}
            if hold_payout > 0:
                _apply_balance_delta(user_id, hold_payout, currency, slot_id, {"phase": "hold_spin_settle"})
            return {
                "success": True,
                "game": slot_id,
                "bet": amount,
                "currency": currency,
                "outcome": "win" if hold_payout > 0 else "loss",
                "payout": hold_payout,
                "net": hold_payout,
                "hold_spin": True,
                "details": {
                    "slot_id": slot_id,
                    "reels": list(grid[0]) if grid else [],
                    "grid": grid,
                    "hold_spin": feature_fx["hold_spin"],
                    "features": feature_fx,
                    "symbol_display": symbol_display,
                    "version": version,
                    "math_id": math_id,
                },
                "balance": _user_balance(user_id, currency),
                "coins_balance": _user_coins(user_id),
                "mn2_balance": _user_mn2_balance(user_id),
                "fiat_balance": _user_fiat_balance(user_id),
            }
        hold_store[hold_key] = hold_state
        _save_json_state("casino_slot_holdspin.json", hold_store)
        feature_fx["hold_spin"] = {
            "active": True,
            "remaining": rem,
            "locked": locked,
            "lock_count": len(locked),
        }
        reels = list(grid[0]) if grid else []
        # Hold respins: no stake debit and do not consume free-spin state
        is_hold_respin = True
    elif math_mode == "strips" and strips:
        grid, stops = slots_engine.spin_strips(strips, floats, rows=rows)
        reels = list(grid[0]) if grid else []
    else:
        reels = slots_engine.spin_reels(reel_count, symbols, weights, floats)
        grid = [reels]

    # Mystery transform → expanding wilds (before pay evaluation)
    if mystery_cfg.get("enabled"):
        myst_sym = str(mystery_cfg.get("symbol") or "mystery")
        cands = mystery_cfg.get("candidates") or [s for s in symbols if s != myst_sym]
        grid, myst_info = slot_features.apply_mystery_transform(
            grid,
            mystery_symbol=myst_sym,
            candidates=cands,
            rand_float=floats[-1] if floats else 0.5,
            enabled=True,
        )
        feature_fx["mystery"] = myst_info
        reels = list(grid[0]) if grid else reels

    if expand_cfg.get("enabled"):
        grid, exp_info = slot_features.apply_expanding_wilds(
            grid, wild_symbols=wild_symbols, enabled=True,
        )
        feature_fx["expanding_wilds"] = exp_info
        reels = list(grid[0]) if grid else reels

    line_info: Dict[str, Any]
    if paylines and grid:
        line_res = slots_engine.evaluate_paylines(grid, paytable, paylines, wild_symbols=wild_symbols)
        mult = float(line_res.get("total_multiplier") or 0)
        best = (line_res.get("lines") or [{}])[0] if line_res.get("lines") else {}
        line_info = {
            "reels": reels,
            "resolved_reels": best.get("resolved_reels") or reels,
            "match": best.get("match") or ("lines" if mult > 0 else "none"),
            "symbol": best.get("symbol"),
            "multiplier": mult,
            "win_positions": best.get("win_positions") or [],
            "paylines_hit": line_res.get("lines") or [],
            "line_count": line_res.get("line_count") or 0,
            "near_miss": False,
        }
    else:
        _, mult, line_info = slots_engine.evaluate_line(reels, paytable, wild_symbols=wild_symbols)

    # Cascades (add extra line mult after base)
    cascade_extra = 0.0
    if cascade_cfg.get("enabled") and strips and mult > 0:
        max_c = int(cascade_cfg.get("max_cascades") or 5)
        grid, stops, cascade_extra, cascade_steps = slot_features.run_cascades(
            grid, strips, stops, paytable, paylines,
            wild_symbols=wild_symbols,
            max_cascades=max_c,
            rand_floats=floats[reel_count:],
        )
        reels = list(grid[0]) if grid else reels
        feature_fx["cascades"] = {"steps": len(cascade_steps), "extra_multiplier": cascade_extra, "trail": cascade_steps}
        mult = float(mult) + float(cascade_extra)
        line_info["reels"] = reels
        line_info["grid"] = grid

    line_mult = float(mult or 0)
    mult_map = _slot_mult_map(game_cfg)
    reel_mult_info = slots_engine.reel_multiplier_product(
        grid if rows > 1 else reels,
        mult_map=mult_map,
    )
    reel_mult = float(reel_mult_info.get("reel_multiplier") or 1.0)

    fs_cfg_block = game_cfg.get("free_spins") if isinstance(game_cfg.get("free_spins"), dict) else {}
    # Opt-in progressive FS mult (v2 machines set progressive_multiplier: true)
    fs_progressive = bool(fs_cfg_block.get("progressive_multiplier"))
    fs_mult_cap = int(fs_cfg_block.get("progressive_cap") or 10)
    fs_multiplier = 1.0
    if is_free_spin and fs_state and fs_progressive:
        fs_multiplier = float(fs_state.get("fs_multiplier") or 1.0)

    total_mult = line_mult * reel_mult * fs_multiplier
    outcome = "win" if total_mult > 0 else "loss"
    payout = _round_payout(amount * total_mult, currency) if total_mult > 0 else 0
    line_info = {
        **line_info,
        "line_multiplier": line_mult,
        "reel_multiplier": reel_mult,
        "fs_multiplier": fs_multiplier,
        "total_multiplier": total_mult,
        "mult_symbols": reel_mult_info.get("mult_symbols") or [],
        "mult_positions": reel_mult_info.get("mult_positions") or [],
        "multiplier": total_mult,
    }

    jackpot_sym = game_cfg.get("jackpot_symbol")
    if jackpot_sym and len(reels) >= 3 and all(r == jackpot_sym for r in reels[:3]):
        bonus_mult = float(game_cfg.get("jackpot_multiplier") or 15.0)
        payout = _round_payout(amount * bonus_mult * reel_mult * fs_multiplier, currency)
        outcome = "win"
        line_info = {
            **line_info,
            "match": "jackpot",
            "symbol": jackpot_sym,
            "line_multiplier": bonus_mult,
            "total_multiplier": bonus_mult * reel_mult * fs_multiplier,
            "multiplier": bonus_mult * reel_mult * fs_multiplier,
            "win_positions": list(range(len(reels))),
        }

    scatter_sym = game_cfg.get("scatter_symbol")
    if scatter_sym and not game_cfg.get("free_spins"):
        sc_count, sc_mult = slots_engine.scatter_bonus(
            reels, scatter_sym, int(game_cfg.get("scatter_min") or 3), float(game_cfg.get("scatter_multiplier") or 2.0)
        )
        if sc_count > 0:
            scatter_pay = _round_payout(amount * sc_mult * reel_mult * fs_multiplier, currency)
            payout = _round_payout(payout + scatter_pay, currency)
            if outcome == "loss":
                outcome = "win"
            line_info = {
                **line_info,
                "scatter_count": sc_count,
                "scatter_bonus": scatter_pay,
                "scatter_multiplier": sc_mult,
            }

    fs_award = {"awarded": 0, "scatter_count": 0}
    if scatter_sym and game_cfg.get("free_spins"):
        fs_award = slots_engine.free_spins_award(
            grid if rows > 1 else reels,
            scatter_symbol=scatter_sym,
            scatter_min=int(fs_cfg_block.get("scatter_min") or game_cfg.get("scatter_min") or 3),
            free_spins_map=fs_cfg_block.get("spins_by_count") if isinstance(fs_cfg_block.get("spins_by_count"), dict) else None,
            default_spins=int(fs_cfg_block.get("default_spins") or 10),
        )
        if fs_award.get("scatter_count"):
            line_info["scatter_count"] = fs_award["scatter_count"]

    # Pick-em bonus trigger (3+ bonus/scatter signs) — paid spin or FS; blocks auto-FS until closed
    bonus_round: Optional[Dict[str, Any]] = None
    bonus_cfg = game_cfg.get("bonus_game") if isinstance(game_cfg.get("bonus_game"), dict) else {}
    if bonus_cfg.get("enabled"):
        bonus_sym = str(bonus_cfg.get("bonus_symbol") or scatter_sym or "").strip()
        bonus_min = int(bonus_cfg.get("bonus_min") or 3)
        if bonus_sym:
            bcount = slots_engine.count_symbol(grid if rows > 1 else reels, bonus_sym)
            if bcount >= bonus_min:
                bonus_round = _open_slot_bonus_round(
                    user_id=user_id,
                    slot_id=slot_id,
                    bet=amount,
                    currency=currency,
                    game_cfg=game_cfg,
                    bonus_cfg=bonus_cfg,
                    scatter_count=bcount,
                    proof=proof,
                )
                line_info["bonus_trigger_count"] = bcount

    # Hold & Spin trigger (paid/FS spin, not mid-respin)
    if hold_cfg.get("enabled") and not is_hold_respin and not feature_fx.get("hold_spin"):
        hold_syms = [str(s) for s in (hold_cfg.get("hold_symbols") or ["cash", "hold"])]
        locked = slot_features.hold_spin_positions(grid, hold_symbols=hold_syms)
        trigger_min = int(hold_cfg.get("trigger_min") or 3)
        if slot_features.hold_spin_should_trigger(len(locked), trigger_min):
            hold_store = _load_json_state("casino_slot_holdspin.json")
            hold_store[hold_key] = {
                "user_id": user_id,
                "slot_id": slot_id,
                "bet": amount,
                "currency": currency,
                "grid": grid,
                "locked": locked,
                "lock_count": len(locked),
                "remaining": int(hold_cfg.get("respins") or 3),
                "stops": stops,
                "started_at": _iso(),
            }
            _save_json_state("casino_slot_holdspin.json", hold_store)
            feature_fx["hold_spin"] = {
                "triggered": True,
                "remaining": int(hold_cfg.get("respins") or 3),
                "locked": locked,
                "lock_count": len(locked),
            }

    # Collect meter
    if meter_cfg.get("enabled"):
        meter_store = _load_json_state("casino_slot_meters.json")
        meter_key = hold_key
        cur_m = int((meter_store.get(meter_key) or {}).get("value") or 0)
        collect_sym = str(meter_cfg.get("symbol") or scatter_sym or "scatter")
        hits = slots_engine.count_symbol(grid if rows > 1 else reels, collect_sym)
        capacity = int(meter_cfg.get("capacity") or 10)
        new_m, filled = slot_features.meter_increment(
            cur_m, hits=hits, step=int(meter_cfg.get("step") or 1), capacity=capacity,
        )
        meter_store[meter_key] = {"value": 0 if filled else new_m, "capacity": capacity}
        _save_json_state("casino_slot_meters.json", meter_store)
        feature_fx["collect_meter"] = {"value": 0 if filled else new_m, "capacity": capacity, "filled": filled, "hits": hits}
        if filled:
            award_spins = int(meter_cfg.get("award_spins") or 8)
            fs_store = _load_slot_fs()
            cur = fs_store.get(fs_key) if isinstance(fs_store.get(fs_key), dict) else {
                "bet": amount, "currency": currency, "remaining": 0, "fs_multiplier": 1.0,
            }
            cur["remaining"] = int(cur.get("remaining") or 0) + award_spins
            cur["bet"] = amount
            cur["currency"] = currency
            fs_store[fs_key] = cur
            _save_slot_fs(fs_store)
            feature_fx["collect_meter"]["award_spins"] = award_spins

    # Jackpot ladder (mini/midi/grand)
    if ladder_cfg.get("enabled"):
        ladder_sym = str(ladder_cfg.get("symbol") or jackpot_sym or "7")
        count = slots_engine.count_symbol(grid if rows > 1 else reels, ladder_sym)
        tier = slot_features.jackpot_ladder_tier(count, ladder_cfg.get("tiers") or [])
        if tier:
            tier_mult = float(tier.get("mult") or tier.get("multiplier") or 0)
            if tier_mult > 0:
                ladder_pay = _round_payout(amount * tier_mult * reel_mult * fs_multiplier, currency)
                if ladder_pay > payout:
                    payout = ladder_pay
                    outcome = "win"
                feature_fx["jackpot_ladder"] = {
                    "tier": tier.get("id") or tier.get("name") or "tier",
                    "count": count,
                    "mult": tier_mult,
                    "payout": ladder_pay,
                }

    # Buy bonus forces free spins on this spin
    if buy_bonus and buy_cfg.get("enabled"):
        forced = int(buy_cfg.get("free_spins") or 10)
        fs_award = {"awarded": max(int(fs_award.get("awarded") or 0), forced), "scatter_count": fs_award.get("scatter_count") or 0}
        feature_fx["buy_bonus"] = {**(feature_fx.get("buy_bonus") or {}), "free_spins": forced}

    # Duel race progress (optional race_id)
    if race_id:
        race_store = _load_json_state("casino_slot_races.json")
        race = race_store.get(race_id) if isinstance(race_store.get(race_id), dict) else None
        if race and not race.get("settled") and user_id in (race.get("players") or {}):
            prog = float((race["players"][user_id] or {}).get("progress") or 0)
            prog = slot_features.duel_race_progress(prog, total_mult)
            race["players"][user_id]["progress"] = prog
            target = float(race.get("target") or 25)
            if prog >= target and not race.get("winner"):
                race["winner"] = user_id
                race["settled"] = True
                race["settled_at"] = _iso()
            race_store[race_id] = race
            _save_json_state("casino_slot_races.json", race_store)
            feature_fx["duel_race"] = {
                "race_id": race_id,
                "progress": prog,
                "target": target,
                "winner": race.get("winner"),
                "settled": bool(race.get("settled")),
            }

    line_info["features"] = feature_fx

    # Mid Hold & Spin respin: show grid, no stake debit (settle path pays)
    if is_hold_respin:
        return {
            "success": True,
            "game": slot_id,
            "bet": amount,
            "currency": currency,
            "outcome": "loss",
            "payout": 0,
            "net": 0,
            "hold_spin": True,
            "hold_spins_remaining": int((feature_fx.get("hold_spin") or {}).get("remaining") or 0),
            "details": {
                **line_info,
                "slot_id": slot_id,
                "label": game_cfg.get("label") or slot_id,
                "symbol_display": symbol_display,
                "version": version,
                "math_id": math_id,
                "math_mode": math_mode,
                "stops": stops,
                "grid": grid,
                "strips": strips,
                "features": feature_fx,
            },
            "balance": _user_balance(user_id, currency),
            "coins_balance": _user_coins(user_id),
            "mn2_balance": _user_mn2_balance(user_id),
            "fiat_balance": _user_fiat_balance(user_id),
        }

    remaining_fs = 0
    if is_free_spin and fs_state:
        next_fs_mult = fs_multiplier
        if payout > 0 and fs_progressive:
            next_fs_mult = min(float(fs_mult_cap), fs_multiplier + 1.0)
        remaining_fs = max(0, int(fs_state.get("remaining") or 0) - 1)
        if remaining_fs > 0:
            fs_store[fs_key] = {
                **fs_state,
                "remaining": remaining_fs,
                "fs_multiplier": next_fs_mult,
            }
        else:
            fs_store.pop(fs_key, None)
        _save_slot_fs(fs_store)
        if payout > 0:
            _apply_balance_delta(
                user_id,
                payout,
                currency,
                slot_id,
                {"phase": "free_spin_win", "math_id": math_id, "fs_multiplier": fs_multiplier},
            )
        result = {
            "success": True,
            "game": slot_id,
            "bet": amount,
            "currency": currency,
            "outcome": outcome if payout > 0 else "loss",
            "payout": payout,
            "net": payout,
            "free_spin": True,
            "free_spins_remaining": remaining_fs if not bonus_round else remaining_fs,
            "details": {
                **line_info,
                "slot": slot_id.replace("slot_", ""),
                "slot_id": slot_id,
                "label": game_cfg.get("label") or slot_id,
                "volatility": game_cfg.get("volatility"),
                "rtp_estimate": game_cfg.get("rtp_estimate"),
                "symbol_display": symbol_display,
                "version": version,
                "math_id": math_id,
                "math_mode": math_mode,
                "stops": stops,
                "grid": grid,
                "strips": strips,
                "fairness": {
                    "server_seed_hash": proof["server_seed_hash"],
                    "client_seed": proof["client_seed"],
                    "nonce": proof["nonce"],
                },
            },
            "balance": _user_balance(user_id, currency),
            "coins_balance": _user_coins(user_id),
            "mn2_balance": _user_mn2_balance(user_id),
            "fiat_balance": _user_fiat_balance(user_id),
        }
        if bonus_round:
            result["bonus_round"] = bonus_round
            result["details"]["bonus_round"] = bonus_round
        if fs_award.get("awarded"):
            cur = fs_store.get(fs_key) if isinstance(fs_store.get(fs_key), dict) else {
                "bet": amount, "currency": currency, "remaining": 0, "fs_multiplier": next_fs_mult
            }
            cur["remaining"] = int(cur.get("remaining") or 0) + int(fs_award["awarded"])
            cur["bet"] = amount
            cur["currency"] = currency
            cur["fs_multiplier"] = float(cur.get("fs_multiplier") or next_fs_mult or 1)
            fs_store[fs_key] = cur
            _save_slot_fs(fs_store)
            result["free_spins_awarded"] = fs_award["awarded"]
            result["free_spins_remaining"] = cur["remaining"]
            result["details"]["free_spins_awarded"] = fs_award["awarded"]
        if feature_fx:
            result["features"] = feature_fx
            result["details"]["features"] = feature_fx
        return result

    if fs_award.get("awarded"):
        fs_store[fs_key] = {
            "bet": amount,
            "currency": currency,
            "remaining": int(fs_award["awarded"]),
            "fs_multiplier": 1.0,
            "started_at": _iso(),
        }
        _save_slot_fs(fs_store)
        line_info["free_spins_awarded"] = fs_award["awarded"]

    finalized = _finalize_bet(
        user_id,
        slot_id,
        amount,
        outcome,
        payout,
        {
            **line_info,
            "slot": slot_id.replace("slot_", ""),
            "slot_id": slot_id,
            "label": game_cfg.get("label") or slot_id,
            "volatility": game_cfg.get("volatility"),
            "rtp_estimate": game_cfg.get("rtp_estimate"),
            "symbol_display": symbol_display,
            "version": version,
            "math_id": math_id,
            "math_mode": math_mode,
            "stops": stops,
            "grid": grid,
            "strips": strips,
            "fairness": {
                "server_seed_hash": proof["server_seed_hash"],
                "client_seed": proof["client_seed"],
                "nonce": proof["nonce"],
            },
        },
        currency=currency,
    )
    if fs_award.get("awarded"):
        finalized["free_spins_awarded"] = fs_award["awarded"]
        finalized["free_spins_remaining"] = int(fs_award["awarded"])
    if bonus_round:
        finalized["bonus_round"] = bonus_round
        det = finalized.get("details") if isinstance(finalized.get("details"), dict) else {}
        det["bonus_round"] = bonus_round
        finalized["details"] = det
    if feature_fx:
        det = finalized.get("details") if isinstance(finalized.get("details"), dict) else {}
        det["features"] = feature_fx
        finalized["details"] = det
        finalized["features"] = feature_fx
    # Clip replay on big wins
    try:
        mult_now = float((finalized.get("details") or {}).get("total_multiplier") or total_mult or 0)
        min_clip = float(clip_cfg.get("min_multiplier") or 5) if clip_cfg.get("enabled", True) else 9999
        if finalized.get("success") and outcome == "win" and mult_now >= min_clip:
            from backend.services import casino_clip_export_service

            clip = casino_clip_export_service.export_big_win_clip(
                user_id=user_id,
                game=slot_id,
                net=float(finalized.get("payout") or payout or 0),
                currency=currency,
                multiplier=mult_now,
            )
            if isinstance(clip, dict) and clip.get("success", True):
                finalized["clip"] = {
                    "url": clip.get("mp4_url") or clip.get("absolute_mp4_url") or clip.get("poster_url"),
                    "png_url": clip.get("poster_url"),
                    "svg_url": clip.get("svg_url"),
                    "encoded": bool(clip.get("encoded")),
                }
                feature_fx["clip_replay"] = finalized["clip"]
    except Exception:
        pass
    return finalized


def create_slot_race(
    user_id: str,
    opponent_id: str,
    slot_id: str,
    *,
    target: float = 25.0,
    currency: str = "coins",
) -> Dict[str, Any]:
    """Thin duel/race: first player to accumulate spin multipliers wins."""
    uid = (user_id or "").strip()
    oid = (opponent_id or "").strip()
    sid = (slot_id or "").strip()
    if not uid or not oid or uid == oid:
        return {"success": False, "error": "Two distinct players required"}
    if not sid.startswith("slot_"):
        sid = "slot_" + sid
    race_id = str(uuid.uuid4())
    store = _load_json_state("casino_slot_races.json")
    store[race_id] = {
        "race_id": race_id,
        "slot_id": sid,
        "currency": _normalize_currency(currency),
        "target": float(target or 25),
        "players": {
            uid: {"progress": 0.0},
            oid: {"progress": 0.0},
        },
        "settled": False,
        "created_at": _iso(),
    }
    _save_json_state("casino_slot_races.json", store)
    return {"success": True, "race_id": race_id, "race": store[race_id]}


def _open_slot_bonus_round(
    *,
    user_id: str,
    slot_id: str,
    bet: float,
    currency: str,
    game_cfg: Dict[str, Any],
    bonus_cfg: Dict[str, Any],
    scatter_count: int,
    proof: Dict[str, Any],
) -> Dict[str, Any]:
    """Create a pick-em bonus session; prizes are committed but not credited yet."""
    from backend.services import casino_rng
    from backend.services.engines import slots as slots_engine

    store = _load_slot_bonus()
    # One active bonus per user+slot
    for bid, row in list(store.items()):
        if not isinstance(row, dict):
            continue
        if row.get("user_id") == user_id and row.get("slot_id") == slot_id and not row.get("settled"):
            return {
                "bonus_id": bid,
                "chests": int(row.get("chests") or 0),
                "picks_remaining": int(row.get("picks_remaining") or 0),
                "picks_total": int(row.get("picks_total") or 0),
                "already_open": True,
            }

    chests = max(3, min(int(bonus_cfg.get("chests") or 5), 8))
    picks = max(1, min(int(bonus_cfg.get("picks") or 3), chests))
    prize_table = bonus_cfg.get("prize_table") if isinstance(bonus_cfg.get("prize_table"), list) else []
    floats = [proof.get("float") or 0.5]
    for _ in range(1, chests):
        floats.append(casino_rng.draw(user_id)["float"])
    deck = slots_engine.build_bonus_prize_deck(prize_table, chests, floats)
    bonus_id = str(uuid.uuid4())
    store[bonus_id] = {
        "bonus_id": bonus_id,
        "user_id": user_id,
        "slot_id": slot_id,
        "bet": float(bet),
        "currency": currency,
        "chests": chests,
        "picks_total": picks,
        "picks_remaining": picks,
        "deck": deck,
        "revealed": {},
        "pot_credits": 0.0,
        "pot_multiplier": 1.0,
        "free_spins_bonus": 0,
        "scatter_count": int(scatter_count),
        "settled": False,
        "created_at": _iso(),
        "fairness": {
            "server_seed_hash": proof.get("server_seed_hash"),
            "client_seed": proof.get("client_seed"),
            "nonce": proof.get("nonce"),
        },
        "label": game_cfg.get("label") or slot_id,
    }
    _save_slot_bonus(store)
    return {
        "bonus_id": bonus_id,
        "chests": chests,
        "picks_remaining": picks,
        "picks_total": picks,
        "scatter_count": scatter_count,
    }


def pick_slot_bonus(user_id: str, bonus_id: str, chest_index: int) -> Dict[str, Any]:
    """Reveal one chest in an active pick-em bonus; settle when picks are exhausted."""
    uid = (user_id or "").strip()
    bid = (bonus_id or "").strip()
    store = _load_slot_bonus()
    state = store.get(bid) if isinstance(store.get(bid), dict) else None
    if not state:
        return {"success": False, "error": "Unknown bonus round", "code": "BONUS_NOT_FOUND"}
    if state.get("user_id") != uid:
        return {"success": False, "error": "Bonus does not belong to this user", "code": "BONUS_OWNER"}
    if state.get("settled"):
        return {
            "success": True,
            "already_settled": True,
            "bonus_id": bid,
            "payout": state.get("final_payout") or 0,
            "fiat_balance": _user_fiat_balance(uid) if state.get("currency") == "usd" else None,
            "balance": _user_balance(uid, str(state.get("currency") or "coins")),
        }
    try:
        idx = int(chest_index)
    except (TypeError, ValueError):
        return {"success": False, "error": "chest_index required"}
    chests = int(state.get("chests") or 0)
    if idx < 0 or idx >= chests:
        return {"success": False, "error": "Invalid chest index", "code": "BAD_CHEST"}
    revealed = state.get("revealed") if isinstance(state.get("revealed"), dict) else {}
    if str(idx) in revealed:
        return {"success": False, "error": "Chest already opened", "code": "ALREADY_OPEN"}
    remaining = int(state.get("picks_remaining") or 0)
    if remaining <= 0:
        return {"success": False, "error": "No picks remaining", "code": "NO_PICKS"}

    deck = state.get("deck") if isinstance(state.get("deck"), list) else []
    # Map pick order to next unrevealed deck slot (committed order)
    opened_count = len(revealed)
    if opened_count >= len(deck):
        return {"success": False, "error": "Bonus deck exhausted", "code": "DECK_EMPTY"}
    prize = dict(deck[opened_count] or {})
    revealed[str(idx)] = {**prize, "order": opened_count}
    state["revealed"] = revealed
    state["picks_remaining"] = remaining - 1

    ptype = str(prize.get("type") or "credits").lower()
    if ptype == "credits":
        state["pot_credits"] = float(state.get("pot_credits") or 0) + float(state.get("bet") or 0) * float(prize.get("mult") or 1)
    elif ptype == "multiplier":
        state["pot_multiplier"] = float(state.get("pot_multiplier") or 1) * float(prize.get("value") or prize.get("mult") or 1)
    elif ptype in ("free_spins", "freespins"):
        state["free_spins_bonus"] = int(state.get("free_spins_bonus") or 0) + int(prize.get("spins") or prize.get("value") or 0)

    settled = False
    final_payout = 0.0
    if int(state["picks_remaining"]) <= 0:
        settled = True
        currency = _normalize_currency(str(state.get("currency") or "coins"))
        pot = float(state.get("pot_credits") or 0) * float(state.get("pot_multiplier") or 1)
        final_payout = _round_payout(pot, currency)
        state["settled"] = True
        state["final_payout"] = final_payout
        state["settled_at"] = _iso()
        if final_payout > 0:
            _apply_balance_delta(
                uid,
                final_payout,
                currency,
                str(state.get("slot_id") or "slot_bonus"),
                {"phase": "bonus_pickem", "bonus_id": bid},
            )
        fs_bonus = int(state.get("free_spins_bonus") or 0)
        if fs_bonus > 0:
            fs_store = _load_slot_fs()
            fs_key = _slot_fs_key(uid, str(state.get("slot_id") or ""))
            cur = fs_store.get(fs_key) if isinstance(fs_store.get(fs_key), dict) else {
                "bet": float(state.get("bet") or 0),
                "currency": currency,
                "remaining": 0,
                "fs_multiplier": 1.0,
            }
            cur["remaining"] = int(cur.get("remaining") or 0) + fs_bonus
            cur["bet"] = float(state.get("bet") or cur.get("bet") or 0)
            cur["currency"] = currency
            cur.setdefault("fs_multiplier", 1.0)
            fs_store[fs_key] = cur
            _save_slot_fs(fs_store)
            state["free_spins_granted"] = fs_bonus

    store[bid] = state
    _save_slot_bonus(store)
    out: Dict[str, Any] = {
        "success": True,
        "bonus_id": bid,
        "chest_index": idx,
        "prize": prize,
        "picks_remaining": int(state.get("picks_remaining") or 0),
        "pot_credits": float(state.get("pot_credits") or 0),
        "pot_multiplier": float(state.get("pot_multiplier") or 1),
        "free_spins_bonus": int(state.get("free_spins_bonus") or 0),
        "settled": settled,
        "revealed": state.get("revealed") or {},
    }
    if settled:
        out["final_payout"] = final_payout
        out["currency"] = state.get("currency")
        out["free_spins_granted"] = int(state.get("free_spins_granted") or 0)
        out["balance"] = _user_balance(uid, _normalize_currency(str(state.get("currency") or "coins")))
        out["coins_balance"] = _user_coins(uid)
        out["mn2_balance"] = _user_mn2_balance(uid)
        out["fiat_balance"] = _user_fiat_balance(uid)
    return out


def play_slot_classic(user_id: str, bet: float, currency: str = "coins") -> Dict[str, Any]:
    return play_slot(user_id, "slot_classic", bet, currency)


def play_slot_diamond(user_id: str, bet: float, currency: str = "coins") -> Dict[str, Any]:
    return play_slot(user_id, "slot_diamond", bet, currency)


# ---------------------------------------------------------------------------
# Wheel of Fortune — single-call weighted spin (provably fair)
# ---------------------------------------------------------------------------

def _wheel_config() -> Dict[str, Any]:
    cfg = _load_config()
    game = (cfg.get("games") or {}).get("wheel") if isinstance(cfg.get("games"), dict) else {}
    game = game if isinstance(game, dict) else {}
    tables = game.get("risk_tables") if isinstance(game.get("risk_tables"), dict) else {}
    clean: Dict[str, List[Dict[str, float]]] = {}
    for risk, segs in tables.items():
        if isinstance(segs, list):
            clean[str(risk).lower()] = [
                {"multiplier": float(s.get("multiplier", 0)), "weight": float(s.get("weight", 1))}
                for s in segs if isinstance(s, dict)
            ]
    return {
        "label": game.get("label") or "Wheel of Fortune",
        "icon": game.get("icon") or "🎡",
        "rtp_estimate": float(game.get("rtp_estimate") or 98.0),
        "risk_tables": clean,
    }


def play_wheel(user_id: str, bet: float, risk: str = "medium", currency: str = "coins") -> Dict[str, Any]:
    from backend.services import casino_rng
    from backend.services.engines import wheel as wheel_engine

    currency = _normalize_currency(currency)
    conf = _wheel_config()
    risk = (risk or "medium").strip().lower()
    segments = conf["risk_tables"].get(risk)
    if not segments:
        return {"success": False, "error": f"risk must be one of {sorted(conf['risk_tables'].keys())}"}

    err = _validate_bet(user_id, bet, currency)
    if err:
        return {"success": False, "error": err}
    amount = _parse_bet_amount(bet, currency) or 0

    proof = casino_rng.draw(user_id)
    res = wheel_engine.spin(proof["float"], segments)
    multiplier = float(res["multiplier"])
    payout = _round_payout(amount * multiplier, currency)
    if payout > amount:
        outcome = "win"
    elif payout == amount:
        outcome = "draw"
    else:
        outcome = "loss"

    result = _finalize_bet(
        user_id,
        "wheel",
        amount,
        outcome,
        payout,
        {
            "risk": risk,
            "index": res["index"],
            "multiplier": multiplier,
            "fairness": {
                "server_seed_hash": proof["server_seed_hash"],
                "client_seed": proof["client_seed"],
                "nonce": proof["nonce"],
            },
        },
        currency=currency,
    )
    try:
        from backend.services import casino_wheel_raid_service
        raid = casino_wheel_raid_service.record_wheel_spin(user_id, currency)
        if raid:
            result["wheel_raid"] = raid
        status = casino_wheel_raid_service.get_status()
        result["wheel_raid_progress"] = {
            "spin_count": status.get("spin_count"),
            "spin_threshold": status.get("spin_threshold"),
            "progress_pct": status.get("progress_pct"),
        }
    except Exception:
        pass
    return result


# ---------------------------------------------------------------------------
# Mines — stateful reveal / cash-out (provably-fair board)
# ---------------------------------------------------------------------------

def _mines_config() -> Dict[str, Any]:
    cfg = _load_config()
    game = (cfg.get("games") or {}).get("mines") if isinstance(cfg.get("games"), dict) else {}
    game = game if isinstance(game, dict) else {}
    return {
        "label": game.get("label") or "Mines",
        "icon": game.get("icon") or "💣",
        "tiles": int(game.get("tiles") or 25),
        "default_mines": int(game.get("default_mines") or 3),
        "min_mines": int(game.get("min_mines") or 1),
        "max_mines": int(game.get("max_mines") or 24),
        "house_edge": float(game.get("house_edge") if game.get("house_edge") is not None else 0.01),
        "max_round_seconds": float(game.get("max_round_seconds") or 7200),
        "rtp_estimate": float(game.get("rtp_estimate") or 99.0),
    }


def _mines_rounds_path() -> str:
    log_dir = _log_dir()
    os.makedirs(log_dir, exist_ok=True)
    return os.path.join(log_dir, "casino_mines_rounds.json")


def _load_mines_rounds() -> Dict[str, Any]:
    path = _mines_rounds_path()
    if not os.path.isfile(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_mines_rounds(data: Dict[str, Any]) -> None:
    try:
        with open(_mines_rounds_path(), "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except OSError:
        pass


def _mines_elapsed_seconds(round_state: Dict[str, Any]) -> float:
    try:
        started = datetime.fromisoformat(round_state.get("started_at"))
    except Exception:
        return 0.0
    return max(0.0, (_utcnow() - started).total_seconds())


def _settle_mines_round(round_state: Dict[str, Any], payout: float, outcome: str) -> Dict[str, Any]:
    """Credit payout for a pre-staked mines round and write a correct ledger row."""
    user_id = round_state["user_id"]
    currency = _normalize_currency(round_state.get("currency"))
    bet = _parse_bet_amount(round_state.get("bet"), currency) or 0
    payout = _round_payout(payout, currency)
    net = _round_payout(payout - bet, currency)
    if payout > 0:
        _apply_balance_delta(user_id, payout, currency, "mines", {"phase": "payout"})
    revealed = round_state.get("revealed") or []
    details = {
        "tiles": round_state.get("tiles"),
        "mines": round_state.get("mines"),
        "mine_positions": round_state.get("mine_positions"),
        "revealed": revealed,
        "revealed_count": len(revealed),
        "multiplier": round_state.get("cashout_multiplier"),
        "fairness": round_state.get("fairness"),
    }
    row = {
        "bet_id": round_state.get("round_id") or str(uuid.uuid4()),
        "user_id": user_id,
        "game": "mines",
        "bet": bet,
        "currency": currency,
        "outcome": outcome,
        "payout": payout,
        "net": net,
        "details": details,
        "created_at": _iso(),
        "exclude_leaderboard": False,
        "parent_bet_id": None,
        "double_step": 0,
    }
    jackpot_award = _append_ledger(row)
    result = {
        "success": True,
        "bet_id": row["bet_id"],
        "round_id": round_state.get("round_id"),
        "game": "mines",
        "bet": bet,
        "currency": currency,
        "outcome": outcome,
        "payout": payout,
        "net": net,
        "multiplier": round_state.get("cashout_multiplier"),
        "mine_positions": round_state.get("mine_positions"),
        "revealed": revealed,
        "balance": _user_balance(user_id, currency),
        "coins_balance": _user_coins(user_id),
        "mn2_balance": _user_mn2_balance(user_id),
        "fiat_balance": _user_fiat_balance(user_id),
        "details": details,
    }
    if jackpot_award:
        result["jackpot"] = jackpot_award
    return result


def _expire_stale_mines_rounds() -> None:
    rounds = _load_mines_rounds()
    conf = _mines_config()
    grace = conf["max_round_seconds"]
    changed = False
    for rid in list(rounds.keys()):
        state = rounds.get(rid)
        if not isinstance(state, dict) or state.get("settled"):
            rounds.pop(rid, None)
            changed = True
            continue
        if _mines_elapsed_seconds(state) > grace:
            state["cashout_multiplier"] = 0.0
            _settle_mines_round(state, payout=0.0, outcome="loss")
            rounds.pop(rid, None)
            changed = True
    if changed:
        _save_mines_rounds(rounds)


def start_mines_round(
    user_id: str,
    bet: float,
    mines: int = 3,
    currency: str = "coins",
) -> Dict[str, Any]:
    from backend.services import casino_rng
    from backend.services.engines import mines as mines_engine

    currency = _normalize_currency(currency)
    conf = _mines_config()
    _expire_stale_mines_rounds()

    try:
        mine_count = int(mines)
    except (TypeError, ValueError):
        mine_count = conf["default_mines"]
    if mine_count < conf["min_mines"] or mine_count > conf["max_mines"]:
        return {"success": False, "error": f"mines must be between {conf['min_mines']} and {conf['max_mines']}"}

    rounds = _load_mines_rounds()
    for rid, state in rounds.items():
        if isinstance(state, dict) and state.get("user_id") == user_id and not state.get("settled"):
            return {
                "success": False,
                "error": "Finish your active mines round first",
                "code": "MINES_ROUND_ACTIVE",
                "round_id": rid,
            }

    err = _validate_bet(user_id, bet, currency)
    if err:
        return {"success": False, "error": err}
    amount = _parse_bet_amount(bet, currency) or 0

    proof = casino_rng.draw(user_id)
    positions = mines_engine.mine_positions(proof["float"], conf["tiles"], mine_count)

    _apply_balance_delta(user_id, -amount, currency, "mines", {"phase": "stake"})

    round_id = str(uuid.uuid4())
    round_state = {
        "round_id": round_id,
        "user_id": user_id,
        "bet": amount,
        "currency": currency,
        "tiles": conf["tiles"],
        "mines": mine_count,
        "house_edge": conf["house_edge"],
        "mine_positions": positions,
        "revealed": [],
        "cashout_multiplier": 1.0,
        "settled": False,
        "started_at": _iso(),
        "fairness": {
            "server_seed_hash": proof["server_seed_hash"],
            "client_seed": proof["client_seed"],
            "nonce": proof["nonce"],
        },
    }
    rounds[round_id] = round_state
    _save_mines_rounds(rounds)

    next_mult = mines_engine.multiplier(conf["tiles"], mine_count, 1, conf["house_edge"])
    return {
        "success": True,
        "round_id": round_id,
        "bet": amount,
        "currency": currency,
        "tiles": conf["tiles"],
        "mines": mine_count,
        "safe_tiles": mines_engine.safe_tiles(conf["tiles"], mine_count),
        "multiplier": 1.0,
        "next_multiplier": next_mult,
        "fairness": round_state["fairness"],
        "balance": _user_balance(user_id, currency),
        "coins_balance": _user_coins(user_id),
        "mn2_balance": _user_mn2_balance(user_id),
        "fiat_balance": _user_fiat_balance(user_id),
    }


def reveal_mines_tile(user_id: str, round_id: str, tile: int) -> Dict[str, Any]:
    from backend.services.engines import mines as mines_engine

    rounds = _load_mines_rounds()
    state = rounds.get(round_id)
    if not isinstance(state, dict):
        return {"success": False, "error": "Round not found", "code": "MINES_ROUND_NOT_FOUND"}
    if state.get("user_id") != user_id:
        return {"success": False, "error": "Round does not belong to this user"}
    if state.get("settled"):
        return {"success": False, "error": "Round already settled", "code": "MINES_ALREADY_SETTLED"}

    try:
        idx = int(tile)
    except (TypeError, ValueError):
        return {"success": False, "error": "tile must be an integer"}
    tiles = int(state.get("tiles") or 25)
    if idx < 0 or idx >= tiles:
        return {"success": False, "error": f"tile must be between 0 and {tiles - 1}"}
    revealed = state.get("revealed") or []
    if idx in revealed:
        return {"success": False, "error": "Tile already revealed"}

    mine_count = int(state.get("mines") or 3)
    house_edge = float(state.get("house_edge") or 0.01)
    positions = state.get("mine_positions") or []

    if idx in positions:
        state["settled"] = True
        state["cashout_multiplier"] = 0.0
        result = _settle_mines_round(state, payout=0.0, outcome="loss")
        rounds.pop(round_id, None)
        _save_mines_rounds(rounds)
        result["hit_mine"] = True
        result["tile"] = idx
        return result

    revealed.append(idx)
    state["revealed"] = revealed
    k = len(revealed)
    current_mult = mines_engine.multiplier(tiles, mine_count, k, house_edge)
    state["cashout_multiplier"] = current_mult
    safe_total = mines_engine.safe_tiles(tiles, mine_count)

    if k >= safe_total:
        # All safe tiles cleared — auto cash out at the maximum multiplier.
        state["settled"] = True
        bet_currency = _normalize_currency(state.get("currency"))
        bet_amount = _parse_bet_amount(state.get("bet"), bet_currency) or 0
        payout = bet_amount * current_mult
        result = _settle_mines_round(state, payout=payout, outcome="win")
        rounds.pop(round_id, None)
        _save_mines_rounds(rounds)
        result["hit_mine"] = False
        result["tile"] = idx
        result["cleared"] = True
        return result

    _save_mines_rounds(rounds)
    next_mult = mines_engine.multiplier(tiles, mine_count, k + 1, house_edge)
    bet_currency = _normalize_currency(state.get("currency"))
    bet_amount = _parse_bet_amount(state.get("bet"), bet_currency) or 0
    return {
        "success": True,
        "hit_mine": False,
        "round_id": round_id,
        "tile": idx,
        "revealed": revealed,
        "revealed_count": k,
        "safe_tiles": safe_total,
        "multiplier": current_mult,
        "next_multiplier": next_mult,
        "potential_payout": _round_payout(bet_amount * current_mult, bet_currency),
        "can_cashout": True,
        "currency": bet_currency,
    }


def cashout_mines_round(user_id: str, round_id: str) -> Dict[str, Any]:
    from backend.services.engines import mines as mines_engine

    rounds = _load_mines_rounds()
    state = rounds.get(round_id)
    if not isinstance(state, dict):
        return {"success": False, "error": "Round not found", "code": "MINES_ROUND_NOT_FOUND"}
    if state.get("user_id") != user_id:
        return {"success": False, "error": "Round does not belong to this user"}
    if state.get("settled"):
        return {"success": False, "error": "Round already settled", "code": "MINES_ALREADY_SETTLED"}

    tiles = int(state.get("tiles") or 25)
    mine_count = int(state.get("mines") or 3)
    house_edge = float(state.get("house_edge") or 0.01)
    k = len(state.get("revealed") or [])
    mult = mines_engine.multiplier(tiles, mine_count, k, house_edge)
    state["cashout_multiplier"] = mult
    state["settled"] = True

    bet_currency = _normalize_currency(state.get("currency"))
    bet_amount = _parse_bet_amount(state.get("bet"), bet_currency) or 0
    payout = bet_amount * mult
    outcome = "win" if payout > bet_amount else "draw"
    result = _settle_mines_round(state, payout=payout, outcome=outcome)
    rounds.pop(round_id, None)
    _save_mines_rounds(rounds)
    result["hit_mine"] = False
    result["cashed_out"] = True
    return result


def _slot_art_theme_key(slot_id: str) -> str:
    sid = str(slot_id or "")
    return sid[:-3] if sid.endswith("_v2") else sid


def _slot_art_pack(
    slot_id: str,
    symbols: Optional[List[Any]] = None,
    symbol_display: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Public URLs for cabinet background + per-symbol tiles."""
    theme = _slot_art_theme_key(slot_id)
    base = f"/static/img/casino/slots/{theme}"

    def _safe(sym: str) -> str:
        return re.sub(r"[^a-zA-Z0-9_-]+", "_", str(sym)).strip("_") or "sym"

    sym_set = set()
    for s in symbols or []:
        sym_set.add(str(s))
    for s in (symbol_display or {}).keys():
        sym_set.add(str(s))
    for s in ("wild", "scatter", "mystery", "cash", "hold", "2x", "3x", "5x", "10x", "?"):
        sym_set.add(s)
    return {
        "theme": theme,
        "bg": f"{base}/bg.svg",
        "symbols_dir": f"{base}/symbols",
        "symbols": {s: f"{base}/symbols/{_safe(s)}.svg" for s in sorted(sym_set)},
    }


def _base_slot_catalog(*, lite: bool = False) -> List[Dict[str, Any]]:
    """Slot metadata from raw config (feature flags) without seasonal merge."""
    cfg = _load_config()
    games = cfg.get("games") if isinstance(cfg.get("games"), dict) else {}
    slots: List[Dict[str, Any]] = []
    for key, game in sorted(games.items()):
        if not str(key).startswith("slot_") or not isinstance(game, dict):
            continue
        symbols = list(game.get("symbols") or [])
        symbol_display = game.get("symbol_display") if isinstance(game.get("symbol_display"), dict) else {}
        art = _slot_art_pack(key, symbols=symbols, symbol_display=symbol_display)
        if lite:
            # Lobby cards only need a bg URL — drop the per-symbol map.
            art = {"theme": art.get("theme"), "bg": art.get("bg"), "symbols_dir": art.get("symbols_dir")}
        row: Dict[str, Any] = {
            "id": key,
            "label": game.get("label") or key,
            "icon": game.get("icon") or "🎰",
            "volatility": game.get("volatility") or "medium",
            "rtp_estimate": game.get("rtp_estimate"),
            "reels": int(game.get("reels") or 3),
            "rows": int(game.get("rows") or 1),
            "has_wild": bool(game.get("wild_symbols")),
            "has_scatter": bool(game.get("scatter_symbol")),
            "has_free_spins": bool(game.get("has_free_spins") or game.get("free_spins")),
            "has_bonus_game": bool(
                (game.get("bonus_game") or {}).get("enabled")
                if isinstance(game.get("bonus_game"), dict)
                else False
            ),
            "has_mult": bool(game.get("mult_symbols")) or any(
                str(s).endswith("x") or str(s).startswith("mult_")
                for strip in (game.get("strips") or [])
                for s in (strip if isinstance(strip, list) else [])
            ),
            "has_hold_spin": bool((game.get("hold_spin") or {}).get("enabled")) if isinstance(game.get("hold_spin"), dict) else False,
            "has_cascades": bool((game.get("cascades") or {}).get("enabled")) if isinstance(game.get("cascades"), dict) else False,
            "has_expanding_wilds": bool((game.get("expanding_wilds") or {}).get("enabled")) if isinstance(game.get("expanding_wilds"), dict) else False,
            "has_mystery": bool((game.get("mystery") or {}).get("enabled")) if isinstance(game.get("mystery"), dict) else False,
            "has_buy_bonus": bool((game.get("buy_bonus") or {}).get("enabled")) if isinstance(game.get("buy_bonus"), dict) else False,
            "has_collect_meter": bool((game.get("collect_meter") or {}).get("enabled")) if isinstance(game.get("collect_meter"), dict) else False,
            "has_jackpot_ladder": bool((game.get("jackpot_ladder") or {}).get("enabled")) if isinstance(game.get("jackpot_ladder"), dict) else False,
            "has_clip_replay": bool((game.get("clip_replay") or {}).get("enabled", True)) if isinstance(game.get("clip_replay"), dict) else True,
            "has_duel_race": bool((game.get("duel_race") or {}).get("enabled")) if isinstance(game.get("duel_race"), dict) else False,
            "buy_bonus_cost_mult": float((game.get("buy_bonus") or {}).get("cost_mult") or 50) if isinstance(game.get("buy_bonus"), dict) else None,
            "scatter_symbol": game.get("scatter_symbol"),
            "jackpot_symbol": game.get("jackpot_symbol"),
            "jackpot_multiplier": game.get("jackpot_multiplier"),
            "theme_color": game.get("theme_color"),
            "accent": game.get("accent"),
            "glow_color": game.get("glow_color"),
            "version": game.get("version") or ("2" if str(key).endswith("_v2") else "1"),
            "math_id": game.get("math_id"),
            "math_mode": game.get("math_mode"),
            "platform": game.get("platform") or ("v2" if str(key).endswith("_v2") else "v1"),
            "payline_count": len(game.get("paylines") or []) if isinstance(game.get("paylines"), list) else 1,
            "art_pack": art,
        }
        if not lite:
            row["symbol_display"] = symbol_display
            row["strips"] = game.get("strips") if isinstance(game.get("strips"), list) else None
            row["art_pack"] = _slot_art_pack(key, symbols=symbols, symbol_display=symbol_display)
        slots.append(row)
    return slots


def list_slot_machines(*, lite: bool = True) -> Dict[str, Any]:
    """Public metadata for all configured slot machines (merges seasonal overlays)."""
    slots = _base_slot_catalog(lite=lite)
    seasonal = get_seasonal_slots()
    seasonal_map = {
        s["id"]: s for s in (seasonal.get("slots") or []) if isinstance(s, dict) and s.get("id")
    }
    for row in slots:
        overlay = seasonal_map.get(row["id"])
        if not overlay:
            continue
        row["label"] = overlay.get("label") or row["label"]
        row["icon"] = overlay.get("icon") or row["icon"]
        row["theme_color"] = overlay.get("theme_color") or row["theme_color"]
        row["accent"] = overlay.get("accent") or row["accent"]
        row["glow_color"] = overlay.get("glow_color") or row["glow_color"]
        if overlay.get("skin_pack"):
            row["skin_pack"] = overlay.get("skin_pack")
        row["seasonal"] = True
        row["seasonal_window"] = overlay.get("seasonal_window")
        row["seasonal_label"] = overlay.get("seasonal_label")
    return {"success": True, "slots": slots, "count": len(slots), "lite": bool(lite)}


def get_slot_machine(slot_id: str) -> Dict[str, Any]:
    """Full cabinet payload for one machine (strips + symbol art)."""
    sid = (slot_id or "").strip()
    if sid and not sid.startswith("slot_"):
        sid = "slot_" + sid
    rows = list_slot_machines(lite=False).get("slots") or []
    for row in rows:
        if row.get("id") == sid:
            return {"success": True, "slot": row}
    return {"success": False, "error": f"Unknown slot: {sid}"}


def get_slot_highscores(limit: int = 12, days: int = 7, currency: str = "coins") -> Dict[str, Any]:
    """Top slot wins for the lobby highscore board."""
    currency = _normalize_currency(currency)
    safe_limit = max(1, min(int(limit or 12), 40))
    safe_days = max(1, min(int(days or 7), 30))
    rows: List[Dict[str, Any]] = []
    try:
        from backend.services import casino_ledger

        raw = casino_ledger.top_big_wins(days=safe_days, limit=80, currency=currency)
        for row in raw or []:
            game = str(row.get("game") or "")
            if not game.startswith("slot_"):
                continue
            rows.append({
                "user_id": row.get("user_id"),
                "game": game,
                "bet": row.get("bet"),
                "payout": row.get("payout"),
                "net": row.get("net"),
                "multiplier": row.get("multiplier"),
                "created_at": row.get("created_at"),
                "currency": row.get("currency") or currency,
            })
            if len(rows) >= safe_limit:
                break
    except Exception:
        rows = []

    # Attach labels/icons from catalog when available.
    labels = {s["id"]: s for s in (_base_slot_catalog(lite=True) or [])}
    for row in rows:
        meta = labels.get(str(row.get("game") or "")) or {}
        row["label"] = meta.get("label") or row.get("game")
        row["icon"] = meta.get("icon") or "🎰"
    return {
        "success": True,
        "period_days": safe_days,
        "currency": currency,
        "highscores": rows,
        "count": len(rows),
    }


# ---------------------------------------------------------------------------
# Keno — single-call (provably-fair draw, hypergeometric pay table)
# ---------------------------------------------------------------------------

def _keno_config() -> Dict[str, Any]:
    cfg = _load_config()
    game = (cfg.get("games") or {}).get("keno") if isinstance(cfg.get("games"), dict) else {}
    game = game if isinstance(game, dict) else {}
    return {
        "label": game.get("label") or "Keno",
        "icon": game.get("icon") or "🔢",
        "pool": int(game.get("pool") or 40),
        "draw": int(game.get("draw") or 10),
        "max_spots": int(game.get("max_spots") or 6),
        "rtp_estimate": float(game.get("rtp_estimate") or 94.0),
        "pay_table": game.get("pay_table") if isinstance(game.get("pay_table"), dict) else {},
    }


def play_keno(user_id: str, bet: float, spots: List[int], currency: str = "coins") -> Dict[str, Any]:
    from backend.services import casino_rng
    from backend.services.engines import keno as keno_engine

    currency = _normalize_currency(currency)
    conf = _keno_config()

    if not isinstance(spots, (list, tuple)):
        return {"success": False, "error": "spots must be a list of numbers"}
    try:
        picks = sorted({int(s) for s in spots})
    except (TypeError, ValueError):
        return {"success": False, "error": "spots must be integers"}
    if not picks:
        return {"success": False, "error": "Pick at least one number"}
    if len(picks) > conf["max_spots"]:
        return {"success": False, "error": f"Pick at most {conf['max_spots']} numbers"}
    if picks[0] < 1 or picks[-1] > conf["pool"]:
        return {"success": False, "error": f"Numbers must be between 1 and {conf['pool']}"}

    err = _validate_bet(user_id, bet, currency)
    if err:
        return {"success": False, "error": err}
    amount = _parse_bet_amount(bet, currency) or 0

    proof = casino_rng.draw(user_id)
    drawn = keno_engine.draw_numbers(proof["float"], conf["pool"], conf["draw"])
    hits = keno_engine.count_hits(picks, drawn)
    multiplier = keno_engine.payout_multiplier(len(picks), hits, conf["pay_table"])
    payout = _round_payout(amount * multiplier, currency)
    if payout > amount:
        outcome = "win"
    elif payout == amount:
        outcome = "draw"
    else:
        outcome = "loss"

    return _finalize_bet(
        user_id,
        "keno",
        amount,
        outcome,
        payout,
        {
            "spots": picks,
            "drawn": drawn,
            "hits": hits,
            "multiplier": multiplier,
            "fairness": {
                "server_seed_hash": proof["server_seed_hash"],
                "client_seed": proof["client_seed"],
                "nonce": proof["nonce"],
            },
        },
        currency=currency,
    )


# ---------------------------------------------------------------------------
# Roulette — single-call (European single-zero, provably-fair pocket)
# ---------------------------------------------------------------------------

def _roulette_config() -> Dict[str, Any]:
    cfg = _load_config()
    game = (cfg.get("games") or {}).get("roulette") if isinstance(cfg.get("games"), dict) else {}
    game = game if isinstance(game, dict) else {}
    side = cfg.get("roulette_side_bets") if isinstance(cfg.get("roulette_side_bets"), dict) else {}
    return {
        "label": game.get("label") or "Roulette",
        "icon": game.get("icon") or "🎯",
        "pockets": int(game.get("pockets") or 37),
        "rtp_estimate": float(game.get("rtp_estimate") or 97.3),
        "side_bets": {
            "enabled": bool(side.get("enabled", True)),
            "hot_numbers": [int(x) for x in (side.get("hot_numbers") or [7, 17, 23])],
            "cold_numbers": [int(x) for x in (side.get("cold_numbers") or [0, 13, 26])],
            "hot_payout": float(side.get("hot_payout") or 8.0),
            "cold_payout": float(side.get("cold_payout") or 8.0),
            "max_fraction_of_main": float(side.get("max_fraction_of_main") or 0.5),
        },
    }


def play_roulette(
    user_id: str,
    bet: float,
    bet_type: str,
    selection: Any = None,
    currency: str = "coins",
    *,
    side_bet: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    from backend.services import casino_rng
    from backend.services.engines import roulette as roulette_engine

    currency = _normalize_currency(currency)
    conf = _roulette_config()
    bt = (bet_type or "").strip().lower()
    valid = ("straight",) + roulette_engine.OUTSIDE_BETS
    if bt not in valid:
        return {"success": False, "error": f"bet_type must be one of {sorted(valid)}"}

    sel: Optional[int] = None
    if bt == "straight":
        try:
            sel = int(selection)
        except (TypeError, ValueError):
            return {"success": False, "error": "straight bet needs a number 0–36"}
        if sel < 0 or sel > conf["pockets"] - 1:
            return {"success": False, "error": f"number must be between 0 and {conf['pockets'] - 1}"}
    elif bt in ("dozen", "column"):
        try:
            sel = int(selection)
        except (TypeError, ValueError):
            return {"success": False, "error": f"{bt} bet needs a selection of 1, 2 or 3"}
        if sel not in (1, 2, 3):
            return {"success": False, "error": f"{bt} selection must be 1, 2 or 3"}

    err = _validate_bet(user_id, bet, currency)
    if err:
        return {"success": False, "error": err}
    amount = _parse_bet_amount(bet, currency) or 0

    side_amount = 0.0
    side_type = None
    side_conf = conf["side_bets"]
    if isinstance(side_bet, dict) and side_conf.get("enabled"):
        side_type = (side_bet.get("type") or side_bet.get("side_bet_type") or "").strip().lower()
        if side_type in ("hot", "cold"):
            try:
                side_amount = float(side_bet.get("amount") or 0)
            except (TypeError, ValueError):
                side_amount = 0.0
            side_amount = _parse_bet_amount(side_amount, currency) or 0
            max_side = amount * float(side_conf.get("max_fraction_of_main") or 0.5)
            if side_amount > max_side:
                return {"success": False, "error": "Side bet exceeds max fraction of main bet"}
            if side_amount > 0:
                err_side = _validate_bet(user_id, side_amount, currency)
                if err_side:
                    return {"success": False, "error": err_side}

    proof = casino_rng.draw(user_id)
    pocket = roulette_engine.spin(proof["float"], conf["pockets"])
    multiplier = roulette_engine.evaluate(pocket, bt, sel)
    payout = _round_payout(amount * multiplier, currency)
    side_payout = 0.0
    if side_type and side_amount > 0:
        hot = side_conf["hot_numbers"]
        cold = side_conf["cold_numbers"]
        side_mult = roulette_engine.evaluate_side_bet(pocket, side_type, hot, cold)
        if side_type == "hot":
            side_mult = side_conf["hot_payout"] if pocket in hot else 0.0
        elif side_type == "cold":
            side_mult = side_conf["cold_payout"] if pocket in cold else 0.0
        side_payout = _round_payout(side_amount * side_mult, currency)
    total_payout = _round_payout(payout + side_payout, currency)
    total_bet = amount + side_amount
    outcome = "win" if total_payout > total_bet else ("draw" if total_payout == total_bet else "loss")

    if total_bet > 0:
        _apply_balance_delta(user_id, -total_bet, currency, "roulette", {"phase": "stake", "main": amount, "side": side_amount})

    return _finalize_bet(
        user_id,
        "roulette",
        total_bet,
        outcome,
        total_payout,
        {
            "pocket": pocket,
            "color": roulette_engine.color(pocket),
            "bet_type": bt,
            "selection": sel,
            "multiplier": multiplier,
            "main_bet": amount,
            "main_payout": payout,
            "side_bet": {"type": side_type, "amount": side_amount, "payout": side_payout} if side_type else None,
            "fairness": {
                "server_seed_hash": proof["server_seed_hash"],
                "client_seed": proof["client_seed"],
                "nonce": proof["nonce"],
            },
        },
        currency=currency,
        skip_stake=True,
    )


# ---------------------------------------------------------------------------
# Hi-Lo — stateful guess / cash-out (provably-fair card stream)
# ---------------------------------------------------------------------------

def _hilo_config() -> Dict[str, Any]:
    cfg = _load_config()
    game = (cfg.get("games") or {}).get("hilo") if isinstance(cfg.get("games"), dict) else {}
    game = game if isinstance(game, dict) else {}
    return {
        "label": game.get("label") or "Hi-Lo",
        "icon": game.get("icon") or "🃏",
        "ranks": int(game.get("ranks") or 13),
        "house_edge": float(game.get("house_edge") if game.get("house_edge") is not None else 0.02),
        "max_round_seconds": float(game.get("max_round_seconds") or 7200),
        "rtp_estimate": float(game.get("rtp_estimate") or 98.0),
    }


def _hilo_rounds_path() -> str:
    log_dir = _log_dir()
    os.makedirs(log_dir, exist_ok=True)
    return os.path.join(log_dir, "casino_hilo_rounds.json")


def _load_hilo_rounds() -> Dict[str, Any]:
    path = _hilo_rounds_path()
    if not os.path.isfile(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_hilo_rounds(data: Dict[str, Any]) -> None:
    try:
        with open(_hilo_rounds_path(), "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except OSError:
        pass


def _hilo_elapsed_seconds(round_state: Dict[str, Any]) -> float:
    try:
        started = datetime.fromisoformat(round_state.get("started_at"))
    except Exception:
        return 0.0
    return max(0.0, (_utcnow() - started).total_seconds())


def _hilo_step_multipliers(card: int, conf: Dict[str, Any]) -> Dict[str, float]:
    from backend.services.engines import hilo as hilo_engine

    ranks = conf["ranks"]
    edge = conf["house_edge"]
    return {
        "higher": hilo_engine.step_multiplier(card, "higher", edge, ranks),
        "lower": hilo_engine.step_multiplier(card, "lower", edge, ranks),
    }


def _settle_hilo_round(round_state: Dict[str, Any], payout: float, outcome: str) -> Dict[str, Any]:
    user_id = round_state["user_id"]
    currency = _normalize_currency(round_state.get("currency"))
    bet = _parse_bet_amount(round_state.get("bet"), currency) or 0
    payout = _round_payout(payout, currency)
    net = _round_payout(payout - bet, currency)
    if payout > 0:
        _apply_balance_delta(user_id, payout, currency, "hilo", {"phase": "payout"})
    details = {
        "cards": round_state.get("cards"),
        "steps": round_state.get("steps"),
        "multiplier": round_state.get("multiplier"),
        "fairness": round_state.get("fairness"),
    }
    row = {
        "bet_id": round_state.get("round_id") or str(uuid.uuid4()),
        "user_id": user_id,
        "game": "hilo",
        "bet": bet,
        "currency": currency,
        "outcome": outcome,
        "payout": payout,
        "net": net,
        "details": details,
        "created_at": _iso(),
        "exclude_leaderboard": False,
        "parent_bet_id": None,
        "double_step": 0,
    }
    jackpot_award = _append_ledger(row)
    result = {
        "success": True,
        "bet_id": row["bet_id"],
        "round_id": round_state.get("round_id"),
        "game": "hilo",
        "bet": bet,
        "currency": currency,
        "outcome": outcome,
        "payout": payout,
        "net": net,
        "multiplier": round_state.get("multiplier"),
        "cards": round_state.get("cards"),
        "balance": _user_balance(user_id, currency),
        "coins_balance": _user_coins(user_id),
        "mn2_balance": _user_mn2_balance(user_id),
        "fiat_balance": _user_fiat_balance(user_id),
        "details": details,
    }
    if jackpot_award:
        result["jackpot"] = jackpot_award
    return result


def _expire_stale_hilo_rounds() -> None:
    rounds = _load_hilo_rounds()
    conf = _hilo_config()
    grace = conf["max_round_seconds"]
    changed = False
    for rid in list(rounds.keys()):
        state = rounds.get(rid)
        if not isinstance(state, dict) or state.get("settled"):
            rounds.pop(rid, None)
            changed = True
            continue
        if _hilo_elapsed_seconds(state) > grace:
            state["settled"] = True
            _settle_hilo_round(state, payout=0.0, outcome="loss")
            rounds.pop(rid, None)
            changed = True
    if changed:
        _save_hilo_rounds(rounds)


def start_hilo_round(user_id: str, bet: float, currency: str = "coins") -> Dict[str, Any]:
    from backend.services import casino_rng
    from backend.services.engines import hilo as hilo_engine

    currency = _normalize_currency(currency)
    conf = _hilo_config()
    _expire_stale_hilo_rounds()

    rounds = _load_hilo_rounds()
    for rid, state in rounds.items():
        if isinstance(state, dict) and state.get("user_id") == user_id and not state.get("settled"):
            return {
                "success": False,
                "error": "Finish your active Hi-Lo round first",
                "code": "HILO_ROUND_ACTIVE",
                "round_id": rid,
            }

    err = _validate_bet(user_id, bet, currency)
    if err:
        return {"success": False, "error": err}
    amount = _parse_bet_amount(bet, currency) or 0

    proof = casino_rng.draw(user_id)
    first_card = hilo_engine.card_from_float(proof["float"], conf["ranks"])

    _apply_balance_delta(user_id, -amount, currency, "hilo", {"phase": "stake"})

    round_id = str(uuid.uuid4())
    round_state = {
        "round_id": round_id,
        "user_id": user_id,
        "bet": amount,
        "currency": currency,
        "ranks": conf["ranks"],
        "house_edge": conf["house_edge"],
        "current_card": first_card,
        "cards": [first_card],
        "steps": [],
        "multiplier": 1.0,
        "settled": False,
        "started_at": _iso(),
        "fairness": {
            "server_seed_hash": proof["server_seed_hash"],
            "client_seed": proof["client_seed"],
            "nonce": proof["nonce"],
        },
    }
    rounds[round_id] = round_state
    _save_hilo_rounds(rounds)

    return {
        "success": True,
        "round_id": round_id,
        "bet": amount,
        "currency": currency,
        "card": first_card,
        "ranks": conf["ranks"],
        "multiplier": 1.0,
        "next_multipliers": _hilo_step_multipliers(first_card, conf),
        "fairness": round_state["fairness"],
        "balance": _user_balance(user_id, currency),
        "coins_balance": _user_coins(user_id),
        "mn2_balance": _user_mn2_balance(user_id),
        "fiat_balance": _user_fiat_balance(user_id),
    }


def hilo_guess(user_id: str, round_id: str, direction: str) -> Dict[str, Any]:
    from backend.services import casino_rng
    from backend.services.engines import hilo as hilo_engine

    direction = (direction or "").strip().lower()
    if direction not in ("higher", "lower"):
        return {"success": False, "error": "direction must be 'higher' or 'lower'"}

    rounds = _load_hilo_rounds()
    state = rounds.get(round_id)
    if not isinstance(state, dict):
        return {"success": False, "error": "Round not found", "code": "HILO_ROUND_NOT_FOUND"}
    if state.get("user_id") != user_id:
        return {"success": False, "error": "Round does not belong to this user"}
    if state.get("settled"):
        return {"success": False, "error": "Round already settled", "code": "HILO_ALREADY_SETTLED"}

    conf = _hilo_config()
    ranks = int(state.get("ranks") or conf["ranks"])
    edge = float(state.get("house_edge") or conf["house_edge"])
    current = int(state.get("current_card"))

    proof = casino_rng.draw(user_id)
    next_card = hilo_engine.card_from_float(proof["float"], ranks)
    state.setdefault("cards", []).append(next_card)
    state.setdefault("steps", []).append({"direction": direction, "from": current, "to": next_card})

    if not hilo_engine.wins(current, next_card, direction):
        state["settled"] = True
        state["multiplier"] = 0.0
        result = _settle_hilo_round(state, payout=0.0, outcome="loss")
        rounds.pop(round_id, None)
        _save_hilo_rounds(rounds)
        result["busted"] = True
        result["card"] = next_card
        return result

    step_mult = hilo_engine.step_multiplier(current, direction, edge, ranks)
    new_mult = round(float(state.get("multiplier") or 1.0) * step_mult, 6)
    state["multiplier"] = new_mult
    state["current_card"] = next_card
    _save_hilo_rounds(rounds)

    bet_currency = _normalize_currency(state.get("currency"))
    bet_amount = _parse_bet_amount(state.get("bet"), bet_currency) or 0
    return {
        "success": True,
        "busted": False,
        "round_id": round_id,
        "card": next_card,
        "previous_card": current,
        "direction": direction,
        "step_multiplier": step_mult,
        "multiplier": new_mult,
        "next_multipliers": _hilo_step_multipliers(next_card, conf),
        "potential_payout": _round_payout(bet_amount * new_mult, bet_currency),
        "can_cashout": True,
        "currency": bet_currency,
    }


def hilo_cashout(user_id: str, round_id: str) -> Dict[str, Any]:
    rounds = _load_hilo_rounds()
    state = rounds.get(round_id)
    if not isinstance(state, dict):
        return {"success": False, "error": "Round not found", "code": "HILO_ROUND_NOT_FOUND"}
    if state.get("user_id") != user_id:
        return {"success": False, "error": "Round does not belong to this user"}
    if state.get("settled"):
        return {"success": False, "error": "Round already settled", "code": "HILO_ALREADY_SETTLED"}

    bet_currency = _normalize_currency(state.get("currency"))
    bet_amount = _parse_bet_amount(state.get("bet"), bet_currency) or 0
    mult = float(state.get("multiplier") or 1.0)
    state["settled"] = True
    payout = bet_amount * mult
    outcome = "win" if payout > bet_amount else "draw"
    result = _settle_hilo_round(state, payout=payout, outcome=outcome)
    rounds.pop(round_id, None)
    _save_hilo_rounds(rounds)
    result["cashed_out"] = True
    return result


# ---------------------------------------------------------------------------
# Blackjack — stateful hit / stand / double
# ---------------------------------------------------------------------------

def _blackjack_config() -> Dict[str, Any]:
    cfg = _load_config()
    game = (cfg.get("games") or {}).get("blackjack") if isinstance(cfg.get("games"), dict) else {}
    game = game if isinstance(game, dict) else {}
    return {
        "label": game.get("label") or "Blackjack",
        "icon": game.get("icon") or "🃏",
        "rtp_estimate": float(game.get("rtp_estimate") or 99.5),
        "blackjack_payout": float(game.get("blackjack_payout") or 1.5),
        "hit_soft_17": bool(game.get("hit_soft_17", True)),
        "max_round_seconds": float(game.get("max_round_seconds") or 7200),
    }


def _bj_rounds_path() -> str:
    os.makedirs(_log_dir(), exist_ok=True)
    return os.path.join(_log_dir(), "casino_blackjack_rounds.json")


def _load_bj_rounds() -> Dict[str, Any]:
    path = _bj_rounds_path()
    if not os.path.isfile(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_bj_rounds(data: Dict[str, Any]) -> None:
    try:
        with open(_bj_rounds_path(), "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except OSError:
        pass


def _bj_cards_public(cards: List[int]) -> List[str]:
    from backend.services.engines import cards as cards_engine
    return [cards_engine.card_label(c) for c in cards]


def _settle_blackjack_round(state: Dict[str, Any], outcome: str, payout: float) -> Dict[str, Any]:
    user_id = state["user_id"]
    currency = _normalize_currency(state.get("currency"))
    bet = _parse_bet_amount(state.get("bet"), currency) or 0
    payout = _round_payout(payout, currency)
    net = _round_payout(payout - bet, currency)
    if payout > 0:
        _apply_balance_delta(user_id, payout, currency, "blackjack", {"phase": "payout"})
    details = {
        "player": _bj_cards_public(state.get("player") or []),
        "dealer": _bj_cards_public(state.get("dealer") or []),
        "dealer_hidden": state.get("dealer_hidden"),
        "doubled": state.get("doubled"),
        "fairness": state.get("fairness"),
    }
    row = {
        "bet_id": state.get("round_id") or str(uuid.uuid4()),
        "user_id": user_id,
        "game": "blackjack",
        "bet": bet,
        "currency": currency,
        "outcome": outcome,
        "payout": payout,
        "net": net,
        "details": details,
        "created_at": _iso(),
        "exclude_leaderboard": False,
        "parent_bet_id": None,
        "double_step": 0,
    }
    jackpot_award = _append_ledger(row)
    result = {
        "success": True,
        "bet_id": row["bet_id"],
        "round_id": state.get("round_id"),
        "game": "blackjack",
        "bet": bet,
        "currency": currency,
        "outcome": outcome,
        "payout": payout,
        "net": net,
        "player": details["player"],
        "dealer": details["dealer"],
        "balance": _user_balance(user_id, currency),
        "coins_balance": _user_coins(user_id),
        "mn2_balance": _user_mn2_balance(user_id),
        "fiat_balance": _user_fiat_balance(user_id),
        "details": details,
    }
    if jackpot_award:
        result["jackpot"] = jackpot_award
    return result


def start_blackjack_round(user_id: str, bet: float, currency: str = "coins") -> Dict[str, Any]:
    from backend.services import casino_rng
    from backend.services.engines import cards as cards_engine

    currency = _normalize_currency(currency)
    conf = _blackjack_config()
    rounds = _load_bj_rounds()
    for rid, state in rounds.items():
        if isinstance(state, dict) and state.get("user_id") == user_id and not state.get("settled"):
            return {"success": False, "error": "Finish your active blackjack hand first", "code": "BJ_ROUND_ACTIVE", "round_id": rid}

    err = _validate_bet(user_id, bet, currency)
    if err:
        return {"success": False, "error": err}
    amount = _parse_bet_amount(bet, currency) or 0
    proof = casino_rng.draw(user_id)
    deck = cards_engine.shuffle_deck(proof["float"])
    player, deck = cards_engine.draw_cards(deck, 2)
    dealer, deck = cards_engine.draw_cards(deck, 2)
    _apply_balance_delta(user_id, -amount, currency, "blackjack", {"phase": "stake"})

    round_id = str(uuid.uuid4())
    state = {
        "round_id": round_id,
        "user_id": user_id,
        "bet": amount,
        "currency": currency,
        "player": player,
        "dealer": dealer,
        "deck": deck,
        "dealer_hidden": True,
        "doubled": False,
        "settled": False,
        "can_double": True,
        "started_at": _iso(),
        "fairness": {"server_seed_hash": proof["server_seed_hash"], "client_seed": proof["client_seed"], "nonce": proof["nonce"]},
        "config": conf,
    }

    if cards_engine.is_blackjack(player):
        state["dealer_hidden"] = False
        if cards_engine.is_blackjack(dealer):
            state["settled"] = True
            result = _settle_blackjack_round(state, "push", amount)
            rounds.pop(round_id, None)
            _save_bj_rounds(rounds)
            return result
        state["settled"] = True
        mult = 1.0 + conf["blackjack_payout"]
        result = _settle_blackjack_round(state, "win", amount * mult)
        rounds.pop(round_id, None)
        _save_bj_rounds(rounds)
        return result

    rounds[round_id] = state
    _save_bj_rounds(rounds)
    return {
        "success": True,
        "round_id": round_id,
        "bet": amount,
        "currency": currency,
        "player": _bj_cards_public(player),
        "dealer_up": _bj_cards_public([dealer[0]])[0],
        "player_value": cards_engine.blackjack_value(player),
        "can_hit": True,
        "can_stand": True,
        "can_double": True,
        "fairness": state["fairness"],
        "balance": _user_balance(user_id, currency),
    }


def _bj_get_round(user_id: str, round_id: str) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
    rounds = _load_bj_rounds()
    state = rounds.get(round_id)
    if not isinstance(state, dict):
        return None, {"success": False, "error": "Round not found", "code": "BJ_ROUND_NOT_FOUND"}
    if state.get("user_id") != user_id:
        return None, {"success": False, "error": "Round does not belong to this user"}
    if state.get("settled"):
        return None, {"success": False, "error": "Round already settled", "code": "BJ_ALREADY_SETTLED"}
    return state, None


def blackjack_hit(user_id: str, round_id: str) -> Dict[str, Any]:
    from backend.services import casino_rng
    from backend.services.engines import cards as cards_engine

    state, err = _bj_get_round(user_id, round_id)
    if err:
        return err
    proof = casino_rng.draw(user_id)
    deck = state.get("deck") or []
    if not deck:
        deck = cards_engine.shuffle_deck(proof["float"])
    drawn, deck = cards_engine.draw_cards(deck, 1)
    state["player"] = list(state.get("player") or []) + drawn
    state["deck"] = deck
    state["can_double"] = False
    val = cards_engine.blackjack_value(state["player"])
    if val > 21:
        state["settled"] = True
        state["dealer_hidden"] = False
        rounds = _load_bj_rounds()
        result = _settle_blackjack_round(state, "loss", 0.0)
        rounds.pop(round_id, None)
        _save_bj_rounds(rounds)
        result["busted"] = True
        result["player_value"] = val
        return result
    rounds = _load_bj_rounds()
    rounds[round_id] = state
    _save_bj_rounds(rounds)
    return {
        "success": True,
        "round_id": round_id,
        "player": _bj_cards_public(state["player"]),
        "player_value": val,
        "can_hit": True,
        "can_stand": True,
        "can_double": False,
    }


def _blackjack_dealer_play(state: Dict[str, Any]) -> None:
    from backend.services import casino_rng
    from backend.services.engines import cards as cards_engine

    conf = state.get("config") or _blackjack_config()
    deck = list(state.get("deck") or [])
    while cards_engine.dealer_should_hit(state["dealer"], conf.get("hit_soft_17", True)):
        if not deck:
            proof = casino_rng.draw(state["user_id"])
            deck = cards_engine.shuffle_deck(proof["float"])
        drawn, deck = cards_engine.draw_cards(deck, 1)
        state["dealer"] = list(state.get("dealer") or []) + drawn
    state["deck"] = deck
    state["dealer_hidden"] = False


def blackjack_stand(user_id: str, round_id: str) -> Dict[str, Any]:
    from backend.services.engines import cards as cards_engine

    state, err = _bj_get_round(user_id, round_id)
    if err:
        return err
    _blackjack_dealer_play(state)
    conf = state.get("config") or _blackjack_config()
    outcome, mult = cards_engine.blackjack_outcome(
        state["player"], state["dealer"], blackjack_payout=conf["blackjack_payout"]
    )
    bet = _parse_bet_amount(state.get("bet"), _normalize_currency(state.get("currency"))) or 0
    state["settled"] = True
    result = _settle_blackjack_round(state, outcome, bet * mult)
    rounds = _load_bj_rounds()
    rounds.pop(round_id, None)
    _save_bj_rounds(rounds)
    result["player_value"] = cards_engine.blackjack_value(state["player"])
    result["dealer_value"] = cards_engine.blackjack_value(state["dealer"])
    return result


def blackjack_double(user_id: str, round_id: str) -> Dict[str, Any]:
    from backend.services import casino_rng
    from backend.services.engines import cards as cards_engine

    state, err = _bj_get_round(user_id, round_id)
    if err:
        return err
    if not state.get("can_double"):
        return {"success": False, "error": "Double not allowed on this hand"}
    currency = _normalize_currency(state.get("currency"))
    extra = _parse_bet_amount(state.get("bet"), currency) or 0
    bal_err = _validate_bet(user_id, extra, currency)
    if bal_err:
        return {"success": False, "error": bal_err}
    _apply_balance_delta(user_id, -extra, currency, "blackjack", {"phase": "double"})
    state["bet"] = extra * 2
    state["doubled"] = True
    state["can_double"] = False
    proof = casino_rng.draw(user_id)
    deck = state.get("deck") or cards_engine.shuffle_deck(proof["float"])
    drawn, deck = cards_engine.draw_cards(deck, 1)
    state["player"] = list(state.get("player") or []) + drawn
    state["deck"] = deck
    val = cards_engine.blackjack_value(state["player"])
    if val > 21:
        state["settled"] = True
        state["dealer_hidden"] = False
        result = _settle_blackjack_round(state, "loss", 0.0)
        rounds = _load_bj_rounds()
        rounds.pop(round_id, None)
        _save_bj_rounds(rounds)
        result["busted"] = True
        return result
    return blackjack_stand(user_id, round_id)


# ---------------------------------------------------------------------------
# Baccarat — single-call player / banker / tie
# ---------------------------------------------------------------------------

def _baccarat_config() -> Dict[str, Any]:
    cfg = _load_config()
    game = (cfg.get("games") or {}).get("baccarat") if isinstance(cfg.get("games"), dict) else {}
    game = game if isinstance(game, dict) else {}
    return {
        "label": game.get("label") or "Baccarat",
        "icon": game.get("icon") or "🎴",
        "rtp_estimate": float(game.get("rtp_estimate") or 98.9),
        "banker_commission": float(game.get("banker_commission") or 0.05),
    }


def play_baccarat(user_id: str, bet: float, side: str, currency: str = "coins") -> Dict[str, Any]:
    from backend.services import casino_rng
    from backend.services.engines import cards as cards_engine

    currency = _normalize_currency(currency)
    conf = _baccarat_config()
    pick = (side or "").strip().lower()
    if pick not in ("player", "banker", "tie"):
        return {"success": False, "error": "side must be player, banker, or tie"}
    err = _validate_bet(user_id, bet, currency)
    if err:
        return {"success": False, "error": err}
    amount = _parse_bet_amount(bet, currency) or 0
    proof = casino_rng.draw(user_id)
    deal = cards_engine.baccarat_deal(proof["float"])
    winner = str(deal["winner"])
    mult = cards_engine.baccarat_payout(pick, winner, banker_commission=conf["banker_commission"])
    payout = _round_payout(amount * mult, currency)
    if mult == 1.0 and pick in ("player", "banker") and winner == "tie":
        outcome = "push"
    elif mult > 1.0:
        outcome = "win"
    elif mult == 0.0:
        outcome = "loss"
    else:
        outcome = "push"
    return _finalize_bet(
        user_id,
        "baccarat",
        amount,
        outcome,
        payout,
        {
            "side": pick,
            "winner": winner,
            "player": _bj_cards_public(list(deal["player"])),
            "banker": _bj_cards_public(list(deal["banker"])),
            "player_total": deal["player_total"],
            "banker_total": deal["banker_total"],
            "multiplier": mult,
            "rtp_estimate": conf["rtp_estimate"],
            "fairness": {
                "server_seed_hash": proof["server_seed_hash"],
                "client_seed": proof["client_seed"],
                "nonce": proof["nonce"],
            },
        },
        currency=currency,
    )


# ---------------------------------------------------------------------------
# Video poker — Jacks or Better (deal + hold/draw)
# ---------------------------------------------------------------------------

def _vp_rounds_path() -> str:
    os.makedirs(_log_dir(), exist_ok=True)
    return os.path.join(_log_dir(), "casino_video_poker_rounds.json")


def _load_vp_rounds() -> Dict[str, Any]:
    path = _vp_rounds_path()
    if not os.path.isfile(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_vp_rounds(data: Dict[str, Any]) -> None:
    try:
        with open(_vp_rounds_path(), "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except OSError:
        pass


def _video_poker_config() -> Dict[str, Any]:
    cfg = _load_config()
    game = (cfg.get("games") or {}).get("video_poker") if isinstance(cfg.get("games"), dict) else {}
    game = game if isinstance(game, dict) else {}
    return {
        "label": game.get("label") or "Video Poker",
        "icon": game.get("icon") or "🎴",
        "rtp_estimate": float(game.get("rtp_estimate") or 99.5),
        "paytable": game.get("paytable") or {},
    }


def start_video_poker_round(user_id: str, bet: float, currency: str = "coins") -> Dict[str, Any]:
    from backend.services import casino_rng
    from backend.services.engines import cards as cards_engine

    currency = _normalize_currency(currency)
    rounds = _load_vp_rounds()
    for rid, state in rounds.items():
        if isinstance(state, dict) and state.get("user_id") == user_id and not state.get("settled"):
            return {"success": False, "error": "Finish your active video poker hand first", "code": "VP_ROUND_ACTIVE", "round_id": rid}
    err = _validate_bet(user_id, bet, currency)
    if err:
        return {"success": False, "error": err}
    amount = _parse_bet_amount(bet, currency) or 0
    proof = casino_rng.draw(user_id)
    hand = cards_engine.video_poker_deal(proof["float"])
    _apply_balance_delta(user_id, -amount, currency, "video_poker", {"phase": "stake"})
    round_id = str(uuid.uuid4())
    state = {
        "round_id": round_id,
        "user_id": user_id,
        "bet": amount,
        "currency": currency,
        "hand": hand,
        "settled": False,
        "fairness": {"server_seed_hash": proof["server_seed_hash"], "client_seed": proof["client_seed"], "nonce": proof["nonce"]},
    }
    rounds[round_id] = state
    _save_vp_rounds(rounds)
    return {
        "success": True,
        "round_id": round_id,
        "bet": amount,
        "currency": currency,
        "hand": _bj_cards_public(hand),
        "fairness": state["fairness"],
        "balance": _user_balance(user_id, currency),
    }


def video_poker_draw(user_id: str, round_id: str, hold: Optional[List[int]] = None) -> Dict[str, Any]:
    from backend.services import casino_rng
    from backend.services.engines import cards as cards_engine

    rounds = _load_vp_rounds()
    state = rounds.get(round_id)
    if not isinstance(state, dict):
        return {"success": False, "error": "Round not found", "code": "VP_ROUND_NOT_FOUND"}
    if state.get("user_id") != user_id:
        return {"success": False, "error": "Round does not belong to this user"}
    if state.get("settled"):
        return {"success": False, "error": "Round already settled", "code": "VP_ALREADY_SETTLED"}

    conf = _video_poker_config()
    hold_idx = [int(i) for i in (hold or []) if 0 <= int(i) < 5]
    proof = casino_rng.draw(user_id)
    final_hand = cards_engine.video_poker_draw(state.get("hand") or [], hold_idx, proof["float"])
    base_paytable = conf.get("paytable") or {}
    ladder_info: Dict[str, Any] = {}
    try:
        from backend.services import casino_video_poker_ladder_service

        ladder_info = casino_video_poker_ladder_service.apply_ladder_on_draw(
            user_id, final_hand, base_paytable
        )
        hand_name = ladder_info.get("hand_name") or "none"
        mult = float(ladder_info.get("payout_multiplier") or 0)
        display_mult = float(ladder_info.get("display_multiplier") or mult)
        display_hand_name = ladder_info.get("display_hand_name") or hand_name
    except Exception:
        hand_name, mult = cards_engine.evaluate_video_poker(final_hand, base_paytable)
        display_mult = mult
        display_hand_name = hand_name
    currency = _normalize_currency(state.get("currency"))
    bet = _parse_bet_amount(state.get("bet"), currency) or 0
    payout = _round_payout(bet * mult, currency) if mult > 0 else 0
    outcome = "win" if payout > bet else ("push" if payout == bet else "loss")
    if payout > 0:
        _apply_balance_delta(user_id, payout, currency, "video_poker", {"phase": "payout"})
    details = {
        "hand": _bj_cards_public(final_hand),
        "hold": hold_idx,
        "hand_name": hand_name,
        "display_hand_name": display_hand_name,
        "multiplier": mult,
        "display_multiplier": display_mult,
        "ladder_tier": ladder_info.get("tier_label") if ladder_info else None,
        "ladder_tier_id": ladder_info.get("tier_id") if ladder_info else None,
        "fairness": {**state.get("fairness", {}), "draw_nonce": proof["nonce"]},
    }
    row = {
        "bet_id": round_id,
        "user_id": user_id,
        "game": "video_poker",
        "bet": bet,
        "currency": currency,
        "outcome": outcome,
        "payout": payout,
        "net": _round_payout(payout - bet, currency),
        "details": details,
        "created_at": _iso(),
        "exclude_leaderboard": False,
        "parent_bet_id": None,
        "double_step": 0,
    }
    jackpot_award = _append_ledger(row)
    rounds.pop(round_id, None)
    _save_vp_rounds(rounds)
    result = {
        "success": True,
        "bet_id": round_id,
        "round_id": round_id,
        "game": "video_poker",
        "bet": bet,
        "currency": currency,
        "outcome": outcome,
        "payout": payout,
        "net": row["net"],
        "hand_name": hand_name,
        "display_hand_name": display_hand_name,
        "multiplier": mult,
        "display_multiplier": display_mult,
        "ladder_tier": details.get("ladder_tier"),
        "hand": details["hand"],
        "balance": _user_balance(user_id, currency),
        "details": details,
    }
    if jackpot_award:
        result["jackpot"] = jackpot_award
    return result


# ---------------------------------------------------------------------------
# PvP duels — coin-flip or RPS head-to-head escrow
# ---------------------------------------------------------------------------

def _duels_path() -> str:
    os.makedirs(_log_dir(), exist_ok=True)
    return os.path.join(_log_dir(), "casino_duels.json")


def _load_duels() -> Dict[str, Any]:
    path = _duels_path()
    if not os.path.isfile(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_duels(data: Dict[str, Any]) -> None:
    try:
        with open(_duels_path(), "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except OSError:
        pass


def _duel_rake() -> float:
    cfg = _load_config()
    social = cfg.get("pvp") if isinstance(cfg.get("pvp"), dict) else {}
    return float(social.get("rake_percent") or 5.0) / 100.0


def create_pvp_duel(
    user_id: str,
    bet: float,
    game: str = "coin_flip",
    choice: str = "",
    currency: str = "coins",
) -> Dict[str, Any]:
    currency = _normalize_currency(currency)
    game = (game or "coin_flip").strip().lower()
    if game not in ("coin_flip", "rps", "dice"):
        return {"success": False, "error": "game must be coin_flip, rps, or dice"}
    pick = (choice or "").strip().lower()
    if game == "coin_flip" and pick not in ("heads", "tails"):
        return {"success": False, "error": "choice must be heads or tails"}
    if game == "rps" and pick not in _RPS_MOVES:
        return {"success": False, "error": f"choice must be one of {_RPS_MOVES}"}
    if game == "dice" and pick not in ("high", "low"):
        return {"success": False, "error": "choice must be high or low"}
    err = _validate_bet(user_id, bet, currency)
    if err:
        return {"success": False, "error": err}
    amount = _parse_bet_amount(bet, currency) or 0
    _apply_balance_delta(user_id, -amount, currency, "pvp_duel", {"phase": "escrow", "role": "challenger"})
    duel_id = str(uuid.uuid4())
    duel = {
        "duel_id": duel_id,
        "game": game,
        "bet": amount,
        "currency": currency,
        "challenger_id": user_id,
        "challenger_choice": pick,
        "acceptor_id": None,
        "acceptor_choice": None,
        "status": "open",
        "created_at": _iso(),
    }
    duels = _load_duels()
    duels[duel_id] = duel
    _save_duels(duels)
    try:
        from backend.services import casino_game_duel_service
        token = casino_game_duel_service.create_invite_token(duel_id)
        invite = casino_game_duel_service.invite_url(token)
    except Exception:
        token = None
        invite = None
    pub = {**duel, "challenger_choice": None}
    if token:
        pub["invite_token"] = token
        pub["invite_url"] = invite
        duel["invite_token"] = token
        duels[duel_id] = duel
        _save_duels(duels)
    return {"success": True, "duel": pub, "invite_token": token, "invite_url": invite}


def accept_pvp_duel(user_id: str, duel_id: str, choice: str = "") -> Dict[str, Any]:
    from backend.services import casino_rng

    duels = _load_duels()
    duel = duels.get(duel_id)
    if not isinstance(duel, dict):
        return {"success": False, "error": "Duel not found"}
    if duel.get("status") != "open":
        return {"success": False, "error": "Duel is not open"}
    if duel.get("challenger_id") == user_id:
        return {"success": False, "error": "Cannot accept your own duel"}
    currency = _normalize_currency(duel.get("currency"))
    amount = _parse_bet_amount(duel.get("bet"), currency) or 0
    game = duel.get("game")
    pick = (choice or "").strip().lower()
    if game == "coin_flip":
        if pick not in ("heads", "tails"):
            return {"success": False, "error": "choice must be heads or tails"}
        if pick == duel.get("challenger_choice"):
            return {"success": False, "error": "Pick the opposite side from the challenger"}
    elif game == "rps":
        if pick not in _RPS_MOVES:
            return {"success": False, "error": f"choice must be one of {_RPS_MOVES}"}
    elif game == "dice":
        if pick not in ("high", "low"):
            return {"success": False, "error": "choice must be high or low"}
        opp = "low" if pick == "high" else "high"
        if pick == duel.get("challenger_choice"):
            return {"success": False, "error": f"Pick {opp} — challenger took {pick}"}
    else:
        return {"success": False, "error": "Unknown duel game"}

    err = _validate_bet(user_id, amount, currency)
    if err:
        return {"success": False, "error": err}
    _apply_balance_delta(user_id, -amount, currency, "pvp_duel", {"phase": "escrow", "role": "acceptor"})

    proof = casino_rng.draw(user_id)
    challenger = duel["challenger_id"]
    c_choice = duel["challenger_choice"]
    pot = amount * 2
    rake = round(pot * _duel_rake(), 8 if currency == "mn2" else 2)
    prize = _round_payout(pot - rake, currency)
    winner_id = None
    result_detail: Dict[str, Any] = {"fairness": {"server_seed_hash": proof["server_seed_hash"], "client_seed": proof["client_seed"], "nonce": proof["nonce"]}}

    if game == "coin_flip":
        outcome_face = "heads" if proof["float"] < 0.5 else "tails"
        result_detail["result"] = outcome_face
        if c_choice == outcome_face:
            winner_id = challenger
        elif pick == outcome_face:
            winner_id = user_id
        result_detail["challenger_choice"] = c_choice
        result_detail["acceptor_choice"] = pick
    elif game == "rps":
        if _RPS_BEATS.get(pick) == c_choice:
            winner_id = user_id
        elif _RPS_BEATS.get(c_choice) == pick:
            winner_id = challenger
        result_detail["challenger_choice"] = c_choice
        result_detail["acceptor_choice"] = pick
    elif game == "dice":
        roll = int(proof["float"] * 6) + 1
        result_detail["roll"] = roll
        high_wins = roll >= 4
        c_wins = (c_choice == "high" and high_wins) or (c_choice == "low" and not high_wins)
        a_wins = (pick == "high" and high_wins) or (pick == "low" and not high_wins)
        if c_wins and not a_wins:
            winner_id = challenger
        elif a_wins and not c_wins:
            winner_id = user_id
        result_detail["challenger_choice"] = c_choice
        result_detail["acceptor_choice"] = pick

    if winner_id:
        _apply_balance_delta(winner_id, prize, currency, "pvp_duel", {"phase": "payout", "duel_id": duel_id})
        outcome = "win"
    else:
        # tie — refund both minus rake split
        half = _round_payout((pot - rake) / 2, currency)
        _apply_balance_delta(challenger, half, currency, "pvp_duel", {"phase": "refund", "duel_id": duel_id})
        _apply_balance_delta(user_id, half, currency, "pvp_duel", {"phase": "refund", "duel_id": duel_id})
        outcome = "push"
        winner_id = None

    duel["status"] = "resolved"
    duel["acceptor_id"] = user_id
    duel["acceptor_choice"] = pick
    duel["winner_id"] = winner_id
    duel["resolved_at"] = _iso()
    duels[duel_id] = duel
    _save_duels(duels)

    for uid, role in ((challenger, "challenger"), (user_id, "acceptor")):
        net = prize - amount if winner_id == uid else (-amount if winner_id else -rake / 2)
        if winner_id is None:
            net = half - amount
        row = {
            "bet_id": str(uuid.uuid4()),
            "user_id": uid,
            "game": "pvp_duel",
            "bet": amount,
            "currency": currency,
            "outcome": outcome if (winner_id == uid or winner_id is None) else "loss",
            "payout": prize if winner_id == uid else (half if winner_id is None else 0),
            "net": net,
            "details": {**result_detail, "duel_id": duel_id, "role": role, "game_type": game},
            "created_at": _iso(),
            "exclude_leaderboard": False,
            "parent_bet_id": None,
            "double_step": 0,
        }
        _append_ledger(row)

    try:
        from backend.services import casino_competition_service
        loser = None
        if winner_id:
            loser = user_id if winner_id == challenger else challenger
        casino_competition_service.on_duel_settled(winner_id, loser, challenger, user_id)
    except Exception:
        pass

    return {
        "success": True,
        "duel_id": duel_id,
        "winner_id": winner_id,
        "prize": prize if winner_id else None,
        "rake": rake,
        "outcome": outcome,
        "details": result_detail,
        "balance": _user_balance(user_id, currency),
    }


def list_pvp_duels(status: str = "open") -> Dict[str, Any]:
    duels = _load_duels()
    status = (status or "open").lower()
    rows = []
    for d in duels.values():
        if not isinstance(d, dict):
            continue
        if status != "all" and d.get("status") != status:
            continue
        pub = {k: v for k, v in d.items() if k != "challenger_choice"}
        rows.append(pub)
    rows.sort(key=lambda r: r.get("created_at") or "", reverse=True)
    return {"success": True, "duels": rows, "count": len(rows)}


# ---------------------------------------------------------------------------
# Tournaments — thin wrappers over the casino_tournaments module
# ---------------------------------------------------------------------------

def list_tournaments(user_id: Optional[str] = None) -> Dict[str, Any]:
    from backend.services import casino_tournaments
    return casino_tournaments.list_tournaments(user_id=user_id)


def get_tournament(tournament_id: str, user_id: Optional[str] = None) -> Dict[str, Any]:
    from backend.services import casino_tournaments
    return casino_tournaments.get_tournament(tournament_id, user_id=user_id)


def join_tournament(user_id: str, tournament_id: str) -> Dict[str, Any]:
    from backend.services import casino_tournaments
    return casino_tournaments.join_tournament(user_id, tournament_id)


def reconcile_tournaments() -> Dict[str, Any]:
    from backend.services import casino_tournaments
    return casino_tournaments.reconcile()


def get_progression(user_id: str) -> Dict[str, Any]:
    from backend.services import casino_progression
    return casino_progression.get_profile(user_id)


def get_achievements(user_id: str) -> Dict[str, Any]:
    from backend.services import casino_progression
    return casino_progression.list_achievements(user_id)


def spin_daily_wheel(user_id: str) -> Dict[str, Any]:
    from backend.services import casino_progression
    return casino_progression.spin_daily_wheel(user_id)


def get_daily_wheel_status(user_id: str) -> Dict[str, Any]:
    from backend.services import casino_progression
    return casino_progression.get_daily_wheel_status(user_id)


def get_shop_catalog(user_id: Optional[str] = None) -> Dict[str, Any]:
    from backend.services import casino_shop_service
    return casino_shop_service.list_catalog(user_id)


def get_shop_owned(user_id: str) -> Dict[str, Any]:
    from backend.services import casino_shop_service
    return casino_shop_service.list_owned(user_id)


def purchase_shop_item(user_id: str, item_id: str, currency: str = "coins") -> Dict[str, Any]:
    from backend.services import casino_shop_service
    return casino_shop_service.purchase(user_id, item_id, currency)


def get_casino_trophies(user_id: str) -> Dict[str, Any]:
    from backend.services import casino_trophies_service
    return casino_trophies_service.list_trophies(user_id)


def get_rival_board(user_id: str, period: str = "week", currency: str = "coins") -> Dict[str, Any]:
    from backend.services import casino_competition_service
    return casino_competition_service.get_rival_board(user_id, period=period, currency=currency)


def get_achievement_races(user_id: str) -> Dict[str, Any]:
    from backend.services import casino_competition_service
    return casino_competition_service.get_achievement_races(user_id)


def get_crew_casino_leaderboard(user_id: str, currency: str = "coins") -> Dict[str, Any]:
    from backend.services import casino_competition_service
    return casino_competition_service.get_crew_casino_leaderboard(user_id, currency=currency)
