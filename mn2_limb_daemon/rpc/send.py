"""Shared MN2 send helper — same command path agents/limbs use for on-chain payouts."""

from __future__ import annotations

from typing import Any

from mn2_limb_daemon.rpc.client import Mn2RpcClient, RpcError


def send_mn2(
    rpc: Mn2RpcClient,
    address: str,
    amount: float,
    *,
    wallet_passphrase: str = "",
    unlock_seconds: int = 60,
) -> dict[str, Any]:
    """
    On-chain sendtoaddress (same CLI/RPC command as server funding).

    Returns {"ok": True, "txid": "...", "address": "...", "amount": ...}
    """
    addr = (address or "").strip()
    amt = float(amount)
    if not addr:
        raise ValueError("address_required")
    if amt <= 0:
        raise ValueError("amount_must_be_positive")

    if wallet_passphrase:
        try:
            rpc.walletpassphrase(wallet_passphrase, unlock_seconds, staking_only=False)
        except RpcError as exc:
            msg = str(exc).lower()
            if "unencrypted" not in msg and "not encrypted" not in msg:
                raise RuntimeError(f"wallet_unlock_failed:{exc}") from exc

    txid = rpc.sendtoaddress(addr, amt)
    return {
        "ok": True,
        "command": "sendtoaddress",
        "txid": txid,
        "address": addr,
        "amount": amt,
    }
