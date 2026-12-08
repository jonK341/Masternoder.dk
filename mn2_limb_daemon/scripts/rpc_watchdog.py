"""Standalone RPC watchdog: probe vault/local RPC; recover on work-queue / down.

Can be run by systemd timer or by the head's rpc_watchdog.recovery_cmd.

Usage:
  .venv/bin/python -m mn2_limb_daemon.scripts.rpc_watchdog
  python mn2_limb_daemon/scripts/rpc_watchdog.py --fix
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from mn2_limb_daemon.rpc.client import Mn2RpcClient, RpcError  # noqa: E402


def _load_cfg() -> dict:
    for name in ("config.server.json", "config.json"):
        path = ROOT / "mn2_limb_daemon" / name
        if path.is_file():
            return json.loads(path.read_text(encoding="utf-8"))
    return {}


def probe(cfg: dict) -> tuple[bool, str]:
    client = Mn2RpcClient(
        url=str(cfg.get("mn2_rpc_url") or "http://127.0.0.1:17645"),
        user=str(cfg.get("mn2_rpc_user") or ""),
        password=str(cfg.get("mn2_rpc_password") or ""),
        timeout_sec=8,
    )
    try:
        ping = client.ping()
        return True, f"ok blockcount={ping.get('blockcount')}"
    except RpcError as exc:
        return False, str(exc)
    except Exception as exc:  # noqa: BLE001
        return False, str(exc)


def main() -> int:
    parser = argparse.ArgumentParser(description="MN2 RPC watchdog")
    parser.add_argument("--fix", action="store_true", help="Run recovery if probe fails")
    parser.add_argument("--loops", type=int, default=1, help="Probe loops before giving up")
    parser.add_argument("--sleep", type=float, default=5.0, help="Seconds between loops")
    args = parser.parse_args()
    cfg = _load_cfg()
    ok = False
    detail = ""
    for i in range(max(1, args.loops)):
        ok, detail = probe(cfg)
        print(f"probe[{i}] ok={ok} {detail}")
        if ok:
            return 0
        if i + 1 < args.loops:
            time.sleep(max(0.5, args.sleep))
    if not args.fix:
        return 1
    # Prefer hard fix for work-queue / unreachable
    fixer = ROOT / "mn2_limb_daemon" / "scripts" / "_ops_fix_mn2d.py"
    if fixer.is_file():
        import subprocess

        print("running", fixer)
        proc = subprocess.run(
            [sys.executable, str(fixer)],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            timeout=300,
            check=False,
        )
        print((proc.stdout or "")[-800:])
        if proc.stderr:
            print((proc.stderr or "")[-400:])
        ok2, detail2 = probe(cfg)
        print(f"after_fix ok={ok2} {detail2}")
        return 0 if ok2 else int(proc.returncode or 1)
    print("no_fixer")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
