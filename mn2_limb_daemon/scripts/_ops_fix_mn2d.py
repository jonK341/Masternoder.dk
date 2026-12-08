"""Force-clear stuck masternoder2d systemd state and bring RPC back."""

from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from deploy_ssh_env import connect_deploy_ssh  # noqa: E402


def run(ssh, script: str, timeout: int = 45) -> tuple[int, str, str]:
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


STATUS = r"""
set +e
echo SYSTEMD=$(systemctl is-active masternoder2d 2>&1)
echo STATE=$(systemctl show masternoder2d -p ActiveState -p SubState --value 2>&1 | tr '\n' ' ')
pgrep -a masternoder2d || echo NO_PROCESS
(ss -lntp 2>/dev/null | grep -E ':9332|:17646') || true
"""

HARD_KILL = r"""
set +e
# Do not wait on systemctl stop if it is wedged.
systemctl kill -s SIGKILL masternoder2d 2>/dev/null || true
pkill -9 masternoder2d 2>/dev/null || true
sleep 1
# Clear failed/deactivating
systemctl reset-failed masternoder2d 2>/dev/null || true
# If unit still thinks it's stopping, force start after kill
systemctl start masternoder2d
sleep 2
echo SYSTEMD=$(systemctl is-active masternoder2d 2>&1)
pgrep -a masternoder2d || echo NO_PROCESS
"""

RPC = r"""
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
for path in ('/', '/wallet/',):
    req=urllib.request.Request(
        f'http://127.0.0.1:{port}{path}',
        data=json.dumps({"jsonrpc":"1.0","id":"x","method":"getbalance","params":[]}).encode(),
        headers={'Authorization':f'Basic {auth}','Content-Type':'text/plain'},
        method='POST',
    )
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            body=resp.read().decode()[:300]
            print('PATH', path, body)
    except Exception as e:
        print('PATH', path, 'ERR', type(e).__name__, e)
# also try getwalletinfo / listwallets
for method in ('getblockcount','listwallets','getwalletinfo','getbalance'):
    req=urllib.request.Request(
        f'http://127.0.0.1:{port}/',
        data=json.dumps({"jsonrpc":"1.0","id":"x","method":method,"params":[]}).encode(),
        headers={'Authorization':f'Basic {auth}','Content-Type':'text/plain'},
        method='POST',
    )
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            print(method, resp.read().decode()[:250])
    except Exception as e:
        print(method, 'ERR', type(e).__name__, e)
PY
"""


def main() -> int:
    ssh, method, _ = connect_deploy_ssh()
    print("ssh_auth=", method)
    try:
        print("--- before ---")
        _, out, err = run(ssh, STATUS, 20)
        print(out)
        if err:
            print(err)

        print("--- hard kill/start ---")
        _, out, err = run(ssh, HARD_KILL, 40)
        print(out)
        if err:
            print(err)

        for i in range(18):
            time.sleep(5)
            print(f"--- wait {i+1} ---")
            _, out, err = run(ssh, STATUS + "\n" + RPC, 30)
            print(out[:1200])
            if '"result"' in out and "ERR" not in out.split("getbalance")[-1][:80]:
                # crude success: getbalance returned something without ERR on same line start
                if "getbalance ERR" not in out and "getbalance {" in out.replace(" ", " "):
                    print("RPC_READY")
                    return 0
            if "getbalance {" in out or ('getbalance' in out and '"result":' in out):
                print("RPC_READY")
                return 0
        print("RPC_NOT_READY")
        return 1
    finally:
        ssh.close()


if __name__ == "__main__":
    raise SystemExit(main())
