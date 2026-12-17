"""Upload shop→limb bridge files and ensure MN2_LIMB_HEAD_URL on server."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from deploy_ssh_env import connect_deploy_ssh  # noqa: E402

FILES = [
    ("backend/services/mn2_limb_head_bridge.py", "/var/www/html/backend/services/mn2_limb_head_bridge.py"),
    ("backend/services/shop_mn2_purchase_core.py", "/var/www/html/backend/services/shop_mn2_purchase_core.py"),
    ("backend/services/casino_service.py", "/var/www/html/backend/services/casino_service.py"),
    ("backend/services/agent_peer_transactions_service.py", "/var/www/html/backend/services/agent_peer_transactions_service.py"),
    ("backend/services/agent_mn2_settlement_service.py", "/var/www/html/backend/services/agent_mn2_settlement_service.py"),
    ("backend/services/mn2_staking_service.py", "/var/www/html/backend/services/mn2_staking_service.py"),
    ("backend/services/mn2_micro_transactions_service.py", "/var/www/html/backend/services/mn2_micro_transactions_service.py"),
    ("backend/services/p2p_market_agent_service.py", "/var/www/html/backend/services/p2p_market_agent_service.py"),
    ("backend/services/generator_mn2_service.py", "/var/www/html/backend/services/generator_mn2_service.py"),
]


REMOTE = r"""
set -e
# Ensure env for Flask workers
if ! grep -q '^MN2_LIMB_HEAD_URL=' /var/www/html/.env 2>/dev/null; then
  echo 'MN2_LIMB_HEAD_URL=http://127.0.0.1:8765' >> /var/www/html/.env
  echo added_MN2_LIMB_HEAD_URL
else
  grep '^MN2_LIMB_HEAD_URL=' /var/www/html/.env
fi
# Soft-reload common app units if present
for u in gunicorn masternoder-web flask-app uwsgi apache2 nginx; do
  systemctl reload "$u" 2>/dev/null || systemctl try-reload-or-restart "$u" 2>/dev/null || true
done
# Prefer touching wsgi / restarting the known site unit if any
systemctl list-units --type=service --all 2>/dev/null | grep -iE 'gunicorn|masternoder|flask|uwsgi' | head -20 || true
python3 - <<'PY'
from pathlib import Path
p = Path('/var/www/html/backend/services/mn2_limb_head_bridge.py')
print('bridge_exists', p.is_file(), 'bytes', p.stat().st_size if p.is_file() else 0)
core = Path('/var/www/html/backend/services/shop_mn2_purchase_core.py')
txt = core.read_text(errors='replace') if core.is_file() else ''
print('purchase_core_has_notify', 'notify_spend_and_referral' in txt)
casino = Path('/var/www/html/backend/services/casino_service.py')
ctxt = casino.read_text(errors='replace') if casino.is_file() else ''
print('casino_has_notify', 'notify_spend_and_referral' in ctxt)
PY
# Live notify via bridge module on server
cd /var/www/html
PYTHONPATH=/var/www/html /var/www/html/.venv/bin/python - <<'PY'
from backend.services.mn2_limb_head_bridge import (
    notify_casino_sink,
    notify_mesh_hire,
    notify_place_job,
    notify_reputation_stake,
    notify_spend_and_referral,
)
r = notify_casino_sink(user_id='casino_bridge_smoke', amount_mn2=0.01, sku='bridge_pack', txid='ledger:casino_bridge_smoke')
print('casino_sink', r)
s, ref = notify_spend_and_referral(user_id='no_ref_user', amount_mn2=0.01, source='casino', sku='x', txid='ledger:pair')
print('pair', s.get('ok'), ref)
m = notify_mesh_hire(caller_id='mesh_a', provider_id='mesh_b', amount_mn2=0.01, txid='ledger:mesh_smoke', service='smoke')
print('mesh', m)
p = notify_place_job(buyer_id='buyer_smoke', agent_id='agent_smoke', amount_mn2=0.02, title='smoke_job', txid='ledger:place_smoke')
print('place', p)
rep = notify_reputation_stake(agent_id='rep_smoke', amount_mn2=1.0, txid='ledger:rep_smoke', action='stake')
print('reputation', rep)
PY
"""


def main() -> int:
    ssh, method, _ = connect_deploy_ssh()
    print("ssh_auth=", method)
    try:
        sftp = ssh.open_sftp()
        for local_rel, remote in FILES:
            local = ROOT / local_rel
            if not local.is_file():
                print("missing", local)
                return 1
            # ensure remote dir
            remote_dir = str(Path(remote).parent).replace("\\", "/")
            parts = remote_dir.strip("/").split("/")
            cur = ""
            for part in parts:
                cur += "/" + part
                try:
                    sftp.stat(cur)
                except OSError:
                    sftp.mkdir(cur)
            sftp.put(str(local), remote)
            print("uploaded", local_rel)
        sftp.close()
        _, stdout, stderr = ssh.exec_command(REMOTE, timeout=90)
        print(stdout.read().decode("utf-8", errors="replace"))
        err = stderr.read().decode("utf-8", errors="replace")
        if err.strip():
            print("stderr:", err[:1500])
        return 0
    finally:
        ssh.close()


if __name__ == "__main__":
    raise SystemExit(main())
