from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from deploy_ssh_env import connect_deploy_ssh  # noqa: E402
from mn2_limb_daemon.head.config import load_config  # noqa: E402
from mn2_limb_daemon.rpc.client import Mn2RpcClient  # noqa: E402

TX = "ae9fd51a11b2005f86b53c7298a07e7eaafffb19bc77e8f37e37328df327bbf4"


def main() -> int:
    cfg = load_config()
    local = Mn2RpcClient(
        url=cfg["mn2_rpc_url"],
        user=cfg["mn2_rpc_user"],
        password=cfg["mn2_rpc_password"],
    )
    print("LOCAL listlockunspent", local.call("listlockunspent"))
    for n in (0, 1):
        print(f"LOCAL gettxout {n}", local.call("gettxout", [TX, n, True]))

    # See if 5000 output was spent by looking at wallet txs involving the address
    addr = "JQ7i6EzU49fRvq1uciVNZcuQE11xmnJkBp"
    try:
        received = local.call("getreceivedbyaddress", [addr, 0])
        print("LOCAL received_by_address", received)
    except Exception as exc:  # noqa: BLE001
        print("LOCAL received_err", exc)
    try:
        txs = local.call("listtransactions", ["*", 50, 0])
        related = [
            t
            for t in txs
            if t.get("txid") == TX
            or t.get("address") == addr
            or (isinstance(t.get("amount"), (int, float)) and abs(float(t["amount"]) - 5000) < 0.01)
        ]
        print("LOCAL related_txs", related[:20])
    except Exception as exc:  # noqa: BLE001
        print("LOCAL listtx_err", exc)

    ssh, method, _ = connect_deploy_ssh()
    print("ssh_auth", method)
    script = f"""
set +e
CLI='/opt/masternoder2d/masternoder2-cli -datadir=/var/www/html/config'
echo SERVER_vout0
$CLI gettxout {TX} 0 true
echo SERVER_vout1
$CLI gettxout {TX} 1 true
"""
    _, stdout, stderr = ssh.exec_command(script, timeout=60)
    stdout.channel.settimeout(60)
    print(stdout.read().decode())
    print(stderr.read().decode()[:300])
    ssh.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
