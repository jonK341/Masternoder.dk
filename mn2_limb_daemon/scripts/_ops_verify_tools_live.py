"""Verify live /api/tools after deploy."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from deploy_ssh_env import connect_deploy_ssh  # noqa: E402


def main() -> int:
    ssh, method, _ = connect_deploy_ssh()
    print(f"ssh_auth={method}")
    try:
        _, stdout, stderr = ssh.exec_command(
            "curl -sS --max-time 5 http://127.0.0.1:8765/api/tools | python3 -c "
            "\"import sys,json; d=json.load(sys.stdin); print('ok',d.get('ok')); "
            "print('installed',[t.get('id') for t in d.get('installed') or []]); "
            "print('tier',(d.get('entitlements') or {}).get('tier')); "
            "print('fee_bps',(d.get('fee') or {}).get('fee_bps'))\"; "
            "echo; curl -sS --max-time 5 -X POST http://127.0.0.1:8765/api/tools/upgrades/purchase "
            "-H 'Content-Type: application/json' "
            "-d '{\"upgrade_id\":\"hands_basic\",\"buyer_id\":\"live_tools\",\"txid\":\"ledger:tools_smoke\"}' "
            "| python3 -c \"import sys,json; d=json.load(sys.stdin); "
            "print('buy',d.get('ok'), (d.get('purchase') or {}).get('upgrade_id'), "
            "(d.get('purchase') or {}).get('fee',{}).get('fee_mn2'))\"",
            timeout=40,
        )
        print(stdout.read().decode("utf-8", errors="replace"))
        err = stderr.read().decode("utf-8", errors="replace")
        if err.strip():
            print("stderr:", err[:400], file=sys.stderr)
        return 0
    finally:
        ssh.close()


if __name__ == "__main__":
    raise SystemExit(main())
