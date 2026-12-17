"""Send MN2 from server hot wallet to a local receive address via SSH+CLI."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from deploy_ssh_env import connect_deploy_ssh  # noqa: E402

CLI = "/opt/masternoder2d/masternoder2-cli -datadir=/var/www/html/config"
DEFAULT_TO = "JX1snxeVmSG49iCtHKE9PWoVvF3Vs6oo4E"
DEFAULT_AMOUNT = 1000.0


def _remote(ssh, script: str, timeout: int = 90) -> tuple[int, str, str]:
    _, stdout, stderr = ssh.exec_command(script, timeout=timeout)
    out = stdout.read().decode("utf-8", errors="replace")
    err = stderr.read().decode("utf-8", errors="replace")
    code = stdout.channel.recv_exit_status()
    return code, out, err


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Send MN2 from server wallet to address")
    parser.add_argument("--to", default=DEFAULT_TO, help="Destination MN2 address")
    parser.add_argument("--amount", type=float, default=DEFAULT_AMOUNT, help="Amount in MN2")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Only check balance/validate; do not send",
    )
    args = parser.parse_args(argv)

    to_addr = (args.to or "").strip()
    amount = float(args.amount)
    if not to_addr:
        print("error: destination address required", file=sys.stderr)
        return 2
    if amount <= 0:
        print("error: amount must be positive", file=sys.stderr)
        return 2

    ssh, method, _ = connect_deploy_ssh()
    print(f"ssh_auth={method}")
    try:
        pre = f"""
set -e
CLI='{CLI}'
echo '--- balance ---'
$CLI getbalance
echo '--- walletinfo ---'
$CLI getwalletinfo
echo '--- validate ---'
$CLI validateaddress '{to_addr}'
"""
        code, out, err = _remote(ssh, pre)
        print(out)
        if err.strip():
            print("stderr:", err.strip()[:800], file=sys.stderr)
        if code != 0:
            print(f"precheck_failed exit={code}", file=sys.stderr)
            return code or 1

        # Parse balance from first non-header numeric line after marker.
        bal = None
        lines = out.splitlines()
        for i, line in enumerate(lines):
            if line.strip() == "--- balance ---" and i + 1 < len(lines):
                try:
                    bal = float(lines[i + 1].strip())
                except ValueError:
                    bal = None
                break
        if bal is None:
            print("error: could not parse server balance", file=sys.stderr)
            return 1
        print(f"server_balance={bal}")
        if bal + 1e-8 < amount:
            print(f"error: insufficient_server_balance {bal} < {amount}", file=sys.stderr)
            return 1

        if args.dry_run:
            print(json.dumps({"ok": True, "dry_run": True, "to": to_addr, "amount": amount, "balance": bal}))
            return 0

        # Unlock if encrypted (ignore failure on unencrypted wallets).
        unlock = f"""
set +e
CLI='{CLI}'
# Try common env unlock if present; ignore errors
if [ -f /var/www/html/.env ]; then
  WP=$(grep -E '^MN2_WALLET_PASSPHRASE=' /var/www/html/.env | head -1 | cut -d= -f2- | tr -d '"' | tr -d "'")  # pragma: allowlist secret
  if [ -n "$WP" ]; then
    $CLI walletpassphrase "$WP" 120 false >/tmp/mn2_unlock.out 2>/tmp/mn2_unlock.err
  fi
fi
echo '--- send ---'
$CLI sendtoaddress '{to_addr}' {amount}
echo SEND_EXIT:$?
"""
        code, out, err = _remote(ssh, unlock, timeout=120)
        print(out)
        if err.strip():
            print("stderr:", err.strip()[:800], file=sys.stderr)
        # Extract txid: line before SEND_EXIT that looks like hex
        txid = None
        for line in out.splitlines():
            s = line.strip()
            if s.startswith("SEND_EXIT:"):
                break
            if len(s) >= 64 and all(c in "0123456789abcdefABCDEF" for c in s):
                txid = s
        if not txid:
            print("error: send failed or txid missing", file=sys.stderr)
            return 1
        print(json.dumps({"ok": True, "txid": txid, "to": to_addr, "amount": amount}))
        return 0
    finally:
        ssh.close()


if __name__ == "__main__":
    raise SystemExit(main())
