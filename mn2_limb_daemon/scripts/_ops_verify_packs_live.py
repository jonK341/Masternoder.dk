"""Verify live pack marketplace register → publish → buy."""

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
curl -sS --max-time 5 http://127.0.0.1:8765/api/tools/packs | python3 -c "import sys,json; d=json.load(sys.stdin); print('list', d.get('ok'), 'packs', d.get('packs') and len(d.get('packs')), 'pubs', d.get('publishers'))"
REG=$(curl -sS --max-time 8 -X POST http://127.0.0.1:8765/api/tools/packs/register -H 'Content-Type: application/json' -d '{"name":"LiveStudio","secret":"live-pack-secret1","pay_address":"JliveSellerAddr001"}')
echo "$REG" | python3 -c "import sys,json; d=json.load(sys.stdin); print('register', d.get('ok'), (d.get('publisher') or {}).get('publisher_id'))"
PID=$(echo "$REG" | python3 -c "import sys,json; print((json.load(sys.stdin).get('publisher') or {}).get('publisher_id') or '')")
PUB=$(curl -sS --max-time 8 -X POST http://127.0.0.1:8765/api/tools/packs/publish -H 'Content-Type: application/json' -d "{\"publisher_id\":\"$PID\",\"secret\":\"live-pack-secret1\",\"title\":\"Live Hands Pack\",\"price_mn2\":1.0,\"pack_id\":\"live_hands\",\"grants\":{\"max_jobs_per_tick\":3},\"limbs\":[\"place\"]}")
echo "$PUB" | python3 -c "import sys,json; d=json.load(sys.stdin); p=d.get('pack') or {}; print('publish', d.get('ok'), p.get('pack_id'), 'sig', bool(p.get('signature')), 'verified', d.get('verified'))"
BUY=$(curl -sS --max-time 8 -X POST http://127.0.0.1:8765/api/tools/packs/buy -H 'Content-Type: application/json' -d '{"pack_id":"live_hands","buyer_id":"pack_smoke"}')
echo "$BUY" | python3 -c "import sys,json; d=json.load(sys.stdin); s=d.get('sale') or {}; print('buy', d.get('ok'), s.get('txid'), 'fee', (s.get('fee') or {}).get('fee_mn2'), 'net', s.get('seller_net_mn2'), 'ctr', (d.get('contract') or {}).get('contract_id'))"
curl -sS --max-time 5 -X POST http://127.0.0.1:8765/api/tools/packs/verify -H 'Content-Type: application/json' -d '{"pack_id":"live_hands"}' | python3 -c "import sys,json; d=json.load(sys.stdin); print('verify', d.get('ok'), d.get('verified'))"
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
