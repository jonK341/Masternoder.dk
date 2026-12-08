#!/usr/bin/env python3
"""Reverse remaining non-zero Sander Sahk custodial assets back to MN2."""
from __future__ import annotations

import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from deploy_ssh_env import connect_deploy_ssh, require_deploy_pass

REMOTE = r'''
set -e
OUT=/tmp/sander_reverse_remaining.json
LOG=/tmp/sander_reverse_remaining.log
python3 - <<'PY' >"$LOG" 2>&1
import os, json, sys
from datetime import datetime, timezone
base = "/var/www/html"
os.chdir(base)
sys.path.insert(0, base)
for line in open(f"{base}/.env", encoding="utf-8", errors="replace"):
    line = line.strip()
    if not line or line.startswith("#") or "=" not in line:
        continue
    k, v = line.split("=", 1)
    os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))

# Quiet noisy imports
class _N:
    def write(self, *a, **k):
        pass
    def flush(self):
        pass
_real_stdout, _real_stderr = sys.stdout, sys.stderr
sys.stdout = _N()
sys.stderr = _N()
try:
    from backend.services import crypto_exchange_service as ex
finally:
    sys.stdout, sys.stderr = _real_stdout, _real_stderr

uid = "Sander Sahk"
before = ex.get_wallet(uid)
assets = before.get("assets") or {}
candidates = [(sym, float(amt or 0)) for sym, amt in assets.items() if sym != "MN2" and float(amt or 0) > 0]
results = []
for sym, amt in candidates:
    q = ex.quote_swap(uid, sym, "sell", amt, "MN2")
    if not q.get("success"):
        results.append({"symbol": sym, "amount": amt, "success": False, "error": "quote_failed", "detail": q})
        continue
    r = ex.execute_swap(uid, q.get("quote_id") or "manualrev2", sym, "sell", amt, "MN2")
    results.append({
        "symbol": sym,
        "amount": amt,
        "quote_received": q.get("quote_received"),
        "success": bool(r.get("success")),
        "error": r.get("error"),
        "trade_id": (r.get("trade") or {}).get("trade_id") if r.get("success") else None,
        "usd_value": (r.get("trade") or {}).get("usd_value") if r.get("success") else None,
    })
after = ex.get_wallet(uid)
payload = {
    "utc": datetime.now(timezone.utc).isoformat(),
    "before_nonzero": {k: v for k, v in assets.items() if float(v or 0) != 0},
    "before_mn2": before.get("mn2_balance"),
    "results": results,
    "after_nonzero": {k: v for k, v in (after.get("assets") or {}).items() if float(v or 0) != 0},
    "after_mn2": after.get("mn2_balance"),
    "mn2_delta": round(float(after.get("mn2_balance") or 0) - float(before.get("mn2_balance") or 0), 8),
}
open("/tmp/sander_reverse_remaining.json", "w", encoding="utf-8").write(json.dumps(payload, indent=2))
print("WROTE_JSON")
PY
echo EXIT:$?
echo '---JSON---'
cat "$OUT"
echo '---LOG_TAIL---'
tail -n 40 "$LOG" || true
'''


def main() -> int:
    ssh, auth, _ = connect_deploy_ssh(require_deploy_pass())
    print(f"connected ({auth})")
    try:
        # Keepalive-friendly: stream in chunks via get_transport
        chan = ssh.get_transport().open_session()
        chan.settimeout(600)
        chan.exec_command(REMOTE)
        chunks = []
        while True:
            if chan.recv_ready():
                data = chan.recv(65536)
                if not data:
                    break
                chunks.append(data)
                text = data.decode("utf-8", errors="replace")
                sys.stdout.write(text)
                sys.stdout.flush()
            if chan.exit_status_ready():
                while chan.recv_ready():
                    data = chan.recv(65536)
                    if not data:
                        break
                    chunks.append(data)
                    sys.stdout.write(data.decode("utf-8", errors="replace"))
                    sys.stdout.flush()
                break
            # small wait
            time.sleep(0.2)
            # also drain stderr
            if chan.recv_stderr_ready():
                err = chan.recv_stderr(65536)
                if err:
                    sys.stdout.write(err.decode("utf-8", errors="replace"))
                    sys.stdout.flush()
        code = chan.recv_exit_status()
        print(f"\nremote_exit={code}")
        return 0 if code == 0 else 1
    finally:
        ssh.close()


if __name__ == "__main__":
    raise SystemExit(main())
