"""send_mn2 must refuse spends when wallet is locked and no passphrase is set."""

from __future__ import annotations

import pytest

from mn2_limb_daemon.rpc.send import send_mn2


class _LockedRpc:
    def getwalletinfo(self) -> dict:
        return {"unlocked_until": 0, "balance": 1.0}

    def walletpassphrase(self, *args, **kwargs):  # noqa: ANN002, ANN003
        raise AssertionError("should not unlock without passphrase")

    def sendtoaddress(self, address: str, amount: float) -> str:
        raise AssertionError("should not send while locked")


class _UnlockedRpc:
    def getwalletinfo(self) -> dict:
        return {"unlocked_until": 9999999999, "balance": 1.0}

    def sendtoaddress(self, address: str, amount: float) -> str:
        return "txid_ok"


def test_send_mn2_blocks_when_spend_locked_without_passphrase() -> None:
    with pytest.raises(RuntimeError, match="wallet_spend_locked"):
        send_mn2(_LockedRpc(), "Jaddr", 0.01, wallet_passphrase="")  # type: ignore[arg-type]


def test_send_mn2_allows_when_already_spend_unlocked() -> None:
    out = send_mn2(_UnlockedRpc(), "Jaddr", 0.01, wallet_passphrase="")  # type: ignore[arg-type]
    assert out["ok"] is True
    assert out["txid"] == "txid_ok"
