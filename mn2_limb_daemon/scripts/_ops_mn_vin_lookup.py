"""Look up collateral vin on chain + masternode outputs on server."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from deploy_ssh_env import connect_deploy_ssh  # noqa: E402

VIN = "ae9fd51a11b2005f86b53c7298a07e7eaafffb19bc77e8f37e37328df327bbf4"


def main() -> int:
    ssh, method, _ = connect_deploy_ssh()
    print("ssh_auth=", method)
    script = f"""
set +e
CLI='/opt/masternoder2d/masternoder2-cli -datadir=/var/www/html/config'
echo '=== getrawtransaction ==='
$CLI getrawtransaction {VIN} 1 2>&1 | head -c 2500
echo
echo
echo '=== masternode outputs ==='
$CLI masternode outputs 2>&1 | head -c 2000
echo
echo '=== listmasternodeconf ==='
$CLI listmasternodeconf 2>&1 | head -c 2000
echo
echo '=== externalip / listeners ==='
hostname -I 2>/dev/null; curl -4 -s ifconfig.me; echo
grep -E '^(externalip|masternode|masternodeaddr|masternodeprivkey)=' /var/www/html/config/masternoder2.conf
echo '=== bak masternode.conf ==='
ls -la /var/www/html/config/masternode.conf* 2>/dev/null
for f in /var/www/html/config/masternode.conf.bak* /var/www/html/config/masternode.conf.bak-*; do
  [ -f "$f" ] || continue
  echo FILE:$f
  head -20 "$f"
done
"""
    _, stdout, stderr = ssh.exec_command(script, timeout=90)
    stdout.channel.settimeout(90)
    print(stdout.read().decode("utf-8", errors="replace")[:7000])
    err = stderr.read().decode("utf-8", errors="replace")
    if err.strip():
        print("stderr:", err[:500], file=sys.stderr)
    ssh.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
