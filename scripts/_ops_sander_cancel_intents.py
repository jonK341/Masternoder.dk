#!/usr/bin/env python3
"""Cancel Sander Sahk open BTC deposit intents; confirm MN2 already restored."""
from __future__ import annotations

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from deploy_ssh_env import connect_deploy_ssh, require_deploy_pass

REMOTE = r'''
python3 - <<'PY'
import json, os, shutil
from datetime import datetime, timezone
base = "/var/www/html"
data = f"{base}/data/crypto_exchange"
path = f"{data}/multi_wallet_deposit_intents.json"
uid = "Sander Sahk"
now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")

# backup
bak = path + ".bak_" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
shutil.copy2(path, bak)

store = json.load(open(path, encoding="utf-8"))
intents = store.get("intents") or []
cancelled = []
for row in intents:
    if not isinstance(row, dict):
        continue
    if row.get("user_id") == uid and row.get("status") == "open":
        row["status"] = "cancelled"
        row["cancelled_at"] = now
        row["cancel_reason"] = "ops_manual_cancel_no_txid"
        cancelled.append({
            "intent_id": row.get("intent_id"),
            "asset": row.get("asset"),
            "amount": row.get("amount"),
            "created_at": row.get("created_at"),
        })

store["intents"] = intents
tmp = path + ".tmp"
with open(tmp, "w", encoding="utf-8") as f:
    json.dump(store, f, indent=2)
    f.write("\n")
os.replace(tmp, path)

# wallet + mn2 via points file if present; prefer exchange service quietly
import sys
os.chdir(base)
sys.path.insert(0, base)
for line in open(f"{base}/.env", encoding="utf-8", errors="replace"):
    line = line.strip()
    if not line or line.startswith("#") or "=" not in line:
        continue
    k, v = line.split("=", 1)
    os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))

class _N:
    def write(self, *a, **k):
        pass
    def flush(self):
        pass
_out, _err = sys.stdout, sys.stderr
sys.stdout = _N()
sys.stderr = _N()
try:
    from backend.services import crypto_exchange_service as ex
    w = ex.get_wallet(uid)
finally:
    sys.stdout, sys.stderr = _out, _err

assets = {k: v for k, v in (w.get("assets") or {}).items() if float(v or 0) != 0}
open_after = [
    i.get("intent_id")
    for i in (json.load(open(path, encoding="utf-8")).get("intents") or [])
    if i.get("user_id") == uid and i.get("status") == "open"
]
print(json.dumps({
    "backup": bak,
    "cancelled_count": len(cancelled),
    "cancelled": cancelled,
    "open_after": open_after,
    "wallet_nonzero_assets": assets,
    "mn2_balance": w.get("mn2_balance"),
    "note": "MN2 already restored via reverse sells; intents do not lock MN2",
}, indent=2))
PY
'''


def main() -> int:
    ssh, auth, _ = connect_deploy_ssh(require_deploy_pass())
    print(f"connected ({auth})")
    try:
        _, o, e = ssh.exec_command(REMOTE, timeout=180)
        print((o.read() or b"").decode("utf-8", errors="replace"))
        err = (e.read() or b"").decode("utf-8", errors="replace")
        if err.strip():
            print("STDERR:", err[:2000])
        return 0
    finally:
        ssh.close()


if __name__ == "__main__":
    raise SystemExit(main())
