"""Verify live 2-key escrow open → fund → dual approve → release."""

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
    script = r"""
set -e
curl -sS --max-time 5 http://127.0.0.1:8765/api/tools/escrow | python3 -c "import sys,json; d=json.load(sys.stdin); print('list', d.get('ok'), 'model', d.get('model'), 'total', d.get('total'))"
OPEN=$(curl -sS --max-time 8 -X POST http://127.0.0.1:8765/api/tools/escrow/open -H 'Content-Type: application/json' -d '{"buyer_id":"esc_buyer","agent_id":"esc_agent","amount_mn2":0.05,"buyer_address":"JbuyerSmokeAddr0001","agent_address":"JagentSmokeAddr0002","title":"live escrow smoke"}')
echo "$OPEN" | python3 -c "import sys,json; d=json.load(sys.stdin); e=d.get('escrow') or {}; print('open', d.get('ok'), e.get('escrow_id'), 'msig', e.get('multisig_available'), 'ctr', (d.get('contract') or {}).get('contract_id'))"
EID=$(echo "$OPEN" | python3 -c "import sys,json; print((json.load(sys.stdin).get('escrow') or {}).get('escrow_id') or '')")
curl -sS --max-time 8 -X POST http://127.0.0.1:8765/api/tools/escrow/fund -H 'Content-Type: application/json' -d "{\"escrow_id\":\"$EID\",\"self_fund\":true}" | python3 -c "import sys,json; d=json.load(sys.stdin); print('fund', d.get('ok'), (d.get('escrow') or {}).get('status'))"
curl -sS --max-time 8 -X POST http://127.0.0.1:8765/api/tools/escrow/approve -H 'Content-Type: application/json' -d "{\"escrow_id\":\"$EID\",\"party\":\"buyer\",\"action\":\"release\",\"party_id\":\"esc_buyer\"}" | python3 -c "import sys,json; d=json.load(sys.stdin); print('approve_buyer', d.get('ok'), d.get('approvals_satisfied'))"
curl -sS --max-time 8 -X POST http://127.0.0.1:8765/api/tools/escrow/approve -H 'Content-Type: application/json' -d "{\"escrow_id\":\"$EID\",\"party\":\"agent\",\"action\":\"release\",\"party_id\":\"esc_agent\"}" | python3 -c "import sys,json; d=json.load(sys.stdin); print('approve_agent', d.get('ok'), d.get('approvals_satisfied'))"
curl -sS --max-time 8 -X POST http://127.0.0.1:8765/api/tools/escrow/release -H 'Content-Type: application/json' -d "{\"escrow_id\":\"$EID\"}" | python3 -c "import sys,json; d=json.load(sys.stdin); s=d.get('settlement') or {}; print('release', d.get('ok'), (d.get('escrow') or {}).get('status'), s.get('txid'), 'fee', s.get('fee_mn2'))"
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
