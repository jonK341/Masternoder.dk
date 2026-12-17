"""Restart local QT so masternode.conf reloads, wait for 5000 confirm, start MN1."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from mn2_limb_daemon.rpc.client import Mn2RpcClient, RpcError  # noqa: E402
from mn2_limb_daemon.scripts._ops_fix_mn1_collateral import (  # noqa: E402
    COLLATERAL,
    MN1_ALIAS,
    _load_local_rpc,
    _start_masternode,
)

QT_EXE = Path(r"C:\Users\jonkh\OneDrive\Skrivebord\masternoder2-qt.exe")
CONF_PATH = Path(os.environ.get("APPDATA", "")) / "MasterNoder2" / "masternode.conf"


def _parse_mn1_line() -> tuple[str, int]:
    for line in CONF_PATH.read_text(encoding="utf-8", errors="replace").splitlines():
        parts = line.strip().split()
        if len(parts) >= 5 and parts[0] == MN1_ALIAS and not line.strip().startswith("#"):
            return parts[3], int(parts[4])
    raise RuntimeError("mn1_line_missing_in_conf")


def _stop_qt() -> None:
    subprocess.run(
        ["taskkill", "/IM", "masternoder2-qt.exe", "/F"],
        capture_output=True,
        text=True,
        check=False,
    )
    time.sleep(3)


def _start_qt() -> None:
    if not QT_EXE.is_file():
        raise RuntimeError(f"qt_missing:{QT_EXE}")
    subprocess.Popen([str(QT_EXE)], cwd=str(QT_EXE.parent))
    print("qt_started", QT_EXE)


def _wait_rpc(timeout_sec: int = 180) -> Mn2RpcClient:
    deadline = time.time() + timeout_sec
    last = ""
    while time.time() < deadline:
        try:
            rpc = _load_local_rpc()
            ping = rpc.ping()
            print("rpc_up", ping)
            return rpc
        except Exception as exc:  # noqa: BLE001
            last = str(exc)
            time.sleep(3)
    raise RuntimeError(f"rpc_timeout:{last}")


def main() -> int:
    print("conf_preview:")
    print(CONF_PATH.read_text(encoding="utf-8", errors="replace"))
    txid, vout = _parse_mn1_line()
    print("target_collateral", txid, vout)

    print("--- restart QT ---")
    _stop_qt()
    _start_qt()
    rpc = _wait_rpc()

    # Confirm listmasternodeconf sees MN1
    for i in range(30):
        try:
            rows = rpc.call("listmasternodeconf", []) or []
        except RpcError:
            rows = []
        aliases = [r.get("alias") for r in rows] if isinstance(rows, list) else []
        print(f"listmasternodeconf[{i}]", aliases)
        if MN1_ALIAS in aliases:
            break
        time.sleep(2)
    else:
        print("MN1 still missing from listmasternodeconf after reload")
        return 1

    # Wait for collateral confirmations (at least 1; many forks want more)
    need = 1
    for i in range(60):
        utxos = rpc.call("listunspent", [0, 9999999]) or []
        hit = next(
            (
                u
                for u in utxos
                if u.get("txid") == txid
                and int(u.get("vout") or -1) == vout
                and abs(float(u.get("amount") or 0) - COLLATERAL) < 1e-8
            ),
            None,
        )
        confs = int((hit or {}).get("confirmations") or 0)
        print(f"confirmations[{i}]", confs, "hit", bool(hit))
        if confs >= need:
            break
        time.sleep(15)
    else:
        print("collateral_unconfirmed_timeout")
        # still try start

    started = _start_masternode(rpc)
    print("start", json.dumps(started, indent=2, default=str)[:2000])
    try:
        rows = rpc.call("listmasternodeconf", []) or []
        print("listmasternodeconf", json.dumps(rows, indent=2, default=str)[:2000])
    except Exception as exc:  # noqa: BLE001
        print("list_err", exc)
    return 0 if started.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
