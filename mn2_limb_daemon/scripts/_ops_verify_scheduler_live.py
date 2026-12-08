"""Verify live cron scheduler list + create + force run."""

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
curl -sS --max-time 5 http://127.0.0.1:8765/api/tools/scheduler | python3 -c "import sys,json; d=json.load(sys.stdin); print('status', d.get('enabled'), 'active', d.get('active'), 'schedules', d.get('schedules'))"
curl -sS --max-time 5 http://127.0.0.1:8765/api/tools/scheduler/schedules | python3 -c "import sys,json; d=json.load(sys.stdin); print('list', d.get('ok'), 'n', len(d.get('schedules') or [])); print('ids', [s.get('schedule_id') for s in (d.get('schedules') or [])[:5]])"
CREATE=$(curl -sS --max-time 8 -X POST http://127.0.0.1:8765/api/tools/scheduler/create -H 'Content-Type: application/json' -d '{"title":"Smoke heartbeat","action":"heartbeat","interval_seconds":30,"schedule_id":"sch_smoke_hb","run_immediately":true,"owner_id":"smoke"}')
echo "$CREATE" | python3 -c "import sys,json; d=json.load(sys.stdin); s=d.get('schedule') or {}; print('create', d.get('ok'), s.get('schedule_id'), s.get('action'), 'next', s.get('next_run_at'))"
RUN=$(curl -sS --max-time 8 -X POST http://127.0.0.1:8765/api/tools/scheduler/run -H 'Content-Type: application/json' -d '{"schedule_id":"sch_smoke_hb","force":true}')
echo "$RUN" | python3 -c "import sys,json; d=json.load(sys.stdin); r=d.get('run') or {}; print('run', d.get('ok'), r.get('run_id'), r.get('action'), r.get('status'), r.get('txid'))"
TICK=$(curl -sS --max-time 8 -X POST http://127.0.0.1:8765/api/tick -H 'Content-Type: application/json' -d '{}')
echo "$TICK" | python3 -c "import sys,json; d=json.load(sys.stdin); print('tick', d.get('ok'), 'scheduler', d.get('scheduler'))"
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
