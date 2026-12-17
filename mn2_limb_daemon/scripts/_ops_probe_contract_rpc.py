"""Probe whether MN2 vault RPC supports OP_RETURN / comment sends for contracts."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from deploy_ssh_env import connect_deploy_ssh  # noqa: E402

REMOTE = r"""
python3 <<'PY'
import json, base64, urllib.request
from pathlib import Path
cfg = {}
for line in Path('/var/www/html/config/masternoder2.conf').read_text(errors='replace').splitlines():
    line = line.strip()
    if not line or line.startswith('#') or '=' not in line:
        continue
    k, v = line.split('=', 1)
    cfg[k.strip()] = v.strip()
auth = base64.b64encode(f"{cfg.get('rpcuser','')}:{cfg.get('rpcpassword','')}".encode()).decode()
port = cfg.get('rpcport', '9332')

def call(method, params=None):
    req = urllib.request.Request(
        f'http://127.0.0.1:{port}/',
        data=json.dumps({'jsonrpc':'1.0','id':'x','method':method,'params':params or []}).encode(),
        headers={'Authorization': f'Basic {auth}', 'Content-Type': 'text/plain'},
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode())

for m in ('sendtoaddress', 'createrawtransaction', 'decoderawtransaction'):
    try:
        d = call('help', [m])
        print('===', m, '===')
        print(str(d.get('result') or d)[:1200])
    except Exception as e:
        print(m, 'ERR', type(e).__name__, e)

# Try building an OP_RETURN-only raw tx (no broadcast)
payload = '4d4e32435452'  # hex MN2CTR
try:
    d = call('createrawtransaction', [[], {'data': payload}])
    print('op_return_create', d)
except Exception as e:
    print('op_return_create_ERR', type(e).__name__, e)

# Try sendtoaddress with comment args
try:
    # help already printed; dry probe invalid addr to see arity errors without sending
    d = call('sendtoaddress', ['invalid', 0.00000001, 'ctr_test', 'ctr_test'])
    print('send_comment', d)
except Exception as e:
    print('send_comment_probe', type(e).__name__, e)
PY
"""


def main() -> int:
    ssh, method, _ = connect_deploy_ssh()
    print("ssh_auth=", method)
    try:
        _, out, err = ssh.exec_command(REMOTE, timeout=60)
        print(out.read().decode("utf-8", errors="replace"))
        e = err.read().decode("utf-8", errors="replace")
        if e.strip():
            print("stderr:", e[:800])
        return 0
    finally:
        ssh.close()


if __name__ == "__main__":
    raise SystemExit(main())
