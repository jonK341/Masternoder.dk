"""Verify live agent passport issue → verify → link → renew."""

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
curl -sS --max-time 5 http://127.0.0.1:8765/api/tools/passport | python3 -c "import sys,json; d=json.load(sys.stdin); print('list', d.get('ok'), 'active', d.get('active'), 'total', d.get('total'))"
ISSUE=$(curl -sS --max-time 8 -X POST http://127.0.0.1:8765/api/tools/passport/issue -H 'Content-Type: application/json' -d '{"agent_id":"passport_smoke","display_name":"Passport Smoke","mn2_address":"JpassportSmokeAddr01","limbs":["place","mesh","reputation"],"skills":{"smoke":1},"bio":"live verify"}')
echo "$ISSUE" | python3 -c "import sys,json; d=json.load(sys.stdin); p=d.get('passport') or {}; print('issue', d.get('ok'), p.get('passport_id'), 'hash', (p.get('terms_hash') or '')[:12], 'ctr', (d.get('contract') or {}).get('contract_id'))"
PID=$(echo "$ISSUE" | python3 -c "import sys,json; print((json.load(sys.stdin).get('passport') or {}).get('passport_id') or '')")
# Re-issue same agent should fail if still active; tolerate already_active from prior smoke.
if [ -z "$PID" ]; then
  LOOK=$(curl -sS --max-time 5 -X POST http://127.0.0.1:8765/api/tools/passport/lookup -H 'Content-Type: application/json' -d '{"agent_id":"passport_smoke"}')
  PID=$(echo "$LOOK" | python3 -c "import sys,json; print((json.load(sys.stdin).get('passport') or {}).get('passport_id') or '')")
  echo "reuse $PID"
fi
curl -sS --max-time 5 -X POST http://127.0.0.1:8765/api/tools/passport/verify -H 'Content-Type: application/json' -d "{\"passport_id\":\"$PID\"}" | python3 -c "import sys,json; d=json.load(sys.stdin); print('verify', d.get('ok'), d.get('verified'), d.get('status'))"
curl -sS --max-time 5 -X POST http://127.0.0.1:8765/api/tools/passport/link -H 'Content-Type: application/json' -d "{\"passport_id\":\"$PID\",\"limb\":\"mesh\",\"event_kind\":\"job_complete\",\"ref_id\":\"smoke_job\",\"txid\":\"ledger:passport_smoke\"}" | python3 -c "import sys,json; d=json.load(sys.stdin); print('link', d.get('ok'), (d.get('link') or {}).get('link_id'))"
curl -sS --max-time 5 -X POST http://127.0.0.1:8765/api/tools/passport/renew -H 'Content-Type: application/json' -d "{\"passport_id\":\"$PID\",\"bio\":\"live verify v2\"}" | python3 -c "import sys,json; d=json.load(sys.stdin); p=d.get('passport') or {}; print('renew', d.get('ok'), 'v', p.get('version'), 'verified', d.get('verified'))"
curl -sS --max-time 5 http://127.0.0.1:8765/api/tools | python3 -c "import sys,json; d=json.load(sys.stdin); ids=[t.get('id') for t in (d.get('installed') or [])]; print('catalog_passport', 'agent_passport' in ids); print('status', d.get('passport'))"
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
