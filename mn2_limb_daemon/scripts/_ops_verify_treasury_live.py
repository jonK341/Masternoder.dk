"""Verify live treasury split quote + distribute."""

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
curl -sS --max-time 5 http://127.0.0.1:8765/api/tools/treasury | python3 -c "import sys,json; d=json.load(sys.stdin); print('status', d.get('enabled'), 'recipients', d.get('recipients'), 'vol', d.get('volume_mn2'))"
curl -sS --max-time 5 http://127.0.0.1:8765/api/tools/treasury/recipients | python3 -c "import sys,json; d=json.load(sys.stdin); print('recipients', [(r.get('id'), r.get('weight'), (r.get('address') or '')[:8]) for r in (d.get('recipients') or [])])"
QUOTE=$(curl -sS --max-time 8 -X POST http://127.0.0.1:8765/api/tools/treasury/quote -H 'Content-Type: application/json' -d '{"amount_mn2":1.0,"kind":"fee"}')
echo "$QUOTE" | python3 -c "import sys,json; d=json.load(sys.stdin); print('quote', d.get('ok'), 'gross', d.get('gross_mn2'), 'legs', [(l.get('recipient_id'), l.get('amount_mn2')) for l in (d.get('legs') or [])])"
DIST=$(curl -sS --max-time 8 -X POST http://127.0.0.1:8765/api/tools/treasury/distribute -H 'Content-Type: application/json' -d '{"amount_mn2":0.1,"source":"treasury_smoke","kind":"fee","note":"live verify"}')
echo "$DIST" | python3 -c "import sys,json; d=json.load(sys.stdin); x=d.get('distribution') or {}; print('dist', d.get('ok'), x.get('distribution_id'), 'legs', len(x.get('legs') or []), 'fwd', d.get('forwarded'), 'ctr', (d.get('contract') or {}).get('kind'))"
curl -sS --max-time 5 http://127.0.0.1:8765/api/tools | python3 -c "import sys,json; d=json.load(sys.stdin); ids=[t.get('id') for t in (d.get('installed') or [])]; print('catalog_treasury', 'treasury_splits' in ids); print('treasury', d.get('treasury'))"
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
