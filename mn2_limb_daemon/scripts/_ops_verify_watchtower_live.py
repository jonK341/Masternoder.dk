"""Verify live watchtower register → open → attest → recommend → resolve."""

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
curl -sS --max-time 5 http://127.0.0.1:8765/api/tools/watchtower | python3 -c "import sys,json; d=json.load(sys.stdin); print('status', d.get('enabled'), 'watchers', d.get('watchers'), 'atts', d.get('attestations'))"
REG=$(curl -sS --max-time 8 -X POST http://127.0.0.1:8765/api/tools/watchtower/register -H 'Content-Type: application/json' -d '{"name":"LiveEye","watcher_id":"wch_smoke","secret":"live-watch-secret1"}')
echo "$REG" | python3 -c "import sys,json; d=json.load(sys.stdin); print('register', d.get('ok'), (d.get('watcher') or {}).get('watcher_id'))"
OPEN=$(curl -sS --max-time 8 -X POST http://127.0.0.1:8765/api/tools/watchtower/open -H 'Content-Type: application/json' -d '{"subject_id":"job_smoke_1","subject_kind":"place_job","reason":"smoke dispute"}')
echo "$OPEN" | python3 -c "import sys,json; d=json.load(sys.stdin); print('open', d.get('ok'), (d.get('case') or {}).get('case_id'), 'reused', d.get('reused'))"
CID=$(echo "$OPEN" | python3 -c "import sys,json; print((json.load(sys.stdin).get('case') or {}).get('case_id') or '')")
ATT=$(curl -sS --max-time 8 -X POST http://127.0.0.1:8765/api/tools/watchtower/attest -H 'Content-Type: application/json' -d '{"watcher_id":"wch_smoke","secret":"live-watch-secret1","subject_id":"job_smoke_1","verdict":"delivered","note":"live ok"}')
echo "$ATT" | python3 -c "import sys,json; d=json.load(sys.stdin); a=d.get('attestation') or {}; print('attest', d.get('ok'), a.get('attestation_id'), 'hash', (a.get('evidence_hash') or '')[:12], 'rec', (d.get('recommendation') or {}).get('dispute_outcome'), 'ctr', (d.get('contract') or {}).get('kind'))"
RES=$(curl -sS --max-time 8 -X POST http://127.0.0.1:8765/api/tools/watchtower/resolve -H 'Content-Type: application/json' -d "{\"case_id\":\"$CID\"}")
echo "$RES" | python3 -c "import sys,json; d=json.load(sys.stdin); print('resolve', d.get('ok'), (d.get('case') or {}).get('resolved_outcome'), (d.get('case') or {}).get('status'))"
curl -sS --max-time 5 http://127.0.0.1:8765/api/tools | python3 -c "import sys,json; d=json.load(sys.stdin); ids=[t.get('id') for t in (d.get('installed') or [])]; print('catalog_watchtower', 'watchtower' in ids); print('catalog_cron', 'scheduler_cron' in ids); print('watchtower', d.get('watchtower')); print('scheduler', d.get('scheduler'))"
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
