"""Diagnose why startmasternode can't allocate a vin."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from deploy_ssh_env import connect_deploy_ssh  # noqa: E402

VIN_TXID = "ae9fd51a11b2005f86b53c7298a07e7eaafffb19bc77e8f37e37328df327bbf4"
VIN_VOUT = 0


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


SCRIPT = f"""
set +e
CLI='/opt/masternoder2d/masternoder2-cli -datadir=/var/www/html/config'
echo '=== masternode.conf ==='
cat /var/www/html/config/masternode.conf 2>/dev/null || echo MISSING
echo
echo '=== conf masternode lines ==='
grep -iE 'masternode|externalip|bind|txindex' /var/www/html/config/masternoder2.conf || true
echo
echo '=== mnsync status ==='
$CLI mnsync status 2>&1
echo
echo '=== masternode status ==='
$CLI masternode status 2>&1 | head -80
echo
echo '=== gettransaction vin ==='
$CLI gettransaction {VIN_TXID} 2>&1 | head -120
echo
echo '=== gettxout ==='
$CLI gettxout {VIN_TXID} {VIN_VOUT} true 2>&1
echo
echo '=== listunspent filter ==='
$CLI listunspent 0 9999999 2>&1 | python3 -c "
import sys,json
raw=sys.stdin.read()
try:
  data=json.loads(raw)
except Exception as e:
  print('parse_fail', e, raw[:300]); raise SystemExit
hits=[u for u in data if u.get('txid')=='{VIN_TXID}']
print('hits', len(hits))
print(json.dumps(hits[:5], indent=2))
print('total_unspent', len(data))
# show 1000-ish collaterals
cols=[u for u in data if abs(float(u.get('amount',0))-1000)<0.0001 or abs(float(u.get('amount',0))-5000)<0.0001]
print('collateral_like', len(cols))
print(json.dumps(cols[:10], indent=2))
"
echo
echo '=== wallet lock / balance ==='
$CLI getwalletinfo 2>&1 | head -40
echo
echo '=== debug recent masternode ==='
grep -iE 'masternode|allocate vin|Collateral|CMasternode' /var/www/html/config/debug.log 2>/dev/null | tail -n 40
"""


def main() -> int:
    ssh, method, _ = connect_deploy_ssh()
    print(f"ssh_auth={method}")
    try:
        code, out, err = run(ssh, SCRIPT, timeout=120)
        print(out)
        if err:
            print("stderr:", err[:800], file=sys.stderr)
        return 0
    finally:
        ssh.close()


if __name__ == "__main__":
    raise SystemExit(main())
