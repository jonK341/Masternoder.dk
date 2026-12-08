"""One-shot remote diagnose of mn2-limb-daemon + vault RPC."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from deploy_ssh_env import connect_deploy_ssh  # noqa: E402


REMOTE = r"""
set +e
echo '=== services ==='
systemctl is-active mn2-limb-daemon.service
systemctl is-active masternoder2d.service || systemctl is-active masternoder2.service || true
echo '=== health/status ==='
curl -sS --max-time 5 http://127.0.0.1:8765/api/health || true
echo
curl -sS --max-time 5 http://127.0.0.1:8765/api/status || true
echo
echo '=== config.server.json rpc fields ==='
python3 - <<'PY'
import json
from pathlib import Path
p = Path('/var/www/html/mn2_limb_daemon/config.server.json')
print('exists', p.exists())
if p.exists():
    d = json.loads(p.read_text())
    print('rpc_url', d.get('mn2_rpc_url'))
    print('user_set', bool(d.get('mn2_rpc_user')))
    print('user_prefix', (d.get('mn2_rpc_user') or '')[:4])
    print('pass_set', bool(d.get('mn2_rpc_password')))
    print('auto_tick', d.get('auto_tick'))
    print('persist_events', d.get('persist_events'))
PY
echo '=== conf path ==='
ls -la /var/www/html/config/masternoder2.conf 2>/dev/null || true
grep -E '^(rpcuser|rpcpassword|rpcport|rpcallowip)=' /var/www/html/config/masternoder2.conf 2>/dev/null | sed 's/rpcpassword=.*/rpcpassword=***/' || true
echo '=== bitcoin-cli / rpc smoke ==='
# Prefer local python urllib against same config
python3 - <<'PY'
import json, base64, urllib.request
from pathlib import Path
cfg = json.loads(Path('/var/www/html/mn2_limb_daemon/config.server.json').read_text())
url = cfg.get('mn2_rpc_url') or 'http://127.0.0.1:9332'
user = cfg.get('mn2_rpc_user') or ''
pw = cfg.get('mn2_rpc_password') or ''
payload = json.dumps({'jsonrpc':'1.0','id':'diag','method':'getblockchaininfo','params':[]}).encode()
req = urllib.request.Request(url, data=payload, headers={'Content-Type':'text/plain'})
if user or pw:
    token = base64.b64encode(f'{user}:{pw}'.encode()).decode()
    req.add_header('Authorization', f'Basic {token}')
try:
    with urllib.request.urlopen(req, timeout=8) as resp:
        body = resp.read().decode('utf-8','replace')
        print('rpc_http', resp.status)
        d = json.loads(body)
        r = d.get('result') or {}
        print('blocks', r.get('blocks'), 'chain', r.get('chain'))
except Exception as exc:
    print('rpc_error', type(exc).__name__, exc)
PY
echo '=== logs tail ==='
tail -n 50 /var/www/html/mn2_limb_daemon/logs/head.err.log 2>/dev/null || true
echo '--- out ---'
tail -n 30 /var/www/html/mn2_limb_daemon/logs/head.out.log 2>/dev/null || true
"""


def main() -> int:
    ssh, method, _ = connect_deploy_ssh()
    print(f"ssh_auth={method}")
    try:
        _, stdout, stderr = ssh.exec_command(REMOTE, timeout=90)
        print(stdout.read().decode("utf-8", errors="replace"))
        err = stderr.read().decode("utf-8", errors="replace")
        if err.strip():
            print("stderr:", err[:2000])
        return 0
    finally:
        ssh.close()


if __name__ == "__main__":
    raise SystemExit(main())
