"""Load server MN2 wallet if needed, then sendtoaddress."""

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


def run(ssh, script: str, timeout: int = 90) -> tuple[int, str, str]:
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


LOAD_AND_SEND = r'''
set +e
echo '=== wallet files ==='
ls -la /var/www/html/config | sed -n '1,60p'
ls -la /var/www/html/config/wallets 2>/dev/null || true
find /var/www/html/config -maxdepth 3 \( -name 'wallet.dat' -o -name '*.dat' \) 2>/dev/null | head -40
echo '=== conf wallet lines ==='
grep -iE 'wallet|disablewallet' /var/www/html/config/masternoder2.conf || true

python3 <<'PY'
import json, urllib.request, base64, sys
from pathlib import Path

to_addr = __TO__
amount = __AMOUNT__

conf = Path('/var/www/html/config/masternoder2.conf')
cfg = {}
for line in conf.read_text(errors='replace').splitlines():
    line = line.strip()
    if not line or line.startswith('#') or '=' not in line:
        continue
    k, v = line.split('=', 1)
    cfg[k.strip()] = v.strip()
user = cfg.get('rpcuser', '')
password = cfg.get('rpcpassword', '')
port = cfg.get('rpcport', '9332')
auth = base64.b64encode(f'{user}:{password}'.encode()).decode()

def rpc(method, params=None, path='/'):
    req = urllib.request.Request(
        f'http://127.0.0.1:{port}{path}',
        data=json.dumps({'jsonrpc': '1.0', 'id': 'x', 'method': method, 'params': params or []}).encode(),
        headers={'Authorization': f'Basic {auth}', 'Content-Type': 'text/plain'},
        method='POST',
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        payload = json.loads(resp.read().decode())
    if payload.get('error'):
        raise RuntimeError(payload['error'])
    return payload.get('result')

def rpc_soft(method, params=None, path='/'):
    try:
        return {'ok': True, 'result': rpc(method, params, path)}
    except Exception as e:
        return {'ok': False, 'error': str(e)}

print('getblockcount', rpc_soft('getblockcount'))
print('listwallets', rpc_soft('listwallets'))

# Discover wallet dirs
wallet_names = []
wdir = Path('/var/www/html/config/wallets')
if wdir.is_dir():
    for p in wdir.iterdir():
        if p.is_dir():
            wallet_names.append(p.name)
if (Path('/var/www/html/config') / 'wallet.dat').exists():
    wallet_names.append('')  # legacy default

# Also try common names
for n in ['', 'wallet', 'main', 'default', 'masternoder2']:
    if n not in wallet_names:
        wallet_names.append(n)

loaded = None
for name in wallet_names:
    params = [name] if name != '' else []
    # loadwallet always wants a name string in modern cores; empty may mean default
    try_params = [name] if name else ['']
    res = rpc_soft('loadwallet', try_params if name != '' else [''])
    print('loadwallet', repr(name), res)
    if res.get('ok'):
        loaded = name
        break
    # already loaded is fine
    err = str(res.get('error') or '')
    if 'already loaded' in err.lower():
        loaded = name
        break

print('listwallets_after', rpc_soft('listwallets'))

# Prefer wallet endpoint if named
paths = ['/']
lw = rpc_soft('listwallets')
names = []
if lw.get('ok') and isinstance(lw.get('result'), list):
    names = list(lw['result'])
for n in names:
    paths.append(f'/wallet/{n}' if n else '/wallet/')
if loaded:
    paths.append(f'/wallet/{loaded}' if loaded else '/wallet/')

balance = None
active_path = '/'
for path in paths:
    res = rpc_soft('getbalance', path=path)
    print('getbalance', path, res)
    if res.get('ok'):
        balance = float(res['result'] or 0)
        active_path = path
        break

if balance is None:
    raise SystemExit('wallet_not_available')

print('ACTIVE_PATH', active_path, 'BALANCE', balance)
if balance + 1e-8 < amount:
    raise SystemExit(f'insufficient_balance:{balance}<{amount}')

info = rpc('validateaddress', [to_addr], path=active_path if active_path.startswith('/wallet') else '/')
print('validate', info)
if not (info or {}).get('isvalid'):
    raise SystemExit('invalid_address')

# unlock
env = Path('/var/www/html/.env')
wp = ''
if env.is_file():
    for line in env.read_text(errors='replace').splitlines():
        if line.startswith('MN2_WALLET_PASSPHRASE='):  # pragma: allowlist secret
            wp = line.split('=', 1)[1].strip().strip('"').strip("'")
if wp:
    try:
        rpc('walletpassphrase', [wp, 120, False], path=active_path)
        print('unlocked')
    except Exception as e:
        print('unlock_skip', e)

txid = rpc('sendtoaddress', [to_addr, float(amount)], path=active_path)
print('TXID', txid)
print(json.dumps({'ok': True, 'txid': txid, 'to': to_addr, 'amount': amount, 'balance_before': balance, 'path': active_path}))
PY
'''


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--to", required=True)
    parser.add_argument("--amount", type=float, required=True)
    args = parser.parse_args()

    script = LOAD_AND_SEND.replace("__TO__", json.dumps(args.to.strip())).replace(
        "__AMOUNT__", repr(float(args.amount))
    )
    ssh, method, _ = connect_deploy_ssh()
    print(f"ssh_auth={method}")
    try:
        # Wait briefly if node still warming
        for i in range(8):
            code, out, err = run(
                ssh,
                "python3 -c \"import urllib.request; urllib.request.urlopen('http://127.0.0.1:9332/', timeout=3)\" 2>&1 | head -1; /opt/masternoder2d/masternoder2-cli -datadir=/var/www/html/config getblockcount 2>&1 | head -1",
                timeout=20,
            )
            print(f"warm {i+1}:", out.strip()[:200])
            if "couldn't parse" not in out and "Connection refused" not in out:
                # even 404 means HTTP is up
                break
            time.sleep(3)

        code, out, err = run(ssh, script, timeout=120)
        print(out)
        if err:
            print("stderr:", err[:1000], file=sys.stderr)
        return 0 if "TXID" in out else 1
    finally:
        ssh.close()


if __name__ == "__main__":
    raise SystemExit(main())
