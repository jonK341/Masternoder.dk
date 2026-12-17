"""Verify live relay register → quote → post → forward."""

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
curl -sS --max-time 5 http://127.0.0.1:8765/api/tools/relay | python3 -c "import sys,json; d=json.load(sys.stdin); print('status', d.get('enabled'), 'clients', d.get('clients'), 'posts', d.get('posts'))"
REG=$(curl -sS --max-time 8 -X POST http://127.0.0.1:8765/api/tools/relay/register -H 'Content-Type: application/json' -d '{"name":"LiveRelaySmoke","client_id":"rcl_smoke","secret":"live-relay-secret1"}')
echo "$REG" | python3 -c "import sys,json; d=json.load(sys.stdin); print('register', d.get('ok'), (d.get('client') or {}).get('client_id'), 'secret', bool(d.get('secret')))"
curl -sS --max-time 5 -X POST http://127.0.0.1:8765/api/tools/relay/quote -H 'Content-Type: application/json' -d '{"payload":{"ping":true},"events":1}' | python3 -c "import sys,json; d=json.load(sys.stdin); print('quote', d.get('ok'), 'gross', d.get('gross_mn2'), 'fee', (d.get('fee') or {}).get('fee_mn2'))"
POST=$(curl -sS --max-time 8 -X POST http://127.0.0.1:8765/api/tools/relay/post -H 'Content-Type: application/json' -d '{"client_id":"rcl_smoke","secret":"live-relay-secret1","limb":"mesh","kind":"service","from_agent":"relay_smoke","to_agent":"masternoder","amount_mn2":0.05,"payload":{"hello":"live"},"note":"smoke"}')
echo "$POST" | python3 -c "import sys,json; d=json.load(sys.stdin); p=d.get('post') or {}; print('post', d.get('ok'), p.get('post_id'), 'fwd', d.get('forwarded'), 'txid', p.get('txid'), 'ctr', (d.get('contract') or {}).get('contract_id'))"
curl -sS --max-time 5 http://127.0.0.1:8765/api/tools | python3 -c "import sys,json; d=json.load(sys.stdin); ids=[t.get('id') for t in (d.get('installed') or [])]; print('catalog_relay', 'live_relay' in ids); print('relay', d.get('relay'))"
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
