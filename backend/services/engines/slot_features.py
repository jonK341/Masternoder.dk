"""
Pure slot show/math features for v2 cabinets.

Features: expanding wilds, mystery transform, cascades, hold & spin helpers,
collect meters, jackpot ladder pick, buy-bonus pricing.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence, Tuple

from backend.services.engines import slots as slots_engine


def _clone_grid(grid: Sequence[Sequence[str]]) -> List[List[str]]:
    return [list(row) for row in grid]


def apply_expanding_wilds(
    grid: Sequence[Sequence[str]],
    *,
    wild_symbols: Sequence[str],
    enabled: bool = True,
) -> Tuple[List[List[str]], Dict[str, Any]]:
    """If any wild lands on a reel, expand that reel to all wilds."""
    out = _clone_grid(grid)
    info: Dict[str, Any] = {"expanded_reels": [], "enabled": bool(enabled)}
    if not enabled or not out or not wild_symbols:
        return out, info
    wilds = set(str(w) for w in wild_symbols)
    rows = len(out)
    cols = len(out[0]) if out else 0
    for c in range(cols):
        if any(out[r][c] in wilds for r in range(rows)):
            for r in range(rows):
                out[r][c] = next(iter(wilds))
            info["expanded_reels"].append(c)
    return out, info


def apply_mystery_transform(
    grid: Sequence[Sequence[str]],
    *,
    mystery_symbol: str,
    candidates: Sequence[str],
    rand_float: float,
    enabled: bool = True,
) -> Tuple[List[List[str]], Dict[str, Any]]:
    """All mystery tiles flip to one weighted/random candidate."""
    out = _clone_grid(grid)
    info: Dict[str, Any] = {"transformed": False, "to": None, "positions": []}
    if not enabled or not mystery_symbol or not candidates:
        return out, info
    myst = str(mystery_symbol)
    pool = [str(c) for c in candidates if str(c) != myst]
    if not pool:
        return out, info
    chosen = slots_engine.pick_symbol(pool, None, rand_float)
    positions: List[Dict[str, int]] = []
    for r, row in enumerate(out):
        for c, cell in enumerate(row):
            if cell == myst:
                out[r][c] = chosen
                positions.append({"row": r, "reel": c})
    if positions:
        info = {"transformed": True, "to": chosen, "positions": positions, "from": myst}
    return out, info


def winning_cell_mask(
    grid: Sequence[Sequence[str]],
    paytable: dict,
    paylines: Optional[Sequence[Sequence[int]]],
    *,
    wild_symbols: Optional[Sequence[str]] = None,
) -> List[List[bool]]:
    """Boolean mask of cells that participate in at least one paying line."""
    rows = len(grid)
    cols = len(grid[0]) if grid else 0
    mask = [[False] * cols for _ in range(rows)]
    if not grid:
        return mask
    if paylines:
        res = slots_engine.evaluate_paylines(grid, paytable, paylines, wild_symbols=wild_symbols)
        for line in res.get("lines") or []:
            line_idx = int(line.get("line") or 0)
            picks = list(paylines[line_idx]) if line_idx < len(paylines) else [0] * cols
            win_pos = line.get("win_positions") or []
            for reel_i in win_pos:
                if 0 <= int(reel_i) < cols:
                    row_i = int(picks[int(reel_i)]) % rows
                    mask[row_i][int(reel_i)] = True
    else:
        _, mult, info = slots_engine.evaluate_line(list(grid[0]), paytable, wild_symbols=wild_symbols)
        if mult > 0:
            for c in info.get("win_positions") or []:
                if 0 <= int(c) < cols:
                    mask[0][int(c)] = True
    return mask


def cascade_once(
    grid: Sequence[Sequence[str]],
    strips: Sequence[Sequence[str]],
    stops: Sequence[int],
    paytable: dict,
    paylines: Optional[Sequence[Sequence[int]]],
    *,
    wild_symbols: Optional[Sequence[str]] = None,
    rand_floats: Sequence[float],
) -> Tuple[List[List[str]], List[int], float, Dict[str, Any]]:
    """
    Remove winning cells, drop symbols down, refill from strip using rand floats.
    Returns (new_grid, new_stops, cascade_line_mult, meta).
    """
    out = _clone_grid(grid)
    rows = len(out)
    cols = len(out[0]) if out else 0
    mask = winning_cell_mask(out, paytable, paylines, wild_symbols=wild_symbols)
    removed = sum(1 for r in range(rows) for c in range(cols) if mask[r][c])
    if removed <= 0:
        return out, list(stops), 0.0, {"removed": 0, "cascaded": False}

    # Clear winners
    for r in range(rows):
        for c in range(cols):
            if mask[r][c]:
                out[r][c] = ""

    # Drop per column
    new_stops = list(stops) if stops else [0] * cols
    floats = list(rand_floats)
    fi = 0
    for c in range(cols):
        col_syms = [out[r][c] for r in range(rows) if out[r][c]]
        need = rows - len(col_syms)
        strip = list(strips[c]) if c < len(strips) else ["blank"]
        for _ in range(need):
            f = floats[fi] if fi < len(floats) else 0.5
            fi += 1
            # Step stop forward along strip
            new_stops[c] = (int(new_stops[c]) - 1) % len(strip)
            col_syms.insert(0, strip[new_stops[c] % len(strip)])
            # consume float for fairness trail
            _ = f
        for r in range(rows):
            out[r][c] = col_syms[r]

    if paylines:
        res = slots_engine.evaluate_paylines(out, paytable, paylines, wild_symbols=wild_symbols)
        line_mult = float(res.get("total_multiplier") or 0)
    else:
        _, line_mult, _ = slots_engine.evaluate_line(list(out[0]), paytable, wild_symbols=wild_symbols)
    return out, new_stops, float(line_mult), {"removed": removed, "cascaded": True, "line_multiplier": float(line_mult)}


def run_cascades(
    grid: Sequence[Sequence[str]],
    strips: Sequence[Sequence[str]],
    stops: Sequence[int],
    paytable: dict,
    paylines: Optional[Sequence[Sequence[int]]],
    *,
    wild_symbols: Optional[Sequence[str]] = None,
    max_cascades: int = 5,
    rand_floats: Optional[Sequence[float]] = None,
) -> Tuple[List[List[str]], List[int], float, List[Dict[str, Any]]]:
    """Apply up to max_cascades cascade steps; sum cascade line multipliers (not including base)."""
    cur = _clone_grid(grid)
    cur_stops = list(stops)
    floats = list(rand_floats or [0.5] * 32)
    total_extra = 0.0
    steps: List[Dict[str, Any]] = []
    for i in range(max(0, int(max_cascades))):
        nxt, cur_stops, cm, meta = cascade_once(
            cur, strips, cur_stops, paytable, paylines,
            wild_symbols=wild_symbols,
            rand_floats=floats[i * 8:(i + 1) * 8] or [0.5] * 8,
        )
        if not meta.get("cascaded"):
            break
        cur = nxt
        total_extra += cm
        steps.append({**meta, "step": i + 1, "grid": _clone_grid(cur)})
        if cm <= 0:
            break
    return cur, cur_stops, total_extra, steps


def hold_spin_positions(
    grid: Sequence[Sequence[str]],
    *,
    hold_symbols: Sequence[str],
) -> List[Dict[str, Any]]:
    """Positions that lock during Hold & Spin."""
    holds = set(str(s) for s in (hold_symbols or []))
    locked: List[Dict[str, Any]] = []
    if not grid or not holds:
        return locked
    first = grid[0]
    if isinstance(first, (list, tuple)):
        for r, row in enumerate(grid):
            for c, cell in enumerate(row):
                if str(cell) in holds:
                    locked.append({"row": r, "reel": c, "symbol": str(cell)})
    else:
        for c, cell in enumerate(grid):
            if str(cell) in holds:
                locked.append({"row": 0, "reel": c, "symbol": str(cell)})
    return locked


def hold_spin_should_trigger(locked_count: int, trigger_min: int) -> bool:
    return int(locked_count) >= int(trigger_min or 3)


def hold_spin_respin_grid(
    grid: Sequence[Sequence[str]],
    locked: Sequence[Dict[str, Any]],
    strips: Sequence[Sequence[str]],
    *,
    rand_floats: Sequence[float],
    blank_symbol: str = "blank",
) -> List[List[str]]:
    """Respin unlocked cells; keep locked symbols."""
    out = _clone_grid(grid)
    rows = len(out)
    cols = len(out[0]) if out else 0
    lock_set = {(int(p["row"]), int(p["reel"])) for p in locked}
    floats = list(rand_floats)
    fi = 0
    for r in range(rows):
        for c in range(cols):
            if (r, c) in lock_set:
                continue
            strip = list(strips[c]) if c < len(strips) and strips[c] else [blank_symbol]
            f = floats[fi] if fi < len(floats) else 0.5
            fi += 1
            out[r][c] = slots_engine.pick_symbol(strip, None, f)
    return out


def meter_increment(
    current: int,
    *,
    hits: int,
    step: int = 1,
    capacity: int = 10,
) -> Tuple[int, bool]:
    """Return (new_value, filled)."""
    nxt = min(int(capacity), int(current) + int(hits) * int(step))
    return nxt, nxt >= int(capacity)


def buy_bonus_cost(bet: float, cost_mult: float) -> float:
    return float(bet) * max(1.0, float(cost_mult or 50))


def jackpot_ladder_tier(
    symbol_count: int,
    tiers: Sequence[Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    """Pick highest tier whose min_count is satisfied."""
    best = None
    for t in tiers or []:
        if not isinstance(t, dict):
            continue
        need = int(t.get("min_count") or 3)
        if symbol_count >= need:
            if best is None or need >= int(best.get("min_count") or 0):
                best = dict(t)
    return best


def duel_race_progress(current_mult: float, spin_mult: float) -> float:
    return float(current_mult) + max(0.0, float(spin_mult))
