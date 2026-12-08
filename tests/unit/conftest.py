"""Unit-test fixtures — keep unified points file-only (no create_app())."""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime

import pytest


@pytest.fixture(autouse=True)
def _fast_unified_points(monkeypatch):
    try:
        from backend.services import unified_points_database as upd
    except ImportError:
        yield
        return

    @contextmanager
    def _noop_ctx():
        yield

    monkeypatch.setattr(upd, "_unified_points_db_context", _noop_ctx)

    def _file_add(self, user_id, point_type, amount, source="system", metadata=None):
        pt = (point_type or "").strip()
        amt = float(amount or 0)
        if not pt:
            return {"success": False, "error": "point_type is required"}
        if amt == 0:
            return {"success": True, "user_id": user_id, "point_type": pt, "amount": 0}

        meta = metadata if isinstance(metadata, dict) else {}
        ref = (meta.get("reference") or meta.get("idempotency_key") or "").strip()
        if ref and pt in upd._MONEY_POINT_TYPES:
            cache_key = f"{user_id}:{pt}:{ref}"
            with upd._IDEMPOTENCY_LOCK:
                if cache_key in upd._IDEMPOTENCY_CACHE:
                    return {
                        "success": True,
                        "duplicate": True,
                        "user_id": user_id,
                        "point_type": pt,
                        "amount": amt,
                        "message": "Idempotent duplicate skipped",
                    }
                upd._IDEMPOTENCY_CACHE[cache_key] = datetime.now().isoformat()

        with upd._user_lock(user_id):
            return self._award_points_file_fallback(user_id, pt, amt, source, metadata)

    def _file_get(self, user_id="default_user"):
        pts = self._points_payload_from_file(user_id)
        return {"success": True, "user_id": user_id, "points": pts}

    monkeypatch.setattr(upd.UnifiedPointsDatabase, "add_points", _file_add)
    monkeypatch.setattr(upd.UnifiedPointsDatabase, "get_all_points", _file_get)
    yield


@pytest.fixture(autouse=True)
def _isolate_paypal_shop_orders(tmp_path, monkeypatch):
    """Keep PayPal pending-order JSON out of data/ so capture tests stay independent."""
    try:
        from backend.services import paypal_service as svc
    except ImportError:
        yield
        return
    monkeypatch.setattr(svc, "_SHOP_ORDERS_PATH", str(tmp_path / "paypal_shop_orders.json"))
    yield


@pytest.fixture
def paper_exchange_liquidity(monkeypatch):
    """Opt a test into paper pool liquidity.

    Production default (prod split 4/7) is live-only: paper_mode_enabled() is
    False unless EXCHANGE_STABLE_PAPER=1, and ensure_paper_seed() only seeds
    when exchange_mn2_pool_config.json has paper_seed_on_empty: true.
    Tests that exercise swaps against the paper pool flip both switches here.
    """
    monkeypatch.setenv("EXCHANGE_STABLE_PAPER", "1")
    try:
        from backend.services import exchange_mn2_pool_service as pool
    except ImportError:
        return
    real_load = pool.load_config

    def _load_with_paper_seed():
        cfg = dict(real_load() or {})
        cfg.setdefault("paper_seed_on_empty", True)
        cfg.setdefault("allow_non_withdrawable_seed", True)
        return cfg

    monkeypatch.setattr(pool, "load_config", _load_with_paper_seed)
