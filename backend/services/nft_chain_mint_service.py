"""Chain-driven NFT mints: the site mints one numbered NFT every N MN2 blocks.

Off-chain metadata minted by the site (same internal edition registry as the
rest of /nft). Nothing here sends MN2 or touches the daemon beyond read-only
getblockcount / getblockhash calls.

Design (see docs/NFT_CHAIN_MINT.md):
- A height H is eligible when H % interval == 0 and the chain tip is at least
  H + confirmations, so a reorg cannot change the hash the NFT was seeded from.
- seed = sha256("mn2-nft-v1|<height>|<block hash>"). Art, traits and rarity are
  pure functions of that seed, so the same block always yields the same NFT.
- Idempotent: the edition id is nft-chain-block#<height>; a height is never
  minted twice. All writes happen under the NFT state lock (flock), so any
  number of gunicorn workers can call sync() at once.
- Pull-based: sync() is called from the page/API (throttled) and from the
  optional cron script scripts/nft_chain_mint.py. No daemon.
- Minted NFTs start owned by the house and are claimed for shop coins through
  the unified points API (atomic spend). After a claim they trade on the
  normal resale book.
"""
from __future__ import annotations

import hashlib
import os
import re
import time
import uuid
from typing import Any, Dict, Iterator, List, Optional, Tuple

from backend.services import nft_exchange_service as nft
from backend.services.mn2_earn_auth import require_earn_user

GENERATOR_VERSION = 1
CHAIN_SKU = "nft-chain-block"
HOUSE_OWNER = "house:chain"
RARITIES = ("common", "uncommon", "rare", "epic", "legendary")

DEFAULT_INTERVAL = 500            # about 7 hours at the ~50 s MN2 block time
DEFAULT_MILESTONE_INTERVAL = 10000
CONFIRMATIONS = 6
MAX_MINTS_PER_SYNC = 5
SYNC_THROTTLE_SEC = 20
TIP_CACHE_SEC = 15
FALLBACK_BLOCK_SECONDS = 60.0

CLAIM_PRICE_COINS = {
    "common": 150,
    "uncommon": 300,
    "rare": 600,
    "epic": 1200,
    "legendary": 3000,
}

_HEX64 = re.compile(r"^[0-9a-fA-F]{64}$")
_TIP_CACHE: Dict[str, Any] = {}

_ADJECTIVES = [
    "Amber", "Arc", "Azure", "Binary", "Bright", "Cobalt", "Crimson", "Cyan", "Dawn", "Deep",
    "Echo", "Ember", "Frost", "Gilded", "Hollow", "Indigo", "Jade", "Kinetic", "Lunar", "Mint",
    "Neon", "Onyx", "Polar", "Quartz", "Rapid", "Solar", "Teal", "Ultra", "Velvet", "Violet",
    "Wild", "Zen",
]
_NOUNS = [
    "Anchor", "Beacon", "Cipher", "Comet", "Crown", "Forge", "Gate", "Harvest", "Key", "Ledger",
    "Lantern", "Node", "Orbit", "Prism", "Relay", "Seal", "Shard", "Signal", "Spire", "Vault",
    "Vertex", "Wave", "Wisp", "Zenith",
]
_PATTERNS = ["blockie", "stairs", "cross", "frame", "scatter", "diamond"]
_AURAS = {"common": "none", "uncommon": "glow", "rare": "halo", "epic": "pulse", "legendary": "crown"}
_RARITY_ICON = {"common": "🧱", "uncommon": "🔷", "rare": "💠", "epic": "🔮", "legendary": "👑"}
_RARITY_RGB = {
    "common": "#9aa7b8",
    "uncommon": "#3ddc97",
    "rare": "#4ea8ff",
    "epic": "#c08cff",
    "legendary": "#ffd966",
}


# ---------------------------------------------------------------- config ----

def _env_int(name: str, default: int, lo: int, hi: int) -> int:
    try:
        value = int(str(os.environ.get(name, "")).strip() or default)
    except (TypeError, ValueError):
        value = default
    return max(lo, min(hi, value))


def config() -> Dict[str, Any]:
    interval = _env_int("NFT_CHAIN_MINT_INTERVAL", DEFAULT_INTERVAL, 10, 1_000_000)
    return {
        "enabled": str(os.environ.get("NFT_CHAIN_MINT_ENABLED", "1")).strip().lower() not in ("0", "false", "no", "off"),
        "interval": interval,
        "milestone_interval": _env_int("NFT_CHAIN_MILESTONE_INTERVAL", DEFAULT_MILESTONE_INTERVAL, interval, 100_000_000),
        "start_height": _env_int("NFT_CHAIN_MINT_START_HEIGHT", 0, 0, 1_000_000_000),
        "confirmations": _env_int("NFT_CHAIN_MINT_CONFIRMATIONS", CONFIRMATIONS, 1, 1000),
        "max_per_sync": MAX_MINTS_PER_SYNC,
    }


# -------------------------------------------------------- deterministic gen --

def make_seed(height: int, block_hash: str) -> str:
    return hashlib.sha256(f"mn2-nft-v{GENERATOR_VERSION}|{int(height)}|{str(block_hash).lower()}".encode()).hexdigest()


def _stream(seed_hex: str) -> Iterator[int]:
    """Endless deterministic stream of 32-bit ints (sha256 counter mode; no random module)."""
    counter = 0
    while True:
        digest = hashlib.sha256(f"{seed_hex}:{counter}".encode()).digest()
        for i in range(0, 32, 4):
            yield int.from_bytes(digest[i:i + 4], "big")
        counter += 1


def _rarity_for(roll: int, height: int, milestone_interval: int) -> str:
    # roll is 0..9999: 1% legendary, 4% epic, 13% rare, 27% uncommon, 55% common
    if roll < 100:
        rarity = "legendary"
    elif roll < 500:
        rarity = "epic"
    elif roll < 1800:
        rarity = "rare"
    elif roll < 4500:
        rarity = "uncommon"
    else:
        rarity = "common"
    if milestone_interval and height % (milestone_interval * 10) == 0:
        return "legendary"
    if milestone_interval and height % milestone_interval == 0 and RARITIES.index(rarity) < RARITIES.index("epic"):
        return "epic"
    return rarity


def generate(height: int, block_hash: str, *, milestone_interval: int = DEFAULT_MILESTONE_INTERVAL) -> Dict[str, Any]:
    """Pure function: the same (height, hash) always returns the same metadata."""
    height = int(height)
    seed = make_seed(height, block_hash)
    rnd = _stream(seed)
    roll = next(rnd) % 10000
    rarity = _rarity_for(roll, height, milestone_interval)
    hue = next(rnd) % 360
    hue2 = (hue + 40 + next(rnd) % 140) % 360
    pattern_bits = "".join(f"{next(rnd) & 0xFFFF:04x}" for _ in range(2))  # 32 bits = 4 columns x 8 rows
    pattern = _PATTERNS[next(rnd) % len(_PATTERNS)]
    adjective = _ADJECTIVES[next(rnd) % len(_ADJECTIVES)]
    noun = _NOUNS[next(rnd) % len(_NOUNS)]
    milestone = bool(milestone_interval and height % milestone_interval == 0)
    traits = {
        "rarity": rarity,
        "roll": roll,
        "hue": hue,
        "hue_accent": hue2,
        "pattern": pattern,
        "pattern_bits": pattern_bits,
        "aura": _AURAS[rarity],
        "milestone": milestone,
    }
    name = f"{adjective} {noun} #{height}"
    return {
        "name": name,
        "rarity": rarity,
        "traits": traits,
        "seed": seed,
        "claim_price_coins": CLAIM_PRICE_COINS[rarity],
        "emblem_icon": _RARITY_ICON[rarity],
    }


def _bit_grid(pattern_bits: str) -> List[List[int]]:
    value = int(pattern_bits, 16)
    cols = 4
    grid: List[List[int]] = []
    for row in range(8):
        left = [(value >> (row * cols + c)) & 1 for c in range(cols)]
        grid.append(left + list(reversed(left)))  # mirror to 8 columns
    return grid


def render_svg(edition: Dict[str, Any]) -> str:
    """Render art for a stored chain edition. Only numbers/hex from our own metadata reach the markup."""
    traits = edition.get("traits") or {}
    rarity = edition.get("rarity") if edition.get("rarity") in RARITIES else "common"
    hue = int(traits.get("hue") or 0) % 360
    hue2 = int(traits.get("hue_accent") or 0) % 360
    bits = str(traits.get("pattern_bits") or "00000000")
    if not re.fullmatch(r"[0-9a-fA-F]{8}", bits):
        bits = "00000000"
    pattern = traits.get("pattern")
    grid = _bit_grid(bits)
    frame = _RARITY_RGB[rarity]
    height = int(edition.get("block_height") or 0)
    cell, ox, oy = 24, 32, 28
    rects: List[str] = []
    for r, row in enumerate(grid):
        for c, on in enumerate(row):
            show = bool(on)
            if pattern == "frame" and (r in (0, 7) or c in (0, 7)):
                show = True
            elif pattern == "cross" and (r in (3, 4) or c in (3, 4)):
                show = True
            elif pattern == "diamond" and abs(r - 3.5) + abs(c - 3.5) <= 3:
                show = not show if (r + c) % 3 == 0 else show
            elif pattern == "stairs" and c <= r and (r + c) % 2 == 0:
                show = True
            if show:
                light = 52 + ((r * 7 + c * 5) % 5) * 5
                h = hue if (r + c) % 2 == 0 else hue2
                rects.append(
                    f'<rect x="{ox + c * cell}" y="{oy + r * cell}" width="{cell - 2}" height="{cell - 2}" '
                    f'rx="4" fill="hsl({h},78%,{light}%)"/>'
                )
    glow = ""
    if rarity != "common":
        glow = f'<rect x="6" y="6" width="244" height="244" rx="18" fill="none" stroke="{frame}" stroke-opacity="0.35" stroke-width="8"/>'
    crown = '<path d="M104 18 l12 -10 l12 10 l12 -10 l12 10" fill="none" stroke="#ffd966" stroke-width="3"/>' if rarity == "legendary" else ""
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 256 256" width="256" height="256" role="img">'
        '<defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1">'
        f'<stop offset="0" stop-color="hsl({hue},45%,14%)"/><stop offset="1" stop-color="hsl({hue2},50%,22%)"/>'
        '</linearGradient></defs>'
        '<rect width="256" height="256" rx="22" fill="url(#g)"/>'
        f'{glow}<rect x="3" y="3" width="250" height="250" rx="20" fill="none" stroke="{frame}" stroke-width="3"/>'
        f'{"".join(rects)}{crown}'
        f'<text x="128" y="244" text-anchor="middle" font-family="monospace" font-size="14" fill="{frame}">'
        f'block {height}</text></svg>'
    )


# ----------------------------------------------------------------- chain I/O --

def _rpc():
    from backend.services import mn2_rpc_client as rpc

    return rpc


def chain_tip() -> Tuple[Optional[int], str]:
    """Current MN2 height and where it came from. Read-only; cached a few seconds per process."""
    now = time.time()
    cached = _TIP_CACHE.get("v")
    if cached and now - cached[2] < TIP_CACHE_SEC:
        return cached[0], cached[1]
    height: Optional[int] = None
    source = "none"
    try:
        out = _rpc().getblockcount(timeout_sec=5)
        if not out.get("error") and out.get("result") is not None:
            height = int(out["result"])
            source = "daemon"
    except Exception:
        height = None
    if height is None or height <= 0:
        height = None
        try:
            from backend.services.mn2_chainz import chainz_getblockcount

            value = chainz_getblockcount()
            if value:
                height = int(value)
                source = "chainz"
        except Exception:
            height = None
    if height is not None:
        _TIP_CACHE["v"] = (height, source, now)
    elif cached:
        return cached[0], cached[1] + "-stale"
    return height, source


def block_hash_at(height: int) -> Optional[str]:
    """Hash of a block from the daemon (read-only). None when the daemon cannot answer."""
    try:
        out = _rpc().getblockhash(int(height))
        value = out.get("result")
        if not out.get("error") and isinstance(value, str) and _HEX64.match(value):
            return value.lower()
    except Exception:
        pass
    return None


def avg_block_seconds() -> float:
    """Average seconds per block from recent blocks (cached by the explorer service); a fallback if unavailable."""
    try:
        from backend.services import mn2_explorer_data

        blocks = mn2_explorer_data.recent_blocks(limit=10)
        times = [int(b["time"]) for b in blocks if b.get("time")]
        if len(times) >= 3:
            span = max(times) - min(times)
            avg = span / (len(times) - 1)
            if 5 <= avg <= 3600:
                return float(avg)
    except Exception:
        pass
    return FALLBACK_BLOCK_SECONDS


# --------------------------------------------------------------------- sync --

def _edition_id(height: int) -> str:
    return f"{CHAIN_SKU}#{int(height)}"


def _chain_meta(state: Dict[str, Any]) -> Dict[str, Any]:
    meta = state.get("chain")
    if not isinstance(meta, dict):
        meta = {}
        state["chain"] = meta
    return meta


def _eligible_heights(last_height: Optional[int], eligible_tip: int, cfg: Dict[str, Any]) -> List[int]:
    interval = cfg["interval"]
    if eligible_tip < interval:
        return []
    if last_height is None:
        start = max(cfg["start_height"], 0)
        if start:
            first = ((start + interval - 1) // interval) * interval
        else:
            first = (eligible_tip // interval) * interval  # no history: begin at the latest eligible block
    else:
        first = (int(last_height) // interval + 1) * interval
    if first > eligible_tip:
        return []
    return list(range(first, eligible_tip + 1, interval))


def sync(*, force: bool = False) -> Dict[str, Any]:
    """Mint every eligible height not yet minted (oldest first, bounded per call). Safe to call from anywhere."""
    cfg = config()
    if not cfg["enabled"]:
        return {"success": True, "enabled": False, "minted": [], "skipped": "disabled"}

    now = time.time()
    state = nft._read_state()
    meta = state.get("chain") if isinstance(state.get("chain"), dict) else {}
    if not force and now - float(meta.get("last_sync_epoch") or 0) < SYNC_THROTTLE_SEC:
        return {"success": True, "enabled": True, "minted": [], "skipped": "throttled"}

    tip, source = chain_tip()
    if tip is None:
        _record_sync(error="chain_height_unavailable")
        return {"success": False, "enabled": True, "minted": [], "error": "chain_height_unavailable"}
    eligible_tip = tip - cfg["confirmations"]
    last = meta.get("last_height")
    todo = _eligible_heights(last if last is None else int(last), eligible_tip, cfg)[: cfg["max_per_sync"]]

    resolved: List[Tuple[int, str]] = []
    for height in todo:
        digest = block_hash_at(height)
        if not digest:
            break  # keep order: never skip a height because one hash lookup failed
        resolved.append((height, digest))

    minted: List[Dict[str, Any]] = []
    with nft._LOCK:
        state = nft._read_state()
        chain = _chain_meta(state)
        existing = {row.get("edition_id") for row in state.get("editions") or []}
        for height, digest in resolved:
            eid = _edition_id(height)
            if eid in existing:
                chain["last_height"] = max(int(chain.get("last_height") or 0), height)
                continue
            gen = generate(height, digest, milestone_interval=cfg["milestone_interval"])
            serial = int(chain.get("count") or 0) + 1
            row = {
                "edition_id": eid,
                "sku": CHAIN_SKU,
                "name": gen["name"],
                "serial": serial,
                "owner_id": HOUSE_OWNER,
                "status": "held",
                "mint_source": "chain",
                "order_id": "",
                "minted_at": nft._iso(),
                "block_height": height,
                "block_hash": digest,
                "seed": gen["seed"],
                "rarity": gen["rarity"],
                "traits": gen["traits"],
                "claim_price_coins": gen["claim_price_coins"],
                "emblem_icon": gen["emblem_icon"],
                "avatar_url": f"/api/nft/chain/art/{height}.svg",
                "generator_version": GENERATOR_VERSION,
            }
            state.setdefault("editions", []).append(row)
            existing.add(eid)
            chain["count"] = serial
            chain["last_height"] = max(int(chain.get("last_height") or 0), height)
            minted.append(nft._public_edition(row))
        chain["last_sync_epoch"] = now
        chain["last_sync_at"] = nft._iso()
        chain["last_tip"] = tip
        chain["last_tip_source"] = source
        chain["last_error"] = "" if len(resolved) == len(todo) else "block_hash_unavailable"
        nft._write_state(state)
    pending = max(0, len(_eligible_heights(chain.get("last_height"), eligible_tip, cfg)))
    return {
        "success": True,
        "enabled": True,
        "tip": tip,
        "tip_source": source,
        "minted": minted,
        "minted_count": len(minted),
        "pending": pending,
        "error": chain.get("last_error") or None,
    }


def _record_sync(error: str) -> None:
    with nft._LOCK:
        state = nft._read_state()
        chain = _chain_meta(state)
        chain["last_sync_epoch"] = time.time()
        chain["last_sync_at"] = nft._iso()
        chain["last_error"] = error
        nft._write_state(state)


# ------------------------------------------------------------------- queries --

def _chain_rows(state: Dict[str, Any]) -> List[Dict[str, Any]]:
    rows = [r for r in state.get("editions") or [] if r.get("mint_source") == "chain"]
    rows.sort(key=lambda r: int(r.get("block_height") or 0), reverse=True)
    return rows


def mask_owner(owner: str) -> str:
    """Public label for an owner id. User ids double as log-in handles, so a public page never shows one in full."""
    owner = str(owner or "")
    if not owner or owner == HOUSE_OWNER or owner.startswith(("house:", "agent:")):
        return owner
    return owner[:4] + "…" if len(owner) > 4 else "…"


def _gallery_row(row: Dict[str, Any], viewer: str = "") -> Dict[str, Any]:
    pub = nft._public_edition(row)
    owner = str(row.get("owner_id") or "")
    mine = bool(viewer) and owner == viewer
    pub["mine"] = mine
    if not mine:
        pub["owner_id"] = mask_owner(owner)
    pub["claimable"] = owner == HOUSE_OWNER and row.get("status") == "held"
    pub["art_url"] = row.get("avatar_url")
    return pub


def mints(limit: int = 24, offset: int = 0, rarity: str = "", owner: str = "", viewer: str = "") -> Dict[str, Any]:
    """Gallery page. owner: "" (all), "unclaimed", or "me" (the signed-in viewer). Other owner ids are not
    accepted: filtering by an arbitrary user id would let anyone enumerate who owns what."""
    state = nft._read_state()
    rows = _chain_rows(state)
    if rarity in RARITIES:
        rows = [r for r in rows if r.get("rarity") == rarity]
    if owner == "unclaimed":
        rows = [r for r in rows if r.get("owner_id") == HOUSE_OWNER]
    elif owner == "me":
        rows = [r for r in rows if viewer and r.get("owner_id") == viewer]
    limit = max(1, min(int(limit or 24), 100))
    offset = max(0, int(offset or 0))
    return {
        "success": True,
        "total": len(rows),
        "limit": limit,
        "offset": offset,
        "mints": [_gallery_row(r, viewer) for r in rows[offset: offset + limit]],
    }


def get_edition_by_height(height: int) -> Optional[Dict[str, Any]]:
    eid = _edition_id(height)
    for row in nft._read_state().get("editions") or []:
        if row.get("edition_id") == eid and row.get("mint_source") == "chain":
            return row
    return None


def status(*, run_sync: bool = True, latest: int = 6, viewer: str = "") -> Dict[str, Any]:
    cfg = config()
    sync_result: Dict[str, Any] = {}
    if run_sync and cfg["enabled"]:
        try:
            sync_result = sync()
        except Exception as exc:  # never break the page because a mint failed
            sync_result = {"success": False, "error": str(exc)[:160]}
    state = nft._read_state()
    chain = state.get("chain") if isinstance(state.get("chain"), dict) else {}
    rows = _chain_rows(state)
    tip, source = chain_tip()
    interval = cfg["interval"]
    out: Dict[str, Any] = {
        "success": True,
        "enabled": cfg["enabled"],
        "interval": interval,
        "milestone_interval": cfg["milestone_interval"],
        "confirmations": cfg["confirmations"],
        "claim_prices": CLAIM_PRICE_COINS,
        "tip": tip,
        "tip_source": source,
        "total_minted": len(rows),
        "unclaimed": sum(1 for r in rows if r.get("owner_id") == HOUSE_OWNER),
        "last_minted_height": chain.get("last_height"),
        "last_sync_at": chain.get("last_sync_at"),
        "last_error": chain.get("last_error") or None,
        "rarity_counts": {k: sum(1 for r in rows if r.get("rarity") == k) for k in RARITIES},
        "latest": [_gallery_row(r, viewer) for r in rows[: max(1, min(int(latest or 6), 24))]],
        "sync": {k: sync_result.get(k) for k in ("minted_count", "pending", "skipped", "error") if k in sync_result},
    }
    if tip is not None:
        eligible_tip = tip - cfg["confirmations"]
        next_height = (max(eligible_tip, 0) // interval + 1) * interval
        remaining = max(0, next_height + cfg["confirmations"] - tip)
        avg = avg_block_seconds()
        out.update({
            "next_mint_height": next_height,
            "blocks_remaining": remaining,
            "avg_block_seconds": round(avg, 1),
            "eta_seconds": int(remaining * avg),
            "next_is_milestone": next_height % cfg["milestone_interval"] == 0,
        })
    return out


# --------------------------------------------------------------------- claim --

def claim(user_id: str, edition_id: str) -> Dict[str, Any]:
    """Buy a house-owned chain NFT with shop coins (unified points atomic spend)."""
    ok, uid = require_earn_user(user_id)
    if not ok:
        return {"success": False, "error": uid}
    edition_id = str(edition_id or "").strip()
    with nft._LOCK:
        state = nft._read_state()
        row = next((r for r in state.get("editions") or [] if r.get("edition_id") == edition_id), None)
        if not row or row.get("mint_source") != "chain":
            return {"success": False, "error": "unknown_edition"}
        if row.get("owner_id") != HOUSE_OWNER or row.get("status") != "held":
            return {"success": False, "error": "already_claimed"}
        price = int(row.get("claim_price_coins") or CLAIM_PRICE_COINS.get(row.get("rarity"), 150))
        # unique per attempt: the points idempotency cache remembers a reference even when the spend
        # was refused, so a fixed reference would turn a retry after "insufficient coins" into a free claim
        ref = f"nft-chain-claim:{edition_id}:{uuid.uuid4().hex[:12]}"
        debit = nft._spend_coins(uid, price, "nft_chain_claim", ref)
        if not debit.get("success"):
            return {"success": False, "error": debit.get("error") or "coin_debit_failed", "price_coins": price}
        row["owner_id"] = uid
        row["claimed_at"] = nft._iso()
        nft._append_trade(state, {
            "trade_id": uuid.uuid4().hex[:16],
            "kind": "primary",
            "edition_id": edition_id,
            "sku": CHAIN_SKU,
            "buyer_id": uid,
            "seller_id": "house",
            "price_coins": price,
            "fee_coins": price,
            "price_usd": 0,
            "created_at": nft._iso(),
        })
        try:
            nft._write_state(state)
        except Exception:
            nft._move_coins(uid, price, "nft_chain_claim_refund", ref + ":refund")
            raise
        public = nft._public_edition(row)
    return {"success": True, "edition": public, "price_coins": price}
