"""Shared MN2 send helper — same command path agents/limbs use for on-chain payouts."""

from __future__ import annotations

from typing import Any

from mn2_limb_daemon.rpc.client import Mn2RpcClient, RpcError


def _spend_unlocked(rpc: Mn2RpcClient) -> bool:
    """True when wallet can sign spends (unlocked_until > 0 or unencrypted)."""
    try:
        info = rpc.getwalletinfo()
    except Exception:  # noqa: BLE001
        return False
    if not isinstance(info, dict):
        return False
    if "unlocked_until" not in info:
        # Unencrypted wallets omit unlocked_until on some forks.
        return True
    try:
        return int(info.get("unlocked_until") or 0) > 0
    except (TypeError, ValueError):
        return False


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
    elif not _spend_unlocked(rpc):
        raise RuntimeError(
            "wallet_spend_locked: set MN2_WALLET_PASSPHRASE in mn2_limb_daemon/.rpc.env "
            "(or env), or unlock the wallet for sending in MasterNoder2-QT"
        )

    txid = rpc.sendtoaddress(addr, amt)
    return {
        "ok": True,
        "command": "sendtoaddress",
        "txid": txid,
        "address": addr,
        "amount": amt,
    }
