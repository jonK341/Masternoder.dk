"""Deploy mn2_limb_daemon to the webserver and enable systemd unit."""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from deploy_ssh_env import connect_deploy_ssh  # noqa: E402

REMOTE_REPO = "/var/www/html"
REMOTE_DAEMON = f"{REMOTE_REPO}/mn2_limb_daemon"
UNIT_NAME = "mn2-limb-daemon.service"
WATCHDOG_SERVICE = "mn2-rpc-watchdog.service"
WATCHDOG_TIMER = "mn2-rpc-watchdog.timer"


def run(ssh, script: str, timeout: int = 120) -> tuple[int, str, str]:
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


def sftp_put_tree(ssh, local: Path, remote: str, *, skip_names: set[str]) -> int:
    sftp = ssh.open_sftp()
    uploaded = 0

    def ensure_dir(path: str) -> None:
        parts = path.strip("/").split("/")
        cur = ""
        for part in parts:
            cur += "/" + part
            try:
                sftp.stat(cur)
            except OSError:
                sftp.mkdir(cur)

    ensure_dir(remote)
    for path in local.rglob("*"):
        rel = path.relative_to(local).as_posix()
        if any(part in skip_names for part in Path(rel).parts):
            continue
        remote_path = f"{remote}/{rel}"
        if path.is_dir():
            ensure_dir(remote_path)
            continue
        ensure_dir(str(Path(remote_path).parent).replace("\\", "/"))
        sftp.put(str(path), remote_path)
        uploaded += 1
    sftp.close()
    return uploaded


def main() -> int:
    local_daemon = ROOT / "mn2_limb_daemon"
    unit_local = ROOT / "systemd" / UNIT_NAME
    if not local_daemon.is_dir():
        print("missing local mn2_limb_daemon", file=sys.stderr)
        return 1

    ssh, method, _ = connect_deploy_ssh()
    print(f"ssh_auth={method}")
    try:
        skip = {"__pycache__", "logs", "data", ".rpc.env", "head.pid", "config.json"}
        count = sftp_put_tree(ssh, local_daemon, REMOTE_DAEMON, skip_names=skip)
        print(f"uploaded_files={count}")

        # Always refresh server config + unit (RPC filled from masternoder2.conf).
        sftp = ssh.open_sftp()
        sftp.put(str(local_daemon / "config.server.json"), f"{REMOTE_DAEMON}/config.server.json")
        sftp.put(str(unit_local), f"/etc/systemd/system/{UNIT_NAME}")
        wd_svc = ROOT / "systemd" / WATCHDOG_SERVICE
        wd_timer = ROOT / "systemd" / WATCHDOG_TIMER
        if wd_svc.is_file():
            sftp.put(str(wd_svc), f"/etc/systemd/system/{WATCHDOG_SERVICE}")
        if wd_timer.is_file():
            sftp.put(str(wd_timer), f"/etc/systemd/system/{WATCHDOG_TIMER}")
        sftp.close()

        code, out, err = run(
            ssh,
            f"""
set -e
mkdir -p {REMOTE_DAEMON}/logs {REMOTE_DAEMON}/data
# Inject RPC credentials from daemon conf into config.server.json
python3 <<'PY'
import json
from pathlib import Path
conf_path = Path('/var/www/html/config/masternoder2.conf')
cfg_path = Path('{REMOTE_DAEMON}/config.server.json')
cfg = json.loads(cfg_path.read_text())
rpc = {{}}
for line in conf_path.read_text(errors='replace').splitlines():
    line=line.strip()
    if not line or line.startswith('#') or '=' not in line:
        continue
    k,v=line.split('=',1)
    rpc[k.strip()] = v.strip()
cfg['mn2_rpc_url'] = f"http://127.0.0.1:{{rpc.get('rpcport','9332')}}"
cfg['mn2_rpc_user'] = rpc.get('rpcuser','')
cfg['mn2_rpc_password'] = rpc.get('rpcpassword','')
# Shop/casino sink treasuries from site mn2_config when present
mn2cfg = Path('/var/www/html/data/mn2_config.json')
if mn2cfg.is_file():
    try:
        mn2 = json.loads(mn2cfg.read_text())
        sinks = cfg.setdefault('limbs', {{}}).setdefault('sinks', {{}})
        shop = (mn2.get('shop_revenue_address') or '').strip()
        casino = (mn2.get('casino_revenue_address') or '').strip()
        if shop:
            sinks['shop_address'] = shop
            print('shop_address', shop)
        if casino:
            sinks['casino_address'] = casino
            print('casino_address', casino)
    except Exception as exc:
        print('sink_address_inject_failed', exc)
# Optional passphrase from site .env
env = Path('/var/www/html/.env')
if env.is_file():
    for line in env.read_text(errors='replace').splitlines():
        if line.startswith('MN2_WALLET_PASSPHRASE='):  # pragma: allowlist secret
            cfg['mn2_wallet_passphrase'] = line.split('=',1)[1].strip().strip('"').strip("'")
cfg_path.write_text(json.dumps(cfg, indent=2) + '\\n')
print('rpc_url', cfg['mn2_rpc_url'], 'user', cfg['mn2_rpc_user'][:4]+'***')
PY
# Ensure Flask/site can reach localhost head
grep -q 'MN2_LIMB_HEAD_URL=' /var/www/html/.env 2>/dev/null || echo 'MN2_LIMB_HEAD_URL=http://127.0.0.1:8765' >> /var/www/html/.env
# Deploy shop bridge + purchase hook files when present locally (already uploaded with tree if in daemon; site files via separate put below)
systemctl daemon-reload
systemctl enable {UNIT_NAME}
systemctl enable {WATCHDOG_TIMER} 2>/dev/null || true
systemctl restart {UNIT_NAME}
systemctl start {WATCHDOG_TIMER} 2>/dev/null || true
systemctl is-active {WATCHDOG_TIMER} 2>/dev/null || true
sleep 2
systemctl is-active {UNIT_NAME}
curl -sS --max-time 5 http://127.0.0.1:8765/api/health || true
echo
curl -sS --max-time 5 http://127.0.0.1:8765/api/status | python3 -c "import sys,json; d=json.load(sys.stdin); print('ticks',d.get('tick_count'),'auto',d.get('auto_tick'),'rpc',d.get('rpc_ok'),'limbs',[(x.get('name'),x.get('ready'),x.get('detail',{{}}).get('rpc_ok')) for x in d.get('limbs',[])])"
# Smoke shop + casino sink paths (site buy-in) and contracts list
curl -sS --max-time 8 -X POST http://127.0.0.1:8765/api/sinks/spend -H 'Content-Type: application/json' -d '{{"source":"shop","user_id":"deploy_smoke","amount_mn2":0.01,"sku":"deploy","txid":"ledger:deploy_smoke"}}' || true
echo
curl -sS --max-time 8 -X POST http://127.0.0.1:8765/api/sinks/spend -H 'Content-Type: application/json' -d '{{"source":"casino","user_id":"casino_smoke","amount_mn2":0.02,"sku":"casino_mn2_starter","txid":"ledger:casino_buyin:smoke"}}' || true
echo
curl -sS --max-time 5 http://127.0.0.1:8765/api/contracts | python3 -c "import sys,json; d=json.load(sys.stdin); rows=d.get('contracts') or []; print('contracts', len(rows), 'kinds', sorted({{r.get('kind') for r in rows}}), 'auto_progress_off_expected'); print('sample', {{k: rows[0].get(k) for k in ('contract_id','kind','terms_hash','txid','onchain')}} if rows else None)" || true
echo
""",
            timeout=180,
        )
        print(out)
        if err.strip():
            print("stderr:", err[:1000], file=sys.stderr)
        return 0 if code == 0 and "healthy" in out else 1
    finally:
        ssh.close()


if __name__ == "__main__":
    raise SystemExit(main())
