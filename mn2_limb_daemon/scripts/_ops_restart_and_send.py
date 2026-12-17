"""Restart wedged server MN2 daemon if needed, then sendtoaddress."""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from deploy_ssh_env import connect_deploy_ssh  # noqa: E402


def run(ssh, script: str, timeout: int = 60) -> tuple[int, str, str]:
    _, stdout, stderr = ssh.exec_command(script, timeout=timeout)
    # Avoid indefinite hang: channel timeout already set via exec timeout on some builds;
    # still use buffered reads with channel timeout.
    stdout.channel.settimeout(timeout)
    stderr.channel.settimeout(timeout)
    try:
        out = stdout.read().decode("utf-8", errors="replace")
        err = stderr.read().decode("utf-8", errors="replace")
        code = stdout.channel.recv_exit_status()
    except Exception as exc:  # noqa: BLE001
        return 1, "", f"remote_timeout:{exc}"
    return code, out, err


def rpc_probe_script() -> str:
    return r"""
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
user=cfg.get('rpcuser','')
password=cfg.get('rpcpassword','')
port=cfg.get('rpcport','9332')
auth=base64.b64encode(f'{user}:{password}'.encode()).decode()
req=urllib.request.Request(
    f'http://127.0.0.1:{port}/',
    data=json.dumps({"jsonrpc":"1.0","id":"x","method":"getbalance","params":[]}).encode(),
    headers={'Authorization':f'Basic {auth}','Content-Type':'text/plain'},
    method='POST',
)
try:
    with urllib.request.urlopen(req, timeout=10) as resp:
        print(resp.read().decode()[:500])
except Exception as e:
    print('RPC_ERROR', type(e).__name__, e)
PY
pgrep -a masternoder2d || echo NO_PROCESS
systemctl is-active masternoder2d || true
"""


def force_restart_script() -> str:
    return r"""
set +e
echo STOP_START
systemctl stop masternoder2d
sleep 2
if pgrep masternoder2d >/dev/null; then
  echo KILLING
  pkill -TERM masternoder2d || true
  sleep 2
  pkill -KILL masternoder2d || true
  sleep 1
fi
systemctl start masternoder2d
sleep 5
systemctl is-active masternoder2d
pgrep -a masternoder2d || echo NO_PROCESS
echo STOP_DONE
"""


def send_script(to_addr: str, amount: float) -> str:
    # Keep address/amount as python literals.
    return f"""
set +e
python3 <<'PY'
import json, urllib.request, base64
from pathlib import Path
to_addr = {to_addr!r}
amount = {amount!r}
conf = Path('/var/www/html/config/masternoder2.conf')
cfg = {{}}
for line in conf.read_text(errors='replace').splitlines():
    line=line.strip()
    if not line or line.startswith('#') or '=' not in line:
        continue
    k,v=line.split('=',1)
    cfg[k.strip()]=v.strip()
user=cfg.get('rpcuser','')
password=cfg.get('rpcpassword','')
port=cfg.get('rpcport','9332')
auth=base64.b64encode(f'{{user}}:{{password}}'.encode()).decode()

def rpc(method, params=None):
    req=urllib.request.Request(
        f'http://127.0.0.1:{{port}}/',
        data=json.dumps({{"jsonrpc":"1.0","id":"x","method":method,"params":params or []}}).encode(),
        headers={{'Authorization':f'Basic {{auth}}','Content-Type':'text/plain'}},
        method='POST',
    )
    with urllib.request.urlopen(req, timeout=90) as resp:
        payload=json.loads(resp.read().decode())
    if payload.get('error'):
        raise RuntimeError(payload['error'])
    return payload.get('result')

bal=float(rpc('getbalance') or 0)
print('balance', bal)
if bal + 1e-8 < amount:
    raise SystemExit(f'insufficient_balance:{{bal}}<{{amount}}')
info=rpc('validateaddress', [to_addr])
print('validate', json.dumps(info))
if not (info or {{}}).get('isvalid'):
    raise SystemExit('invalid_address')
env=Path('/var/www/html/.env')
wp=''
if env.is_file():
    for line in env.read_text(errors='replace').splitlines():
        if line.startswith('MN2_WALLET_PASSPHRASE='):  # pragma: allowlist secret
            wp=line.split('=',1)[1].strip().strip('"').strip("'")
if wp:
    try:
        rpc('walletpassphrase', [wp, 120, False])
        print('unlocked')
    except Exception as e:
        print('unlock_skip', e)
txid=rpc('sendtoaddress', [to_addr, float(amount)])
print('TXID', txid)
print(json.dumps({{'ok': True, 'txid': txid, 'to': to_addr, 'amount': amount, 'balance_before': bal}}))
PY
"""


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--to", required=True)
    parser.add_argument("--amount", type=float, required=True)
    parser.add_argument("--restart-only", action="store_true")
    args = parser.parse_args()

    ssh, method, _ = connect_deploy_ssh()
    print(f"ssh_auth={method}")
    try:
        print("--- probe ---")
        code, out, err = run(ssh, rpc_probe_script(), timeout=30)
        print(out)
        if err:
            print("stderr:", err[:500], file=sys.stderr)

        needs_restart = ("RPC_ERROR" in out) or ("NO_PROCESS" in out) or ("couldn't parse" in out)
        if needs_restart or args.restart_only:
            print("--- force restart ---")
            code, out, err = run(ssh, force_restart_script(), timeout=90)
            print(out)
            if err:
                print("stderr:", err[:500], file=sys.stderr)
            # Wait for wallet to warm
            for i in range(12):
                time.sleep(5)
                code, out, err = run(ssh, rpc_probe_script(), timeout=30)
                print(f"--- probe {i+1} ---")
                print(out.strip()[:400])
                if "RPC_ERROR" not in out and "result" in out:
                    break
                if '"error":null' in out.replace(" ", "") or '"result":' in out:
                    break

        if args.restart_only:
            return 0

        print("--- send ---")
        code, out, err = run(ssh, send_script(args.to.strip(), float(args.amount)), timeout=120)
        print(out)
        if err:
            print("stderr:", err[:800], file=sys.stderr)
        if "TXID" not in out:
            return 1
        return 0
    finally:
        ssh.close()


if __name__ == "__main__":
    raise SystemExit(main())
