"""Economy engagement — MN2 spend/earn, views, and per-user earnings highscore."""

from __future__ import annotations

import json
import logging
import os
import shutil
import tempfile
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

try:  # POSIX only; Windows dev boxes fall back to the thread lock.
    import fcntl
except ImportError:  # pragma: no cover
    fcntl = None  # type: ignore[assignment]

logger = logging.getLogger(__name__)

_BASE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_STORE = os.path.join(_BASE, "data", "economy_engagement.json")


class _StoreLock:
    """Re-entrant lock for the JSON store.

    A thread RLock covers threads in one process; an advisory flock on
    <store>.lock covers the several gunicorn worker processes (ports 5000
    and 5001) that share the file. Every read-modify-write runs inside
    "with _LOCK:" so no process can overwrite another's update.
    """

    def __init__(self) -> None:
        self._tlock = threading.RLock()
        self._depth = 0
        self._fh = None

    def __enter__(self) -> "_StoreLock":
        self._tlock.acquire()
        try:
            if self._depth == 0 and fcntl is not None:
                try:
                    os.makedirs(os.path.dirname(_STORE), exist_ok=True)
                    fh = open(_STORE + ".lock", "a+")
                    try:
                        fcntl.flock(fh, fcntl.LOCK_EX)
                    except Exception:
                        fh.close()
                        raise
                    self._fh = fh
                except OSError as exc:
                    logger.warning("economy store flock unavailable, thread lock only: %s", exc)
                    self._fh = None
            self._depth += 1
        except BaseException:
            self._tlock.release()
            raise
        return self

    def __exit__(self, *exc: Any) -> None:
        self._depth -= 1
        if self._depth == 0 and self._fh is not None:
            try:
                fcntl.flock(self._fh, fcntl.LOCK_UN)
            finally:
                self._fh.close()
                self._fh = None
        self._tlock.release()


_LOCK = _StoreLock()

DAILY_VISIT_MN2 = 0.01
HEARTBEAT_REWARD_MN2 = 0.002
HEARTBEAT_EVERY = 5
DAILY_EARN_CAP_MN2 = 0.15
PACK_COMMIT_BONUS_MN2 = 0.02
TIP_COMMIT_BONUS_BPS = 500  # 5% of tip back as engagement earn (capped)
BOOST_PRICE_MN2 = 0.1
BOOST_MULTIPLIER = 2.0
BOOST_SECONDS = 3600
PLEDGE_MIN_MN2 = 0.1
PLEDGE_YIELD_BPS = 800  # 8% on unlock after hold
PLEDGE_HOLD_SEC = 24 * 3600
STREAK_BONUS_PER_DAY = 0.005
STREAK_BONUS_CAP = 0.05
RECENT_ACTIVITY_LIMIT = 10

# Short-lived cache of limb-head calls so every poll does not wait on an 8 s timeout.
HEAD_CACHE_OK_SEC = 4.0
HEAD_CACHE_FAIL_SEC = 3.0
_HEAD_CACHE: Dict[str, tuple] = {}
_HEAD_CACHE_LOCK = threading.Lock()

CHALLENGES: tuple[dict[str, Any], ...] = (
    {
        "id": "first_tip",
        "title": "First tip",
        "goal": 1,
        "metric": "tips_count",
        "reward_mn2": 0.02,
        "description": "Tip operators once.",
    },
    {
        "id": "spend_quarter",
        "title": "Spend 0.25 MN2",
        "goal": 0.25,
        "metric": "spent_mn2",
        "reward_mn2": 0.03,
        "description": "Put 0.25 MN2 into the economy loop.",
    },
    {
        "id": "presence_25",
        "title": "25 heartbeats",
        "goal": 25,
        "metric": "heartbeats",
        "reward_mn2": 0.025,
        "description": "Stay present on /economy/.",
    },
    {
        "id": "pack_buyer",
        "title": "Buy a pack",
        "goal": 1,
        "metric": "packs_bought",
        "reward_mn2": 0.03,
        "description": "Purchase any house/limb pack.",
    },
    {
        "id": "streak_3",
        "title": "3-day streak",
        "goal": 3,
        "metric": "streak_days",
        "reward_mn2": 0.04,
        "description": "Claim daily commitment three days in a row.",
    },
)


def _utc_day() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _utc_week() -> str:
    now = datetime.now(timezone.utc)
    iso = now.isocalendar()
    return f"{iso.year}-W{iso.week:02d}"


def _now() -> float:
    return time.time()


def seconds_until_utc_midnight(now: Optional[float] = None) -> int:
    ts = float(now if now is not None else _now())
    nxt = (datetime.fromtimestamp(ts, timezone.utc) + timedelta(days=1)).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    return max(0, int(nxt.timestamp() - ts) + 1)


def reset_head_cache() -> None:
    with _HEAD_CACHE_LOCK:
        _HEAD_CACHE.clear()


def head_call(key: str, fn) -> Dict[str, Any]:
    """Call a limb-head getter through a short TTL cache (failures cached briefly too)."""
    now = time.monotonic()
    with _HEAD_CACHE_LOCK:
        hit = _HEAD_CACHE.get(key)
        if hit and hit[0] > now:
            return hit[1]
    try:
        result = fn()
    except Exception as exc:  # noqa: BLE001
        result = {"ok": False, "error": "head_exception", "detail": str(exc)[:200]}
    if not isinstance(result, dict):
        result = {"ok": False, "error": "head_bad_response"}
    note_head_result(key, result)
    return result


def note_head_result(key: str, result: Dict[str, Any]) -> None:
    ttl = HEAD_CACHE_OK_SEC if result.get("ok") else HEAD_CACHE_FAIL_SEC
    with _HEAD_CACHE_LOCK:
        _HEAD_CACHE[key] = (time.monotonic() + ttl, result)


def head_recently_down() -> bool:
    """True while a cached head call failed within the last few seconds."""
    now = time.monotonic()
    with _HEAD_CACHE_LOCK:
        return any(v[0] > now and not v[1].get("ok") for v in _HEAD_CACHE.values())


def head_state(result: Optional[Dict[str, Any]]) -> str:
    """online | starting | offline for a limb-head result."""
    if result and result.get("ok"):
        return "online"
    text = ("%s %s" % ((result or {}).get("error"), (result or {}).get("detail"))).lower()
    if "daemon_starting" in text or "http_503" in text or "warm" in text or "-28" in text:
        return "starting"
    return "offline"


def _prev_utc_day(day: str) -> str:
    try:
        dt = datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=timezone.utc)
        return (dt - timedelta(days=1)).strftime("%Y-%m-%d")
    except Exception:
        return ""


def _empty_store() -> Dict[str, Any]:
    return {"users": {}, "views": 0, "events": [], "updated_at": None}


def _load_file(path: str):
    """Return (data, error). data is a dict, or None when missing or corrupt."""
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except FileNotFoundError:
        return None, None
    except ValueError as exc:  # JSONDecodeError / UnicodeDecodeError
        return None, exc
    # other OSError (permissions, I/O): propagate, never treat as an empty store
    if not isinstance(data, dict):
        return None, ValueError("store is not a JSON object")
    return data, None


def _read() -> Dict[str, Any]:
    """Load the store. Call inside "with _LOCK".

    A corrupt file is moved aside (.corrupt-<ts>) and the last good .bak is
    used, instead of returning an empty store that the next write would
    persist over every user's data.
    """
    data, err = _load_file(_STORE)
    if data is not None:
        return data
    if err is None:
        return _empty_store()
    aside = "%s.corrupt-%d" % (_STORE, int(time.time()))
    try:
        os.replace(_STORE, aside)
    except OSError:
        pass
    logger.error("economy store corrupt (%s); moved to %s", err, aside)
    bak, _ = _load_file(_STORE + ".bak")
    if bak is not None:
        logger.warning("economy store restored from .bak")
        return bak
    return _empty_store()


def _write(data: Dict[str, Any]) -> None:
    """Atomically replace the store. Call inside "with _LOCK"."""
    directory = os.path.dirname(_STORE)
    os.makedirs(directory, exist_ok=True)
    data["updated_at"] = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    fd, tmp = tempfile.mkstemp(prefix=os.path.basename(_STORE) + ".", suffix=".tmp", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2)
            fh.write(chr(10))
            fh.flush()
            os.fsync(fh.fileno())
        if os.path.isfile(_STORE):
            try:
                shutil.copyfile(_STORE, _STORE + ".bak")
            except OSError:
                pass
        os.replace(tmp, _STORE)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _fingerprint(data: Dict[str, Any]) -> str:
    return json.dumps(data, sort_keys=True, default=str)


def _write_if_changed(data: Dict[str, Any], before: str) -> bool:
    """Write only when data differs from the _fingerprint taken right after reading."""
    if _fingerprint(data) == before:
        return False
    _write(data)
    return True


def _user_row(data: Dict[str, Any], user_id: str) -> Dict[str, Any]:
    uid = (user_id or "").strip() or "anon"
    users = dict(data.get("users") or {})
    row = dict(users.get(uid) or {})
    row.setdefault("user_id", uid)
    row.setdefault("views", 0)
    row.setdefault("spent_mn2", 0.0)
    row.setdefault("earned_mn2", 0.0)
    row.setdefault("weekly_earned_mn2", 0.0)
    row.setdefault("week_id", "")
    row.setdefault("heartbeats", 0)
    row.setdefault("tips_count", 0)
    row.setdefault("packs_bought", 0)
    row.setdefault("last_day", "")
    row.setdefault("daily_earned_mn2", 0.0)
    row.setdefault("daily_visit_claimed", "")
    row.setdefault("streak_days", 0)
    row.setdefault("streak_best", 0)
    row.setdefault("boost_until", 0.0)
    row.setdefault("challenges", {})
    row.setdefault("pledge", None)
    row.setdefault("invite_code", "")
    row.setdefault("referred_by", "")
    row.setdefault("referral_count", 0)
    row.setdefault("display_name", uid[:24])
    users[uid] = row
    data["users"] = users
    return row


def _append_event(data: Dict[str, Any], event: Dict[str, Any]) -> None:
    events = list(data.get("events") or [])
    events.insert(0, event)
    data["events"] = events[:400]


def _boost_mult(row: Dict[str, Any], *, now: float | None = None) -> float:
    ts = float(now if now is not None else _now())
    until = float(row.get("boost_until") or 0)
    if until > ts:
        return BOOST_MULTIPLIER
    return 1.0


def _roll_week(row: Dict[str, Any]) -> None:
    week = _utc_week()
    if row.get("week_id") != week:
        row["week_id"] = week
        row["weekly_earned_mn2"] = 0.0


def _book_earn(row: Dict[str, Any], amount: float) -> float:
    """Apply boost + book earned/weekly counters. Returns final amount."""
    _roll_week(row)
    mult = _boost_mult(row)
    final = round(float(amount or 0) * mult, 8)
    if final <= 0:
        return 0.0
    row["earned_mn2"] = round(float(row.get("earned_mn2") or 0) + final, 8)
    row["weekly_earned_mn2"] = round(float(row.get("weekly_earned_mn2") or 0) + final, 8)
    row["daily_earned_mn2"] = round(float(row.get("daily_earned_mn2") or 0) + final, 8)
    return final


def _progress_challenges(data: Dict[str, Any], row: Dict[str, Any]) -> list[dict[str, Any]]:
    """Mark completed challenges; returns newly completed (not yet paid) rows."""
    completed: list[dict[str, Any]] = []
    state = dict(row.get("challenges") or {})
    metrics = {
        "tips_count": float(row.get("tips_count") or 0),
        "spent_mn2": float(row.get("spent_mn2") or 0),
        "heartbeats": float(row.get("heartbeats") or 0),
        "packs_bought": float(row.get("packs_bought") or 0),
        "streak_days": float(row.get("streak_days") or 0),
    }
    for ch in CHALLENGES:
        cid = str(ch["id"])
        cur = dict(state.get(cid) or {})
        progress = float(metrics.get(str(ch["metric"]), 0) or 0)
        cur["progress"] = progress
        cur["goal"] = float(ch["goal"])
        if progress + 1e-12 >= float(ch["goal"]) and not cur.get("claimed"):
            if not cur.get("completed"):
                cur["completed"] = True
                cur["completed_at"] = _now()
                completed.append({"id": cid, "reward_mn2": float(ch["reward_mn2"]), **ch})
        state[cid] = cur
    row["challenges"] = state
    return completed


def get_mn2_balance(user_id: str) -> float:
    uid = (user_id or "").strip()
    if not uid:
        return 0.0
    try:
        from backend.services.mn2_wallet_service import get_balance_fast

        bal = get_balance_fast(uid)
        return float(bal.get("mn2_balance") or 0)
    except Exception:
        try:
            from backend.services.unified_points_database import unified_points_db

            points = unified_points_db.get_all_points(uid).get("points") or {}
            bal = float(points.get("mn2_balance") or 0)
            if bal == 0 and isinstance(points.get("systems"), dict):
                bal = float(points["systems"].get("mn2_balance") or 0)
            return bal
        except Exception:
            return 0.0


def debit_mn2(user_id: str, amount: float, *, source: str, metadata: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    uid = (user_id or "").strip()
    amt = float(amount or 0)
    if not uid or amt <= 0:
        return {"ok": False, "error": "invalid_debit"}
    from backend.services.unified_points_database import unified_points_db

    # One atomic check-and-subtract (thread + cross-process lock) instead of read balance, then write.
    result = unified_points_db.spend_points(
        user_id=uid,
        point_type="mn2_balance",
        amount=amt,
        source=source,
        metadata=metadata or {},
    )
    if not result.get("success", False):
        if result.get("error") == "insufficient_funds":
            return {
                "ok": False,
                "error": "insufficient_mn2",
                "mn2_balance": float(result.get("balance") or 0),
                "need_mn2": amt,
            }
        return {"ok": False, "error": "debit_failed", "detail": result}
    try:
        from backend.services.mn2_ledger import append_entry

        append_entry(
            uid,
            "economy_spend",
            -amt,
            metadata={"source": source, **(metadata or {})},
        )
    except Exception:
        pass
    return {"ok": True, "mn2_balance": get_mn2_balance(uid), "debited_mn2": amt}


def credit_engagement(user_id: str, amount: float, *, source: str, reference: str, metadata: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    uid = (user_id or "").strip()
    amt = float(amount or 0)
    if not uid or amt <= 0:
        return {"ok": False, "error": "invalid_credit"}
    from backend.services.game_mn2_rewards import credit_mn2
    from backend.services.mn2_chain_rewards_service import payout_reward_on_chain
    from backend.services.mn2_wallet_service import get_or_create_deposit_address

    # Ensure the user has an on-chain deposit wallet before crediting.
    wallet = get_or_create_deposit_address(uid)
    credited = credit_mn2(
        uid,
        amt,
        source=source,
        reference=reference,
        metadata={**(metadata or {}), "deposit_address": wallet.get("deposit_address")},
    )
    out: Dict[str, Any] = {
        "ok": bool(credited.get("ok") or credited.get("success")),
        "credit": credited,
        "wallet": {
            "deposit_address": wallet.get("deposit_address"),
            "success": bool(wallet.get("success")),
            "error": wallet.get("error"),
        },
        "mn2_balance": get_mn2_balance(uid),
        "earned_mn2": amt if (credited.get("ok") or credited.get("success")) else 0.0,
    }
    if out["ok"]:
        chain = payout_reward_on_chain(
            uid,
            amt,
            source=source,
            reference=reference,
            metadata=metadata or {},
        )
        out["chain"] = chain
        if chain.get("txid"):
            out["chain_txid"] = chain.get("txid")
            out["chain_address"] = chain.get("address")
    return out


def record_view(*, user_id: str = "", viewer_id: str = "", page: str = "/economy/") -> Dict[str, Any]:
    with _LOCK:
        data = _read()
        data["views"] = int(data.get("views") or 0) + 1
        uid = (user_id or viewer_id or "anon").strip() or "anon"
        row = _user_row(data, uid)
        row["views"] = int(row.get("views") or 0) + 1
        row["last_seen"] = _now()
        _append_event(
            data,
            {
                "id": f"view_{uuid.uuid4().hex[:8]}",
                "kind": "view",
                "user_id": uid,
                "page": page,
                "ts": _now(),
            },
        )
        _write(data)
        return {
            "ok": True,
            "views_total": int(data["views"]),
            "user_views": int(row["views"]),
            "user_id": uid,
        }


def _credit_and_book(
    *,
    user_id: str,
    base_amount: float,
    source: str,
    reference: str,
    metadata: Optional[Dict[str, Any]] = None,
    event_source: str = "",
) -> Dict[str, Any]:
    """Apply boost, credit wallet, book local counters."""
    uid = (user_id or "").strip()
    base = float(base_amount or 0)
    if not uid or base <= 0:
        return {"ok": False, "earned_mn2": 0.0}
    with _LOCK:
        data = _read()
        row = _user_row(data, uid)
        day = _utc_day()
        if row.get("last_day") != day:
            row["last_day"] = day
            row["daily_earned_mn2"] = 0.0
        daily = float(row.get("daily_earned_mn2") or 0)
        room = max(0.0, DAILY_EARN_CAP_MN2 - daily)
        mult = _boost_mult(row)
        target = round(min(base * mult, room), 8)
        _write(data)
    if target <= 0:
        return {"ok": False, "earned_mn2": 0.0, "error": "daily_cap_reached"}

    credited = credit_engagement(
        uid,
        target,
        source=source,
        reference=reference,
        metadata={**(metadata or {}), "base_mn2": base, "boost": mult},
    )
    ok = bool(credited.get("ok") or credited.get("success"))
    if not ok:
        return {"ok": False, "earned_mn2": 0.0, "credit": credited}

    with _LOCK:
        data = _read()
        row = _user_row(data, uid)
        _roll_week(row)
        row["earned_mn2"] = round(float(row.get("earned_mn2") or 0) + target, 8)
        row["weekly_earned_mn2"] = round(float(row.get("weekly_earned_mn2") or 0) + target, 8)
        row["daily_earned_mn2"] = round(float(row.get("daily_earned_mn2") or 0) + target, 8)
        _progress_challenges(data, row)
        _append_event(
            data,
            {
                "id": f"earn_{uuid.uuid4().hex[:8]}",
                "kind": "earn",
                "user_id": uid,
                "amount_mn2": target,
                "source": event_source or source,
                "ts": _now(),
            },
        )
        _write(data)
    out = {"ok": True, "earned_mn2": target, "credit": credited, "boost": mult}
    if isinstance(credited, dict):
        if credited.get("chain_txid"):
            out["chain_txid"] = credited.get("chain_txid")
            out["chain_address"] = credited.get("chain_address")
        chain = credited.get("chain") if isinstance(credited.get("chain"), dict) else None
        if chain and chain.get("txid"):
            out["chain_txid"] = chain.get("txid")
            out["chain_address"] = chain.get("address")
    return out


def record_heartbeat_earn(*, user_id: str, viewer_id: str = "") -> Dict[str, Any]:
    """Count heartbeats; every HEARTBEAT_EVERY awards a small MN2 earn under daily cap."""
    uid = (user_id or viewer_id or "").strip()
    if not uid:
        return {"ok": True, "earned_mn2": 0, "skipped": True, "reason": "no_user"}
    with _LOCK:
        data = _read()
        row = _user_row(data, uid)
        day = _utc_day()
        if row.get("last_day") != day:
            row["last_day"] = day
            row["daily_earned_mn2"] = 0.0
        row["heartbeats"] = int(row.get("heartbeats") or 0) + 1
        hb = int(row["heartbeats"])
        awarded = 0.0
        if hb % HEARTBEAT_EVERY == 0:
            awarded = HEARTBEAT_REWARD_MN2
        _progress_challenges(data, row)
        _write(data)

    if awarded <= 0:
        return {"ok": True, "earned_mn2": 0.0, "heartbeats": hb}
    out = _credit_and_book(
        user_id=uid,
        base_amount=awarded,
        source="economy_heartbeat",
        reference=f"economy_hb:{uid}:{_utc_day()}:{hb}",
        metadata={"heartbeats": hb},
        event_source="heartbeat",
    )
    out["heartbeats"] = hb
    return out


def claim_daily_visit(*, user_id: str) -> Dict[str, Any]:
    uid = (user_id or "").strip()
    if not uid:
        return {"ok": False, "error": "user_id_required"}
    day = _utc_day()
    streak = 1
    with _LOCK:
        data = _read()
        row = _user_row(data, uid)
        if row.get("daily_visit_claimed") == day:
            return {"ok": False, "error": "already_claimed_today", "earned_mn2": 0, "streak_days": int(row.get("streak_days") or 0)}
        saved = {k: row.get(k) for k in ("daily_visit_claimed", "streak_days", "streak_best")}
        prev = _prev_utc_day(day)
        if row.get("daily_visit_claimed") == prev:
            streak = int(row.get("streak_days") or 0) + 1
        else:
            streak = 1
        row["streak_days"] = streak
        row["streak_best"] = max(int(row.get("streak_best") or 0), streak)
        row["daily_visit_claimed"] = day
        if row.get("last_day") != day:
            row["last_day"] = day
            row["daily_earned_mn2"] = 0.0
        _progress_challenges(data, row)
        _write(data)

    streak_bonus = min(STREAK_BONUS_CAP, STREAK_BONUS_PER_DAY * max(0, streak - 1))
    base = DAILY_VISIT_MN2 + streak_bonus
    out = _credit_and_book(
        user_id=uid,
        base_amount=base,
        source="economy_daily_visit",
        reference=f"economy_daily:{uid}:{day}",
        metadata={"day": day, "streak_days": streak, "streak_bonus": streak_bonus},
        event_source="daily_visit",
    )
    out["day"] = day
    out["streak_days"] = streak
    out["streak_bonus_mn2"] = streak_bonus
    if not out.get("ok") and out.get("error") == "daily_cap_reached":
        out["seconds_until_reset"] = seconds_until_utc_midnight()
    if not out.get("ok"):
        # allow reclaim next call if credit failed
        with _LOCK:
            data = _read()
            row = _user_row(data, uid)
            if row.get("daily_visit_claimed") == day and float(out.get("earned_mn2") or 0) <= 0:
                # Credit failed: put back exactly what was there so the streak survives.
                for k, v in saved.items():
                    row[k] = v if v is not None else ("" if k == "daily_visit_claimed" else 0)
                _write(data)
    return out


def track_spend(*, user_id: str, amount_mn2: float, kind: str, bonus_mn2: float = 0.0) -> Dict[str, Any]:
    uid = (user_id or "").strip()
    amt = float(amount_mn2 or 0)
    bonus = float(bonus_mn2 or 0)
    if not uid or amt <= 0:
        return {"ok": False, "error": "invalid_spend"}
    with _LOCK:
        data = _read()
        row = _user_row(data, uid)
        row["spent_mn2"] = round(float(row.get("spent_mn2") or 0) + amt, 8)
        if kind == "tip":
            row["tips_count"] = int(row.get("tips_count") or 0) + 1
        if kind == "pack":
            row["packs_bought"] = int(row.get("packs_bought") or 0) + 1
        if bonus > 0:
            _roll_week(row)
            row["earned_mn2"] = round(float(row.get("earned_mn2") or 0) + bonus, 8)
            row["weekly_earned_mn2"] = round(float(row.get("weekly_earned_mn2") or 0) + bonus, 8)
        _progress_challenges(data, row)
        _append_event(
            data,
            {
                "id": f"spend_{uuid.uuid4().hex[:8]}",
                "kind": "spend",
                "user_id": uid,
                "amount_mn2": amt,
                "bonus_mn2": bonus,
                "source": kind,
                "ts": _now(),
            },
        )
        _write(data)
        return {"ok": True, "spent_mn2": row["spent_mn2"], "earned_mn2": row["earned_mn2"]}


def spend_and_tip(*, user_id: str, amount_mn2: float, note: str = "") -> Dict[str, Any]:
    from backend.services import mn2_limb_head_bridge as limb

    uid = (user_id or "").strip()
    amt = float(amount_mn2 or 0)
    if amt <= 0:
        return {"ok": False, "error": "amount_required"}
    debit = debit_mn2(uid, amt, source="economy_tip", metadata={"note": note[:200]})
    if not debit.get("ok"):
        return debit
    try:
        tip = limb.economy_tip(amount_mn2=amt, from_user=uid, note=note or "economy tip")
    except Exception as exc:
        tip = {"ok": False, "error": "head_exception", "detail": str(exc)[:200]}
    base_bonus = min(0.05, round(amt * (TIP_COMMIT_BONUS_BPS / 10000.0), 8))
    bonus_out = {"ok": False, "earned_mn2": 0.0}
    if base_bonus > 0:
        bonus_out = _credit_and_book(
            user_id=uid,
            base_amount=base_bonus,
            source="economy_tip_commit",
            reference=f"economy_tip_bonus:{uid}:{uuid.uuid4().hex[:8]}",
            metadata={"tip_mn2": amt},
            event_source="tip_commit",
        )
    track_spend(user_id=uid, amount_mn2=amt, kind="tip", bonus_mn2=0.0)
    payload = tip.get("response") if isinstance(tip.get("response"), dict) else tip
    # Local debit + commit bonus is enough for the easy money loop when head is down.
    return {
        "ok": True,
        "debited_mn2": amt,
        "commit_bonus_mn2": float(bonus_out.get("earned_mn2") or 0),
        "mn2_balance": debit.get("mn2_balance"),
        "tip": payload,
        "head_online": bool(tip.get("ok")),
        "head_error": None if tip.get("ok") else tip.get("error"),
    }


def spend_and_buy_pack(*, user_id: str, pack_id: str = "", price_hint: float = 0.0) -> Dict[str, Any]:
    from backend.services import mn2_limb_head_bridge as limb

    uid = (user_id or "").strip()
    # Prefer live pack price from head snapshot
    price = float(price_hint or 0)
    if price <= 0:
        snap = limb.economy_snapshot()
        offers = []
        if snap.get("ok"):
            resp = snap.get("response") if isinstance(snap.get("response"), dict) else {}
            offers = list(resp.get("offers") or [])
        if pack_id:
            match = next((o for o in offers if str(o.get("pack_id")) == pack_id), None)
            if match:
                price = float(match.get("price_mn2") or 0)
        elif offers:
            pack_id = str(offers[0].get("pack_id") or "")
            price = float(offers[0].get("price_mn2") or 0)
    if price <= 0:
        price = 1.0
    debit = debit_mn2(uid, price, source="economy_pack", metadata={"pack_id": pack_id})
    if not debit.get("ok"):
        return debit
    buy = limb.economy_buy_pack(pack_id=pack_id, buyer_id=uid)
    bonus_out = _credit_and_book(
        user_id=uid,
        base_amount=PACK_COMMIT_BONUS_MN2,
        source="economy_pack_commit",
        reference=f"economy_pack_bonus:{uid}:{pack_id or 'auto'}:{uuid.uuid4().hex[:6]}",
        metadata={"pack_id": pack_id, "price_mn2": price},
        event_source="pack_commit",
    )
    track_spend(user_id=uid, amount_mn2=price, kind="pack", bonus_mn2=0.0)
    payload = buy.get("response") if isinstance(buy.get("response"), dict) else buy
    return {
        "ok": bool(buy.get("ok")),
        "debited_mn2": price,
        "commit_bonus_mn2": float(bonus_out.get("earned_mn2") or 0),
        "mn2_balance": debit.get("mn2_balance"),
        "buy": payload,
        "head_error": None if buy.get("ok") else buy.get("error"),
    }


def _challenge_views(row: Dict[str, Any]) -> list[dict[str, Any]]:
    state = dict(row.get("challenges") or {})
    out = []
    for ch in CHALLENGES:
        cur = dict(state.get(ch["id"]) or {})
        out.append(
            {
                "id": ch["id"],
                "title": ch["title"],
                "description": ch["description"],
                "goal": float(ch["goal"]),
                "progress": float(cur.get("progress") or 0),
                "reward_mn2": float(ch["reward_mn2"]),
                "completed": bool(cur.get("completed")),
                "claimed": bool(cur.get("claimed")),
            }
        )
    return out


def user_stats(user_id: str) -> Dict[str, Any]:
    uid = (user_id or "").strip()
    recent: List[Dict[str, Any]] = []
    with _LOCK:
        data = _read()
        before = _fingerprint(data)
        row = {}
        if uid:
            live_row = _user_row(data, uid)
            _roll_week(live_row)
            _progress_challenges(data, live_row)
            _write_if_changed(data, before)
            row = dict(live_row)
            for ev in data.get("events") or []:
                if ev.get("user_id") == uid and ev.get("kind") != "view":
                    recent.append({
                        "id": ev.get("id"),
                        "kind": ev.get("kind"),
                        "amount_mn2": ev.get("amount_mn2"),
                        "bonus_mn2": ev.get("bonus_mn2"),
                        "source": ev.get("source"),
                        "ts": ev.get("ts"),
                    })
                    if len(recent) >= RECENT_ACTIVITY_LIMIT:
                        break
    now = _now()
    claimed_today = row.get("daily_visit_claimed") == _utc_day()
    reset_in = seconds_until_utc_midnight(now)
    boost_left = max(0.0, float(row.get("boost_until") or 0) - now)
    pledge = row.get("pledge") if isinstance(row.get("pledge"), dict) else None
    return {
        "ok": True,
        "user_id": uid,
        "mn2_balance": get_mn2_balance(uid) if uid else 0.0,
        "views": int(row.get("views") or 0),
        "spent_mn2": float(row.get("spent_mn2") or 0),
        "earned_mn2": float(row.get("earned_mn2") or 0),
        "weekly_earned_mn2": float(row.get("weekly_earned_mn2") or 0),
        "heartbeats": int(row.get("heartbeats") or 0),
        "tips_count": int(row.get("tips_count") or 0),
        "packs_bought": int(row.get("packs_bought") or 0),
        "daily_earned_mn2": float(row.get("daily_earned_mn2") or 0),
        "daily_cap_mn2": DAILY_EARN_CAP_MN2,
        "daily_visit_claimed": claimed_today,
        "daily_claim_seconds_left": reset_in if claimed_today else 0,
        "daily_reset_seconds_left": reset_in,
        "daily_cap_reached": float(row.get("daily_earned_mn2") or 0) + 1e-12 >= DAILY_EARN_CAP_MN2,
        "server_time": now,
        "recent_activity": recent,
        "streak_days": int(row.get("streak_days") or 0),
        "streak_best": int(row.get("streak_best") or 0),
        "boost_active": boost_left > 0,
        "boost_seconds_left": int(boost_left),
        "boost_multiplier": BOOST_MULTIPLIER if boost_left > 0 else 1.0,
        "challenges": _challenge_views(row) if uid else [],
        "pledge": pledge,
        "invite_code": row.get("invite_code") or "",
        "referral_count": int(row.get("referral_count") or 0),
    }


def leaderboard(*, limit: int = 20, period: str = "all") -> Dict[str, Any]:
    with _LOCK:
        data = _read()
        before = _fingerprint(data)
        rows = list((data.get("users") or {}).values())
        for r in rows:
            _roll_week(r)
        _write_if_changed(data, before)
        rows = list((data.get("users") or {}).values())
    key = "weekly_earned_mn2" if period == "weekly" else "earned_mn2"
    rows.sort(key=lambda r: float(r.get(key) or 0), reverse=True)
    board = []
    for i, r in enumerate(rows[: max(1, min(100, int(limit)))]):
        board.append(
            {
                "rank": i + 1,
                "user_id": r.get("user_id"),
                "display_name": r.get("display_name") or r.get("user_id"),
                "earned_mn2": float(r.get("earned_mn2") or 0),
                "weekly_earned_mn2": float(r.get("weekly_earned_mn2") or 0),
                "spent_mn2": float(r.get("spent_mn2") or 0),
                "views": int(r.get("views") or 0),
                "streak_days": int(r.get("streak_days") or 0),
            }
        )
    return {"ok": True, "leaderboard": board, "count": len(board), "period": period, "week": _utc_week()}


def activity_feed(*, limit: int = 30) -> Dict[str, Any]:
    with _LOCK:
        data = _read()
        events = list(data.get("events") or [])
    clean = []
    for ev in events:
        if ev.get("kind") in ("view",):
            continue
        clean.append(
            {
                "id": ev.get("id"),
                "kind": ev.get("kind"),
                "user_id": ev.get("user_id"),
                "amount_mn2": ev.get("amount_mn2"),
                "bonus_mn2": ev.get("bonus_mn2"),
                "source": ev.get("source"),
                "ts": ev.get("ts"),
            }
        )
        if len(clean) >= max(1, min(100, int(limit))):
            break
    return {"ok": True, "events": clean, "count": len(clean)}


def monitor(*, user_id: str = "") -> Dict[str, Any]:
    from backend.services import mn2_limb_head_bridge as limb

    with _LOCK:
        data = _read()
        views_total = int(data.get("views") or 0)
        users = list((data.get("users") or {}).values())
    live = 0
    revenue = 0.0
    head_ok = False
    snap = head_call("status", limb.economy_status) if hasattr(limb, "economy_status") else {"ok": False}
    if snap.get("ok"):
        head_ok = True
        resp = snap.get("response") if isinstance(snap.get("response"), dict) else {}
        live = int(resp.get("viewers_live") or 0)
        revenue = float(resp.get("revenue_mn2") or 0)
    top = leaderboard(limit=10).get("leaderboard") or []
    weekly = leaderboard(limit=5, period="weekly").get("leaderboard") or []
    me = user_stats(user_id) if user_id else None
    feed = activity_feed(limit=8).get("events") or []
    return {
        "ok": True,
        "head_online": head_ok,
        "head_state": head_state(snap),
        "server_time": _now(),
        "views_total": views_total,
        "viewers_live": live,
        "house_revenue_mn2": revenue,
        "users_tracked": len(users),
        "highscore": top,
        "weekly_highscore": weekly,
        "activity": feed,
        "me": me,
        "public_page": "/economy/",
        "earn_rules": {
            "daily_visit_mn2": DAILY_VISIT_MN2,
            "heartbeat_every": HEARTBEAT_EVERY,
            "heartbeat_reward_mn2": HEARTBEAT_REWARD_MN2,
            "daily_cap_mn2": DAILY_EARN_CAP_MN2,
            "pack_commit_bonus_mn2": PACK_COMMIT_BONUS_MN2,
            "tip_commit_bonus_bps": TIP_COMMIT_BONUS_BPS,
            "boost_price_mn2": BOOST_PRICE_MN2,
            "boost_multiplier": BOOST_MULTIPLIER,
            "boost_seconds": BOOST_SECONDS,
            "pledge_min_mn2": PLEDGE_MIN_MN2,
            "pledge_yield_bps": PLEDGE_YIELD_BPS,
            "pledge_hold_sec": PLEDGE_HOLD_SEC,
            "streak_bonus_per_day": STREAK_BONUS_PER_DAY,
        },
    }


def spend_and_buy_upgrade(*, user_id: str, upgrade_id: str = "hands_basic") -> Dict[str, Any]:
    """Debit MN2 then purchase a limb-head upgrade SKU."""
    from backend.services import mn2_limb_head_bridge as limb

    uid = (user_id or "").strip()
    sku = (upgrade_id or "hands_basic").strip() or "hands_basic"
    price = 1.0
    listed = limb._get_json("/api/tools/upgrades")
    if listed.get("ok"):
        resp = listed.get("response") if isinstance(listed.get("response"), dict) else {}
        for row in resp.get("upgrades") or []:
            if str(row.get("id") or "") == sku:
                price = float(row.get("price_mn2") or price)
                break
    debit = debit_mn2(uid, price, source="economy_upgrade", metadata={"upgrade_id": sku})
    if not debit.get("ok"):
        return debit
    buy = limb._post_json(
        "/api/tools/upgrades/purchase",
        {"upgrade_id": sku, "buyer_id": uid, "txid": f"ledger:economy:{uid}:{sku}"},
    )
    track_spend(user_id=uid, amount_mn2=price, kind="upgrade", bonus_mn2=0.0)
    payload = buy.get("response") if isinstance(buy.get("response"), dict) else buy
    return {
        "ok": bool(buy.get("ok")),
        "debited_mn2": price,
        "mn2_balance": debit.get("mn2_balance"),
        "upgrade": payload,
        "head_error": None if buy.get("ok") else buy.get("error"),
    }


def buy_boost(*, user_id: str) -> Dict[str, Any]:
    """Spend MN2 for a timed earn multiplier."""
    uid = (user_id or "").strip()
    if not uid:
        return {"ok": False, "error": "user_id_required"}
    debit = debit_mn2(uid, BOOST_PRICE_MN2, source="economy_boost", metadata={"seconds": BOOST_SECONDS})
    if not debit.get("ok"):
        return debit
    until = _now() + BOOST_SECONDS
    with _LOCK:
        data = _read()
        row = _user_row(data, uid)
        prev = float(row.get("boost_until") or 0)
        row["boost_until"] = max(prev, _now()) + BOOST_SECONDS if prev > _now() else until
        until = float(row["boost_until"])
        track_local = True
        _append_event(
            data,
            {
                "id": f"boost_{uuid.uuid4().hex[:8]}",
                "kind": "boost",
                "user_id": uid,
                "amount_mn2": BOOST_PRICE_MN2,
                "source": "earn_boost",
                "ts": _now(),
            },
        )
        _write(data)
    if track_local:
        track_spend(user_id=uid, amount_mn2=BOOST_PRICE_MN2, kind="boost", bonus_mn2=0.0)
    return {
        "ok": True,
        "debited_mn2": BOOST_PRICE_MN2,
        "boost_until": until,
        "boost_seconds_left": int(max(0, until - _now())),
        "multiplier": BOOST_MULTIPLIER,
        "mn2_balance": debit.get("mn2_balance"),
    }


def open_pledge(*, user_id: str, amount_mn2: float) -> Dict[str, Any]:
    """Lock MN2 for a hold period; unlock later with yield."""
    uid = (user_id or "").strip()
    amt = float(amount_mn2 or 0)
    if not uid:
        return {"ok": False, "error": "user_id_required"}
    if amt < PLEDGE_MIN_MN2:
        return {"ok": False, "error": f"pledge_min:{PLEDGE_MIN_MN2}"}
    with _LOCK:
        data = _read()
        row = _user_row(data, uid)
        if isinstance(row.get("pledge"), dict) and row["pledge"].get("amount_mn2"):
            return {"ok": False, "error": "pledge_already_open", "pledge": row["pledge"]}
    debit = debit_mn2(uid, amt, source="economy_pledge", metadata={"hold_sec": PLEDGE_HOLD_SEC})
    if not debit.get("ok"):
        return debit
    unlock_at = _now() + PLEDGE_HOLD_SEC
    pledge = {
        "amount_mn2": amt,
        "opened_at": _now(),
        "unlock_at": unlock_at,
        "yield_bps": PLEDGE_YIELD_BPS,
    }
    with _LOCK:
        data = _read()
        row = _user_row(data, uid)
        row["pledge"] = pledge
        _append_event(
            data,
            {
                "id": f"pledge_{uuid.uuid4().hex[:8]}",
                "kind": "pledge",
                "user_id": uid,
                "amount_mn2": amt,
                "source": "open",
                "ts": _now(),
            },
        )
        _write(data)
    track_spend(user_id=uid, amount_mn2=amt, kind="pledge", bonus_mn2=0.0)
    return {"ok": True, "pledge": pledge, "mn2_balance": debit.get("mn2_balance")}


def unlock_pledge(*, user_id: str) -> Dict[str, Any]:
    uid = (user_id or "").strip()
    if not uid:
        return {"ok": False, "error": "user_id_required"}
    with _LOCK:
        data = _read()
        row = _user_row(data, uid)
        pledge = row.get("pledge") if isinstance(row.get("pledge"), dict) else None
        if not pledge:
            return {"ok": False, "error": "no_pledge"}
        if float(pledge.get("unlock_at") or 0) > _now():
            return {
                "ok": False,
                "error": "pledge_locked",
                "seconds_left": int(float(pledge.get("unlock_at") or 0) - _now()),
                "pledge": pledge,
            }
        principal = float(pledge.get("amount_mn2") or 0)
        yield_amt = round(principal * (float(pledge.get("yield_bps") or PLEDGE_YIELD_BPS) / 10000.0), 8)
        row["pledge"] = None
        _write(data)

    total = round(principal + yield_amt, 8)
    credited = credit_engagement(
        uid,
        total,
        source="economy_pledge_unlock",
        reference=f"economy_pledge:{uid}:{uuid.uuid4().hex[:8]}",
        metadata={"principal": principal, "yield_mn2": yield_amt},
    )
    ok = bool(credited.get("ok") or credited.get("success"))
    if ok:
        with _LOCK:
            data = _read()
            row = _user_row(data, uid)
            _roll_week(row)
            row["earned_mn2"] = round(float(row.get("earned_mn2") or 0) + yield_amt, 8)
            row["weekly_earned_mn2"] = round(float(row.get("weekly_earned_mn2") or 0) + yield_amt, 8)
            _append_event(
                data,
                {
                    "id": f"pledge_{uuid.uuid4().hex[:8]}",
                    "kind": "pledge_unlock",
                    "user_id": uid,
                    "amount_mn2": total,
                    "bonus_mn2": yield_amt,
                    "source": "unlock",
                    "ts": _now(),
                },
            )
            _write(data)
    else:
        # restore pledge on credit failure
        with _LOCK:
            data = _read()
            row = _user_row(data, uid)
            row["pledge"] = pledge
            _write(data)
    return {
        "ok": ok,
        "principal_mn2": principal,
        "yield_mn2": yield_amt if ok else 0.0,
        "returned_mn2": total if ok else 0.0,
        "credit": credited,
    }


def claim_challenge(*, user_id: str, challenge_id: str) -> Dict[str, Any]:
    uid = (user_id or "").strip()
    cid = (challenge_id or "").strip()
    if not uid or not cid:
        return {"ok": False, "error": "user_id_and_challenge_required"}
    ch = next((c for c in CHALLENGES if c["id"] == cid), None)
    if not ch:
        return {"ok": False, "error": "unknown_challenge"}
    with _LOCK:
        data = _read()
        row = _user_row(data, uid)
        _progress_challenges(data, row)
        state = dict(row.get("challenges") or {})
        cur = dict(state.get(cid) or {})
        if cur.get("claimed"):
            return {"ok": False, "error": "already_claimed"}
        if not cur.get("completed"):
            return {"ok": False, "error": "not_completed", "progress": cur.get("progress"), "goal": ch["goal"]}
        _write(data)

    out = _credit_and_book(
        user_id=uid,
        base_amount=float(ch["reward_mn2"]),
        source="economy_challenge",
        reference=f"economy_ch:{uid}:{cid}",
        metadata={"challenge_id": cid},
        event_source=f"challenge:{cid}",
    )
    if out.get("ok"):
        with _LOCK:
            data = _read()
            row = _user_row(data, uid)
            state = dict(row.get("challenges") or {})
            cur = dict(state.get(cid) or {})
            cur["claimed"] = True
            cur["claimed_at"] = _now()
            state[cid] = cur
            row["challenges"] = state
            _write(data)
    out["challenge_id"] = cid
    return out


def ensure_invite_code(*, user_id: str) -> Dict[str, Any]:
    uid = (user_id or "").strip()
    if not uid:
        return {"ok": False, "error": "user_id_required"}
    with _LOCK:
        data = _read()
        row = _user_row(data, uid)
        code = str(row.get("invite_code") or "").strip()
        if not code:
            code = f"ECO{uuid.uuid4().hex[:6].upper()}"
            row["invite_code"] = code
            _write(data)
    return {"ok": True, "invite_code": code, "share_url": f"/economy/?ref={code}"}


def redeem_invite(*, user_id: str, code: str) -> Dict[str, Any]:
    uid = (user_id or "").strip()
    raw = (code or "").strip().upper()
    if not uid or not raw:
        return {"ok": False, "error": "user_id_and_code_required"}
    with _LOCK:
        data = _read()
        row = _user_row(data, uid)
        if row.get("referred_by"):
            return {"ok": False, "error": "already_referred"}
        inviter_id = None
        for other in (data.get("users") or {}).values():
            if str(other.get("invite_code") or "").upper() == raw:
                inviter_id = str(other.get("user_id") or "")
                break
        if not inviter_id or inviter_id == uid:
            return {"ok": False, "error": "invalid_code"}
        row["referred_by"] = inviter_id
        inv = _user_row(data, inviter_id)
        inv["referral_count"] = int(inv.get("referral_count") or 0) + 1
        _write(data)

    bonus = 0.02
    mine = _credit_and_book(
        user_id=uid,
        base_amount=bonus,
        source="economy_referral_join",
        reference=f"economy_ref_join:{uid}:{raw}",
        metadata={"code": raw, "inviter": inviter_id},
        event_source="referral_join",
    )
    theirs = _credit_and_book(
        user_id=inviter_id,
        base_amount=bonus,
        source="economy_referral_invite",
        reference=f"economy_ref_inv:{inviter_id}:{uid}",
        metadata={"invitee": uid, "code": raw},
        event_source="referral_invite",
    )
    return {
        "ok": True,
        "referred_by": inviter_id,
        "join_bonus_mn2": float(mine.get("earned_mn2") or 0),
        "inviter_bonus_mn2": float(theirs.get("earned_mn2") or 0),
    }


def mechanics_catalog() -> Dict[str, Any]:
    """Site-facing map of daemon menu mechanics people can drive from /economy/."""
    return {
        "ok": True,
        "mechanics": [
            {"id": "heartbeat", "label": "Stay present", "earn": True, "spend": False, "api": "heartbeat"},
            {"id": "daily_visit", "label": "Daily commitment", "earn": True, "spend": False, "api": "claim-daily"},
            {"id": "boost", "label": "Earn boost 2x/1h", "earn": True, "spend": True, "api": "boost"},
            {"id": "pledge", "label": "Commitment pledge", "earn": True, "spend": True, "api": "pledge"},
            {"id": "challenges", "label": "Challenges", "earn": True, "spend": False, "api": "challenges"},
            {"id": "tip", "label": "Tip operators", "earn": True, "spend": True, "api": "tip"},
            {"id": "buy_pack", "label": "Buy starter pack", "earn": True, "spend": True, "api": "buy-pack"},
            {"id": "upgrade_hands", "label": "Buy Hands Basic", "earn": False, "spend": True, "api": "buy-upgrade"},
            {"id": "missions", "label": "Mission board", "earn": False, "spend": False, "proxy": "/api/economy/tools/missions"},
            {"id": "upgrades", "label": "Paid upgrades", "earn": False, "spend": True, "proxy": "/api/economy/tools/upgrades"},
            {"id": "packs", "label": "Pack marketplace", "earn": False, "spend": True, "proxy": "/api/economy/tools/packs"},
            {"id": "treasury", "label": "Treasury splits", "earn": False, "spend": False, "proxy": "/api/economy/tools/treasury"},
            {"id": "battle", "label": "Battle bridge", "earn": False, "spend": False, "proxy": "/api/economy/tools/battle"},
            {"id": "mobile", "label": "Mobile companion", "earn": False, "spend": False, "proxy": "/api/economy/tools/mobile"},
        ],
    }


def revenue_breakdown() -> Dict[str, Any]:
    """Read-only revenue split from the limb head snapshot (cached a few seconds)."""
    from backend.services import mn2_limb_head_bridge as limb

    snap = head_call("snapshot", limb.economy_snapshot)
    state = head_state(snap)
    if not snap.get("ok"):
        return {"ok": True, "head_online": False, "head_state": state, "revenue_mn2": 0.0,
                "slices": [], "fee_bps": 0, "pack_sales": 0, "heartbeats": 0, "viewers_live": 0}
    resp = snap.get("response") if isinstance(snap.get("response"), dict) else {}
    br = resp.get("breakdown") if isinstance(resp.get("breakdown"), dict) else {}

    def _f(k: str) -> float:
        try:
            return float(br.get(k) or 0)
        except (TypeError, ValueError):
            return 0.0

    slices = [
        {"id": "tips", "label": "Tips", "mn2": _f("tips_mn2")},
        {"id": "packs", "label": "Packs", "mn2": _f("pack_volume_mn2")},
        {"id": "battles", "label": "Battles", "mn2": _f("battle_volume_mn2")},
        {"id": "treasury", "label": "Treasury (fee share)", "mn2": _f("treasury_volume_mn2")},
    ]
    return {
        "ok": True,
        "head_online": True,
        "head_state": "online",
        "revenue_mn2": float(resp.get("revenue_mn2") or 0),
        "fee_bps": int(br.get("fee_bps") or 0),
        "pack_sales": int(br.get("pack_sales") or 0),
        "heartbeats": int(resp.get("heartbeats") or 0),
        "viewers_live": int(resp.get("viewers_live") or 0),
        "slices": slices,
    }
