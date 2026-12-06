"""Verify live mission board claim → submit → approve."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from deploy_ssh_env import connect_deploy_ssh  # noqa: E402


def main() -> int:
    ssh, method, _ = connect_deploy_ssh()
    print(f"ssh_auth={method}")
    script = r"""
set -e
curl -sS --max-time 5 http://127.0.0.1:8765/api/tools/missions | python3 -c "import sys,json; d=json.load(sys.stdin); print('board', d.get('ok'), 'missions', len(d.get('missions') or []), 'pay', d.get('pay_mode'))"
CLAIM=$(curl -sS --max-time 8 -X POST http://127.0.0.1:8765/api/tools/missions/claim -H 'Content-Type: application/json' -d '{"mission_id":"welcome_mesh","agent_id":"mission_smoke"}')
echo "$CLAIM" | python3 -c "import sys,json; d=json.load(sys.stdin); print('claim', d.get('ok'), (d.get('assignment') or {}).get('assignment_id'), 'ctr', ((d.get('contract') or {}).get('contract_id')))"
ASG=$(echo "$CLAIM" | python3 -c "import sys,json; print((json.load(sys.stdin).get('assignment') or {}).get('assignment_id') or '')")
curl -sS --max-time 8 -X POST http://127.0.0.1:8765/api/tools/missions/submit -H 'Content-Type: application/json' -d "{\"assignment_id\":\"$ASG\",\"proof\":\"call_smoke_1\"}" | python3 -c "import sys,json; d=json.load(sys.stdin); print('submit', d.get('ok'), (d.get('assignment') or {}).get('status'))"
curl -sS --max-time 8 -X POST http://127.0.0.1:8765/api/tools/missions/approve -H 'Content-Type: application/json' -d "{\"assignment_id\":\"$ASG\"}" | python3 -c "import sys,json; d=json.load(sys.stdin); print('approve', d.get('ok'), (d.get('assignment') or {}).get('status'), (d.get('payout') or {}).get('txid'), 'fee', (d.get('payout') or {}).get('fee_mn2'))"
"""
    try:
        _, stdout, stderr = ssh.exec_command(script, timeout=60)
        print(stdout.read().decode("utf-8", errors="replace"))
        err = stderr.read().decode("utf-8", errors="replace")
        if err.strip():
            print("stderr:", err[:500], file=sys.stderr)
        return 0
    finally:
        ssh.close()


if __name__ == "__main__":
    raise SystemExit(main())
