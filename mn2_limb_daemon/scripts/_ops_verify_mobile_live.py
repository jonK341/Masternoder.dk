"""Verify live mobile companion snapshot + action endpoints."""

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
curl -sS --max-time 5 http://127.0.0.1:8765/api/tools/mobile | python3 -c "import sys,json; d=json.load(sys.stdin); print('status', d.get('enabled'), 'actions', len(d.get('actions') or []))"
curl -sS --max-time 8 http://127.0.0.1:8765/api/tools/mobile/snapshot | python3 -c "import sys,json; d=json.load(sys.stdin); print('snap', d.get('ok'), 'installed', d.get('installed_count'), 'mobile_in', 'mobile_companion' in (d.get('installed') or []))"
curl -sS --max-time 5 http://127.0.0.1:8765/api/tools/mobile/tui | python3 -c "import sys,json; d=json.load(sys.stdin); t=d.get('text') or ''; print('tui', d.get('ok'), 'lines', len(t.splitlines()), 'has_title', 'Mobile Companion' in t)"
ACT=$(curl -sS --max-time 8 -X POST http://127.0.0.1:8765/api/tools/mobile/action -H 'Content-Type: application/json' -d '{"action":"fee_quote","amount_mn2":0.05}')
echo "$ACT" | python3 -c "import sys,json; d=json.load(sys.stdin); print('action', d.get('ok'), d.get('action'), 'keys', sorted((d.get('result') or {}).keys())[:6])"
curl -sS --max-time 5 http://127.0.0.1:8765/ | python3 -c "import sys; h=sys.stdin.read(); print('ui_tools', 'Tools — installed stack' in h); print('ui_mobile', 'Mobile companion' in h); print('ui_btn', 'btn-mobile-snap' in h)"
curl -sS --max-time 5 http://127.0.0.1:8765/api/tools | python3 -c "import sys,json; d=json.load(sys.stdin); ids=[t.get('id') for t in (d.get('installed') or [])]; print('catalog_mobile', 'mobile_companion' in ids); print('mobile', d.get('mobile'))"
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
