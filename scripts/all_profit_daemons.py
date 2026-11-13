#!/usr/bin/env python3
"""Run every local profit daemon in one process (exchange + grid + stuck + casino + micro-chain).

Exchange tick (via exchange_master_daemon.run_once):
  - Cross-venue arbitrage (6+ paper agents + live Binance/NonKYC)
  - AI multi-venue trader (18 symbols)
  - Internal cross-trade bots (7 rotation agents)
  - Extended strategies (stablecoin peg, triangular, meme, defi, payments)
  - User marketplace agents, sales pool, mesh matcher, treasury liquidity
  - PayPal auto-sweep when profit pool is ready

Casino tick (via casino_agent_daemon.run_once):
  - Autonomous casino agents (Nova, Luna, Sage, Ember, Iris)

Profiles (EXCHANGE_PROFIT_PROFILE env or --profile):
  max       — all extended strategies + 120s fast rescan loop
  standard  — core extended strategies (default)
  fast      — shorter intervals, aggressive scans
  live-only — exchange live farm only, no casino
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

PROFILE_INTERVALS = {
    "max": {"exchange": 300, "casino": 300, "fast": 120, "grid": 30, "stuck": 600, "micro": 120, "dual_farm": 45, "circles": 60, "hunter": 20, "pbook": 25, "head": 45, "courier": 60, "latch": 20, "closer": 45, "executor": 30, "datamaxi": 45, "basis": 120, "swing": 300, "momentum": 60, "vwap": 90},
    "standard": {"exchange": 300, "casino": 300, "fast": 0, "grid": 45, "stuck": 900, "micro": 180, "dual_farm": 60, "circles": 90, "hunter": 30, "pbook": 45, "head": 60, "courier": 90, "latch": 30, "closer": 60, "executor": 45, "datamaxi": 60, "basis": 180, "swing": 600, "momentum": 90, "vwap": 120},
    "fast": {"exchange": 120, "casino": 180, "fast": 90, "grid": 25, "stuck": 480, "micro": 90, "dual_farm": 30, "circles": 45, "hunter": 15, "pbook": 20, "head": 30, "courier": 45, "latch": 15, "closer": 30, "executor": 20, "datamaxi": 30, "basis": 90, "swing": 180, "momentum": 45, "vwap": 60},
    "live-only": {"exchange": 180, "casino": 0, "fast": 120, "grid": 30, "stuck": 600, "micro": 120, "dual_farm": 30, "circles": 60, "hunter": 15, "pbook": 20, "head": 45, "courier": 45, "latch": 15, "closer": 30, "executor": 25, "datamaxi": 40, "basis": 120, "swing": 300, "momentum": 60, "vwap": 90},
}

# Aggressive live-profit mode (set EXCHANGE_LIVE_PROFIT_MAX=1 in .env)
_LIVE_PROFIT_MAX_INTERVALS = {
    "exchange": 120, "casino": 300, "fast": 60, "grid": 25, "stuck": 480, "micro": 90, "dual_farm": 30, "circles": 45, "hunter": 15, "pbook": 20, "head": 30, "courier": 45, "latch": 15, "closer": 30, "executor": 20, "datamaxi": 40, "basis": 90, "swing": 240, "momentum": 45, "vwap": 60,
}


def _resolve_intervals(profile: str, iv: dict) -> dict:
    if os.environ.get("EXCHANGE_LIVE_PROFIT_MAX", "").strip().lower() in ("1", "true", "yes", "on"):
        if profile in ("max", "fast", "live-only"):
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
    oo = sum(int(t.get("open_orders") or 0) for t in ticks if isinstance(t, dict))
    parts = [
        "leg=grid",
        f"live={not res.get('skipped')}",
        f"ticks={len(ticks)}",
        f"open_orders={oo}",
        f"realized=${float(res.get('realized_pnl_usd') or 0):.2f}",
    ]
    thin = res.get("thin_quote_venues") or []
    if thin:
        parts.append(f"thin_quote={','.join(thin)}")
    paused = res.get("paused_venues") or []
    if paused and not thin:
        parts.append(f"paused={','.join(paused)}")
    qa = res.get("quarantined_assets") or []
    if qa:
        parts.append(f"quarantine={len(qa)}")
    if res.get("universe_shrunk"):
        parts.append(f"universe={res.get('targets_ticked', 0)}/-{res.get('universe_skipped', 0)}")
    if res.get("reseed_venues"):
        parts.append(f"reseed={','.join(res.get('reseed_venues') or [])}")
    if res.get("reason"):
        parts.append(f"reason={res.get('reason')}")
    return " ".join(parts)


def _summarize_head(res: Dict[str, Any]) -> str:
    return str(res.get("summary") or f"dec={len(res.get('decisions') or [])}")


def _head_once() -> Dict[str, Any]:
    from backend.services.exchange_profit_head_service import run_head_tick
    return run_head_tick(force=True)


def _head_loop(interval: int, stop: threading.Event) -> None:
    print(f"[all-profit] head interval={interval}s (steer arms+legs)", flush=True)
    while not stop.is_set():
        try:
            res = _head_once()
            summary = _summarize_head(res)
            print(f"[all-profit] head {summary}", flush=True)
            _write_heartbeat("head", summary, extra={"head": res.get("limbs")})
        except Exception as exc:
            print(f"[all-profit] head error: {exc}", flush=True)
        stop.wait(max(15, interval))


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


def _summarize_hunter(res: Dict[str, Any]) -> str:
    top = res.get("top") or {}
    assigns = res.get("assignments") or []
    parts = [
        f"assign={'+'.join(assigns) if assigns else 'hunt'}",
        f"exec={'yes' if res.get('executed') else 'no'}",
        f"univ={res.get('universe_size', 0)}",
        f"qual={res.get('qualifying', 0)}",
    ]
    if top.get("net_bps") is not None:
        parts.append(f"best={float(top['net_bps']):.1f}bps")
        if top.get("est_profit_usd") is not None:
            parts.append(f"${float(top['est_profit_usd']):.4f}")
        parts.append(f"sym={top.get('symbol') or '?'}")
        parts.append(f"route={top.get('buy_venue') or '?'}→{top.get('sell_venue') or '?'}")
    bf = res.get("backfill")
    if isinstance(bf, dict):
        if bf.get("raised_usd"):
            parts.append(f"backfill=${float(bf['raised_usd']):.2f}")
        else:
            parts.append(f"backfill={bf.get('reason') or ('ok' if bf.get('success') else 'no')}")
    tech = res.get("technique_executor")
    if isinstance(tech, dict) and tech.get("applied"):
        parts.append(f"tech={'+'.join(str(t) for t in tech['applied'][:3])}")
    if res.get("prefund"):
        pref = res["prefund"]
        if pref.get("success"):
            parts.append("prefund=ok")
        elif pref.get("steps"):
            parts.append("prefund=tried")
    if res.get("skip_reason"):
        parts.append(f"skip={res.get('skip_reason')}")
    if res.get("skipped"):
        parts.append(f"disabled={res.get('reason')}")
    return " ".join(parts)


def _summarize_executor(res: Dict[str, Any]) -> str:
    return str(res.get("summary") or f"ready={'yes' if res.get('ready') else 'no'} skip={res.get('skip_reason') or '-'}")


def _executor_loop(interval: int, stop: threading.Event) -> None:
    print(f"[all-profit] technique-executor interval={interval}s (pbook tech → live apply)", flush=True)
    while not stop.is_set():
        try:
            from backend.services.exchange_technique_executor_service import run_technique_executor_tick

            res = run_technique_executor_tick()
            summary = _summarize_executor(res)
            print(f"[all-profit] executor {summary}", flush=True)
            _write_heartbeat("executor", summary)
        except Exception as exc:
            print(f"[all-profit] executor error: {exc}", flush=True)
        stop.wait(max(15, interval))


def _summarize_datamaxi(res: Dict[str, Any]) -> str:
    return str(res.get("summary") or f"qual={res.get('qualifying_count', 0)} hand={res.get('handed_to_hunter')}")


def _datamaxi_loop(interval: int, stop: threading.Event) -> None:
    print(f"[all-profit] datamaxi CEX-CEX playbook interval={interval}s", flush=True)
    while not stop.is_set():
        try:
            from backend.services.exchange_datamaxi_cex_spread_service import run_datamaxi_cex_spread_tick

            res = run_datamaxi_cex_spread_tick()
            summary = _summarize_datamaxi(res)
            print(f"[all-profit] datamaxi {summary}", flush=True)
            _write_heartbeat("datamaxi", summary)
        except Exception as exc:
            print(f"[all-profit] datamaxi error: {exc}", flush=True)
        stop.wait(max(20, interval))


def _summarize_basis(res: Dict[str, Any]) -> str:
    return str(res.get("summary") or f"act={res.get('actionable_count', 0)} skip={res.get('skip_reason') or '-'}")


def _basis_loop(interval: int, stop: threading.Event) -> None:
    print(f"[all-profit] funding-basis arm interval={interval}s (spot-perp / funding)", flush=True)
    while not stop.is_set():
        try:
            from backend.services.exchange_funding_basis_arm_service import run_funding_basis_tick

            res = run_funding_basis_tick()
            summary = _summarize_basis(res)
            print(f"[all-profit] basis {summary}", flush=True)
            _write_heartbeat("basis", summary)
        except Exception as exc:
            print(f"[all-profit] basis error: {exc}", flush=True)
        stop.wait(max(30, interval))


def _summarize_swing(res: Dict[str, Any]) -> str:
    return str(res.get("summary") or f"levels={res.get('count', 0)}")


def _swing_loop(interval: int, stop: threading.Event) -> None:
    print(f"[all-profit] precision-swing interval={interval}s (pivot S/R discipline)", flush=True)
    while not stop.is_set():
        try:
            from backend.services.exchange_precision_swing_service import run_precision_swing_tick

            res = run_precision_swing_tick()
            summary = _summarize_swing(res)
            print(f"[all-profit] swing {summary}", flush=True)
            _write_heartbeat("swing", summary)
        except Exception as exc:
            print(f"[all-profit] swing error: {exc}", flush=True)
        stop.wait(max(60, interval))


def _summarize_momentum(res: Dict[str, Any]) -> str:
    return str(res.get("summary") or res.get("skip_reason") or "ok")


def _momentum_loop(interval: int, stop: threading.Event) -> None:
    print(f"[all-profit] momentum arm interval={interval}s (volume burst + tight stop)", flush=True)
    while not stop.is_set():
        try:
            from backend.services.exchange_momentum_arm_service import run_momentum_tick

            res = run_momentum_tick()
            summary = _summarize_momentum(res)
            print(f"[all-profit] momentum {summary}", flush=True)
            _write_heartbeat("momentum", summary)
        except Exception as exc:
            print(f"[all-profit] momentum error: {exc}", flush=True)
        stop.wait(max(20, interval))


def _summarize_vwap(res: Dict[str, Any]) -> str:
    return str(res.get("summary") or res.get("skip_reason") or "ok")


def _vwap_loop(interval: int, stop: threading.Event) -> None:
    print(f"[all-profit] VWAP levels interval={interval}s (intraday S/R vs day volume)", flush=True)
    while not stop.is_set():
        try:
            from backend.services.exchange_vwap_arm_service import run_vwap_tick

            res = run_vwap_tick()
            summary = _summarize_vwap(res)
            print(f"[all-profit] vwap {summary}", flush=True)
            _write_heartbeat("vwap", summary)
        except Exception as exc:
            print(f"[all-profit] vwap error: {exc}", flush=True)
        stop.wait(max(30, interval))


def _hunter_loop(interval: int, stop: threading.Event) -> None:
    print(f"[all-profit] spread-hunter arm interval={interval}s (wide BN↔NK catalog)", flush=True)
    while not stop.is_set():
        try:
            from backend.services.exchange_spread_hunter_arm_service import run_spread_hunter_tick

            res = run_spread_hunter_tick()
            summary = _summarize_hunter(res)
            print(f"[all-profit] hunter {summary}", flush=True)
            _write_heartbeat("hunter", summary)
        except Exception as exc:
            print(f"[all-profit] hunter error: {exc}", flush=True)
        stop.wait(max(10, interval))


def _summarize_courier(res: Dict[str, Any]) -> str:
    return str(res.get("summary") or f"moved={'yes' if res.get('moved') else 'no'} skip={res.get('skip_reason') or '-'}")


def _courier_loop(interval: int, stop: threading.Event) -> None:
    print(f"[all-profit] courier arm interval={interval}s (BN↔NK quote balance)", flush=True)
    while not stop.is_set():
        try:
            from backend.services.exchange_courier_arm_service import run_courier_tick

            res = run_courier_tick()
            summary = _summarize_courier(res)
            print(f"[all-profit] courier {summary}", flush=True)
            _write_heartbeat("courier", summary)
        except Exception as exc:
            print(f"[all-profit] courier error: {exc}", flush=True)
        stop.wait(max(20, interval))


def _summarize_latch(res: Dict[str, Any]) -> str:
    return str(res.get("summary") or f"pending={res.get('pending', 0)} fired={'yes' if res.get('fired') else 'no'}")


def _latch_loop(interval: int, stop: threading.Event) -> None:
    print(f"[all-profit] latch sniper interval={interval}s (skew wait→strike)", flush=True)
    while not stop.is_set():
        try:
            from backend.services.exchange_latch_sniper_service import run_latch_tick

            res = run_latch_tick()
            summary = _summarize_latch(res)
            print(f"[all-profit] latch {summary}", flush=True)
            _write_heartbeat("latch", summary)
        except Exception as exc:
            print(f"[all-profit] latch error: {exc}", flush=True)
        stop.wait(max(10, interval))


def _summarize_closer(res: Dict[str, Any]) -> str:
    return str(res.get("summary") or f"open={res.get('open_after', 0)} closed={res.get('closed', 0)} dust={res.get('dust_sold', 0)}")


def _closer_loop(interval: int, stop: threading.Event) -> None:
    print(f"[all-profit] closer claw interval={interval}s (half-legs + dust)", flush=True)
    while not stop.is_set():
        try:
            from backend.services.exchange_closer_claw_service import run_closer_tick

            res = run_closer_tick()
            summary = _summarize_closer(res)
            print(f"[all-profit] closer {summary}", flush=True)
            _write_heartbeat("closer", summary)
        except Exception as exc:
            print(f"[all-profit] closer error: {exc}", flush=True)
        stop.wait(max(15, interval))


def _summarize_pbook(res: Dict[str, Any]) -> str:
    best = res.get("best") or ((res.get("top5") or [{}])[0] if res.get("top5") else {})
    parts = [
        f"deals={res.get('deal_count', 0)}",
        f"qual={res.get('qualifying_count', 0)}",
    ]
    if best.get("net_bps") is not None:
        parts.append(f"best={float(best['net_bps']):.1f}bps")
        if best.get("est_profit_usd") is not None:
            parts.append(f"${float(best['est_profit_usd']):.4f}")
        parts.append(f"sym={best.get('symbol') or '?'}")
        parts.append(f"tech={best.get('best_technique') or '?'}")
    if res.get("applied"):
        parts.append(f"applied={res['applied'].get('technique')}")
    if res.get("ready_to_exec"):
        parts.append("ready=yes")
    if res.get("skip_reason"):
        parts.append(f"skip={res.get('skip_reason')}")
    if res.get("skipped"):
        parts.append(f"disabled={res.get('reason')}")
    return " ".join(parts)


def _pbook_loop(interval: int, stop: threading.Event) -> None:
    print(f"[all-profit] profit-order-book leg interval={interval}s (top5 + ledger + techniques)", flush=True)
    while not stop.is_set():
        try:
            from backend.services.exchange_profit_order_book_service import run_profit_order_book_tick

            res = run_profit_order_book_tick()
            summary = _summarize_pbook(res)
            print(f"[all-profit] pbook {summary}", flush=True)
            _write_heartbeat("pbook", summary)
        except Exception as exc:
            print(f"[all-profit] pbook error: {exc}", flush=True)
        stop.wait(max(10, interval))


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


def _maybe_cycle_circles() -> None:
    """Always estimate BN↔NK circle profit; execute only when edge clears big-profit gate."""
    try:
        from backend.services.venue_cycle_circles_service import maybe_auto_cycle_circles

        outcome = maybe_auto_cycle_circles(force=False)
        if outcome.get("skipped") and outcome.get("reason") in ("throttled", "circles_disabled"):
            return
        best = outcome.get("best_net_bps")
        est = outcome.get("est_arb_profit_usd")
        big = outcome.get("big_profit_count")
        print(
            f"[all-profit] circles plan best={best}bps est=${est} "
            f"profitable={outcome.get('profitable_count')} big={big} "
            f"auto={outcome.get('auto_execute')}",
            flush=True,
        )
        if outcome.get("skipped_exec") and outcome.get("skipped_exec") != "no_big_profit":
            print(
                f"[all-profit] circles skip_exec reason={outcome.get('skipped_exec')} "
                f"top={outcome.get('top_candidate')}",
                flush=True,
            )
        for row in outcome.get("executed") or []:
            ok = row.get("success")
            print(
                f"[all-profit] circles exec {row.get('direction')} {row.get('symbol')} "
                f"net={row.get('net_bps')}bps est=${row.get('est_profit_usd')} success={ok}",
                flush=True,
            )
    except Exception as exc:
        print(f"[all-profit] circles error: {exc}", flush=True)


def _circles_loop(interval: int, stop: threading.Event) -> None:
    print(f"[all-profit] cycle-circles loop interval={interval}s (plan always; exec on big profit)", flush=True)
    while not stop.is_set():
        _maybe_cycle_circles()
        stop.wait(max(20, interval))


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
            _maybe_cycle_circles()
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
        stop.wait(max(30, interval))


def _summarize_dual_farm(res: Dict[str, Any]) -> str:
    top = res.get("top") or {}
    parts = [
        f"exec={'yes' if res.get('executed') else 'no'}",
        f"qual={res.get('external_qualifying', 0)}",
    ]
    if top.get("net_bps") is not None:
        parts.append(f"best={float(top['net_bps']):.1f}bps")
        parts.append(f"sym={top.get('symbol') or '?'}")
        route = f"{top.get('buy_venue') or '?'}→{top.get('sell_venue') or '?'}"
        parts.append(f"route={route}")
    if res.get("prefund"):
        pref = res["prefund"]
        if pref.get("action") == "prefund_sell":
            parts.append(f"prefund={pref.get('symbol')}:${pref.get('sell_usd')}")
        elif pref.get("reason"):
            parts.append(f"prefund={pref.get('reason')}")
    if res.get("skip_reason"):
        parts.append(f"skip={res.get('skip_reason')}")
    if res.get("skipped"):
        parts.append(f"disabled={res.get('reason')}")
    return " ".join(parts)


def _dual_farm_loop(interval: int, stop: threading.Event) -> None:
    print(f"[all-profit] dual-farm arm interval={interval}s (BN↔NK + prefund)", flush=True)
    while not stop.is_set():
        try:
            from backend.services.exchange_dual_farm_arm_service import run_dual_farm_arm_tick

            res = run_dual_farm_arm_tick()
            summary = _summarize_dual_farm(res)
            print(f"[all-profit] dual_farm {summary}", flush=True)
            _write_heartbeat("dual_farm", summary)
        except Exception as exc:
            print(f"[all-profit] dual_farm error: {exc}", flush=True)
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
    print(f"[all-profit] grid leg interval={interval}s (maker stance)", flush=True)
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
    parser.add_argument("--profile", choices=["max", "standard", "fast", "live-only"], default="max",
                        help="Profit strategy profile (default: max = everything)")
    parser.add_argument("--interval", type=int, default=0, help="Override main exchange interval")
    parser.add_argument("--exchange-interval", type=int, default=0, help="Override exchange interval")
    parser.add_argument("--casino-interval", type=int, default=0, help="Override casino interval")
    parser.add_argument("--skip-casino", action="store_true", help="Exchange engines only")
    parser.add_argument("--skip-exchange", action="store_true", help="Casino agents only")
    parser.add_argument("--skip-grid", action="store_true", help="Do not run grid bot loop")
    parser.add_argument("--skip-stuck", action="store_true", help="Do not run stuck-inventory strategy")
    parser.add_argument("--skip-micro-chain", action="store_true", help="Do not run portal micro-chain loop")
    parser.add_argument(
        "--skip-hunter",
        action="store_true",
        help="Do not run spread-hunter arm (wide BN↔NK catalog hunt)",
    )
    parser.add_argument(
        "--skip-pbook",
        action="store_true",
        help="Do not run profit order-book leg (top5 hitlist + ledger + techniques)",
    )
    parser.add_argument(
        "--skip-dual-farm",
        action="store_true",
        help="Do not run dedicated Binance↔NonKYC dual-farm arm",
    )
    parser.add_argument(
        "--skip-head",
        action="store_true",
        help="Do not run profit head (steer arms+legs, kill-shots, learning)",
    )
    parser.add_argument(
        "--skip-courier",
        action="store_true",
        help="Do not run courier arm (BN↔NK quote balancer)",
    )
    parser.add_argument(
        "--skip-latch",
        action="store_true",
        help="Do not run latch sniper (skew wait→strike)",
    )
    parser.add_argument(
        "--skip-closer",
        action="store_true",
        help="Do not run closer claw (half-legs + dust harvest)",
    )
    parser.add_argument(
        "--skip-executor",
        action="store_true",
        help="Do not run technique executor loop (pbook tech → live apply)",
    )
    parser.add_argument(
        "--skip-datamaxi",
        action="store_true",
        help="Do not run DataMaxi CEX-CEX spread playbook limb",
    )
    parser.add_argument(
        "--skip-basis",
        action="store_true",
        help="Do not run Hummingbot-style funding/basis arm",
    )
    parser.add_argument(
        "--skip-swing",
        action="store_true",
        help="Do not run precision level swing TA limb",
    )
    parser.add_argument(
        "--skip-momentum",
        action="store_true",
        help="Do not run momentum volume-burst arm",
    )
    parser.add_argument(
        "--skip-vwap",
        action="store_true",
        help="Do not run VWAP intraday levels limb",
    )
    parser.add_argument(
        "--skip-feed",
        action="store_true",
        help="Accepted for systemd start scripts when exchange-feed runs as a separate unit (no-op here)",
    )
    parser.add_argument("--auto-sweep", action="store_true",
                        help="Force PayPal sweep when ready (also set EXCHANGE_AUTO_PAYPAL_SWEEP=1; "
                             "min threshold via EXCHANGE_AUTO_SWEEP_MIN_USD or payout_config min_sweep_usd)")
    parser.add_argument("--casino-dry-run", action="store_true", help="Casino bets simulated only")
    parser.add_argument("--skip-preflight", action="store_true", help="Skip startup health checks")
    parser.add_argument("--json", action="store_true", help="With --once, dump full JSON instead of one-line summary")
    args = parser.parse_args()

    load_dotenv()
    profile = os.environ.get("EXCHANGE_PROFIT_PROFILE") or args.profile
    os.environ["EXCHANGE_PROFIT_PROFILE"] = profile
    iv = _resolve_intervals(profile, PROFILE_INTERVALS.get(profile, PROFILE_INTERVALS["standard"]))
    ex_iv = args.exchange_interval or args.interval or iv["exchange"]
    cas_iv = args.casino_interval or args.interval or int(os.environ.get("CASINO_AGENT_INTERVAL") or 0) or iv["casino"]
    fast_iv = iv.get("fast") or 0
    grid_iv = int(os.environ.get("EXCHANGE_GRID_INTERVAL") or 0) or iv.get("grid") or 30
    stuck_iv = int(os.environ.get("EXCHANGE_STUCK_INTERVAL") or 0) or iv.get("stuck") or 600
    micro_iv = int(os.environ.get("MN2_MICRO_CHAIN_INTERVAL") or 0) or iv.get("micro") or 120
    circles_iv = int(os.environ.get("CYCLE_CIRCLES_INTERVAL_SEC") or 0) or iv.get("circles") or 60
    hunter_iv = int(os.environ.get("SPREAD_HUNTER_INTERVAL_SEC") or 0) or iv.get("hunter") or 20
    pbook_iv = int(os.environ.get("PROFIT_BOOK_INTERVAL_SEC") or 0) or iv.get("pbook") or 25
    dual_iv = int(os.environ.get("DUAL_FARM_INTERVAL_SEC") or 0) or iv.get("dual_farm") or 0
    head_iv = int(os.environ.get("PROFIT_HEAD_INTERVAL_SEC") or 0) or iv.get("head") or 45
    courier_iv = int(os.environ.get("COURIER_INTERVAL_SEC") or 0) or iv.get("courier") or 60
    latch_iv = int(os.environ.get("LATCH_INTERVAL_SEC") or 0) or iv.get("latch") or 20
    closer_iv = int(os.environ.get("CLOSER_INTERVAL_SEC") or 0) or iv.get("closer") or 45
    executor_iv = int(os.environ.get("TECH_EXECUTOR_INTERVAL_SEC") or 0) or iv.get("executor") or 30
    datamaxi_iv = int(os.environ.get("DATAMAXI_INTERVAL_SEC") or 0) or iv.get("datamaxi") or 45
    basis_iv = int(os.environ.get("FUNDING_BASIS_INTERVAL_SEC") or 0) or iv.get("basis") or 120
    swing_iv = int(os.environ.get("PRECISION_SWING_INTERVAL_SEC") or 0) or iv.get("swing") or 300
    momentum_iv = int(os.environ.get("MOMENTUM_INTERVAL_SEC") or 0) or iv.get("momentum") or 60
    vwap_iv = int(os.environ.get("VWAP_INTERVAL_SEC") or 0) or iv.get("vwap") or 90
    casino_dry_run = _casino_dry_run(args.casino_dry_run)

    from scripts.exchange_master_daemon import _auto_sweep_default

    auto_sweep = _auto_sweep_default(args.auto_sweep) or profile == "live-only"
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
            if not args.skip_dual_farm:
                from backend.services.exchange_dual_farm_arm_service import run_dual_farm_arm_tick

                out["dual_farm"] = run_dual_farm_arm_tick(force=True)
            if not args.skip_hunter:
                from backend.services.exchange_spread_hunter_arm_service import run_spread_hunter_tick

                out["hunter"] = run_spread_hunter_tick(force=True)
            if not args.skip_pbook:
                from backend.services.exchange_profit_order_book_service import run_profit_order_book_tick

                out["pbook"] = run_profit_order_book_tick(force=True)
            if not args.skip_head:
                out["head"] = _head_once()
            if not args.skip_courier:
                from backend.services.exchange_courier_arm_service import run_courier_tick

                out["courier"] = run_courier_tick(force=True)
            if not args.skip_latch:
                from backend.services.exchange_latch_sniper_service import run_latch_tick

                out["latch"] = run_latch_tick(force=True)
            if not args.skip_closer:
                from backend.services.exchange_closer_claw_service import run_closer_tick

                out["closer"] = run_closer_tick(force=True)
            if not args.skip_executor:
                from backend.services.exchange_technique_executor_service import run_technique_executor_tick

                out["executor"] = run_technique_executor_tick(force=True)
            if not args.skip_datamaxi:
                from backend.services.exchange_datamaxi_cex_spread_service import run_datamaxi_cex_spread_tick

                out["datamaxi"] = run_datamaxi_cex_spread_tick(force=True)
            if not args.skip_basis:
                from backend.services.exchange_funding_basis_arm_service import run_funding_basis_tick

                out["basis"] = run_funding_basis_tick(force=True)
            if not args.skip_swing:
                from backend.services.exchange_precision_swing_service import run_precision_swing_tick

                out["swing"] = run_precision_swing_tick(force=True)
            if not args.skip_momentum:
                from backend.services.exchange_momentum_arm_service import run_momentum_tick

                out["momentum"] = run_momentum_tick(force=True)
            if not args.skip_vwap:
                from backend.services.exchange_vwap_arm_service import run_vwap_tick

                out["vwap"] = run_vwap_tick(force=True)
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
            if "dual_farm" in out:
                print(f"[all-profit] dual_farm {_summarize_dual_farm(out['dual_farm'])}", flush=True)
            if "hunter" in out:
                print(f"[all-profit] hunter {_summarize_hunter(out['hunter'])}", flush=True)
            if "pbook" in out:
                print(f"[all-profit] pbook {_summarize_pbook(out['pbook'])}", flush=True)
            if "head" in out:
                print(f"[all-profit] head {_summarize_head(out['head'])}", flush=True)
            if "courier" in out:
                print(f"[all-profit] courier {_summarize_courier(out['courier'])}", flush=True)
            if "latch" in out:
                print(f"[all-profit] latch {_summarize_latch(out['latch'])}", flush=True)
            if "closer" in out:
                print(f"[all-profit] closer {_summarize_closer(out['closer'])}", flush=True)
            if "executor" in out:
                print(f"[all-profit] executor {_summarize_executor(out['executor'])}", flush=True)
            if "datamaxi" in out:
                print(f"[all-profit] datamaxi {_summarize_datamaxi(out['datamaxi'])}", flush=True)
            if "basis" in out:
                print(f"[all-profit] basis {_summarize_basis(out['basis'])}", flush=True)
            if "swing" in out:
                print(f"[all-profit] swing {_summarize_swing(out['swing'])}", flush=True)
            if "momentum" in out:
                print(f"[all-profit] momentum {_summarize_momentum(out['momentum'])}", flush=True)
            if "vwap" in out:
                print(f"[all-profit] vwap {_summarize_vwap(out['vwap'])}", flush=True)
        return 0 if out else 1

    stop = threading.Event()
    threads: list[threading.Thread] = []

    unified = os.environ.get("UNIFIED_TRADING_DAEMON", "").strip() in ("1", "true", "yes")
    print("=" * 72)
    print("MasterNoder — UNIFIED trading daemon (single process)" if unified else "MasterNoder — ALL profit daemons (single process)")
    print(f"  profile={profile} mode={daemon_mode_label()} auto_sweep={auto_sweep}")
    if not args.skip_exchange:
        print("  exchange engines:")
        print("    - spatial arb + AI + cross-trade + extended + fleet")
        print(f"    interval={ex_iv}s")
        if fast_iv:
            print(f"    fast rescan interval={fast_iv}s")
        dual_iv = iv.get("dual_farm") or 0
        env_dual = os.environ.get("DUAL_FARM_INTERVAL_SEC", "").strip()
        if env_dual:
            try:
                dual_iv = int(float(env_dual))
            except ValueError:
                pass
        if dual_iv and not args.skip_dual_farm:
            print(f"  dual-farm arm (BN↔NK live + prefund) interval={dual_iv}s")
        if not args.skip_grid:
            print(f"  grid leg (maker stance) interval={grid_iv}s")
        if not args.skip_stuck:
            print(f"  stuck inventory → grid strategy interval={stuck_iv}s")
        if not args.skip_micro_chain:
            print(f"  portal micro-chain (MN2) interval={micro_iv}s")
        print(f"  cycle-circles (profit estimate + big-edge exec) interval={circles_iv}s")
        if hunter_iv and not args.skip_hunter:
            print(f"  spread-hunter arm interval={hunter_iv}s")
        if pbook_iv and not args.skip_pbook:
            print(f"  profit-order-book leg interval={pbook_iv}s")
        if head_iv and not args.skip_head:
            print(f"  profit head (steer body) interval={head_iv}s")
        if courier_iv and not args.skip_courier:
            print(f"  courier arm interval={courier_iv}s")
        if latch_iv and not args.skip_latch:
            print(f"  latch sniper interval={latch_iv}s")
        if closer_iv and not args.skip_closer:
            print(f"  closer claw interval={closer_iv}s")
        if executor_iv and not args.skip_executor:
            print(f"  technique-executor interval={executor_iv}s")
        if datamaxi_iv and not args.skip_datamaxi:
            print(f"  datamaxi CEX-CEX playbook interval={datamaxi_iv}s")
        if basis_iv and not args.skip_basis:
            print(f"  funding-basis arm interval={basis_iv}s")
        if swing_iv and not args.skip_swing:
            print(f"  precision-swing interval={swing_iv}s")
        if momentum_iv and not args.skip_momentum:
            print(f"  momentum arm interval={momentum_iv}s")
        if vwap_iv and not args.skip_vwap:
            print(f"  VWAP levels interval={vwap_iv}s")
    if not skip_casino and not args.skip_exchange:
        dr = "dry_run" if casino_dry_run else "live"
        print(f"  casino agents ({cas_iv}s, {dr})")
    print("=" * 72)

    if not args.skip_exchange:
        threads.append(threading.Thread(
            target=_exchange_loop, args=(ex_iv, auto_sweep, profile, stop), name="exchange", daemon=True,
        ))
        if fast_iv:
            threads.append(threading.Thread(
                target=_fast_loop, args=(fast_iv, profile, stop), name="fast", daemon=True,
            ))
        dual_iv = iv.get("dual_farm") or 0
        env_dual = os.environ.get("DUAL_FARM_INTERVAL_SEC", "").strip()
        if env_dual:
            try:
                dual_iv = int(float(env_dual))
            except ValueError:
                pass
        if dual_iv and not args.skip_dual_farm:
            threads.append(threading.Thread(
                target=_dual_farm_loop, args=(dual_iv, stop), name="dual_farm", daemon=True,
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
        threads.append(threading.Thread(
            target=_circles_loop, args=(circles_iv, stop), name="cycle_circles", daemon=True,
        ))
        if hunter_iv and not args.skip_hunter:
            threads.append(threading.Thread(
                target=_hunter_loop, args=(hunter_iv, stop), name="hunter", daemon=True,
            ))
        if pbook_iv and not args.skip_pbook:
            threads.append(threading.Thread(
                target=_pbook_loop, args=(pbook_iv, stop), name="pbook", daemon=True,
            ))
        if head_iv and not args.skip_head:
            threads.append(threading.Thread(
                target=_head_loop, args=(head_iv, stop), name="head", daemon=True,
            ))
        if courier_iv and not args.skip_courier:
            threads.append(threading.Thread(
                target=_courier_loop, args=(courier_iv, stop), name="courier", daemon=True,
            ))
        if latch_iv and not args.skip_latch:
            threads.append(threading.Thread(
                target=_latch_loop, args=(latch_iv, stop), name="latch", daemon=True,
            ))
        if closer_iv and not args.skip_closer:
            threads.append(threading.Thread(
                target=_closer_loop, args=(closer_iv, stop), name="closer", daemon=True,
            ))
        if executor_iv and not args.skip_executor:
            threads.append(threading.Thread(
                target=_executor_loop, args=(executor_iv, stop), name="executor", daemon=True,
            ))
        if datamaxi_iv and not args.skip_datamaxi:
            threads.append(threading.Thread(
                target=_datamaxi_loop, args=(datamaxi_iv, stop), name="datamaxi", daemon=True,
            ))
        if basis_iv and not args.skip_basis:
            threads.append(threading.Thread(
                target=_basis_loop, args=(basis_iv, stop), name="basis", daemon=True,
            ))
        if swing_iv and not args.skip_swing:
            threads.append(threading.Thread(
                target=_swing_loop, args=(swing_iv, stop), name="swing", daemon=True,
            ))
        if momentum_iv and not args.skip_momentum:
            threads.append(threading.Thread(
                target=_momentum_loop, args=(momentum_iv, stop), name="momentum", daemon=True,
            ))
        if vwap_iv and not args.skip_vwap:
            threads.append(threading.Thread(
                target=_vwap_loop, args=(vwap_iv, stop), name="vwap", daemon=True,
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

    for t in threads:
        t.start()

    print("[all-profit] running — Ctrl+C to stop", flush=True)
    try:
        while True:
            stop.wait(timeout=30)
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
