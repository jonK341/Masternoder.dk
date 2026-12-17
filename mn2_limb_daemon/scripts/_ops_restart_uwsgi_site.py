"""Restart site uWSGI so shop bridge + MN2_LIMB_HEAD_URL are live."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from deploy_ssh_env import connect_deploy_ssh  # noqa: E402

REMOTE = r"""
set +e
echo '=== env ==='
grep -E '^MN2_LIMB_HEAD_URL=' /var/www/html/.env || echo MISSING
echo '=== restart uwsgi apps ==='
systemctl restart uwsgi-vidgenerator.service
systemctl restart uwsgi-vidgenerator-5001.service
# main site often under emperor vassals
if [ -d /etc/uwsgi/apps-enabled ]; then
  ls /etc/uwsgi/apps-enabled
fi
systemctl restart uwsgi.service 2>/dev/null || true
# touch reload
find /etc/uwsgi -name '*.ini' 2>/dev/null | head
for f in /var/www/html/*.py /var/www/html/wsgi.py /var/www/html/run.py; do
  [ -f "$f" ] && touch "$f" && echo touched "$f"
done
sleep 2
systemctl is-active uwsgi-vidgenerator.service
systemctl is-active uwsgi-vidgenerator-5001.service
# bridge smoke again inside venv
cd /var/www/html
PYTHONPATH=/var/www/html /var/www/html/.venv/bin/python - <<'PY'
from backend.services.mn2_limb_head_bridge import notify_shop_sink
import os
print('env', os.environ.get('MN2_LIMB_HEAD_URL'))
r = notify_shop_sink(user_id='bridge_smoke2', amount_mn2=0.01, sku='bridge2', txid='ledger:bridge_smoke2', source='shop')
print(r)
PY
# head status ticks
curl -sS --max-time 5 http://127.0.0.1:8765/api/status | python3 -c "import sys,json; d=json.load(sys.stdin); print('rpc',d.get('rpc_ok'),'ticks',d.get('tick_count'),'events',d.get('real_event_count'),'persist',d.get('events_persisted'))"
"""


def main() -> int:
    ssh, method, _ = connect_deploy_ssh()
    print("ssh_auth=", method)
    try:
        _, out, err = ssh.exec_command(REMOTE, timeout=120)
        print(out.read().decode("utf-8", errors="replace"))
        e = err.read().decode("utf-8", errors="replace")
        if e.strip():
            print("stderr:", e[:1500])
        return 0
    finally:
        ssh.close()


if __name__ == "__main__":
    raise SystemExit(main())
