#!/usr/bin/env python3
"""Run every local profit daemon in one process (exchange + grid + stuck + casino + micro-chain + book).

Exchange tick (via exchange_master_daemon.run_once):
  - Cross-venue arbitrage (6+ paper agents + live Binance/NonKYC)
  - AI multi-venue trader (18 symbols)
  - Internal cross-trade bots (7 rotation agents)
  - Extended strategies (stablecoin peg, triangular, meme, defi, payments)
  - User marketplace agents, sales pool, mesh matcher, treasury liquidity
  - PayPal auto-sweep when profit pool is ready

Book loop (daemon-owned; sets EXCHANGE_DAEMON_OWNS_BOOK=1):
  - Maker quotes + multi-venue ladder (cron limit-tick becomes fallback)

Market feed loop (optional; needs redis + websockets packages):
  - Binance bookTicker → Redis/file bus for ladder/maker mids

Casino tick (via casino_agent_daemon.run_once):
  - Autonomous casino agents (Nova, Luna, Sage, Ember, Iris)

Profiles (EXCHANGE_PROFIT_PROFILE env or --profile):
  max       — all extended strategies + 120s fast rescan loop
  standard  — core extended strategies (default)
  fast      — shorter intervals, aggressive scans
  live-only — exchange live farm only, no casino
  paypal    — alias of max with PayPal sweep armed (server profile)
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

os.environ.setdefault("DAEMON_QUIET", "1")
os.environ.setdefault("LITE_APP", "1")
os.environ.setdefault("PYTHONUNBUFFERED", "1")

from scripts.daemon_env import daemon_mode_label, load_dotenv
from backend.services.profit_daemon_leveling_service import active_directive, level_pulse

PROFILE_INTERVALS = {
    # book = ladder + maker (daemon-owned resting strategies; cron becomes fallback).
    "max": {"exchange": 300, "casino": 300, "fast": 120, "grid": 30, "stuck": 600, "micro": 120, "desk": 120, "book": 45},
    "standard": {"exchange": 300, "casino": 300, "fast": 0, "grid": 45, "stuck": 900, "micro": 180, "desk": 300, "book": 60},
    "fast": {"exchange": 120, "casino": 180, "fast": 90, "grid": 25, "stuck": 480, "micro": 90, "desk": 90, "book": 30},
    "live-only": {"exchange": 180, "casino": 0, "fast": 120, "grid": 30, "stuck": 600, "micro": 120, "desk": 60, "book": 45},
    # Host .env alias: max engines + PayPal sweep + faster order sender (withdraw plan).
    "paypal": {"exchange": 30, "casino": 300, "fast": 20, "grid": 25, "stuck": 480, "micro": 90, "desk": 60, "book": 30},
}

_PROFILE_ALIASES = {"paypal": "max"}

# Aggressive live-profit mode (set EXCHANGE_LIVE_PROFIT_MAX=1 in .env).
# Prefunded gaps die in seconds — keep the order sender near 15–30s (withdraw plan).
_LIVE_PROFIT_MAX_INTERVALS = {
    "exchange": 20,
    "casino": 300,
    "fast": 20,
    "grid": 25,
    "stuck": 480,
    "micro": 90,
    "desk": 60,
    "book": 30,
}


def _normalize_profile(profile: str) -> str:
    raw = str(profile or "max").strip().lower() or "max"
    return _PROFILE_ALIASES.get(raw, raw)


def resolve_profile(name: Optional[str]) -> str:
    # Unknown EXCHANGE_PROFIT_PROFILE values must not crash-loop systemd (argparse or bad intervals).  # pragma: allowlist secret
    raw = (name or "").strip().lower() or "max"
    profile = _PROFILE_ALIASES.get(raw, raw)
    if profile not in PROFILE_INTERVALS:
        print(f"[all-profit] WARN unknown profile {raw!r}; using 'max'", flush=True)
        return "max"
    return profile


def _resolve_intervals(profile: str, iv: dict) -> dict:
    if os.environ.get("EXCHANGE_LIVE_PROFIT_MAX", "").strip().lower() in ("1", "true", "yes", "on"):
        if profile in ("max", "fast", "live-only", "paypal"):
            return {**iv, **_LIVE_PROFIT_MAX_INTERVALS}
    return iv


def _exchange_once(auto_sweep: bool, profile: str) -> Dict[str, Any]:
    os.environ["EXCHANGE_PROFIT_PROFILE"] = profile
    from scripts.exchange_master_daemon import run_once

    return run_once(auto_sweep=auto_sweep)


def _extended_once(profile: str) -> Dict[str, Any]:
    from backend.services.exchange_extended_profit_service import run_extended_profit_tick

    return run_extended_profit_tick(profile=profile)


def _casino_dry_run(cli_dry_run: bool) -> bool:
    if cli_dry_run:
        return True
    env = os.environ.get("CASINO_AGENT_DRY_RUN", "").strip().lower()
    if env in ("1", "true", "yes", "on"):
        return True
    if env in ("0", "false", "no", "off"):
        return False
    # Default: dry-run in paper mode, live bets when profit daemons are live
    from scripts.daemon_env import daemon_mode_label
    return daemon_mode_label() != "live"


def _casino_once(*, dry_run: bool) -> Dict[str, Any]:
    from scripts.casino_agent_daemon import run_once

    return run_once(dry_run=dry_run)


def _grid_once() -> Dict[str, Any]:
    from backend.services.exchange_grid_bot_service import grid_live_enabled, run_all

    dry = None if grid_live_enabled() else True
    return run_all(dry_run=dry)


def _stuck_once(*, apply_grid: bool = True) -> Dict[str, Any]:
    from backend.services.exchange_stuck_inventory_service import run_stuck_strategy_tick

    return run_stuck_strategy_tick(apply_grid=apply_grid)


def _micro_chain_once() -> Dict[str, Any]:
    from backend.services.portal_micro_chain_service import ingest_recent_activity_events, process_queue_tick

    ingest_recent_activity_events(limit=60)
    return process_queue_tick()


def _summarize_grid(res: Dict[str, Any]) -> str:
    ticks = res.get("ticks") or []
    oo = sum(int(t.get("open_orders") or 0) for t in ticks)
    return (
        f"live={not res.get('skipped')} ticks={len(ticks)} open_orders={oo} "
        f"realized=${float(res.get('realized_pnl_usd') or 0):.2f}"
    )


def _summarize_stuck(res: Dict[str, Any]) -> str:
    sc = res.get("scan") or {}
    ap = res.get("grid_apply") or {}
    return (
        f"stuck={sc.get('count', 0)} added={len(ap.get('added') or [])} "
        f"applied={ap.get('applied')}"
    )


def _summarize_micro(res: Dict[str, Any]) -> str:
    if res.get("skipped") or res.get("reason"):
        return f"pending={res.get('pending', '?')} reason={res.get('reason', res.get('skipped'))}"
    return f"mode={res.get('mode')} mn2={res.get('mn2')} txid={str(res.get('txid') or '')[:16]}"


def _iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _heartbeat_path() -> str:
    return os.path.join(ROOT, "logs", "daemon_all_profit_heartbeat.json")


def _write_heartbeat(loop: str, summary: str, extra: Optional[Dict[str, Any]] = None) -> None:
    path = _heartbeat_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    existing: Dict[str, Any] = {}
    if os.path.isfile(path):
        try:
            with open(path, encoding="utf-8") as f:
                existing = json.load(f)
        except Exception:
            existing = {}
    loops = existing.get("loops") if isinstance(existing.get("loops"), dict) else {}
    loops[loop] = {"updated_at": _iso(), "summary": summary}
    payload = {
        "updated_at": _iso(),
        "loop": loop,
        "summary": summary,
        "loops": loops,
        "profile": os.environ.get("EXCHANGE_PROFIT_PROFILE", "max"),
        "mode": daemon_mode_label(),
    }
    if extra:
        payload.update(extra)
    try:
        directive = active_directive()
        payload["level"] = directive.get("level")
        payload["vision"] = directive.get("vision") or ""
        payload["next_profit_move"] = directive.get("next_profit_move") or ""
    except Exception:
        pass
    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2)
    except OSError:
        pass


def _best_arb_bps(arb: Dict[str, Any]) -> Optional[float]:
    best: Optional[float] = None
    for action in arb.get("actions") or []:
        if not isinstance(action, dict):
            continue
        row = action.get("best") if isinstance(action.get("best"), dict) else {}
        nb = row.get("net_bps")
        if nb is None:
            continue
        val = float(nb)
        if best is None or val > best:
            best = val
    return best


def _classify_ai_skip(ai: Dict[str, Any]) -> Optional[str]:
    """Classify why AI trader did not execute for daemon heartbeat."""
    if ai.get("executed"):
        return None
    skip = ai.get("skip_reason")
    if skip in ("no_signal", "below_threshold", "no_creds"):
        return str(skip)
    action = ai.get("action") if isinstance(ai.get("action"), dict) else {}
    nested = str(action.get("skip_reason") or "")
    if nested in ("no_signal", "below_threshold", "no_creds"):
        return nested
    reason = str(action.get("reason") or "")
    if reason == "no_actionable_ai_signal":
        best = action.get("best") if isinstance(action.get("best"), dict) else {}
        if float(best.get("net_bps") or 0) > 0:
            return "below_threshold"
        return "no_signal"
    if "credential" in reason.lower():
        return "no_creds"
    return "no_signal"


def _classify_arb_block(arb: Dict[str, Any]) -> Optional[str]:
    """When spatial arb executes 0 fills, classify dominant blocker for ops."""
    if int(arb.get("executed_count") or 0) > 0:
        return None
    bq = arb.get("best_qualifying") or {}
    if bq.get("funded") and bq.get("qualifies"):
        reason = str(bq.get("reason") or "")
        if reason == "global_threshold_ready":
            force = arb.get("force_attempt") or {}
            if force.get("reason") == "force_attempt_exhausted":
                return "funding"
            return None
        if reason not in ("below_threshold", "no_profitable_spread", "insufficient_venue_balance"):
            return None
    force = arb.get("force_attempt") or {}
    if force.get("reason") == "force_attempt_exhausted" and bq.get("funded"):
        return "funding"
    min_margin = float(arb.get("min_margin_bps") or 14)
    qualifying: List[Dict[str, Any]] = []
    for action in arb.get("actions") or []:
        if not isinstance(action, dict) or action.get("executed"):
            continue
        row = action.get("best") if isinstance(action.get("best"), dict) else {}
        nb = float(row.get("net_bps") or -999)
        if nb >= min_margin and float(row.get("est_profit_usd") or 0) > 0:
            qualifying.append(action)
    if qualifying:
        top = max(
            qualifying,
            key=lambda a: float((a.get("best") or {}).get("net_bps") or 0),
        )
        r = str(
            top.get("reason")
            or (top.get("execution") or {}).get("error")
            or "unknown"
        )
        if r in ("insufficient_venue_balance", "insufficient_balance"):
            return "funding"
        if r in ("below_threshold", "no_profitable_spread"):
            return "threshold"
        if "balance" in r or "fund" in r:
            return "funding"
        if r in ("execution_failed", "unknown") and top.get("max_funded_usd") is not None:
            return "funding"
        if "threshold" in r or "margin" in r:
            return "threshold"
        return "spread"
    reasons: Dict[str, int] = {}
    for action in arb.get("actions") or []:
        if not isinstance(action, dict) or action.get("executed"):
            continue
        r = str(action.get("reason") or "unknown")
        reasons[r] = reasons.get(r, 0) + 1
    if not reasons:
        return None
    top = max(reasons, key=reasons.get)
    if top in ("insufficient_venue_balance", "insufficient_balance"):
        return "funding"
    if top == "below_threshold":
        return "threshold"
    if top == "no_profitable_spread":
        return "spread"
    if "balance" in top or "fund" in top:
        return "funding"
    if "threshold" in top or "margin" in top:
        return "threshold"
    return "spread"


def _format_pair_search(ps: Dict[str, Any]) -> str:
    """One-line pair search status for daemon stdout."""
    if not ps.get("success"):
        return f"ok=no error={ps.get('error', '?')}"
    hot = ps.get("hot_symbols") or []
    parts = [f"ok=yes hits={ps.get('hit_count', len(hot))}"]
    if hot:
        parts.append(f"hot={','.join(hot[:4])}")
        if len(hot) > 4:
            parts.append(f"n={len(hot)}")
    else:
        parts.append("hot=none")
    return " ".join(parts)


_zero_fill_streak = 0
_ZERO_FILL_WARN = int(os.environ.get("EXCHANGE_ZERO_FILL_WARN", "3") or "3")


def _track_zero_fill_streak(res: Dict[str, Any]) -> int:
    """Count consecutive hot exchange ticks with arb_exec=0."""
    global _zero_fill_streak
    plat = res.get("platform") or {}
    arb = (plat.get("results") or {}).get("arbitrage") or {}
    if int(arb.get("executed_count") or 0) > 0:
        _zero_fill_streak = 0
        return 0
    bq = arb.get("best_qualifying") or {}
    min_m = float(bq.get("min_margin_bps") or arb.get("min_margin_bps") or 14)
    net = float(bq.get("net_bps") or 0)
    hot_tick = bool(bq.get("qualifies") and net >= min_m)
    if not hot_tick:
        try:
            from backend.services.exchange_extended_profit_service import read_arb_threshold_state

            state = read_arb_threshold_state()
            state_net = float(state.get("best_net_bps") or 0)
            hot_tick = bool(state.get("ready") and state_net >= min_m)
        except Exception:
            pass
    if hot_tick:
        _zero_fill_streak += 1
        if _zero_fill_streak >= _ZERO_FILL_WARN:
            sym = bq.get("symbol") or "?"
            funded = "yes" if bq.get("funded") else "no"
            print(
                f"[all-profit] WARN zero_fill_streak={_zero_fill_streak} "
                f"best_net={net:.1f} min={min_m:.0f} symbol={sym} funded={funded}",
                flush=True,
            )
    else:
        _zero_fill_streak = 0
    return _zero_fill_streak


def _summarize_exchange(res: Dict[str, Any]) -> str:
    plat = res.get("platform") or {}
    results = plat.get("results") or {}
    arb = results.get("arbitrage") or {}
    ai = results.get("ai_trading") or {}
    cross = results.get("cross_trade") or {}
    ext = results.get("extended_profit") or {}
    pair_search = plat.get("profit_pair_search") or {}
    best_bps = _best_arb_bps(arb)
    parts = [
        f"platform_ok={plat.get('success')}",
        f"arb_exec={arb.get('executed_count', '?')}/{arb.get('agent_count', '?')}",
    ]
    if pair_search.get("success"):
        hot = pair_search.get("hot_symbols") or []
        hit_n = int(pair_search.get("hit_count") or len(hot))
        if hot:
            parts.append(f"pair_search={','.join(hot[:4])}")
            if hit_n > 4:
                parts.append(f"pair_search_n={hit_n}")
    if best_bps is not None:
        parts.append(f"best_bps={best_bps:.1f}")
    bq = arb.get("best_qualifying") or {}
    if bq.get("agent_id") is not None and bq.get("net_bps") is not None:
        parts.append(f"best_agent={bq.get('agent_id')}")
        parts.append(f"best_net={float(bq['net_bps']):.1f}")
        parts.append(f"min_margin={bq.get('min_margin_bps', arb.get('min_margin_bps', '?'))}")
        parts.append(f"funded={'yes' if bq.get('funded') else 'no'}")
    elif arb.get("min_margin_bps") is not None:
        parts.append(f"min_margin={arb.get('min_margin_bps')}")
    arb_actions = arb.get("actions") or []
    if arb_actions and int(arb.get("executed_count") or 0) == 0:
        arb_block = _classify_arb_block(arb)
        if arb_block:
            parts.append(f"arb_block={arb_block}")
        force = arb.get("force_attempt") or {}
        if force.get("forced_global") and not force.get("executed"):
            parts.append(f"force={force.get('reason', '?')}")
        reasons: Dict[str, int] = {}
        for a in arb_actions:
            if a.get("executed"):
                continue
            r = str(a.get("reason") or "unknown")
            reasons[r] = reasons.get(r, 0) + 1
        if reasons:
            top_reason = max(reasons, key=reasons.get)
            parts.append(f"arb_skip={top_reason}x{reasons[top_reason]}")
            if top_reason == "insufficient_venue_balance":
                caps = [
                    float(a.get("max_funded_usd") or 0)
                    for a in arb_actions
                    if a.get("reason") == "insufficient_venue_balance" and a.get("max_funded_usd")
                ]
                if caps:
                    parts.append(f"max_funded=${min(caps):.0f}")
    live_trades = sum(
        1 for a in (arb.get("actions") or [])
        if a.get("executed") and ((a.get("execution") or {}).get("mode") or a.get("mode")) == "live"
    )
    if live_trades:
        parts.append(f"live_trades={live_trades}")
    parts.extend([
        f"ai_exec={ai.get('executed')}",
    ])
    ai_skip = _classify_ai_skip(ai)
    if ai_skip and not ai.get("executed"):
        parts.append(f"ai_skip={ai_skip}")
    parts.extend([
        f"cross_actions={len((cross.get('actions') or []))}",
        f"ext_exec={ext.get('executed_count', '?')}",
        f"user_agents={res.get('user_agent_ticks', 0)}",
    ])
    sweep_res = res.get("sweep")
    if isinstance(sweep_res, dict) and sweep_res.get("success"):
        swept = sweep_res.get("swept") or {}
        mode = swept.get("mode") or ("live" if sweep_res.get("live") else "paper")
        amt = swept.get("amount_usd")
        if amt is not None:
            parts.append(f"sweep=yes mode={mode} amount=${float(amt):.2f}")
        else:
            parts.append(f"sweep=yes mode={mode}")
    else:
        parts.append(f"sweep={'yes' if sweep_res else 'no'}")
    return " ".join(parts)


def _summarize_fast(res: Dict[str, Any]) -> str:
    far = (res.get("results") or {}).get("fast_arb_rescan") or {}
    ready = far.get("ready")
    best_bps = far.get("top_net_bps")
    threshold = far.get("threshold_bps")
    if ready is None or best_bps is None or threshold is None:
        try:
            from backend.services.exchange_extended_profit_service import read_arb_threshold_state

            state = read_arb_threshold_state()
            if ready is None:
                ready = state.get("ready")
            if best_bps is None:
                best_bps = state.get("best_net_bps")
            if threshold is None:
                threshold = state.get("threshold_bps")
        except Exception:
            pass
    parts = [f"ext_exec={res.get('executed_count', 0)}"]
    if ready is not None:
        parts.append(f"ready={'yes' if ready else 'no'}")
    if best_bps is not None:
        parts.append(f"best_bps={float(best_bps):.1f}")
    if threshold is not None:
        parts.append(f"threshold={float(threshold):.0f}")
        if best_bps is not None and float(threshold) - float(best_bps) <= 2.0:
            parts.append("near_threshold=yes")
            if not os.environ.get("EXCHANGE_FAST_MIN_BPS"):
                parts.append("hint=EXCHANGE_FAST_MIN_BPS")
    parts.append(f"strategies={res.get('strategy_count', 0)}")
    far = (res.get("results") or {}).get("fast_arb_rescan") or {}
    ps = far.get("profit_pair_search") or {}
    if ps.get("success"):
        hot = ps.get("hot_symbols") or []
        if hot:
            parts.append(f"search_hot={','.join(hot[:4])}")
            if len(hot) > 4:
                parts.append(f"search_n={len(hot)}")
    return " ".join(parts)


def _summarize_casino(res: Dict[str, Any]) -> str:
    skipped = res.get("skipped") or {}
    skip_bits = [f"{k}={v}" for k, v in list(skipped.items())[:2]]
    skip_str = f" skipped={','.join(skip_bits)}" if skip_bits else ""
    return (
        f"success={res.get('success')} ran={res.get('ran', res.get('agent_count', '?'))}"
        f"/{res.get('agent_count', '?')}{skip_str}"
    )


def _maybe_hot_pair_prefund(res: Dict[str, Any]) -> None:
    """Targeted prefund when hot pair qualifies but is unfunded."""
    try:
        from backend.services.exchange_swap_rotation_service import maybe_hot_pair_prefund

        outcome = maybe_hot_pair_prefund(res)
        if outcome.get("prefund_executed"):
            label = outcome.get("action") or "?"
            mode = outcome.get("mode") or "?"
            venue = outcome.get("venue_id") or "?"
            sym = outcome.get("symbol") or "?"
            market = outcome.get("market") or "?"
            pair_info = f" venue={venue} pair={sym} market={market}"
            if outcome.get("success"):
                print(
                    f"[all-profit] hot_prefund executed: {label}{pair_info} mode={mode} success=True",
                    flush=True,
                )
            else:
                print(
                    f"[all-profit] hot_prefund skip: {label}{pair_info} reason={outcome.get('skip_reason') or 'failed'}",
                    flush=True,
                )
    except Exception:
        pass


def _maybe_auto_rotation(res: Dict[str, Any]) -> None:
    """After arb_exec=0 ticks, auto-execute top rotation suggestion when enabled."""
    try:
        from backend.services.exchange_swap_rotation_service import maybe_auto_rotation

        outcome = maybe_auto_rotation(res)
        if outcome.get("auto_executed"):
            label = outcome.get("action") or "?"
            mode = outcome.get("mode") or "?"
            venue = outcome.get("venue_id") or "?"
            sym = outcome.get("symbol") or "?"
            market = outcome.get("market") or "?"
            pair_info = f" venue={venue} pair={sym} market={market}"
            success = outcome.get("success")
            skip = outcome.get("skip_reason")
            if success:
                applied = " already_applied" if outcome.get("already_applied") else ""
                print(
                    f"[all-profit] rotation executed: {label}{pair_info} mode={mode} success=True{applied}",
                    flush=True,
                )
            else:
                print(
                    f"[all-profit] rotation skip: {label}{pair_info} reason={skip or 'failed'}",
                    flush=True,
                )
        elif outcome.get("skipped") and outcome.get("reason") not in ("auto_disabled", "arb_executed", "no_actions"):
            label = outcome.get("action") or "?"
            venue = outcome.get("venue_id") or "?"
            sym = outcome.get("symbol") or "?"
            market = outcome.get("market") or "?"
            print(
                f"[all-profit] rotation skip: {label} venue={venue} pair={sym} market={market} reason={outcome.get('reason')}",
                flush=True,
            )
        elif outcome.get("skipped") and outcome.get("reason") == "auto_disabled":
            top = outcome.get("suggested") or "?"
            from backend.services.exchange_swap_rotation_service import suggest_swap_actions

            rot = suggest_swap_actions(hours=6, limit=5)
            actions = rot.get("actions") or []
            extra = f" (+{len(actions) - 1} more)" if len(actions) > 1 else ""
            print(f"[all-profit] rotation suggest: {top}{extra}", flush=True)
    except Exception:
        pass


def _exchange_loop(interval: int, auto_sweep: bool, profile: str, stop: threading.Event) -> None:
    print(f"[all-profit] exchange loop interval={interval}s profile={profile} mode={daemon_mode_label()}", flush=True)
    while not stop.is_set():
        try:
            res = _exchange_once(auto_sweep, profile)
            plat = res.get("platform") or {}
            ps = plat.get("profit_pair_search")
            if ps is not None:
                print(f"[all-profit] pair_search {_format_pair_search(ps)}", flush=True)
            summary = _summarize_exchange(res)
            print(f"[all-profit] exchange {summary}", flush=True)
            streak = _track_zero_fill_streak(res)
            _maybe_hot_pair_prefund(res)
            _maybe_auto_rotation(res)
            _write_heartbeat("exchange", summary, extra={"zero_fill_streak": streak})
            try:
                from backend.services.profit_daemon_news_service import maybe_publish_tick_news
                maybe_publish_tick_news("exchange", summary, res=res)
            except Exception:
                pass
        except Exception as exc:
            print(f"[all-profit] exchange error: {exc}", flush=True)
        stop.wait(max(15, interval))


def _fast_loop(interval: int, profile: str, stop: threading.Event) -> None:
    print(f"[all-profit] fast rescan loop interval={interval}s profile={profile}", flush=True)
    while not stop.is_set():
        try:
            res = _extended_once(profile)
            far = (res.get("results") or {}).get("fast_arb_rescan") or {}
            ps = far.get("profit_pair_search")
            if ps is not None:
                print(f"[all-profit] pair_search {_format_pair_search(ps)}", flush=True)
            summary = _summarize_fast(res)
            print(f"[all-profit] fast {summary}", flush=True)
            _write_heartbeat("fast", summary)
        except Exception as exc:
            print(f"[all-profit] fast error: {exc}", flush=True)
        stop.wait(max(15, interval))


def _desk_once() -> Dict[str, Any]:
    from backend.services.exchange_ladder_strategy_improve import run_desk_maintenance_tick

    return run_desk_maintenance_tick()


def _book_once() -> Dict[str, Any]:
    """Daemon-owned resting book: maker quotes + multi-venue ladder."""
    from backend.services.exchange_ladder_service import run_ladder, write_ladder_log
    from backend.services.exchange_maker_quote_service import run_maker_quotes, write_maker_log
    from backend.services.exchange_registry_service import ladder_venues

    # Claim ownership so cron limit-tick skips the same writers (no double-tick).
    os.environ.setdefault("EXCHANGE_DAEMON_OWNS_BOOK", "1")
    out: Dict[str, Any] = {"success": True, "owned_by": "all_profit_daemons"}
    try:
        maker = run_maker_quotes()
        write_maker_log(maker)
        out["maker"] = maker
    except Exception as exc:
        out["maker"] = {"success": False, "error": str(exc)[:180]}
    ladders: Dict[str, Any] = {}
    for venue in ladder_venues():
        try:
            ladder = run_ladder(venue=venue)
            write_ladder_log(ladder)
            ladders[venue] = ladder
        except Exception as exc:
            ladders[venue] = {"success": False, "error": str(exc)[:180], "venue": venue}
    out["ladders"] = ladders
    try:
        from backend.services.profit_trade_stream_service import append_trade

        mk = out.get("maker") or {}
        if mk.get("execute") and not mk.get("error"):
            from backend.services.exchange_maker_quote_service import load_config as load_maker_cfg

            venue = str(mk.get("venue") or load_maker_cfg().get("venue") or "nonkyc")
            open_n = mk.get("open")
            if open_n is None:
                quotes = mk.get("quotes") or []
                open_n = sum(
                    1
                    for q in quotes
                    if isinstance(q, dict) and (q.get("resting") or (q.get("success") and q.get("coid")))
                )
            append_trade(
                strategy="maker",
                message=f"open={open_n} · {venue}",
                mode="live" if mk.get("execute") else "paper",
                delta_usd=0.0,
                extra={"venue": venue, "open": open_n},
            )
        for venue, row in ladders.items():
            if not isinstance(row, dict) or row.get("error"):
                continue
            open_n = row.get("open")
            if open_n is None:
                open_n = row.get("open_orders")
            if open_n is None:
                orders = row.get("orders") or {}
                open_n = len(orders) if isinstance(orders, dict) else 0
            append_trade(
                strategy="ladder",
                message=f"{venue} open={open_n} pnl=${float(row.get('realized_usd') or 0):.2f}",
                mode="live" if row.get("execute") else "paper",
                delta_usd=float(row.get("realized_usd") or 0),
                extra={"venue": venue, "open": open_n},
            )
    except Exception:
        pass
    return out


def _summarize_book(res: Dict[str, Any]) -> str:
    mk = res.get("maker") or {}
    mk_open = mk.get("open")
    if mk_open is None:
        quotes = mk.get("quotes") or mk.get("placed") or []
        if isinstance(quotes, list):
            # Count live/resting quotes, not skipped inventory rows.
            live = [
                q for q in quotes
                if isinstance(q, dict) and (q.get("success") or q.get("resting") or q.get("coid"))
            ]
            mk_open = len(live) if live else len(quotes)
        else:
            mk_open = "?"
    parts = [
        f"maker_exec={bool(mk.get('execute'))}",
        f"maker_open={mk_open}",
    ]
    if mk.get("yielded_to_ladder"):
        parts.append("maker_buys=yielded")
    if mk.get("error"):
        parts.append(f"maker_err={str(mk.get('error'))[:40]}")
    for venue, row in (res.get("ladders") or {}).items():
        if not isinstance(row, dict):
            continue
        if row.get("error"):
            parts.append(f"{venue}_err={str(row.get('error'))[:40]}")
            continue
        open_n = row.get("open")
        if open_n is None:
            open_n = row.get("open_orders")
        if open_n is None:
            orders = row.get("orders") or {}
            open_n = len(orders) if isinstance(orders, dict) else "?"
        parts.append(f"{venue}_open={open_n}")
        if row.get("realized_usd") is not None:
            parts.append(f"{venue}_pnl=${float(row.get('realized_usd') or 0):.2f}")
    return " ".join(parts)


def _feed_loop(stop: threading.Event) -> None:
    """Binance bookTicker → Redis/file bus (blocks until process exit)."""
    from backend.services.exchange_market_feed_service import (
        DEFAULT_SYMBOLS,
        run_feed_forever,
        tech_pack_status,
    )
    from backend.services.exchange_redis_bus import backend_name

    symbols = [s.strip().upper() for s in (os.environ.get("EXCHANGE_FEED_SYMBOLS") or "").split(",") if s.strip()]
    symbols = symbols or list(DEFAULT_SYMBOLS)
    pack = tech_pack_status()
    speed = ",".join(
        name for name in ("orjson", "uvloop", "aiohttp") if (pack.get(name) or {}).get("ok")
    ) or "stdlib"
    print(
        f"[all-profit] market-feed bus={backend_name()} json={pack.get('json')} "
        f"speed=[{speed}] symbols={','.join(symbols)}",
        flush=True,
    )
    _write_heartbeat("feed", f"bus={backend_name()} json={pack.get('json')} speed={speed} symbols={len(symbols)}")
    # run_feed_forever never returns; daemon thread dies with the process.
    while not stop.is_set():
        try:
            run_feed_forever(symbols)
        except Exception as exc:
            print(f"[all-profit] market-feed error: {exc}", flush=True)
            _write_heartbeat("feed", f"error={exc}")
            stop.wait(5)


def _desk_loop(interval: int, stop: threading.Event) -> None:
    print(f"[all-profit] desk maintenance loop interval={interval}s", flush=True)
    while not stop.is_set():
        try:
            res = _desk_once()
            tops = res.get("topups") or []
            sold = sum(1 for t in tops if (t.get("sells") or []) and not t.get("skipped"))
            fm = res.get("fill_model") or {}
            summary = f"topups={len(tops)} sold={sold} fill_model={fm.get('status') or fm.get('reason') or fm.get('error') or '?'}"
            print(f"[all-profit] desk {summary}", flush=True)
            _write_heartbeat("desk", summary)
        except Exception as exc:
            print(f"[all-profit] desk error: {exc}", flush=True)
        stop.wait(max(30, interval))


def _book_loop(interval: int, stop: threading.Event) -> None:
    print(f"[all-profit] book (ladder+maker) loop interval={interval}s", flush=True)
    while not stop.is_set():
        try:
            res = _book_once()
            summary = _summarize_book(res)
            print(f"[all-profit] book {summary}", flush=True)
            _write_heartbeat("book", summary)
        except Exception as exc:
            print(f"[all-profit] book error: {exc}", flush=True)
            _write_heartbeat("book", f"error={exc}")
        stop.wait(max(15, interval))


def _casino_loop(interval: int, dry_run: bool, stop: threading.Event) -> None:
    label = "dry_run" if dry_run else "live"
    print(f"[all-profit] casino loop interval={interval}s {label}", flush=True)
    while not stop.is_set():
        try:
            res = _casino_once(dry_run=dry_run)
            summary = _summarize_casino(res)
            print(f"[all-profit] casino {summary}", flush=True)
            _write_heartbeat("casino", summary)
            try:
                from backend.services.profit_daemon_news_service import maybe_publish_tick_news
                maybe_publish_tick_news("casino", summary, res=res)
            except Exception:
                pass
        except Exception as exc:
            print(f"[all-profit] casino error: {exc}", flush=True)
        stop.wait(max(30, interval))


def _grid_loop(interval: int, stop: threading.Event) -> None:
    print(f"[all-profit] grid loop interval={interval}s", flush=True)
    while not stop.is_set():
        try:
            res = _grid_once()
            summary = _summarize_grid(res)
            print(f"[all-profit] grid {summary}", flush=True)
            _write_heartbeat("grid", summary, extra={"grid": {"open_orders": res.get("ticks")}})
            try:
                from backend.services.profit_daemon_news_service import maybe_publish_tick_news
                res["tick_count"] = len(res.get("ticks") or [])
                maybe_publish_tick_news("grid", summary, res=res)
            except Exception:
                pass
        except Exception as exc:
            print(f"[all-profit] grid error: {exc}", flush=True)
        stop.wait(max(15, interval))


def _stuck_loop(interval: int, stop: threading.Event) -> None:
    print(f"[all-profit] stuck-inventory loop interval={interval}s", flush=True)
    while not stop.is_set():
        try:
            res = _stuck_once(apply_grid=True)
            summary = _summarize_stuck(res)
            print(f"[all-profit] stuck {summary}", flush=True)
            _write_heartbeat("stuck", summary)
            try:
                from backend.services.profit_daemon_news_service import maybe_publish_tick_news
                maybe_publish_tick_news("stuck", summary, res=res)
            except Exception:
                pass
        except Exception as exc:
            print(f"[all-profit] stuck error: {exc}", flush=True)
        stop.wait(max(60, interval))


def _micro_chain_loop(interval: int, stop: threading.Event) -> None:
    print(f"[all-profit] portal micro-chain loop interval={interval}s", flush=True)
    while not stop.is_set():
        try:
            res = _micro_chain_once()
            summary = _summarize_micro(res)
            print(f"[all-profit] micro_chain {summary}", flush=True)
            _write_heartbeat("micro_chain", summary)
            try:
                from backend.services.profit_daemon_news_service import maybe_publish_tick_news
                maybe_publish_tick_news("micro_chain", summary, res=res)
            except Exception:
                pass
        except Exception as exc:
            print(f"[all-profit] micro_chain error: {exc}", flush=True)
        stop.wait(max(30, interval))


def _warm_flask_for_daemons() -> None:
    """Load Flask once before worker threads — avoids parallel blueprint registration.

    Trading daemons run with LITE_APP=1 and do not require SQLAlchemy/Flask. Skip warm by
    default (DAEMON_SKIP_FLASK_WARM=1) so a broken local Flask/SQLAlchemy install cannot
    block exchange/grid/casino loops. Opt in with DAEMON_WARM_FLASK=1 if you need full app.
    """
    skip = os.environ.get("DAEMON_SKIP_FLASK_WARM", "").strip().lower()
    if skip in ("1", "true", "yes", "on"):
        return
    if os.environ.get("LITE_APP", "").strip().lower() in ("1", "true", "yes", "on"):
        if os.environ.get("DAEMON_WARM_FLASK", "").strip().lower() not in ("1", "true", "yes", "on"):
            return
    if os.environ.get("DAEMON_QUIET", "").strip().lower() not in ("1", "true", "yes", "on"):
        return
    try:
        from src.app import create_app

        create_app()
    except Exception as exc:
        print(
            f"[all-profit] WARN Flask warm skipped ({exc!s}) — daemon continues in LITE_APP mode.",
            flush=True,
        )


def main() -> int:
    parser = argparse.ArgumentParser(description="All profit daemons in one process")
    parser.add_argument("--once", action="store_true", help="Single tick and exit")
    parser.add_argument(
        "--profile",
        default="max",
        help="Profit strategy profile: max, standard, fast, live-only, paypal "  # pragma: allowlist secret
             "(default: max; unknown values fall back to max; paypal = max engines + sweep)",
    )
    parser.add_argument("--interval", type=int, default=0, help="Override main exchange interval")
    parser.add_argument("--exchange-interval", type=int, default=0, help="Override exchange interval")
    parser.add_argument("--casino-interval", type=int, default=0, help="Override casino interval")
    parser.add_argument("--skip-casino", action="store_true", help="Exchange engines only")
    parser.add_argument("--skip-exchange", action="store_true", help="Casino agents only")
    parser.add_argument("--skip-grid", action="store_true", help="Do not run grid bot loop")
    parser.add_argument("--skip-stuck", action="store_true", help="Do not run stuck-inventory strategy")
    parser.add_argument("--skip-micro-chain", action="store_true", help="Do not run portal micro-chain loop")
    parser.add_argument("--skip-desk", action="store_true", help="Do not run desk dust/fill-model maintenance")
    parser.add_argument("--skip-book", action="store_true", help="Do not run daemon-owned ladder+maker book loop")
    parser.add_argument("--skip-feed", action="store_true", help="Do not run Binance bookTicker market-feed loop")
    parser.add_argument("--auto-sweep", action="store_true",
                        help="Force PayPal sweep when ready (also set EXCHANGE_AUTO_PAYPAL_SWEEP=1; "
                             "min threshold via EXCHANGE_AUTO_SWEEP_MIN_USD or payout_config min_sweep_usd)")
    parser.add_argument("--casino-dry-run", action="store_true", help="Casino bets simulated only")
    parser.add_argument("--skip-preflight", action="store_true", help="Skip startup health checks")
    parser.add_argument("--json", action="store_true", help="With --once, dump full JSON instead of one-line summary")
    args = parser.parse_args()

    load_dotenv()
    requested_profile = str(os.environ.get("EXCHANGE_PROFIT_PROFILE") or args.profile or "max").strip().lower() or "max"
    profile = resolve_profile(requested_profile)
    interval_key = requested_profile if requested_profile in PROFILE_INTERVALS else profile
    os.environ["EXCHANGE_PROFIT_PROFILE"] = profile
    iv = _resolve_intervals(interval_key, PROFILE_INTERVALS[interval_key])
    ex_iv = args.exchange_interval or args.interval or iv["exchange"]
    cas_iv = args.casino_interval or args.interval or int(os.environ.get("CASINO_AGENT_INTERVAL") or 0) or iv["casino"]
    fast_iv = iv.get("fast") or 0
    grid_iv = int(os.environ.get("EXCHANGE_GRID_INTERVAL") or 0) or iv.get("grid") or 30
    stuck_iv = int(os.environ.get("EXCHANGE_STUCK_INTERVAL") or 0) or iv.get("stuck") or 600
    micro_iv = int(os.environ.get("MN2_MICRO_CHAIN_INTERVAL") or 0) or iv.get("micro") or 120
    desk_iv = int(os.environ.get("EXCHANGE_DESK_INTERVAL") or 0) or iv.get("desk") or 120
    book_iv = int(os.environ.get("EXCHANGE_BOOK_INTERVAL") or 0) or iv.get("book") or 45
    casino_dry_run = _casino_dry_run(args.casino_dry_run)

    from scripts.exchange_master_daemon import _auto_sweep_default

    # paypal alias keeps max engines but arms sweep like the server profile.
    auto_sweep = _auto_sweep_default(args.auto_sweep) or profile == "live-only" or requested_profile == "paypal"
    skip_casino = args.skip_casino or profile == "live-only"

    if args.once:
        _warm_flask_for_daemons()
        out: Dict[str, Any] = {}
        if not args.skip_exchange:
            out["exchange"] = _exchange_once(auto_sweep, profile)
            if not args.skip_grid:
                out["grid"] = _grid_once()
            if not args.skip_stuck:
                out["stuck"] = _stuck_once(apply_grid=True)
            if not args.skip_micro_chain:
                out["micro_chain"] = _micro_chain_once()
            if not args.skip_desk:
                out["desk"] = _desk_once()
            if not args.skip_book:
                out["book"] = _book_once()
        if not skip_casino and not args.skip_exchange:
            out["casino"] = _casino_once(dry_run=casino_dry_run)
        if args.json:
            print(json.dumps(out, indent=2, default=str))
        else:
            if "exchange" in out:
                ex_res = out["exchange"]
                ps = (ex_res.get("platform") or {}).get("profit_pair_search")
                if ps is not None:
                    print(f"[all-profit] pair_search {_format_pair_search(ps)}", flush=True)
                print(f"[all-profit] exchange {_summarize_exchange(ex_res)}", flush=True)
            if "casino" in out:
                print(f"[all-profit] casino {_summarize_casino(out['casino'])}", flush=True)
            if "grid" in out:
                print(f"[all-profit] grid {_summarize_grid(out['grid'])}", flush=True)
            if "stuck" in out:
                print(f"[all-profit] stuck {_summarize_stuck(out['stuck'])}", flush=True)
            if "micro_chain" in out:
                print(f"[all-profit] micro_chain {_summarize_micro(out['micro_chain'])}", flush=True)
            if "desk" in out:
                fm = (out["desk"].get("fill_model") or {})
                print(
                    f"[all-profit] desk topups={len(out['desk'].get('topups') or [])} "
                    f"fill_model={fm.get('status') or fm.get('reason') or fm.get('error') or '?'}",
                    flush=True,
                )
            if "book" in out:
                print(f"[all-profit] book {_summarize_book(out['book'])}", flush=True)
        return 0 if out else 1

    stop = threading.Event()
    threads: list[threading.Thread] = []

    unified = os.environ.get("UNIFIED_TRADING_DAEMON", "").strip() in ("1", "true", "yes")
    brand = (os.environ.get("PROFIT_DAEMON_BRAND") or "").strip()
    if not brand and os.environ.get("PROFIT_DAEMON_JON", "").strip() in ("1", "true", "yes"):
        brand = "The Profit Daemon Jon"
    print("=" * 72)
    if brand:
        print(f"{brand} — UNIFIED trading daemon" if unified else f"{brand} — ALL profit engines")
    else:
        print("MasterNoder — UNIFIED trading daemon (single process)" if unified else "MasterNoder — ALL profit daemons (single process)")
    print(f"  profile={profile} mode={daemon_mode_label()} auto_sweep={auto_sweep}")
    if not args.skip_exchange:
        print("  exchange engines:")
        print("    - spatial arb + AI + cross-trade + extended + fleet")
        print(f"    interval={ex_iv}s")
        if fast_iv:
            print(f"    fast rescan interval={fast_iv}s")
        if not args.skip_grid:
            print(f"  grid market-maker interval={grid_iv}s")
        if not args.skip_stuck:
            print(f"  stuck inventory → grid strategy interval={stuck_iv}s")
        if not args.skip_micro_chain:
            print(f"  portal micro-chain (MN2) interval={micro_iv}s")
        if not args.skip_desk:
            print(f"  desk dust/fill-model interval={desk_iv}s")
        if not args.skip_book:
            print(f"  book ladder+maker interval={book_iv}s (daemon-owned)")
        if not args.skip_feed:
            print("  market-feed Binance bookTicker → Redis/file bus")
    if not skip_casino and not args.skip_exchange:
        dr = "dry_run" if casino_dry_run else "live"
        print(f"  casino agents ({cas_iv}s, {dr})")
    print("=" * 72)

    # Optional Prometheus scrape endpoint (no-op when prometheus_client missing).
    try:
        from backend.services.exchange_metrics_service import start_metrics_server

        metrics = start_metrics_server()
        if metrics.get("ok"):
            print(f"  metrics :{metrics.get('port')} (prometheus)", flush=True)
        else:
            print(f"  metrics skipped ({metrics.get('error')})", flush=True)
    except Exception as exc:
        print(f"  metrics skipped ({exc})", flush=True)

    if not args.skip_exchange:
        threads.append(threading.Thread(
            target=_exchange_loop, args=(ex_iv, auto_sweep, profile, stop), name="exchange", daemon=True,
        ))
        if fast_iv:
            threads.append(threading.Thread(
                target=_fast_loop, args=(fast_iv, profile, stop), name="fast", daemon=True,
            ))
        if not args.skip_grid:
            threads.append(threading.Thread(
                target=_grid_loop, args=(grid_iv, stop), name="grid", daemon=True,
            ))
        if not args.skip_stuck:
            threads.append(threading.Thread(
                target=_stuck_loop, args=(stuck_iv, stop), name="stuck", daemon=True,
            ))
        if not args.skip_micro_chain:
            threads.append(threading.Thread(
                target=_micro_chain_loop, args=(micro_iv, stop), name="micro_chain", daemon=True,
            ))
        if not args.skip_desk:
            threads.append(threading.Thread(
                target=_desk_loop, args=(desk_iv, stop), name="desk", daemon=True,
            ))
        if not args.skip_book:
            threads.append(threading.Thread(
                target=_book_loop, args=(book_iv, stop), name="book", daemon=True,
            ))
        if not args.skip_feed:
            threads.append(threading.Thread(
                target=_feed_loop, args=(stop,), name="feed", daemon=True,
            ))
    if not skip_casino and not args.skip_exchange:
        threads.append(threading.Thread(
            target=_casino_loop, args=(cas_iv, casino_dry_run, stop), name="casino", daemon=True,
        ))

    if not threads:
        print("Nothing to run.")
        return 1

    if not args.skip_preflight:
        from scripts.daemon_preflight import format_preflight, run_preflight
        pf = run_preflight()
        print(format_preflight(pf), flush=True)

    _warm_flask_for_daemons()
    try:
        pulse = level_pulse()
        if pulse.get("log"):
            print(pulse["log"], flush=True)
    except Exception as exc:
        print(f"[all-profit] level pulse skipped: {exc}", flush=True)

    for t in threads:
        t.start()

    print("[all-profit] running — Ctrl+C to stop", flush=True)
    try:
        while True:
            stop.wait(timeout=30)
            try:
                pulse = level_pulse()
                if pulse.get("log"):
                    print(pulse["log"], flush=True)
            except Exception as exc:
                print(f"[all-profit] level pulse skipped: {exc}", flush=True)
            if stop.is_set():
                break
            dead = [t.name for t in threads if not t.is_alive()]
            if dead:
                print(f"[all-profit] ERROR worker thread(s) died: {', '.join(dead)}", flush=True)
                stop.set()
                break
    except KeyboardInterrupt:
        print("\n[all-profit] stopping...", flush=True)
        stop.set()
    for t in threads:
        t.join(timeout=5)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
