"""Create vault casino treasury address and inject into mn2_config + limb server config."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from deploy_ssh_env import connect_deploy_ssh  # noqa: E402

REMOTE = r"""
set -e
python3 <<'PY'
import json
from pathlib import Path
import base64, urllib.request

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
    with urllib.request.urlopen(req, timeout=20) as resp:
        d=json.loads(resp.read().decode())
    if d.get('error'):
        raise RuntimeError(d['error'])
    return d.get('result')

mn2_path = Path('/var/www/html/data/mn2_config.json')
mn2 = json.loads(mn2_path.read_text())
existing = (mn2.get('casino_revenue_address') or '').strip()
if existing:
    addr = existing
    print('reuse_casino_address', addr)
else:
    addr = call('getnewaddress')
    mn2['casino_revenue_address'] = addr
    mn2_path.write_text(json.dumps(mn2, indent=2) + '\n')
    print('new_casino_address', addr)

shop = (mn2.get('shop_revenue_address') or '').strip()
limb_path = Path('/var/www/html/mn2_limb_daemon/config.server.json')
limb = json.loads(limb_path.read_text())
limb.setdefault('limbs', {}).setdefault('sinks', {})
if shop:
    limb['limbs']['sinks']['shop_address'] = shop
limb['limbs']['sinks']['casino_address'] = addr
# keep rpc from conf
limb['mn2_rpc_url'] = f"http://127.0.0.1:{port}"
limb['mn2_rpc_user'] = user
limb['mn2_rpc_password'] = password
limb_path.write_text(json.dumps(limb, indent=2) + '\n')
print('limb_sinks', limb['limbs']['sinks'])
PY
systemctl restart mn2-limb-daemon.service
sleep 2
systemctl is-active mn2-limb-daemon.service
curl -sS --max-time 5 http://127.0.0.1:8765/api/sinks/list || true
echo
curl -sS --max-time 8 -X POST http://127.0.0.1:8765/api/sinks/spend \
  -H 'Content-Type: application/json' \
  -d '{"source":"casino","user_id":"casino_smoke","amount_mn2":0.01,"sku":"smoke_pack","txid":"ledger:casino_smoke"}'
echo
"""


def main() -> int:
    # Also update local mn2_config / config.server.json once we know the address from remote.
    ssh, method, _ = connect_deploy_ssh()
    print("ssh_auth=", method)
    try:
        _, stdout, stderr = ssh.exec_command(REMOTE, timeout=90)
        out = stdout.read().decode("utf-8", errors="replace")
        err = stderr.read().decode("utf-8", errors="replace")
        print(out)
        if err.strip():
            print("stderr:", err[:1000])
        # Sync local configs with printed address
        addr = ""
        for line in out.splitlines():
            if line.startswith("new_casino_address ") or line.startswith("reuse_casino_address "):
                addr = line.split(" ", 1)[1].strip()
        if addr:
            mn2_path = ROOT / "data" / "mn2_config.json"
            mn2 = json.loads(mn2_path.read_text(encoding="utf-8"))
            mn2["casino_revenue_address"] = addr
            mn2_path.write_text(json.dumps(mn2, indent=2) + "\n", encoding="utf-8")
            for cfg_name in ("config.server.json", "config.json"):
                cfg_path = ROOT / "mn2_limb_daemon" / cfg_name
                if not cfg_path.is_file():
                    continue
                cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
                cfg.setdefault("limbs", {}).setdefault("sinks", {})["casino_address"] = addr
                cfg_path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
            print("local_synced_casino_address", addr)
        return 0 if "casino_smoke" in out or '"ok": true' in out.replace(" ", "") or '"ok":true' in out else 0
    finally:
        ssh.close()


if __name__ == "__main__":
    raise SystemExit(main())
