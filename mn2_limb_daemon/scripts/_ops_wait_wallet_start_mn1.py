"""Wait until local QT wallet RPC enables, then start MN2_Masternode_1."""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from mn2_limb_daemon.rpc.client import Mn2RpcClient, RpcError  # noqa: E402

MN1_ALIAS = "MN2_Masternode_1"
TXID = "694e3e0c1ef717b63428529ffcb599e4835b85e797fc26dd8f5723998cf454c3"
VOUT = 0


def load_rpc() -> Mn2RpcClient:
    cfg = json.loads((ROOT / "mn2_limb_daemon" / "config.json").read_text(encoding="utf-8"))
    return Mn2RpcClient(
        url=str(cfg.get("mn2_rpc_url") or "http://127.0.0.1:17645"),
        user=str(cfg.get("mn2_rpc_user") or ""),
        password=str(cfg.get("mn2_rpc_password") or ""),
        timeout_sec=30,
    )


def start_mn(rpc: Mn2RpcClient) -> dict:
    try:
        return {"ok": True, "result": rpc.call("startmasternode", ["alias", False, MN1_ALIAS])}
    except RpcError as exc:
        try:
            return {
                "ok": True,
                "result": rpc.call("startmasternode", ["alias", "false", MN1_ALIAS]),
                "via": "string_false",
            }
        except RpcError as exc2:
            return {"ok": False, "error": str(exc), "error2": str(exc2)}


def main() -> int:
    rpc = load_rpc()
    wallet_ready = False
    for i in range(90):
        try:
            bal = rpc.getbalance()
            print(f"balance[{i}]", bal)
            wallet_ready = True
            break
        except Exception as exc:  # noqa: BLE001
            print(f"wallet_wait[{i}]", exc)
            time.sleep(5)
    if not wallet_ready:
        print("wallet_never_ready")
        return 1

    # Prefer gettransaction confirmations for our collateral
    for i in range(80):
        try:
            tx = rpc.call("gettransaction", [TXID]) or {}
            confs = int(tx.get("confirmations") or 0)
            print(f"tx_confs[{i}]", confs)
            if confs >= 1:
                break
        except Exception as exc:  # noqa: BLE001
            print(f"tx_wait[{i}]", exc)
        time.sleep(15)
    else:
        print("still_unconfirmed_trying_start_anyway")

    rows = rpc.call("listmasternodeconf", []) or []
    print("conf", json.dumps(rows, indent=2, default=str)[:2000])
    started = start_mn(rpc)
    print("start", json.dumps(started, indent=2, default=str)[:2500])
    rows2 = rpc.call("listmasternodeconf", []) or []
    print("conf_after", json.dumps(rows2, indent=2, default=str)[:2000])
    detail = (started.get("result") or {}).get("detail") if isinstance(started.get("result"), dict) else None
    ok = False
    if isinstance(detail, list):
        for row in detail:
            if row.get("alias") == MN1_ALIAS and str(row.get("result", "")).lower() in {
                "successful",
                "success",
                "started",
                "enabled",
            }:
                ok = True
    # Also accept ENABLED status in listmasternodeconf
    for row in rows2 or []:
        if row.get("alias") == MN1_ALIAS and str(row.get("status", "")).upper() in {
            "ENABLED",
            "PRE_ENABLED",
            "ACTIVE",
            "MASTernode_SYNC",
        }:
            ok = True
            print("mn1_status", row.get("status"))
    return 0 if started.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
