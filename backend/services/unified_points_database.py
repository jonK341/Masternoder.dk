"""
Unified Points Database
Stores and aggregates user points across all systems.

Implementation notes:
- **Canonical writes:** `add_points` persists to the file store first (`logs/unified_points/<user_id>.json`),
  then best-effort SQL (`player_levels`, `system_point_snapshots`, etc.).
- **Canonical reads:** `get_all_points` merges **file + DB** with `max()` per scalar and per `systems` key
  so UI/shop/profile never disagree when one backend lags the other.
- Uses SQLite tables created by existing migration scripts (e.g. player_levels, xp_history, system_point_snapshots).
- Works without ORM models (raw SQL via SQLAlchemy db.session.execute(text(...))).
"""
import logging
import os
import json
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime
from typing import Dict, Optional, Any

try:  # POSIX only; on Windows dev boxes the thread lock is all there is.
    import fcntl
except ImportError:  # pragma: no cover
    fcntl = None

from sqlalchemy import text

_logger = logging.getLogger(__name__)

# Gate S: per-user file lock + idempotency cache for money-critical point types
_USER_LOCKS: Dict[str, threading.RLock] = {}
_IDEMPOTENCY_LOCK = threading.RLock()
_IDEMPOTENCY_CACHE: Dict[str, str] = {}
_MONEY_POINT_TYPES = frozenset({
    "mn2_balance", "coins", "casino_fiat_balance", "mn2_staked", "shop_balance",
})


# Durable idempotency: references seen for money types are kept in the user's own
# file (store["refs"]), so they survive restarts and are shared by every worker.
_MAX_DURABLE_REFS = 500

_FLOCK_STATE = threading.local()


@contextmanager
def _cross_process_lock(lock_path: str):
    """Exclusive flock on ``lock_path``, re-entrant within one thread.

    Gunicorn runs several worker processes, so a threading lock alone does not stop
    two workers from interleaving a read-modify-write of the same file.
    """
    depth = getattr(_FLOCK_STATE, "held", None)
    if depth is None:
        depth = _FLOCK_STATE.held = {}
    if depth.get(lock_path):
        depth[lock_path] += 1
        try:
            yield
        finally:
            depth[lock_path] -= 1
        return
    handle = None
    try:
        if fcntl is not None:
            os.makedirs(os.path.dirname(lock_path) or ".", exist_ok=True)
            handle = open(lock_path, "a+")
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        depth[lock_path] = 1
        yield
    finally:
        depth.pop(lock_path, None)
        if handle is not None:
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
            finally:
                handle.close()


def atomic_write_json(path: str, payload: Any, *, indent: Optional[int] = 2) -> None:
    """Write JSON via a unique temp file + fsync + os.replace (never a shared ``.tmp`` name)."""
    tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.{uuid.uuid4().hex[:8]}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=indent)
            f.flush()
            try:
                os.fsync(f.fileno())
            except OSError:
                pass
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _user_lock(user_id: str) -> threading.RLock:
    with _IDEMPOTENCY_LOCK:
        lock = _USER_LOCKS.get(user_id)
        if lock is None:
            lock = threading.RLock()
            _USER_LOCKS[user_id] = lock
        return lock


@contextmanager
def _unified_points_db_context():
    """
    Use the active Flask app during HTTP requests.
    Avoid calling create_app() on every read/write — that spins up the full app stack and can stall workers.
    """
    try:
        from flask import has_app_context, has_request_context

        if has_request_context() or has_app_context():
            yield
            return
    except Exception:
        pass
    from src.app import create_app

    app = create_app()
    with app.app_context():
        yield


class UnifiedPointsDatabase:
    """DB-backed unified points store with sane defaults and fallbacks."""

    def __init__(self, base_dir: Optional[str] = None):
        self.base_dir = base_dir or os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        self.points_dir = os.path.join(self.base_dir, "logs", "unified_points")
        os.makedirs(self.points_dir, exist_ok=True)

    def _points_file(self, user_id: str) -> str:
        return os.path.join(self.points_dir, f"{user_id}.json")

    def _load_file_store(self, user_id: str) -> Dict[str, Any]:
        path = self._points_file(user_id)
        if os.path.exists(path):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    return json.load(f) or {}
            except Exception:
                return {}
        return {}

    @staticmethod
    def _effective_systems(store: Dict[str, Any]) -> Dict[str, Any]:
        """The store's "systems" plus legacy top-level money keys the "systems" block lacks.

        Old files kept mn2_balance / coins at the top level. Every reader and writer resolves a
        balance through this one view, so the fast path, the merged path and the writer agree.
        """
        raw = store.get("systems") if isinstance(store.get("systems"), dict) else {}
        eff = dict(raw)
        for k in _MONEY_POINT_TYPES:
            if k not in eff and k in store and isinstance(store.get(k), (int, float)):
                eff[k] = store[k]
        return eff

    def _sql_seed_value(self, user_id: str, point_type: str) -> float:
        """Latest SQL snapshot for a money type the user's file has no key for (0 when none / no DB)."""
        try:
            db_pts = self._points_payload_from_db(user_id)
        except Exception:
            return 0.0
        if not db_pts:
            return 0.0
        try:
            return float((db_pts.get("systems") or {}).get(point_type, 0) or 0)
        except (TypeError, ValueError):
            return 0.0

    def get_money_balance(self, user_id: str, point_type: str = "mn2_balance", *, allow_sql: bool = True) -> float:
        """THE balance of a money type: file key, else legacy top-level key, else SQL snapshot, else 0.

        This is exactly the value get_all_points reports and the value a debit is checked against.
        """
        store = self._load_file_store(user_id)
        eff = self._effective_systems(store)
        if point_type in eff:
            try:
                return float(eff[point_type] or 0)
            except (TypeError, ValueError):
                return 0.0
        if allow_sql and point_type in _MONEY_POINT_TYPES:
            return self._sql_seed_value(user_id, point_type)
        return 0.0

    def _flock_path(self, user_id: str) -> str:
        return os.path.join(self.points_dir, f"{user_id}.lock")

    def _store_lock(self, user_id: str):
        """Cross-process lock for one user's points file."""
        return _cross_process_lock(self._flock_path(user_id))

    def _save_file_store(self, user_id: str, store: Dict[str, Any]) -> None:
        """Atomic write (unique tmp + fsync + os.replace) under the per-user thread and file locks."""
        path = self._points_file(user_id)
        with _user_lock(user_id):
            with self._store_lock(user_id):
                atomic_write_json(path, store)

    _ensured_player_levels: set = set()

    def _ensure_player_level_row(self, db, user_id: str):
        # Skip repeat INSERT OR IGNORE on the read path — SQLite write locks stall profile loads.
        uid = (user_id or "").strip()
        if uid and uid in UnifiedPointsDatabase._ensured_player_levels:
            return
        # Production schemas may differ; try the most complete schema first, then fall back.
        try:
            db.session.execute(
                text(
                    """
                    INSERT OR IGNORE INTO player_levels (user_id, level, total_xp, current_level_xp, xp_to_next_level)
                    VALUES (:user_id, 1, 0, 0, 100)
                    """
                ),
                {"user_id": user_id},
            )
            if uid:
                UnifiedPointsDatabase._ensured_player_levels.add(uid)
            return
        except Exception:
            pass

        try:
            db.session.execute(
                text(
                    """
                    INSERT OR IGNORE INTO player_levels (user_id, total_xp)
                    VALUES (:user_id, 0)
                    """
                ),
                {"user_id": user_id},
            )
            if uid:
                UnifiedPointsDatabase._ensured_player_levels.add(uid)
            return
        except Exception:
            pass

        try:
            db.session.execute(
                text("INSERT OR IGNORE INTO player_levels (user_id) VALUES (:user_id)"),
                {"user_id": user_id},
            )
            if uid:
                UnifiedPointsDatabase._ensured_player_levels.add(uid)
        except Exception:
            # If player_levels doesn't exist at all, we'll fall back to snapshots.
            pass

    @staticmethod
    def _durable_ref_key(point_type: str, metadata: Optional[Dict[str, Any]]) -> str:
        """``<type>:<reference>`` for money types that carry a reference, else ''."""
        meta = metadata if isinstance(metadata, dict) else {}
        if point_type not in _MONEY_POINT_TYPES and not meta.get("durable_reference"):
            return ""
        ref = str(meta.get("reference") or meta.get("idempotency_key") or "").strip()
        return f"{point_type}:{ref}" if ref else ""

    def _award_points_file_fallback(
        self,
        user_id: str,
        point_type: str,
        amount: float,
        source: str,
        metadata: Optional[Dict[str, Any]] = None,
        *,
        _require_funds: bool = False,
    ) -> Dict:
        """Apply one delta to the user's file under the thread + cross-process locks.

        Money types with a ``reference`` are deduplicated durably (``store["refs"]``).
        With ``_require_funds`` a negative delta is refused if it would overdraw.
        """
        pt = (point_type or "").strip()
        amt = float(amount or 0)
        if not pt:
            return {"success": False, "error": "point_type is required"}

        with _user_lock(user_id):
            with self._store_lock(user_id):
                store = self._load_file_store(user_id)
                systems = store.get("systems") if isinstance(store.get("systems"), dict) else {}
                for _k, _v in self._effective_systems(store).items():
                    systems.setdefault(_k, _v)

                ref_key = self._durable_ref_key(pt, metadata)
                refs = store.get("refs") if isinstance(store.get("refs"), dict) else {}
                if ref_key and ref_key in refs:
                    return {
                        "success": True,
                        "duplicate": True,
                        "user_id": user_id,
                        "point_type": pt,
                        "amount": amt,
                        "message": "Idempotent duplicate skipped",
                    }

                is_xp = pt in ("xp", "xp_points", "xp_total")
                if is_xp:
                    current = float(store.get("xp_total", 0) or 0)
                elif pt in systems:
                    current = float(systems.get(pt, 0) or 0)
                elif pt in _MONEY_POINT_TYPES:
                    # The file has no key yet: start from what the user is shown (the SQL snapshot), so a
                    # first credit or debit does not make the visible balance jump or fail.
                    current = self._sql_seed_value(user_id, pt)
                else:
                    current = 0.0
                if _require_funds and amt < 0 and current + 1e-12 < -amt:
                    return {
                        "success": False,
                        "error": "insufficient_funds",
                        "user_id": user_id,
                        "point_type": pt,
                        "balance": current,
                        "need": -amt,
                    }

                if is_xp:
                    store["xp_total"] = current + amt
                    balance_after = store["xp_total"]
                else:
                    systems[pt] = current + amt
                    balance_after = systems[pt]
                    if pt == "trophy_points":
                        systems["trophies_collected"] = int(systems.get("trophies_collected", 0) or 0) + 1
                    store["systems"] = systems

                if ref_key:
                    refs[ref_key] = datetime.now().isoformat()
                    if len(refs) > _MAX_DURABLE_REFS:
                        for old in list(refs)[: len(refs) - _MAX_DURABLE_REFS]:
                            refs.pop(old, None)
                    store["refs"] = refs

                xp_total = float(store.get("xp_total", 0) or 0)
                store["level"] = max(1, int(xp_total // 1000) + 1)
                store["updated_at"] = datetime.now().isoformat()
                store["last_source"] = source
                store["last_metadata"] = metadata or {}
                self._save_file_store(user_id, store)

        return {
            "success": True,
            "user_id": user_id,
            "point_type": pt,
            "amount": amt,
            "balance_after": balance_after,
            "balance_before": current,
            "reference": ref_key.split(":", 1)[1] if ref_key else None,
            "message": "Points updated (file)",
        }

    def _remember_idempotency(self, user_id: str, pt: str, metadata: Optional[Dict[str, Any]]) -> Optional[Dict]:
        """In-process fast path; the durable check in the file store is authoritative."""
        meta = metadata if isinstance(metadata, dict) else {}
        ref = str(meta.get("reference") or meta.get("idempotency_key") or "").strip()
        if not (ref and (pt in _MONEY_POINT_TYPES or meta.get("durable_reference"))):
            return None
        cache_key = f"{user_id}:{pt}:{ref}"
        with _IDEMPOTENCY_LOCK:
            if cache_key in _IDEMPOTENCY_CACHE:
                return {
                    "success": True,
                    "duplicate": True,
                    "user_id": user_id,
                    "point_type": pt,
                    "message": "Idempotent duplicate skipped",
                }
            _IDEMPOTENCY_CACHE[cache_key] = datetime.now().isoformat()
        return None

    def _forget_idempotency(self, user_id: str, pt: str, metadata: Optional[Dict[str, Any]]) -> None:
        meta = metadata if isinstance(metadata, dict) else {}
        ref = str(meta.get("reference") or meta.get("idempotency_key") or "").strip()
        if ref:
            with _IDEMPOTENCY_LOCK:
                _IDEMPOTENCY_CACHE.pop(f"{user_id}:{pt}:{ref}", None)

    def transfer_points(
        self,
        from_user_id: str,
        to_user_id: str,
        point_type: str,
        amount: float,
        reason: str = "transfer",
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Dict:
        """Move non-money points from one user to another: atomic debit, then credit, refund if the credit fails.

        Needs metadata["reference"]. Each leg carries its own durable reference, so a retry or a double click
        applies once; if a crash left only the debit applied, the retry finishes the credit. Money types, XP
        and self-transfers are refused (MN2 and coins move through the MN2 transfer and gift services).
        """
        pt = (point_type or "").strip()
        src, dst = str(from_user_id or "").strip(), str(to_user_id or "").strip()
        try:
            amt = float(amount)
        except (TypeError, ValueError):
            return {"success": False, "error": "invalid_amount"}
        if amt != amt or amt in (float("inf"), float("-inf")) or amt <= 0:
            return {"success": False, "error": "amount must be positive"}
        if not (pt and src and dst):
            return {"success": False, "error": "from_user_id, to_user_id and point_type are required"}
        if src == dst:
            return {"success": False, "error": "cannot_transfer_to_self"}
        if pt in _MONEY_POINT_TYPES or pt in ("xp", "xp_points", "xp_total", "credits"):
            return {"success": False, "error": "point_type_not_allowed"}
        meta = dict(metadata) if isinstance(metadata, dict) else {}
        ref = str(meta.get("reference") or meta.get("idempotency_key") or "").strip()
        if not ref:
            return {"success": False, "error": "reference_required"}
        base = {k: v for k, v in meta.items() if k not in ("reference", "idempotency_key")}
        base.update({"durable_reference": True, "reason": reason, "from": src, "to": dst})
        debit = self.spend_points(src, pt, amt, source="transfer_out", metadata={**base, "reference": f"transfer:{ref}:out:{src}"})
        if not debit.get("success"):
            return debit
        credit = self.add_points(dst, pt, amt, source="transfer_in", metadata={**base, "reference": f"transfer:{ref}:in:{dst}"})
        if not credit.get("success"):
            self.add_points(src, pt, amt, source="transfer_refund", metadata={**base, "reference": f"transfer:{ref}:refund:{src}"})
            return {"success": False, "error": "credit_failed_refunded"}
        return {
            "success": True,
            "duplicate": bool(debit.get("duplicate") and credit.get("duplicate")),
            "from_user_id": src, "to_user_id": dst, "point_type": pt, "amount": amt, "reference": ref,
        }

    def add_points_batch(self, user_id: str, items: Any, source: str = "batch") -> Dict:
        """Apply several non-money credits. The whole batch is validated first; nothing is applied if any item is bad."""
        if not isinstance(items, list) or not items:
            return {"success": False, "error": "points_batch must be a non-empty list"}
        clean = []
        for it in items[:100]:
            if not isinstance(it, dict):
                return {"success": False, "error": "invalid_item"}
            pt = str(it.get("point_type") or it.get("type") or "").strip()
            try:
                amt = float(it.get("amount") or 0)
            except (TypeError, ValueError):
                return {"success": False, "error": "invalid_amount"}
            if not pt or pt in _MONEY_POINT_TYPES or amt != amt or amt <= 0:
                return {"success": False, "error": "invalid_item", "point_type": pt}
            clean.append((pt, amt, it.get("metadata") if isinstance(it.get("metadata"), dict) else None))
        results = [self.add_points(user_id, pt, amt, source, meta) for pt, amt, meta in clean]
        return {"success": all(r.get("success") for r in results), "user_id": user_id, "applied": len(results)}

    def add_points(self, user_id: str, point_type: str, amount: float, source: str = "system", metadata: Optional[Dict[str, Any]] = None) -> Dict:
        """Add (or, with a negative amount, remove) points. File store first, SQL mirror best-effort."""
        pt = (point_type or "").strip()
        amt = float(amount or 0)
        if not pt:
            return {"success": False, "error": "point_type is required"}
        if amt == 0:
            return {"success": True, "user_id": user_id, "point_type": pt, "amount": 0, "message": "No-op"}

        dup = self._remember_idempotency(user_id, pt, metadata)
        if dup:
            dup["amount"] = amt
            return dup

        meta_d = metadata if isinstance(metadata, dict) else {}
        # A debit of a money type can never overdraw (the check runs under the same lock as the write).
        # Clawbacks that must be allowed to go negative say so with metadata["allow_overdraft"].
        guard = amt < 0 and pt in _MONEY_POINT_TYPES and not meta_d.get("allow_overdraft")
        file_result = self._award_points_file_fallback(user_id, pt, amt, source, metadata, _require_funds=guard)
        if not file_result.get("success"):
            self._forget_idempotency(user_id, pt, metadata)  # a refused write must stay retryable
        if not file_result.get("success") or file_result.get("duplicate"):
            return file_result
        self._after_file_write(user_id, pt, amt, source, metadata, file_result)
        return file_result

    def spend_points(self, user_id: str, point_type: str, amount: float, source: str = "spend", metadata: Optional[Dict[str, Any]] = None) -> Dict:
        """Atomically subtract ``amount`` (> 0) if the balance covers it.

        The balance check and the write happen under the same thread and cross-process lock,
        so two concurrent spends cannot both pass the check. Returns
        ``{"success": False, "error": "insufficient_funds", "balance": ..., "need": ...}`` on overdraw.
        """
        pt = (point_type or "").strip()
        try:
            amt = float(amount or 0)
        except (TypeError, ValueError):
            return {"success": False, "error": "invalid_amount"}
        if not pt:
            return {"success": False, "error": "point_type is required"}
        if amt <= 0:
            return {"success": False, "error": "amount must be positive"}
        if pt in ("xp", "xp_points", "xp_total"):
            return {"success": False, "error": "xp cannot be spent"}

        dup = self._remember_idempotency(user_id, pt, metadata)
        if dup:
            dup["amount"] = -amt
            return dup

        file_result = self._award_points_file_fallback(
            user_id, pt, -amt, source, metadata, _require_funds=True
        )
        if not file_result.get("success"):
            self._forget_idempotency(user_id, pt, metadata)  # insufficient funds must stay retryable
        if not file_result.get("success") or file_result.get("duplicate"):
            return file_result
        self._after_file_write(user_id, pt, -amt, source, metadata, file_result)
        return file_result

    def _after_file_write(self, user_id: str, pt: str, amt: float, source: str, metadata: Optional[Dict[str, Any]], file_result: Dict[str, Any]) -> None:
        try:
            from backend.services.unified_points_sync import unified_points_sync_device
            unified_points_sync_device.record_points_activity()
        except Exception:
            pass
        try:
            self._mirror_to_sql(user_id, pt, amt, source, metadata, file_result)
        except Exception:
            file_result["db"] = "skipped"

    # ---- SQL mirror (schema-aware) -------------------------------------------------

    def _mirror_to_sql(self, user_id: str, pt: str, amt: float, source: str, metadata: Optional[Dict[str, Any]], file_result: Dict[str, Any]) -> None:
        """Best-effort copy of one file write into the SQL tables. Never raises into the caller.

        The snapshot value is the file's new total (the file is canonical), written in whichever
        ``system_point_snapshots`` shape the database has: ``(system_name, point_value, ...)`` or the
        ORM shape ``(point_type, total)``. Column handling is shared with points_ledger_sync_service.
        """
        from sqlalchemy import text as _text
        from src.db.models import db
        from backend.services import points_ledger_sync_service as sync

        with _unified_points_db_context():
            self._ensure_player_level_row(db, user_id)

            if pt in ("xp", "xp_points", "xp_total"):
                try:
                    db.session.execute(
                        _text("UPDATE player_levels SET total_xp = COALESCE(total_xp, 0) + :amt WHERE user_id = :user_id"),
                        {"amt": int(amt), "user_id": user_id},
                    )
                    db.session.commit()
                    file_result["db"] = "ok"
                except Exception:
                    db.session.rollback()
                    file_result["db"] = "skipped"
                return

            balance_after = file_result.get("balance_after")
            if balance_after is None:
                file_result["db"] = "skipped"
                return
            balance_before = file_result.get("balance_before")
            ref = file_result.get("reference")
            try:
                cols = sync._snapshot_columns(db.session)
                if balance_before is None:
                    balance_before = sync._latest_snapshot(db.session, user_id, pt, cols) or 0.0
                if cols:
                    sync._insert_snapshot(
                        db.session,
                        user_id=user_id,
                        system_name=pt,
                        value=float(balance_after),
                        previous=float(balance_before),
                        delta=float(amt),
                        now=datetime.now().isoformat(),
                        path=f"add_points:{source}",
                        cols=cols,
                        source=(source or "add_points")[:100],
                        sync_tag="add_points",
                    )
                try:
                    db.session.execute(
                        _text(
                            """
                            INSERT INTO point_transactions
                            (user_id, system_name, transaction_type, amount, balance_before, balance_after,
                             source, reference_id, metadata, created_at)
                            VALUES (:user_id, :system_name, :txn_type, :amount, :before, :after,
                                    :source, :ref, :metadata, CURRENT_TIMESTAMP)
                            """
                        ),
                        {
                            "user_id": user_id,
                            "system_name": pt[:100],
                            "txn_type": "credit" if amt > 0 else "debit",
                            "amount": amt,
                            "before": float(balance_before),
                            "after": float(balance_after),
                            "source": (source or "")[:100],
                            "ref": (ref or None),
                            "metadata": json.dumps(metadata or {}, default=str),
                        },
                    )
                except Exception:
                    # point_transactions may not exist on a fresh database.
                    pass
                db.session.commit()
                file_result["db"] = "ok"
                try:
                    from backend.services.platform_events_service import emit_platform_event
                    emit_platform_event(
                        "points.credit" if amt > 0 else "points.debit",
                        user_id=user_id,
                        source=source or "unified_points",
                        reference_id=ref or None,
                        payload={"point_type": pt, "amount": amt, "balance_after": balance_after},
                    )
                except Exception:
                    pass
            except Exception:
                db.session.rollback()
                file_result["db"] = "skipped"

    @staticmethod
    def _float_max(a: Any, b: Any) -> float:
        try:
            return max(float(a or 0), float(b or 0))
        except (TypeError, ValueError):
            try:
                return float(a or 0)
            except (TypeError, ValueError):
                return float(b or 0)

    @staticmethod
    def _int_max(a: Any, b: Any) -> int:
        try:
            return max(int(float(a or 0)), int(float(b or 0)))
        except (TypeError, ValueError):
            return 0

    def _points_payload_from_file(self, user_id: str) -> Dict[str, Any]:
        """Normalized points dict from JSON file store only (no game_time keys)."""
        store = self._load_file_store(user_id)
        systems = self._effective_systems(store)
        xp_total = int(float(store.get("xp_total", 0) or 0))
        level = int(store.get("level", max(1, int(xp_total // 1000) + 1)) or 1)
        trophies_collected = int(float(systems.get("trophies_collected", 0) or 0))
        points = {
            "xp_total": xp_total,
            "level": level,
            "activity_points": float(systems.get("activity_points", 0) or 0),
            "quest_points": float(systems.get("quest_points", 0) or 0),
            "stats_points_total": float(systems.get("stats_points_total", 0) or 0),
            "stats_points_available": float(systems.get("stats_points_available", 0) or 0),
            "achievements_earned": int(systems.get("achievements_earned", 0) or 0),
            "milestones_reached": int(systems.get("milestones_reached", 0) or 0),
            "trophy_points": float(systems.get("trophy_points", 0) or 0),
            "trophies_collected": trophies_collected,
            "coins": float(systems.get("coins", 0) or 0),
            "credits": float(systems.get("credits", 0) or 0),
            "battle_points": float(systems.get("battle_points", 0) or 0),
            "social_points": float(systems.get("social_points", 0) or 0),
            "knowledge_points": float(systems.get("knowledge_points", 0) or 0),
            "dna_manipulation_points": float(systems.get("dna_manipulation_points", 0) or 0),
            "dna_cloning_points": float(systems.get("dna_cloning_points", 0) or 0),
            "communication_psychology_points": float(systems.get("communication_psychology_points", 0) or 0),
            "compendium_points": float(systems.get("compendium_points", 0) or 0),
            "generation_points": float(systems.get("generation_points", 0) or 0),
            "game_points": float(systems.get("game_points", 0) or 0),
            "accuracy_grade": "A+",
            "mn2_balance": float(systems.get("mn2_balance", 0) or 0),
            "mn2_staked": float(systems.get("mn2_staked", 0) or 0),
        }
        points["crypto_points"] = max(
            float(systems.get("crypto_points", 0) or 0),
            points["mn2_balance"],
        )
        points["systems"] = {k: float(v or 0) for k, v in systems.items()}
        if "mn2_balance" not in points["systems"]:
            points["systems"]["mn2_balance"] = points.get("mn2_balance", 0)
        if "crypto_points" not in points["systems"]:
            points["systems"]["crypto_points"] = points.get("crypto_points", 0)
        if "game_points" not in points["systems"]:
            points["systems"]["game_points"] = points.get("game_points", 0)
        return points

    def _points_payload_from_db(self, user_id: str) -> Optional[Dict[str, Any]]:
        """Load points from DB only; return None if unavailable."""
        try:
            from src.db.models import db

            with _unified_points_db_context():
                # Read path: no INSERT/ensure — write locks here made profile aggregated multi-second.
                level = 1
                xp_total = 0
                try:
                    pl = db.session.execute(
                        text("SELECT level, total_xp FROM player_levels WHERE user_id = :user_id LIMIT 1"),
                        {"user_id": user_id},
                    ).fetchone()
                    level = int(pl[0]) if pl and pl[0] is not None else 1
                    xp_total = int(pl[1]) if pl and pl[1] is not None else 0
                except Exception:
                    from backend.services import points_ledger_sync_service as _sync

                    latest_xp = _sync._latest_snapshot(db.session, user_id, "xp_total")
                    xp_total = int(latest_xp) if latest_xp is not None else 0
                    level = max(1, int(xp_total // 1000) + 1)

                from backend.services import points_ledger_sync_service as sync

                cols = sync._snapshot_columns(db.session)
                if "point_value" in cols and "system_name" in cols:
                    name_col, value_col = "system_name", "point_value"
                elif "total" in cols and "point_type" in cols:
                    name_col, value_col = "point_type", "total"
                else:
                    return None
                rows = db.session.execute(
                    text(
                        f"""
                        SELECT s.{name_col}, s.{value_col}
                        FROM system_point_snapshots s
                        JOIN (
                            SELECT {name_col} AS n, MAX(id) AS max_id
                            FROM system_point_snapshots
                            WHERE user_id = :user_id
                            GROUP BY {name_col}
                        ) t ON s.id = t.max_id
                        WHERE s.user_id = :user_id
                        """
                    ),
                    {"user_id": user_id},
                ).fetchall()

                snapshots = {r[0]: r[1] for r in rows} if rows else {}

                trophies_collected = 0
                try:
                    tr = db.session.execute(
                        text("SELECT COUNT(*) FROM user_trophy_unlocks WHERE user_id = :user_id"),
                        {"user_id": user_id},
                    ).fetchone()
                    trophies_collected = int(tr[0]) if tr and tr[0] is not None else 0
                except Exception:
                    pass

                points = {
                    "xp_total": xp_total,
                    "level": level,
                    "activity_points": float(snapshots.get("activity_points", 0) or 0),
                    "quest_points": float(snapshots.get("quest_points", 0) or 0),
                    "stats_points_total": float(snapshots.get("stats_points_total", 0) or 0),
                    "stats_points_available": float(snapshots.get("stats_points_available", 0) or 0),
                    "achievements_earned": int(snapshots.get("achievements_earned", 0) or 0),
                    "milestones_reached": int(snapshots.get("milestones_reached", 0) or 0),
                    "trophy_points": float(snapshots.get("trophy_points", 0) or 0),
                    "trophies_collected": trophies_collected,
                    "coins": float(snapshots.get("coins", 0) or 0),
                    "credits": float(snapshots.get("credits", 0) or 0),
                    "battle_points": float(snapshots.get("battle_points", 0) or 0),
                    "social_points": float(snapshots.get("social_points", 0) or 0),
                    "knowledge_points": float(snapshots.get("knowledge_points", 0) or 0),
                    "dna_manipulation_points": float(snapshots.get("dna_manipulation_points", 0) or 0),
                    "dna_cloning_points": float(snapshots.get("dna_cloning_points", 0) or 0),
                    "communication_psychology_points": float(snapshots.get("communication_psychology_points", 0) or 0),
                    "compendium_points": float(snapshots.get("compendium_points", 0) or 0),
                    "generation_points": float(snapshots.get("generation_points", 0) or 0),
                    "game_points": float(snapshots.get("game_points", 0) or 0),
                    "accuracy_grade": "A+",
                    "mn2_balance": float(snapshots.get("mn2_balance", 0) or 0),
                    "mn2_staked": float(snapshots.get("mn2_staked", 0) or 0),
                }
                points["crypto_points"] = max(
                    float(snapshots.get("crypto_points", 0) or 0),
                    points["mn2_balance"],
                )
                points["systems"] = {k: float(v or 0) for k, v in snapshots.items()}
                if "mn2_balance" not in points["systems"]:
                    points["systems"]["mn2_balance"] = points.get("mn2_balance", 0)
                if "crypto_points" not in points["systems"]:
                    points["systems"]["crypto_points"] = points.get("crypto_points", 0)
                if "game_points" not in points["systems"]:
                    points["systems"]["game_points"] = points.get("game_points", 0)
                return points
        except Exception as e:
            _logger.debug("unified_points DB read failed for %s: %s", user_id, e)
            return None

    def _merge_points_payloads(self, file_pts: Dict[str, Any], db_pts: Dict[str, Any], file_keys: Optional[set] = None) -> Dict[str, Any]:
        """Merge file and SQL payloads. The file store is canonical.

        - Keys present in the user's file (``file_keys``) always take the file value, so a spend that
          lowered a balance is not hidden by an older, higher SQL snapshot.
        - Keys the file does not have fall back to SQL.
        - ``xp_total`` and ``level`` keep ``max()``: SQL also receives XP from other writers.
        - When ``file_keys`` is None (legacy callers) money types take the file value and the rest keep ``max()``.
        """
        numeric_keys = (
            "xp_total", "activity_points", "quest_points", "stats_points_total", "stats_points_available",
            "trophy_points", "coins", "credits", "battle_points", "social_points", "knowledge_points",
            "dna_manipulation_points", "dna_cloning_points", "communication_psychology_points",
            "compendium_points", "generation_points", "game_points", "mn2_balance", "mn2_staked",
        )
        int_keys = ("achievements_earned", "milestones_reached", "trophies_collected")

        def pick(k: str, as_int: bool = False):
            fv, dv = file_pts.get(k), db_pts.get(k)
            if k == "xp_total":
                return self._int_max(fv, dv) if as_int else self._float_max(fv, dv)
            if file_keys is not None:
                chosen = fv if k in file_keys else dv
            elif k in _MONEY_POINT_TYPES:
                chosen = fv
            else:
                return self._int_max(fv, dv) if as_int else self._float_max(fv, dv)
            if as_int:
                return self._int_max(chosen, 0)
            return self._float_max(chosen, 0)

        out = {k: pick(k) for k in numeric_keys}
        for k in int_keys:
            out[k] = pick(k, as_int=True)
        out["level"] = max(int(file_pts.get("level", 1) or 1), int(db_pts.get("level", 1) or 1))
        out["accuracy_grade"] = file_pts.get("accuracy_grade") or db_pts.get("accuracy_grade") or "A+"

        fs = file_pts.get("systems") if isinstance(file_pts.get("systems"), dict) else {}
        ds = db_pts.get("systems") if isinstance(db_pts.get("systems"), dict) else {}
        merged_sys = {}
        for k in set(fs) | set(ds):
            if k == "xp_total":
                merged_sys[k] = self._float_max(fs.get(k), ds.get(k))
            elif file_keys is not None:
                merged_sys[k] = self._float_max(fs.get(k) if k in file_keys else ds.get(k), 0)
            elif k in _MONEY_POINT_TYPES:
                merged_sys[k] = self._float_max(fs.get(k), 0)
            else:
                merged_sys[k] = self._float_max(fs.get(k), ds.get(k))
        out["systems"] = merged_sys
        out["crypto_points"] = max(
            float(merged_sys.get("crypto_points", 0) or 0),
            float(out.get("mn2_balance", 0) or 0),
        )
        return out

    def get_all_points_fast(self, user_id: str = "default_user") -> Dict:
        """File-only points for profile/first-paint — skips DB merge and SQLite write locks."""
        points = dict(self._points_payload_from_file(user_id))
        gt_boost = self.get_game_time_and_boosters(user_id)
        points["game_time_remaining_minutes"] = gt_boost.get("game_time_remaining_minutes", 0)
        points["active_boosters"] = gt_boost.get("active_boosters", [])
        return {"success": True, "user_id": user_id, "points": points, "fast": True}

    def get_all_points(self, user_id: str = "default_user") -> Dict:
        """Return a normalized dict used by frontend unified counters (file + DB merged)."""
        file_pts = self._points_payload_from_file(user_id)
        db_pts = self._points_payload_from_db(user_id)
        if db_pts:
            file_keys = set(self._effective_systems(self._load_file_store(user_id)))
            points = self._merge_points_payloads(file_pts, db_pts, file_keys=file_keys)
        else:
            points = dict(file_pts)
        gt_boost = self.get_game_time_and_boosters(user_id)
        points["game_time_remaining_minutes"] = gt_boost.get("game_time_remaining_minutes", 0)
        points["active_boosters"] = gt_boost.get("active_boosters", [])
        return {"success": True, "user_id": user_id, "points": points}

    def save_user_points(self, user_id: str, points_data: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Merge a points snapshot into the file store used by save-all-stats callers."""
        uid = (user_id or "default_user").strip() or "default_user"
        payload = points_data if isinstance(points_data, dict) else {}
        with _user_lock(uid):
            store = self._load_file_store(uid)
            systems = store.get("systems") if isinstance(store.get("systems"), dict) else {}
            for key, value in payload.items():
                if key in ("systems", "user_id"):
                    continue
                if key in ("xp_total", "total_xp", "xp"):
                    try:
                        store["xp_total"] = max(int(float(store.get("xp_total", 0) or 0)), int(float(value or 0)))
                    except (TypeError, ValueError):
                        pass
                    continue
                if key == "level":
                    try:
                        store["level"] = max(int(store.get("level", 1) or 1), int(float(value or 1)))
                    except (TypeError, ValueError):
                        pass
                    continue
                try:
                    systems[key] = float(value or 0)
                except (TypeError, ValueError):
                    systems[key] = value
            nested = payload.get("systems")
            if isinstance(nested, dict):
                for key, value in nested.items():
                    try:
                        systems[key] = float(value or 0)
                    except (TypeError, ValueError):
                        systems[key] = value
            store["systems"] = systems
            store["user_id"] = uid
            self._save_file_store(uid, store)
        return {"success": True, "user_id": uid, "points": self.get_all_points_fast(uid).get("points", {})}

    def add_game_time_minutes(self, user_id: str, minutes: int) -> Dict:
        """Add game time (e.g. from shop purchase) to user. Stored in file fallback."""
        if not user_id or minutes <= 0:
            return {"success": False, "error": "user_id and positive minutes required"}
        store = self._load_file_store(user_id)
        current = int(store.get("game_time_remaining_minutes", 0) or 0)
        store["game_time_remaining_minutes"] = current + minutes
        store["updated_at"] = datetime.now().isoformat()
        self._save_file_store(user_id, store)
        return {"success": True, "user_id": user_id, "added_minutes": minutes, "total_remaining": current + minutes}

    def add_booster(self, user_id: str, booster_id: str, duration_minutes: int, name: str = "") -> Dict:
        """Activate a booster for the user (e.g. from shop). Stored in file fallback."""
        if not user_id or not booster_id or duration_minutes <= 0:
            return {"success": False, "error": "user_id, booster_id and positive duration required"}
        from datetime import timedelta
        expires = (datetime.now() + timedelta(minutes=duration_minutes)).isoformat()
        store = self._load_file_store(user_id)
        boosters = list(store.get("active_boosters") or [])
        boosters.append({"id": booster_id, "expires_at": expires, "name": name or booster_id})
        store["active_boosters"] = boosters
        store["updated_at"] = datetime.now().isoformat()
        self._save_file_store(user_id, store)
        return {"success": True, "user_id": user_id, "booster_id": booster_id, "expires_at": expires}

    def get_game_time_and_boosters(self, user_id: str) -> Dict:
        """Return game_time_remaining_minutes and active_boosters (excluding expired)."""
        store = self._load_file_store(user_id)
        now = datetime.now()
        boosters = store.get("active_boosters") or []
        active = [b for b in boosters if isinstance(b, dict) and (b.get("expires_at") or "") > now.isoformat()]
        if active != boosters:
            store["active_boosters"] = active
            store["updated_at"] = now.isoformat()
            self._save_file_store(user_id, store)
        return {
            "game_time_remaining_minutes": int(store.get("game_time_remaining_minutes", 0) or 0),
            "active_boosters": active,
        }

    @staticmethod
    def _safe_int(val: Any, default: int = 0) -> int:
        try:
            return int(float(val))
        except (TypeError, ValueError):
            return default

    def get_all_users_points(self) -> Dict[str, Dict[str, Any]]:
        """
        All users with file-backed unified points (for leaderboards).
        Scans logs/unified_points/*.json — fast, no per-user create_app().
        """
        merged: Dict[str, Dict[str, Any]] = {}
        try:
            if not os.path.isdir(self.points_dir):
                return merged
            for fn in os.listdir(self.points_dir):
                if not fn.endswith(".json"):
                    continue
                uid = fn[:-5]
                if not uid:
                    continue
                raw = self._load_file_store(uid)
                if not raw:
                    continue
                xp = self._safe_int(raw.get("xp_total", raw.get("xp", 0)))
                lvl = self._safe_int(raw.get("level", max(1, xp // 1000 + 1)), 1)
                systems = raw.get("systems") if isinstance(raw.get("systems"), dict) else {}
                merged[uid] = {
                    "xp_total": xp,
                    "level": lvl,
                    "systems": systems,
                }
        except Exception:
            return merged
        return merged


# Global instance
unified_points_db = UnifiedPointsDatabase()

