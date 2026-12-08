"""
Slot engine (pure) — v1 weighted reels + v2 paylines / strips / free-spins helpers.

casino_service orchestrates bet validation and balance updates; this module only
computes outcomes, RTP estimates, and free-spin award math.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence, Tuple


def pick_symbol(symbols: Sequence[str], weights: Optional[Dict[str, float]], rand_float: float) -> str:
    pool = list(symbols)
    if weights:
        wts = [float(weights.get(s) or 1) for s in pool]
        total = sum(wts) or 1.0
        r = min(max(float(rand_float), 0.0), 0.999999999) * total
        acc = 0.0
        for sym, wt in zip(pool, wts):
            acc += wt
            if r <= acc:
                return sym
    idx = int(min(max(float(rand_float), 0.0), 0.999999999) * len(pool))
    return pool[min(idx, len(pool) - 1)]


def spin_reels(
    reel_count: int,
    symbols: Sequence[str],
    weights: Optional[Dict[str, float]],
    rand_floats: Sequence[float],
) -> List[str]:
    """Legacy independent weighted reels (one symbol per reel / single row)."""
    n = max(1, int(reel_count))
    floats = list(rand_floats)
    while len(floats) < n:
        floats.append(floats[-1] if floats else 0.5)
    return [pick_symbol(symbols, weights, floats[i]) for i in range(n)]


def spin_strips(
    strips: Sequence[Sequence[str]],
    rand_floats: Sequence[float],
    *,
    rows: int = 1,
) -> Tuple[List[List[str]], List[int]]:
    """
    Spin explicit reel strips. Returns (grid[row][reel], stop_indices).
    rows=1 yields a single visible row (compatible with evaluate_line).
    """
    reels = list(strips or [])
    if not reels:
        return [], []
    floats = list(rand_floats)
    while len(floats) < len(reels):
        floats.append(floats[-1] if floats else 0.5)
    stops: List[int] = []
    cols: List[List[str]] = []
    row_n = max(1, int(rows))
    for i, strip in enumerate(reels):
        strip = list(strip) or ["blank"]
        stop = int(min(max(float(floats[i]), 0.0), 0.999999999) * len(strip)) % len(strip)
        stops.append(stop)
        col = [strip[(stop + r) % len(strip)] for r in range(row_n)]
        cols.append(col)
    # grid as rows × reels
    grid = [[cols[c][r] for c in range(len(cols))] for r in range(row_n)]
    return grid, stops


def _resolve_wild(reels: List[str], wild_symbols: Sequence[str]) -> List[str]:
    wilds = set(wild_symbols or [])
    if not wilds:
        return list(reels)
    resolved = list(reels)
    anchor = next((r for r in reels if r not in wilds), None)
    if anchor is None:
        return resolved
    for i, sym in enumerate(resolved):
        if sym in wilds:
            resolved[i] = anchor
    return resolved


def _pay_key_for_count(count: int) -> str:
    if count >= 5:
        return "five"
    if count == 4:
        return "four"
    if count == 3:
        return "three"
    if count == 2:
        return "two"
    return "one"


def _lookup_mult(paytable: dict, key: str, symbol: str) -> float:
    block = paytable.get(key) if isinstance(paytable, dict) else None
    if isinstance(block, dict) and symbol in block:
        return float(block.get(symbol) or 0)
    default_key = f"default_{key}"
    if isinstance(paytable, dict) and paytable.get(default_key) is not None:
        return float(paytable.get(default_key) or 0)
    return 0.0


def evaluate_left_to_right(
    reels: Sequence[str],
    paytable: dict,
    *,
    wild_symbols: Optional[Sequence[str]] = None,
    min_count: int = 3,
) -> Tuple[Optional[str], float, dict]:
    """
    Left-to-right consecutive match on a single row.
    For 5-reel machines, a 3-of-a-kind from the left pays paytable.three.
    """
    raw = list(reels)
    resolved = _resolve_wild(raw, wild_symbols or [])
    n = len(resolved)
    details_base = {"reels": raw, "resolved_reels": resolved, "near_miss": False, "eval": "ltr"}
    if n == 0:
        return None, 0.0, {**details_base, "match": "none", "symbol": None, "multiplier": 0, "win_positions": []}

    symbol = resolved[0]
    count = 1
    for i in range(1, n):
        if resolved[i] == symbol:
            count += 1
        else:
            break

    # 3-reel pair fallback (legacy)
    if n == 3 and count < 2:
        pair = None
        pair_pos = None
        if resolved[0] == resolved[1]:
            pair, pair_pos = resolved[0], "left"
        elif resolved[1] == resolved[2]:
            pair, pair_pos = resolved[1], "right"
        elif resolved[0] == resolved[2]:
            pair, pair_pos = resolved[0], "outer"
        if pair:
            mult = _lookup_mult(paytable, "two", pair) or float(paytable.get("default_two") or 1.2)
            win_pos = [0, 1] if pair_pos == "left" else ([1, 2] if pair_pos == "right" else [0, 2])
            return pair, mult, {
                **details_base,
                "match": "two",
                "symbol": pair,
                "multiplier": mult,
                "win_positions": win_pos,
            }
        wilds = set(wild_symbols or [])
        base = [r for r in raw if r not in wilds]
        if len(set(base)) == 2 and len(base) >= 2:
            details_base["near_miss"] = True
        return None, 0.0, {**details_base, "match": "none", "symbol": None, "multiplier": 0, "win_positions": []}

    need = 2 if n <= 3 else max(2, int(min_count))
    if count < need:
        if n >= 5 and count == 2:
            details_base["near_miss"] = True
        return None, 0.0, {**details_base, "match": "none", "symbol": None, "multiplier": 0, "win_positions": []}

    # Prefer exact count key; fall back to longest available
    key = _pay_key_for_count(count if n >= 5 or count >= 3 else (3 if count >= 3 else count))
    if n <= 3 and count >= 3:
        key = "three"
    mult = _lookup_mult(paytable, key, symbol)
    if mult <= 0 and count >= 3:
        for alt in ("five", "four", "three"):
            mult = _lookup_mult(paytable, alt, symbol)
            if mult > 0:
                key = alt
                break
    if mult <= 0 and count == 2:
        mult = _lookup_mult(paytable, "two", symbol) or float(paytable.get("default_two") or 0)
        key = "two"
    if mult <= 0:
        return None, 0.0, {**details_base, "match": "none", "symbol": None, "multiplier": 0, "win_positions": []}

    return symbol, mult, {
        **details_base,
        "match": key,
        "symbol": symbol,
        "multiplier": mult,
        "win_positions": list(range(count)),
        "match_count": count,
    }


def evaluate_line(
    reels: List[str],
    paytable: dict,
    *,
    wild_symbols: Optional[Sequence[str]] = None,
) -> Tuple[Optional[str], float, dict]:
    """Primary payline — L→R consecutive (fixes unfinished 5-reel three-of-a-kind)."""
    return evaluate_left_to_right(reels, paytable, wild_symbols=wild_symbols, min_count=3)


def evaluate_paylines(
    grid: Sequence[Sequence[str]],
    paytable: dict,
    paylines: Sequence[Sequence[int]],
    *,
    wild_symbols: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    """
    Evaluate multiple paylines on a rows×reels grid.
    Each payline is a list of row indices, one per reel.
    """
    lines_hit: List[Dict[str, Any]] = []
    total_mult = 0.0
    if not grid or not paylines:
        # Treat single-row list as one line
        if grid and len(grid) == 1:
            sym, mult, info = evaluate_line(list(grid[0]), paytable, wild_symbols=wild_symbols)
            if mult > 0:
                lines_hit.append({"line": 0, "symbol": sym, "multiplier": mult, **info})
                total_mult += mult
        return {"lines": lines_hit, "total_multiplier": total_mult, "line_count": len(lines_hit)}

    for li, line in enumerate(paylines):
        row_picks = list(line)
        reels_n = len(grid[0]) if grid else 0
        while len(row_picks) < reels_n:
            row_picks.append(0)
        symbols = []
        for reel_i in range(reels_n):
            row_i = int(row_picks[reel_i]) % len(grid)
            symbols.append(grid[row_i][reel_i])
        sym, mult, info = evaluate_left_to_right(symbols, paytable, wild_symbols=wild_symbols, min_count=3)
        if mult > 0:
            lines_hit.append({"line": li, "symbol": sym, "multiplier": mult, **info})
            total_mult += mult
    return {"lines": lines_hit, "total_multiplier": total_mult, "line_count": len(lines_hit)}


def scatter_bonus(
    reels: Sequence[str],
    scatter_symbol: Optional[str],
    scatter_min: int,
    scatter_multiplier: float,
) -> Tuple[int, float]:
    if not scatter_symbol:
        return 0, 0.0
    count = sum(1 for r in reels if r == scatter_symbol)
    if count < int(scatter_min or 3):
        return 0, 0.0
    return count, float(scatter_multiplier)


def count_symbol(grid_or_reels: Sequence, symbol: str) -> int:
    if not grid_or_reels:
        return 0
    first = grid_or_reels[0]
    if isinstance(first, (list, tuple)):
        return sum(1 for row in grid_or_reels for cell in row if cell == symbol)
    return sum(1 for r in grid_or_reels if r == symbol)


def free_spins_award(
    grid_or_reels: Sequence,
    *,
    scatter_symbol: Optional[str],
    scatter_min: int = 3,
    free_spins_map: Optional[Dict[str, int]] = None,
    default_spins: int = 10,
) -> Dict[str, Any]:
    """Return free-spin award from scatter count. free_spins_map keys are counts as strings."""
    if not scatter_symbol:
        return {"awarded": 0, "scatter_count": 0}
    count = count_symbol(grid_or_reels, scatter_symbol)
    if count < int(scatter_min or 3):
        return {"awarded": 0, "scatter_count": count}
    spins = int(default_spins)
    if isinstance(free_spins_map, dict):
        spins = int(free_spins_map.get(str(count)) or free_spins_map.get(count) or spins)
    return {"awarded": max(0, spins), "scatter_count": count}


def parse_mult_symbol(sym: str, mult_map: Optional[Dict[str, float]] = None) -> float:
    """Return multiplier value for a reel symbol, or 0 if not a mult symbol."""
    s = str(sym or "").strip().lower()
    if not s:
        return 0.0
    if isinstance(mult_map, dict) and s in {str(k).lower(): v for k, v in mult_map.items()}:
        keyed = {str(k).lower(): float(v) for k, v in mult_map.items()}
        return float(keyed.get(s) or 0)
    if s.endswith("x") and s[:-1].replace(".", "", 1).isdigit():
        try:
            return float(s[:-1])
        except ValueError:
            return 0.0
    if s.startswith("mult_") and s[5:].replace(".", "", 1).isdigit():
        try:
            return float(s[5:])
        except ValueError:
            return 0.0
    return 0.0


def reel_multiplier_product(
    grid_or_reels: Sequence,
    *,
    mult_map: Optional[Dict[str, float]] = None,
) -> Dict[str, Any]:
    """Product of all multiplier symbols on the visible grid/reels (default 1)."""
    cells: List[str] = []
    if not grid_or_reels:
        return {"reel_multiplier": 1.0, "mult_symbols": [], "mult_positions": []}
    first = grid_or_reels[0]
    if isinstance(first, (list, tuple)):
        for r_i, row in enumerate(grid_or_reels):
            for c_i, cell in enumerate(row):
                cells.append((str(cell), r_i, c_i))
    else:
        for c_i, cell in enumerate(grid_or_reels):
            cells.append((str(cell), 0, c_i))
    product = 1.0
    found: List[str] = []
    positions: List[Dict[str, Any]] = []
    for sym, r_i, c_i in cells:
        val = parse_mult_symbol(sym, mult_map)
        if val > 1.0:
            product *= val
            found.append(sym)
            positions.append({"symbol": sym, "value": val, "row": r_i, "reel": c_i})
    if not found:
        return {"reel_multiplier": 1.0, "mult_symbols": [], "mult_positions": []}
    return {
        "reel_multiplier": float(product),
        "mult_symbols": found,
        "mult_positions": positions,
    }


def weighted_pick_prize(prize_table: Sequence[Dict[str, Any]], rand_float: float) -> Dict[str, Any]:
    """Pick one prize row from a weighted prize_table using rand_float in [0,1)."""
    rows = [r for r in (prize_table or []) if isinstance(r, dict)]
    if not rows:
        return {"type": "credits", "mult": 1}
    weights = [
        max(0.0, float(r["weight"]) if r.get("weight") is not None else 1.0)
        for r in rows
    ]
    total = sum(weights) or 1.0
    r = min(max(float(rand_float), 0.0), 0.999999999) * total
    acc = 0.0
    for row, wt in zip(rows, weights):
        acc += wt
        if r <= acc:
            return dict(row)
    return dict(rows[-1])


def build_bonus_prize_deck(
    prize_table: Sequence[Dict[str, Any]],
    chests: int,
    rand_floats: Sequence[float],
) -> List[Dict[str, Any]]:
    """Build a shuffled-looking deck of `chests` prizes from the weighted table."""
    n = max(1, int(chests))
    floats = list(rand_floats)
    while len(floats) < n:
        floats.append(floats[-1] if floats else 0.5)
    return [weighted_pick_prize(prize_table, floats[i]) for i in range(n)]


def rtp(
    *,
    symbols: Sequence[str],
    weights: Optional[Dict[str, float]] = None,
    paytable: Optional[dict] = None,
    wild_symbols: Optional[Sequence[str]] = None,
    reel_count: int = 3,
    strips: Optional[Sequence[Sequence[str]]] = None,
    paylines: Optional[Sequence[Sequence[int]]] = None,
    rows: int = 1,
    mult_map: Optional[Dict[str, float]] = None,
    avg_fs_mult: float = 1.0,
    simulations: int = 20000,
    seed: float = 0.314159,
) -> float:
    """Monte Carlo mean total-return multiplier (≈ RTP as fraction, e.g. 0.96)."""
    paytable = paytable or {}
    wild_symbols = wild_symbols or []
    fs_factor = max(1.0, float(avg_fs_mult or 1.0))
    total = 0.0
    # Simple LCG for deterministic sims without importing random
    state = abs(float(seed)) % 1.0 or 0.314159

    def nxt() -> float:
        nonlocal state
        state = (state * 1_103_515_245 + 12345) % 2**31
        return (state % 10_000_000) / 10_000_000.0

    for _ in range(max(100, int(simulations))):
        floats = [nxt() for _ in range(max(reel_count, len(strips or []) or reel_count))]
        if strips:
            grid, _ = spin_strips(strips, floats, rows=rows)
            if paylines:
                res = evaluate_paylines(grid, paytable, paylines, wild_symbols=wild_symbols)
                line_mult = float(res.get("total_multiplier") or 0)
            else:
                row0 = grid[0] if grid else []
                _, line_mult, _ = evaluate_line(list(row0), paytable, wild_symbols=wild_symbols)
            reel_m = float(reel_multiplier_product(grid, mult_map=mult_map).get("reel_multiplier") or 1)
            total += line_mult * reel_m * fs_factor
        else:
            reels = spin_reels(reel_count, symbols, weights, floats)
            _, line_mult, _ = evaluate_line(reels, paytable, wild_symbols=wild_symbols)
            reel_m = float(reel_multiplier_product(reels, mult_map=mult_map).get("reel_multiplier") or 1)
            total += line_mult * reel_m * fs_factor
    return total / float(max(100, int(simulations)))
