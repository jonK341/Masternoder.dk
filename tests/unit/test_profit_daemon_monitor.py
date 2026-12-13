"""Profit daemon monitor API."""
from __future__ import annotations


def test_monitor_status_structure():
    from backend.services.profit_daemon_monitor_service import monitor_status
    st = monitor_status()
    assert st.get("success") is True
    assert isinstance(st.get("loops"), list)
    assert isinstance(st.get("stats"), list)
    assert st.get("stat_count", 0) >= 31
    assert "blockers" in st
    assert "profit_readiness_pct" in st
