"""Real-money casino paths must fail closed when security or spork checks error."""
from unittest.mock import patch

from tests.unit.test_utils import ensure_project_root

ensure_project_root()


def test_real_money_balances_fail_closed_on_error():
    import backend.services.account_security_service as sec

    class Boom:
        def _load_file_store(self, uid):
            raise RuntimeError("store down")

        def get_all_points(self, uid):
            raise RuntimeError("db down")

    with patch("backend.services.unified_points_database.unified_points_db", Boom()):
        out = sec._real_money_balances("u1")
    assert out["has_real_money"] is True


def test_real_money_balances_confirms_with_full_read_when_file_store_empty():
    import backend.services.account_security_service as sec

    class Store:
        def _load_file_store(self, uid):
            return {}

        def get_all_points(self, uid):
            return {"mn2_balance": 2.5}

    with patch("backend.services.unified_points_database.unified_points_db", Store()):
        out = sec._real_money_balances("u1")
    assert out["has_real_money"] is True and out["mn2_balance"] == 2.5


def test_fiat_withdraw_blocks_when_security_check_errors(monkeypatch):
    import backend.services.casino_service as casino

    monkeypatch.setattr(casino, "_paypal_enabled", lambda: True)
    monkeypatch.setattr(casino, "_payment_config", lambda: {
        "withdraw_enabled": True, "withdraw_min_usd": 1.0, "withdraw_max_usd": 100.0,
        "withdraw_daily_cap_usd": 100.0,
    })

    def boom(*a, **k):
        raise RuntimeError("security down")

    monkeypatch.setattr("backend.services.account_security_service.check_real_money_action", boom)
    out = casino.request_fiat_withdraw("u1", 10.0, "a@b.dk")
    assert out["success"] is False
    assert out["code"] == "SECURITY_CHECK_UNAVAILABLE"


def test_real_money_bet_paused_when_spork_check_errors(monkeypatch):
    import backend.services.casino_service as casino
    import backend.services.mn2_spork_service as spork

    def boom(*a, **k):
        raise RuntimeError("rpc down")

    monkeypatch.setattr(spork, "casino_real_money_spork_ok", boom)
    err = casino._validate_bet("u1", 1.0, "mn2")
    assert err and "paused" in err


def test_real_money_bet_blocked_when_security_check_errors(monkeypatch):
    import backend.services.casino_service as casino
    import backend.services.mn2_spork_service as spork

    monkeypatch.setattr(spork, "casino_real_money_spork_ok", lambda *a, **k: (True, ""))

    def boom(*a, **k):
        raise RuntimeError("security down")

    monkeypatch.setattr("backend.services.account_security_service.check_real_money_action", boom)
    err = casino._validate_bet("u1", 1.0, "mn2")
    assert err and "Security verification unavailable" in err
