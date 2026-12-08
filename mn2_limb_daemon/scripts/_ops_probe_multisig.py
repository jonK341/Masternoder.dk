"""Probe MN2 vault for createmultisig / addmultisigaddress."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from deploy_ssh_env import connect_deploy_ssh  # noqa: E402


def main() -> int:
    ssh, method, _ = connect_deploy_ssh()
    print(f"ssh_auth={method}")
    remote = r"""
python3 <<'PY'
import json, base64, urllib.request
from pathlib import Path
cfg = json.loads(Path('/var/www/html/mn2_limb_daemon/config.server.json').read_text())
auth = base64.b64encode(f"{cfg['mn2_rpc_user']}:{cfg['mn2_rpc_password']}".encode()).decode()

def call(method, params=None):
    req = urllib.request.Request(
        cfg['mn2_rpc_url'],
        data=json.dumps({"jsonrpc": "1.0", "id": "ms", "method": method, "params": params or []}).encode(),
        headers={"Content-Type": "text/plain", "Authorization": "Basic " + auth},
    )
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            data = json.loads(resp.read().decode())
        if data.get("error"):
            print(method, "RPC_ERR", data["error"])
        else:
            result = data.get("result")
            text = str(result)
            print(method, "OK", text[:240].replace("\n", " | "))
    except Exception as exc:
        print(method, "HTTP_ERR", type(exc).__name__, str(exc)[:160])

for name in ("createmultisig", "addmultisigaddress", "getnewaddress"):
    call("help", [name])
PY
"""
    try:
        _, stdout, stderr = ssh.exec_command(remote, timeout=40)
        print(stdout.read().decode("utf-8", errors="replace"))
        err = stderr.read().decode("utf-8", errors="replace")
        if err.strip():
            print("stderr:", err[:400], file=sys.stderr)
        return 0
    finally:
        ssh.close()


if __name__ == "__main__":
    raise SystemExit(main())
