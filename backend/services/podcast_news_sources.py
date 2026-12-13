"""Podcast / news pipeline — step 1: collect grounded facts.

Every number the news writer or the podcast host may say comes from the bundle
built here. Each source is optional: a source that fails is recorded in
facts["sources"] and its section is simply left out, so nothing is invented.

Sources (read-only GETs against the site's own public API, plus git history):
  chain      /api/mn2/network-overview   block height, supply, masternodes, price
  history    /api/mn2/network-history    24h movement of blocks and price
  economy    /api/economy/monitor        aggregate engagement numbers (no user names)
  exchange   /api/exchange/health        asset count and tradeable pairs (no balances)
  nft        /api/nft/catalog + /listings
  news       /api/news/platform          platform news items
  changes    git log --merges            recently merged pull requests
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import urllib.request
from datetime import datetime, timedelta, timezone
try:
    from zoneinfo import ZoneInfo
except Exception:  # pragma: no cover
    ZoneInfo = None  # type: ignore
from typing import Any, Callable, Dict, List, Optional

_BASE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_STATE_FILE = os.path.join(_BASE, "data", "podcast_news_state.json")

DEFAULT_FACTS_BASE = "http://127.0.0.1:5000"
HTTP_TIMEOUT_SEC = 25

# Platform-news channels that are never turned into a public report or an episode.
EXCLUDED_NEWS_CHANNELS = frozenset({"casino", "profit", "security"})

# Pull-request titles that must never be read out to listeners.
_UNSAFE_CHANGE_RE = re.compile(
    r"secret|password|passwd|credential|token|api[ _-]?key|private[ _-]?key|seed|"
    r"theft|stolen|sweep|incident|exploit|vulnerab|security|hack|leak|drain|"
    r"forensic|profit[ _-]?daemon|rpc[ _-]?pass|ssh|deploy[ _-]?pass",
    re.I,
)
_PR_MERGE_RE = re.compile(r"Merge pull request #(\d+)")


LOCAL_TZ_NAME = "Europe/Copenhagen"
SLOT_HOURS = (6, 18)  # local hours at which the two daily editions are due


def _local_tz():
    if ZoneInfo is not None:
        try:
            return ZoneInfo(LOCAL_TZ_NAME)
        except Exception:
            pass
    return timezone(timedelta(hours=1), "CET")


def slot_for(now: datetime, force: Optional[str] = None) -> Dict[str, str]:
    """Which 12-hour edition a moment belongs to (Europe/Copenhagen).

    morning = 06:00-17:59 local, evening = 18:00-05:59 local. Times before 06:00 belong to the
    previous day's evening edition, so one slot is one episode however late the run starts.
    """
    local = now.astimezone(_local_tz())
    if force in ("morning", "evening"):
        slot, day = force, local.date()
    elif SLOT_HOURS[0] <= local.hour < SLOT_HOURS[1]:
        slot, day = "morning", local.date()
    elif local.hour >= SLOT_HOURS[1]:
        slot, day = "evening", local.date()
    else:
        slot, day = "evening", local.date() - timedelta(days=1)
    return {"slot": slot, "slot_date": day.isoformat(), "slot_id": f"{day.strftime('%Y%m%d')}-{slot}",
            "local_time": local.strftime("%H:%M"), "tz": local.tzname() or "CET"}


def _iso(dt: Optional[datetime] = None) -> str:
    return (dt or datetime.now(timezone.utc)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _num(value: Any) -> Optional[float]:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    return None


def _pick(src: Any, *keys: str) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    if not isinstance(src, dict):
        return out
    for k in keys:
        v = src.get(k)
        if isinstance(v, (int, float, str, bool)) and v is not None:
            out[k] = v
    return out


def http_get_json(url: str, timeout: int = HTTP_TIMEOUT_SEC) -> Any:
    req = urllib.request.Request(url, headers={"User-Agent": "MasterNoder-PodcastNews/1", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 - fixed http(s) base
        return json.loads(resp.read().decode("utf-8"))


# --------------------------------------------------------------------------- normalisers

def normalise_chain(raw: Any) -> Dict[str, Any]:
    if not isinstance(raw, dict) or raw.get("success") is False:
        raise ValueError("chain overview unavailable")
    out = _pick(
        raw, "block_height", "circulating_supply", "connections", "difficulty",
        "masternode_count", "mn2_usd_price", "network_hashps", "pool_apr_percent", "pool_total_staked",
    )
    if "block_height" not in out:
        raise ValueError("chain overview has no block_height")
    daemon = raw.get("daemon") or {}
    if isinstance(daemon, dict) and isinstance(daemon.get("subversion"), str):
        out["daemon_version"] = daemon["subversion"].strip("/")
    sh = raw.get("staking_health") or {}
    if isinstance(sh, dict) and isinstance(sh.get("status"), str):
        out["staking_status"] = sh["status"]
    p2p = _pick(raw.get("p2p"), "open_listings", "p2p_volume_usd_24h", "mn2_traded_24h")
    if p2p:
        out["p2p"] = p2p
    onramp = _pick(raw.get("onramp"), "funded_orders", "onramp_volume_usd_24h", "open_orders")
    if onramp:
        out["onramp"] = onramp
    return out


def normalise_history(raw: Any, now: Optional[datetime] = None) -> Dict[str, Any]:
    rows = raw.get("history") if isinstance(raw, dict) else None
    if not isinstance(rows, list) or len(rows) < 2:
        raise ValueError("history too short")
    rows = [r for r in rows if isinstance(r, dict) and r.get("ts") and _num(r.get("block_height"))]
    rows.sort(key=lambda r: r["ts"])
    if len(rows) < 2:
        raise ValueError("history too short")
    first, last = rows[0], rows[-1]
    try:
        t0 = datetime.fromisoformat(str(first["ts"]).replace("Z", "+00:00"))
        t1 = datetime.fromisoformat(str(last["ts"]).replace("Z", "+00:00"))
        hours = round((t1 - t0).total_seconds() / 3600.0, 1)
    except Exception:
        hours = None
    out: Dict[str, Any] = {
        "samples": len(rows),
        "blocks_in_window": int(last["block_height"]) - int(first["block_height"]),
    }
    if hours:
        out["window_hours"] = hours
    p0, p1 = _num(first.get("mn2_usd_price")), _num(last.get("mn2_usd_price"))
    prices = [p for p in (_num(r.get("mn2_usd_price")) for r in rows) if p]
    if p0 and p1:
        out["price_change_pct"] = round((p1 - p0) / p0 * 100.0, 2)
    if prices:
        out["price_low"] = round(min(prices), 4)
        out["price_high"] = round(max(prices), 4)
    return out


def normalise_economy(raw: Any) -> Dict[str, Any]:
    if not isinstance(raw, dict) or raw.get("ok") is False:
        raise ValueError("economy monitor unavailable")
    out = _pick(raw, "users_tracked", "views_total", "house_revenue_mn2", "viewers_live")
    weekly = [r for r in (raw.get("weekly_highscore") or []) if isinstance(r, dict)]
    earned = [_num(r.get("weekly_earned_mn2")) or 0.0 for r in weekly]
    if weekly:
        out["weekly_earners"] = sum(1 for e in earned if e > 0)
        out["weekly_earned_mn2"] = round(sum(earned), 6)
    rules = raw.get("earn_rules") or {}
    if isinstance(rules, dict):
        for k in ("daily_cap_mn2", "daily_visit_mn2", "heartbeat_reward_mn2", "boost_price_mn2"):
            if _num(rules.get(k)) is not None:
                out[k] = rules[k]
        bps = _num(rules.get("pledge_yield_bps"))
        if bps is not None:
            out["pledge_yield_percent"] = round(bps / 100.0, 2)
    return out


def normalise_exchange(raw: Any) -> Dict[str, Any]:
    if not isinstance(raw, dict) or raw.get("success") is False:
        raise ValueError("exchange health unavailable")
    out = _pick(raw, "asset_count", "paper_mode")
    pairs = raw.get("quote_currencies")
    if isinstance(pairs, list):
        out["quote_currencies"] = [str(p) for p in pairs][:8]
    mp = raw.get("mn2_pool") or {}
    tp = mp.get("tradeable_pairs") if isinstance(mp, dict) else None
    if isinstance(tp, list):
        out["tradeable_pairs"] = [str(p) for p in tp][:8]
    if "asset_count" not in out:
        raise ValueError("exchange health has no asset_count")
    return out


def normalise_nft(catalog: Any, listings: Any) -> Dict[str, Any]:
    skus = catalog.get("skus") if isinstance(catalog, dict) else None
    if not isinstance(skus, list) or not skus:
        raise ValueError("nft catalog unavailable")
    rows = []
    for s in skus:
        if not isinstance(s, dict):
            continue
        rows.append({
            "name": s.get("name"), "series": s.get("series"), "rarity": s.get("rarity"),
            "price_usd": s.get("price_usd"), "supply": s.get("supply"), "minted": s.get("minted"),
        })
    out: Dict[str, Any] = {
        "editions": len(rows),
        "total_supply": sum(int(r.get("supply") or 0) for r in rows),
        "total_minted": sum(int(r.get("minted") or 0) for r in rows),
        "skus": rows[:12],
    }
    if _num(catalog.get("secondary_fee_percent")) is not None:
        out["secondary_fee_percent"] = catalog["secondary_fee_percent"]
    ls = listings.get("listings") if isinstance(listings, dict) else None
    if isinstance(ls, list):
        open_ls = [l for l in ls if isinstance(l, dict) and l.get("status", "open") == "open"]
        out["open_listings"] = len(open_ls)
        prices = [int(l["price_coins"]) for l in open_ls if _num(l.get("price_coins")) is not None]
        if prices:
            out["floor_price_coins"] = min(prices)
    return out


def normalise_news(raw: Any, limit: int = 5, today: Optional[datetime] = None, max_age_days: int = 14) -> List[Dict[str, Any]]:
    items = raw.get("news") if isinstance(raw, dict) else raw
    if not isinstance(items, list):
        raise ValueError("news unavailable")
    cutoff = ((today or datetime.now(timezone.utc)) - timedelta(days=max_age_days)).strftime("%Y-%m-%d")
    out = []
    for it in items:
        if not isinstance(it, dict):
            continue
        ch = str(it.get("channel") or it.get("category") or "").lower()
        if ch in EXCLUDED_NEWS_CHANNELS:
            continue
        date = str(it.get("date") or "")
        if date and date < cutoff:
            continue
        out.append({
            "id": it.get("id"), "title": str(it.get("title") or "")[:160],
            "summary": str(it.get("summary") or "")[:300], "date": date, "channel": ch or "platform",
        })
        if len(out) >= limit:
            break
    return out


# --------------------------------------------------------------------------- git changes

def public_change_title(title: str) -> Optional[str]:
    """Clean a PR title so it can be read to listeners, or None if it must not be published."""
    t = re.sub(r"\s+", " ", (title or "").replace("`", "")).strip()
    t = re.sub(r"\s*\(#\d+\)$", "", t)
    if not t or _UNSAFE_CHANGE_RE.search(t):
        return None
    m = re.match(r"^(?:feat|fix|chore|docs|refactor|perf|test)\(([^)]+)\):\s*(.+)$", t, re.I)  # conventional commit
    if m:
        t = f"{m.group(1).strip().capitalize()}: {m.group(2).strip()}"
    else:
        t = re.sub(r"^(?:feat|fix|chore|docs|refactor|perf|test):\s*", "", t, flags=re.I)
    t = re.sub(r"\s*\([^)]*\)", "", t)                       # drop parenthetical asides
    t = re.sub(r"(?<=\w)\(\)", "", t)                         # list_packs() -> list_packs
    t = re.sub(r"/([A-Za-z0-9_-]+)(?:/([A-Za-z0-9_-]+))*/?", lambda mm: mm.group(0).strip("/").replace("/", " "), t)
    t = t.replace("_", " ")
    t = re.sub(r"\s+", " ", t).strip(" :;,")
    return t[:140] if len(t) >= 8 else None


def collect_changes(days: int = 7, limit: int = 8, repo_dir: Optional[str] = None,
                    run: Optional[Callable[..., Any]] = None, now: Optional[datetime] = None) -> List[Dict[str, Any]]:
    """Merged pull requests from the last N days (newest first)."""
    run = run or subprocess.run
    since = ((now or datetime.now(timezone.utc)) - timedelta(days=days)).strftime("%Y-%m-%d")
    cmd = ["git", "log", "--merges", f"--since={since}", "--format=%H%x1f%ad%x1f%s%x1f%b%x1e", "--date=short"]
    proc = run(cmd, cwd=repo_dir or _BASE, capture_output=True, text=True, timeout=15)
    if getattr(proc, "returncode", 1) != 0:
        raise RuntimeError("git log failed")
    out: List[Dict[str, Any]] = []
    for rec in (proc.stdout or "").split("\x1e"):
        parts = rec.strip("\n").split("\x1f")
        if len(parts) < 4:
            continue
        _sha, date, subject, body = parts[0], parts[1], parts[2], parts[3]
        m = _PR_MERGE_RE.search(subject)
        if not m:
            continue
        title = public_change_title(body.strip().splitlines()[0] if body.strip() else "")
        if not title:
            continue
        out.append({"pr": int(m.group(1)), "title": title, "date": date})
        if len(out) >= limit:
            break
    return out


# --------------------------------------------------------------------------- state (continuity)

def load_state(path: Optional[str] = None) -> Dict[str, Any]:
    try:
        with open(path or _STATE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_state(facts: Dict[str, Any], path: Optional[str] = None, opener: Optional[str] = None) -> None:
    chain = facts.get("chain") or {}
    state = {
        "as_of": facts.get("as_of"),
        "block_height": chain.get("block_height"),
        "mn2_usd_price": chain.get("mn2_usd_price"),
        "masternode_count": chain.get("masternode_count"),
        "nft_minted": (facts.get("nft") or {}).get("total_minted"),
        "last_pr": max([c["pr"] for c in facts.get("changes") or []] or [0]),
        "slot_id": facts.get("slot_id"),
        "openers": ((load_state(path).get("openers") or []) + ([opener] if opener else []))[-4:],
    }
    p = path or _STATE_FILE
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = f"{p}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2)
    os.replace(tmp, p)


def since_last(facts: Dict[str, Any], state: Dict[str, Any]) -> Dict[str, Any]:
    """Deltas against the previous published briefing (the show's memory)."""
    chain = facts.get("chain") or {}
    if not state or not state.get("as_of") or "block_height" not in chain:
        return {}
    out: Dict[str, Any] = {}
    try:
        t0 = datetime.fromisoformat(str(state["as_of"]).replace("Z", "+00:00"))
        t1 = datetime.fromisoformat(str(facts["as_of"]).replace("Z", "+00:00"))
        hours = round((t1 - t0).total_seconds() / 3600.0, 1)
        if hours > 0:
            out["hours"] = hours
    except Exception:
        return {}
    if _num(state.get("block_height")) is not None:
        out["blocks"] = int(chain["block_height"]) - int(state["block_height"])
    p0, p1 = _num(state.get("mn2_usd_price")), _num(chain.get("mn2_usd_price"))
    if p0 and p1:
        out["price_change_pct"] = round((p1 - p0) / p0 * 100.0, 2)
    m0, m1 = _num(state.get("masternode_count")), _num(chain.get("masternode_count"))
    if m0 is not None and m1 is not None:
        out["masternode_delta"] = int(m1 - m0)
    n0, n1 = _num(state.get("nft_minted")), _num((facts.get("nft") or {}).get("total_minted"))
    if n0 is not None and n1 is not None:
        out["nft_minted_delta"] = int(n1 - n0)
    return out


# --------------------------------------------------------------------------- explainers

# One short, evergreen explainer per briefing, rotated by day of year. They contain no live
# numbers and no claims about prices, so they cannot go stale.
EXPLAINERS: List[Dict[str, str]] = [
    {"id": "masternode", "topic": "What a masternode does",
     "text": "A masternode is a server that keeps the full chain and stays online around the clock. In return for that "
             "service and for locking up collateral, it earns a share of block rewards. More masternodes spread the "
             "network across more independent machines."},
    {"id": "staking", "topic": "How staking works",
     "text": "Staking means keeping coins in an unlocked wallet that stays online, so it can help create new blocks. "
             "The wallet signs blocks with its coins instead of burning electricity, and the reward is paid in the "
             "same coin. A pool APR can change over time, so treat it as a rate, not a promise."},
    {"id": "difficulty", "topic": "What difficulty and hash rate tell you",
     "text": "Difficulty is how hard it is to find the next block, and it adjusts so blocks keep arriving at a steady pace. "
             "Hash rate is the combined work the network is doing. Watching both together shows whether the network is "
             "getting stronger or quieter."},
    {"id": "nft-editions", "topic": "How numbered NFT editions work",
     "text": "A numbered edition is one item out of a fixed supply, each with its own serial. Supply is capped, so a "
             "low serial is simply a different item, not a better one. On the resale market the seller sets the price "
             "and the house keeps a small fee."},
    {"id": "paper-live", "topic": "Paper mode versus live mode",
     "text": "Paper mode means trades are simulated with no real assets moving. Live mode settles against real inventory. "
             "That is why the exchange always shows which mode it is in, and why you should check it before you trade."},
    {"id": "supply", "topic": "Circulating supply",
     "text": "Circulating supply counts the coins that exist and can move today. It grows as new blocks pay rewards, "
             "which is how a proof-of-stake chain pays the people who secure it."},
    {"id": "wallet-safety", "topic": "Keeping a wallet safe",
     "text": "Your recovery phrase is the wallet. Anyone who has it can move your coins, and nobody from a real team will "
             "ever ask for it. Write it down offline, and test a small transfer before you move a large one."},
    {"id": "confirmations", "topic": "Why confirmations matter",
     "text": "A transaction is final only after the chain has built more blocks on top of it. Each extra block makes a "
             "reversal harder, so exchanges wait for a few confirmations before they credit a deposit."},
]


def pick_explainer(date: str, slot: str = "morning") -> Dict[str, str]:
    try:
        day = datetime.strptime(date, "%Y-%m-%d").timetuple().tm_yday
    except Exception:
        day = 0
    return dict(EXPLAINERS[(day * 2 + (1 if slot == "evening" else 0)) % len(EXPLAINERS)])


# Rotating angles keep the shows from sounding alike. The LLM writer is told which one to use today.
ANGLES: List[str] = [
    "Open with the single most surprising number from the facts, then explain what it means in one plain sentence.",
    "Open with a short question the listener might actually have about MN2 today, and answer it with the facts.",
    "Open as if telling a friend what happened since they last checked: calm, specific, a little amused.",
    "Open with a tiny everyday comparison for the chain (a busy post office, a night shift) and keep it going lightly.",
    "Open with the biggest change shipped to the site and why a regular visitor should care.",
    "Open with a one-line weather report for the network (steady, busy, quiet) and back it with numbers.",
]


def pick_style(slot_id: str, openers: Optional[List[str]] = None) -> Dict[str, Any]:
    idx = sum(ord(c) for c in slot_id) % len(ANGLES)
    return {"angle": ANGLES[idx], "avoid_openers": [o for o in (openers or []) if o][-4:]}


# --------------------------------------------------------------------------- collector

def collect_facts(
    base_url: Optional[str] = None,
    *,
    http_get: Optional[Callable[[str], Any]] = None,
    changes_fn: Optional[Callable[[], List[Dict[str, Any]]]] = None,
    now: Optional[datetime] = None,
    state: Optional[Dict[str, Any]] = None,
    change_days: int = 7,
    slot: Optional[str] = None,
) -> Dict[str, Any]:
    base = (base_url or os.environ.get("PODCAST_NEWS_FACTS_BASE") or DEFAULT_FACTS_BASE).rstrip("/")
    get = http_get or http_get_json
    now = now or datetime.now(timezone.utc)
    sl = slot_for(now, slot)
    facts: Dict[str, Any] = {
        "as_of": _iso(now), "date": sl["slot_date"], "slot": sl["slot"], "slot_id": sl["slot_id"],
        "local_time": sl["local_time"], "tz": sl["tz"], "sources": {},
    }

    def fetch(name: str, path: str) -> Any:
        return get(base + path)

    def step(name: str, fn: Callable[[], Any]) -> None:
        try:
            facts[name] = fn()
            facts["sources"][name] = {"ok": True}
        except Exception as exc:  # a failed source only removes its own section
            facts["sources"][name] = {"ok": False, "error": str(exc)[:120]}

    step("chain", lambda: normalise_chain(fetch("chain", "/api/mn2/network-overview")))
    step("history", lambda: normalise_history(fetch("history", "/api/mn2/network-history")))
    step("economy", lambda: normalise_economy(fetch("economy", "/api/economy/monitor")))
    step("exchange", lambda: normalise_exchange(fetch("exchange", "/api/exchange/health")))
    step("nft", lambda: normalise_nft(fetch("nft", "/api/nft/catalog"), fetch("nft", "/api/nft/listings")))
    step("news", lambda: normalise_news(fetch("news", "/api/news/platform?limit=30"), today=now))
    step("changes", (lambda: changes_fn()) if changes_fn else (lambda: collect_changes(days=change_days, now=now)))

    facts["explainer"] = pick_explainer(facts["date"], facts["slot"])
    st = state if state is not None else load_state()
    facts["since_last"] = since_last(facts, st)
    if st.get("last_pr") and isinstance(facts.get("changes"), list):
        facts["changes_new"] = [c for c in facts["changes"] if c["pr"] > int(st["last_pr"])]
    facts["style"] = pick_style(facts["slot_id"], st.get("openers"))
    facts["source_ok"] = sum(1 for s in facts["sources"].values() if s.get("ok"))
    facts["digest"] = hashlib.sha256(
        json.dumps({k: v for k, v in facts.items() if k not in ("digest", "as_of")}, sort_keys=True, default=str).encode()
    ).hexdigest()[:16]
    return facts


def has_enough_facts(facts: Dict[str, Any]) -> bool:
    """A report needs the chain plus at least one other live source."""
    return bool(facts.get("chain")) and facts.get("source_ok", 0) >= 2


# --------------------------------------------------------------------------- grounding

def _variants(x: float) -> set:
    out = set()
    for dp in range(0, 7):
        r = round(x, dp)
        out.add(f"{r:.{dp}f}")
        out.add(f"{r:,.{dp}f}")
        if dp == 0:
            out.add(str(int(r)))
            out.add(f"{int(r):,}")
    for div in (1e3, 1e6, 1e9, 1e12):
        if abs(x) >= div:
            for dp in (0, 1, 2):
                out.add(f"{round(x / div, dp):.{dp}f}")
    out.add(f"{abs(x):.2f}")
    out.add(f"{abs(x):.1f}")
    out.add(str(int(abs(x))) if abs(x) == int(abs(x)) else f"{abs(x)}")
    return out


_NUM_RE = re.compile(r"\d[\d,]*(?:\.\d+)?")


def allowed_numbers(facts: Dict[str, Any]) -> set:
    allowed: set = set()

    def walk(v: Any) -> None:
        if isinstance(v, bool) or v is None:
            return
        if isinstance(v, (int, float)):
            allowed.update(_variants(float(v)))
        elif isinstance(v, str):
            for m in _NUM_RE.findall(v):
                allowed.add(m)
                allowed.add(m.replace(",", ""))
        elif isinstance(v, dict):
            for k, x in v.items():
                if k in ("digest", "sources", "style"):
                    continue
                walk(x)
        elif isinstance(v, (list, tuple)):
            for x in v:
                walk(x)

    walk(facts)
    for key in ("as_of", "date"):
        for m in _NUM_RE.findall(str(facts.get(key) or "")):
            allowed.add(m)
            allowed.add(str(int(m)) if m.isdigit() else m)
    now = str(facts.get("date") or "")
    if len(now) == 10:
        y, mo, d = now.split("-")
        allowed.update({y, str(int(mo)), str(int(d)), mo, d})
    # counts derived by the writer itself (sections, number of changes, sources)
    for n in range(0, 11):
        allowed.add(str(n))
    return allowed


def ungrounded_numbers(text: str, facts: Dict[str, Any]) -> List[str]:
    allowed = allowed_numbers(facts)
    bad = []
    for m in _NUM_RE.findall(text or ""):
        tok = m.rstrip(",.")
        if tok in allowed or tok.replace(",", "") in allowed:
            continue
        bad.append(tok)
    return sorted(set(bad))
