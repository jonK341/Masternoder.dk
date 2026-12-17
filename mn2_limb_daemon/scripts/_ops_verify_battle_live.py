"""Verify live battle bridge house + duel settle."""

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
curl -sS --max-time 5 http://127.0.0.1:8765/api/tools/battle | python3 -c "import sys,json; d=json.load(sys.stdin); print('status', d.get('enabled'), 'outcomes', d.get('outcomes'), 'vol', d.get('volume_mn2'))"
HOUSE=$(curl -sS --max-time 8 -X POST http://127.0.0.1:8765/api/tools/battle/house -H 'Content-Type: application/json' -d '{"player_id":"battle_smoke","game":"battle_outcome","bet_mn2":0.05,"outcome":"loss","payout_mn2":0,"bet_id":"smoke_house_1"}')
echo "$HOUSE" | python3 -c "import sys,json; d=json.load(sys.stdin); o=d.get('outcome') or {}; print('house', d.get('ok'), o.get('outcome_id'), o.get('route'), 'fwd', d.get('forwarded'), 'ctr', (d.get('contract') or {}).get('contract_id'), 'kind', (d.get('contract') or {}).get('kind'))"
DUEL=$(curl -sS --max-time 8 -X POST http://127.0.0.1:8765/api/tools/battle/duel -H 'Content-Type: application/json' -d '{"player_id":"battle_smoke","opponent_id":"battle_rival","bet_mn2":0.05,"winner_id":"battle_smoke","game":"arena_duel","bet_id":"smoke_duel_1"}')
echo "$DUEL" | python3 -c "import sys,json; d=json.load(sys.stdin); o=d.get('outcome') or {}; print('duel', d.get('ok'), o.get('outcome_id'), o.get('route'), 'result', o.get('result'), 'ctr', (d.get('contract') or {}).get('kind'))"
curl -sS --max-time 5 http://127.0.0.1:8765/api/tools | python3 -c "import sys,json; d=json.load(sys.stdin); ids=[t.get('id') for t in (d.get('installed') or [])]; print('catalog_battle', 'battle_bridge' in ids); print('battle', d.get('battle'))"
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
