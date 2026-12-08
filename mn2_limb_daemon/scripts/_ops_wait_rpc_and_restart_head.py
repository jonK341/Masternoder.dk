"""Wait until vault RPC answers getbalance, inject shop sink address, restart limb head."""

from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from deploy_ssh_env import connect_deploy_ssh  # noqa: E402


def run(ssh, script: str, timeout: int = 60) -> tuple[int, str, str]:
    _, stdout, stderr = ssh.exec_command(script, timeout=timeout)
    stdout.channel.settimeout(timeout)
    stderr.channel.settimeout(timeout)
    try:
        out = stdout.read().decode("utf-8", errors="replace")
        err = stderr.read().decode("utf-8", errors="replace")
        code = stdout.channel.recv_exit_status()
    except Exception as exc:  # noqa: BLE001
        return 1, "", f"remote_timeout:{exc}"
    return code, out, err


PROBE = r"""
set +e
python3 <<'PY'
import json, urllib.request, base64
from pathlib import Path
conf = Path('/var/www/html/config/masternoder2.conf')
cfg = {}
for line in conf.read_text(errors='replace').splitlines():
    line=line.strip()
    if not line or line.startswith('#') or '=' not in line:
        continue
    k,v=line.split('=',1)
    cfg[k.strip()]=v.strip()
user=cfg.get('rpcuser',''); password=cfg.get('rpcpassword',''); port=cfg.get('rpcport','9332')
auth=base64.b64encode(f'{user}:{password}'.encode()).decode()

def call(method, params=None):
    req=urllib.request.Request(
        f'http://127.0.0.1:{port}/',
        data=json.dumps({"jsonrpc":"1.0","id":"x","method":method,"params":params or []}).encode(),
        headers={'Authorization':f'Basic {auth}','Content-Type':'text/plain'},
        method='POST',
    )
    with urllib.request.urlopen(req, timeout=12) as resp:
        return json.loads(resp.read().decode())

for method in ('getblockcount','getblockchaininfo','getwalletinfo','getbalance','listunspent'):
    try:
        d = call(method, [] if method != 'listunspent' else [0])
        err = d.get('error')
        res = d.get('result')
        if method == 'getblockchaininfo' and isinstance(res, dict):
            print(method, 'blocks', res.get('blocks'), 'headers', res.get('headers'), 'error', err)
        elif method == 'listunspent' and isinstance(res, list):
            print(method, 'utxos', len(res), 'error', err)
        elif method == 'getwalletinfo' and isinstance(res, dict):
            print(method, 'balance', res.get('balance'), 'txcount', res.get('txcount'), 'error', err)
        else:
            print(method, res if not isinstance(res, (dict, list)) else str(res)[:120], 'error', err)
    except Exception as e:
        print(method, 'EXC', type(e).__name__, e)
PY
"""

INJECT_AND_RESTART = r"""
set -e
python3 <<'PY'
import json
from pathlib import Path
shop = 'JNKzUoRpc7nhnPKZkzxJe4Vkmaz82o8jiX'
cfg_path = Path('/var/www/html/mn2_limb_daemon/config.server.json')
cfg = json.loads(cfg_path.read_text())
# reinject rpc from daemon conf
conf_path = Path('/var/www/html/config/masternoder2.conf')
rpc = {}
for line in conf_path.read_text(errors='replace').splitlines():
    line=line.strip()
    if not line or line.startswith('#') or '=' not in line:
        continue
    k,v=line.split('=',1)
    rpc[k.strip()] = v.strip()
cfg['mn2_rpc_url'] = f"http://127.0.0.1:{rpc.get('rpcport','9332')}"
cfg['mn2_rpc_user'] = rpc.get('rpcuser','')
cfg['mn2_rpc_password'] = rpc.get('rpcpassword','')
cfg.setdefault('limbs', {}).setdefault('sinks', {})
cfg['limbs']['sinks']['shop_address'] = shop
cfg['persist_events'] = True
cfg['auto_tick'] = True
cfg_path.write_text(json.dumps(cfg, indent=2) + '\n')
print('shop_address', shop)
print('rpc_user', (cfg['mn2_rpc_user'] or '')[:4]+'***')
PY
systemctl restart mn2-limb-daemon.service
sleep 3
systemctl is-active mn2-limb-daemon.service
curl -sS --max-time 5 http://127.0.0.1:8765/api/health
echo
curl -sS --max-time 5 http://127.0.0.1:8765/api/status | python3 -c "import sys,json; d=json.load(sys.stdin); print('ticks',d.get('tick_count'),'rpc',d.get('rpc_ok'),'rpc_err',d.get('rpc_error'),'persist',d.get('events_persisted')); print('sinks', [x for x in d.get('limbs',[]) if x.get('name')=='sinks'])"
# smoke shop sink notify
curl -sS --max-time 8 -X POST http://127.0.0.1:8765/api/sinks/spend \
  -H 'Content-Type: application/json' \
  -d '{"source":"shop","user_id":"smoke_user","amount_mn2":0.01,"sku":"smoke","txid":"ledger:smoke1"}'
echo
"""


def main() -> int:
    ssh, method, _ = connect_deploy_ssh()
    print("ssh_auth=", method)
    try:
        ready = False
        for i in range(24):
            print(f"--- probe {i+1} ---")
            _, out, err = run(ssh, PROBE, 40)
            print(out)
            if err.strip():
                print("stderr", err[:400])
            if "getbalance" in out and "EXC" not in out.split("getbalance", 1)[-1][:40]:
                # accept numeric balance result
                line = [ln for ln in out.splitlines() if ln.startswith("getbalance")]
                if line and "EXC" not in line[0] and "Work queue" not in line[0]:
                    # result -1 is bad for blockcount but balance can be float
                    if "None" not in line[0] or "error None" in line[0]:
                        ready = True
                        break
            time.sleep(5)
        if not ready:
            print("RPC_WALLET_NOT_READY")
            # still restart head so it can pick up when wallet comes
        print("--- inject shop + restart head ---")
        code, out, err = run(ssh, INJECT_AND_RESTART, 60)
        print(out)
        if err.strip():
            print("stderr", err[:1000])
        return 0 if code == 0 else 1
    finally:
        ssh.close()


if __name__ == "__main__":
    raise SystemExit(main())
