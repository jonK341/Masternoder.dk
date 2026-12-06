"""On-chain contract helpers for MN2.

MN2 RPC (this build) supports sendtoaddress comments (wallet-local only) and
escrow-style addresses, but not OP_RETURN data outputs.

Honest on-chain modes:
- settlement: the economic txid (buy-in, mesh pay, stake, …) *is* the proof
- escrow: allocate a dedicated address for a job/bond; fund/settle later
- anchor: optional dust sendtoaddress with wallet comment = contract_id
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from mn2_limb_daemon.rpc.client import Mn2RpcClient, RpcError
from mn2_limb_daemon.rpc.send import send_mn2


def canonical_terms_hash(
    *,
    kind: str,
    limb: str,
    parties: list[dict[str, str]],
    amount_mn2: float,
    terms: dict[str, Any] | None,
) -> str:
    payload = {
        "kind": kind,
        "limb": limb,
        "parties": parties,
        "amount_mn2": round(float(amount_mn2), 8),
        "terms": terms or {},
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def proof_kind_for_txid(txid: str | None) -> str:
    """Classify a linked proof id: chain hex, site ledger id, or none."""
    raw = (txid or "").strip()
    if not raw:
        return "none"
    if raw.startswith("ledger:") or raw.startswith("dry-"):
        return "ledger"
    # Typical MN2/Bitcoin txid: 64 hex chars
    if len(raw) == 64 and all(c in "0123456789abcdefABCDEF" for c in raw):
        return "chain"
    return "external"


def allocate_escrow_address(rpc: Mn2RpcClient) -> str:
    addr = rpc.getnewaddress()
    if not isinstance(addr, str) or not addr:
        raise RpcError("getnewaddress_failed")
    return addr


def anchor_dust(
    rpc: Mn2RpcClient,
    *,
    address: str,
    contract_id: str,
    amount_mn2: float,
    wallet_passphrase: str = "",
    unlock_seconds: int = 60,
) -> dict[str, Any]:
    """Send a dust anchor. Comment is wallet-local; txid is the on-chain proof."""
    # Prefer extended sendtoaddress with comment when available.
    if wallet_passphrase:
        try:
            rpc.walletpassphrase(wallet_passphrase, unlock_seconds, staking_only=False)
        except RpcError as exc:
            msg = str(exc).lower()
            if "unencrypted" not in msg and "not encrypted" not in msg:
                raise
    try:
        txid = rpc.call(
            "sendtoaddress",
            [address, float(amount_mn2), f"limb_contract:{contract_id}", contract_id],
        )
        if isinstance(txid, str) and txid:
            return {
                "ok": True,
                "mode": "anchor",
                "txid": txid,
                "address": address,
                "amount_mn2": float(amount_mn2),
                "comment": f"limb_contract:{contract_id}",
            }
    except RpcError:
        # Fall back to plain send without comment.
        pass
    sent = send_mn2(
        rpc,
        address,
        float(amount_mn2),
        wallet_passphrase="",
        unlock_seconds=unlock_seconds,
    )
    return {
        "ok": True,
        "mode": "anchor",
        "txid": sent["txid"],
        "address": address,
        "amount_mn2": float(amount_mn2),
        "comment": None,
    }
