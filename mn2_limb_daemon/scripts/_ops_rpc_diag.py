"""One-off: diagnose server MN2 RPC and optionally sendtoaddress."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from deploy_ssh_env import connect_deploy_ssh  # noqa: E402

DIAG = r"""
set +e
echo '=== process ==='
pgrep -a masternoder2d || true
echo '=== ports ==='
(ss -lntp 2>/dev/null || netstat -lntp 2>/dev/null) | grep -E '9332|17645|masternoder' || true
echo '=== conf rpc bits ==='
CONF=/var/www/html/config/masternoder2.conf
if [ -f "$CONF" ]; then
  grep -E '^(rpcuser|rpcpassword|rpcport|rpcallowip|server)=' "$CONF" | sed 's/rpcpassword=.*/rpcpassword=***/'
else
  echo missing_conf
  ls /var/www/html/config | head -40
fi
echo '=== debug tail ==='
for p in /var/www/html/config/debug.log /var/www/html/config/masternoder2/debug.log; do
  if [ -f "$p" ]; then echo FILE:$p; tail -n 30 "$p"; break; fi
done
echo '=== cli getblockcount ==='
/opt/masternoder2d/masternoder2-cli -datadir=/var/www/html/config getblockcount 2>&1 | head -5
echo '=== curl getbalance ==='
USER=$(grep '^rpcuser=' /var/www/html/config/masternoder2.conf 2>/dev/null | cut -d= -f2-)
PASS=$(grep '^rpcpassword=' /var/www/html/config/masternoder2.conf 2>/dev/null | cut -d= -f2-)
PORT=$(grep '^rpcport=' /var/www/html/config/masternoder2.conf 2>/dev/null | cut -d= -f2-)
PORT=${PORT:-9332}
python3 - <<PY
import json, urllib.request, base64, os
user = """ + '"$(grep \'^rpcuser=\' /var/www/html/config/masternoder2.conf | cut -d= -f2-)"' + r"""
PY
"""


def remote(ssh, script: str, timeout: int = 120) -> tuple[int, str, str]:
    _, stdout, stderr = ssh.exec_command(script, timeout=timeout)
    out = stdout.read().decode("utf-8", errors="replace")
    err = stderr.read().decode("utf-8", errors="replace")
    code = stdout.channel.recv_exit_status()
    return code, out, err


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--to", default="")
    parser.add_argument("--amount", type=float, default=0.0)
    parser.add_argument("--send", action="store_true")
    args = parser.parse_args()

    ssh, method, _ = connect_deploy_ssh()
    print(f"ssh_auth={method}")
    try:
        code, out, err = remote(
            ssh,
            r"""
set +e
echo '=== process ==='
pgrep -a masternoder2d || true
echo '=== ports ==='
(ss -lntp 2>/dev/null || netstat -lntp 2>/dev/null) | grep -E '9332|17645|masternoder' || true
CONF=/var/www/html/config/masternoder2.conf
echo '=== conf ==='
if [ -f "$CONF" ]; then
  grep -E '^(rpcuser|rpcpassword|rpcport|rpcallowip|server)=' "$CONF" | sed 's/rpcpassword=.*/rpcpassword=***/'
else
  echo missing_conf; ls /var/www/html/config | head -40
fi
echo '=== debug ==='
for p in /var/www/html/config/debug.log /var/www/html/config/masternoder2/debug.log /home/*/.masternoder2/debug.log; do
  [ -f "$p" ] && echo FILE:$p && tail -n 25 "$p" && break
done
echo '=== cli ==='
/opt/masternoder2d/masternoder2-cli -datadir=/var/www/html/config getblockcount 2>&1 | head -8
echo '=== python rpc ==='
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
    with urllib.request.urlopen(req, timeout=15) as resp:
        print(resp.read().decode()[:800])
except Exception as e:
    print('RPC_ERROR', type(e).__name__, e)
PY
""",
            timeout=90,
        )
        print(out)
        if err.strip():
            print("stderr:", err.strip()[:800], file=sys.stderr)
        if not args.send:
            return 0 if code == 0 else code

        to_addr = args.to.strip()
        amount = float(args.amount)
        if not to_addr or amount <= 0:
            print("error: --to and --amount required for --send", file=sys.stderr)
            return 2

        send_script = f"""
set +e
CONF=/var/www/html/config/masternoder2.conf
python3 <<'PY'
import json, urllib.request, base64, time
from pathlib import Path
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
    with urllib.request.urlopen(req, timeout=60) as resp:
        payload=json.loads(resp.read().decode())
    if payload.get('error'):
        raise RuntimeError(payload['error'])
    return payload.get('result')

bal=float(rpc('getbalance') or 0)
print('balance', bal)
if bal + 1e-8 < {amount}:
    raise SystemExit(f'insufficient_balance:{{bal}}<{amount}')
info=rpc('validateaddress', ['{to_addr}'])
print('validate', json.dumps(info))
if not (info or {{}}).get('isvalid'):
    raise SystemExit('invalid_address')
# unlock if needed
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
txid=rpc('sendtoaddress', ['{to_addr}', {amount}])
print('TXID', txid)
PY
"""
        code2, out2, err2 = remote(ssh, send_script, timeout=120)
        print(out2)
        if err2.strip():
            print("stderr:", err2.strip()[:800], file=sys.stderr)
        return 0 if "TXID" in out2 else (code2 or 1)
    finally:
        ssh.close()


if __name__ == "__main__":
    raise SystemExit(main())
