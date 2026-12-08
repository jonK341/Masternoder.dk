#!/usr/bin/env python3
"""Confirm Sander Sahk 30 BTC: ledger provenance, Binance deposits, spot BTC, transfer feasibility."""
from __future__ import annotations

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from deploy_ssh_env import connect_deploy_ssh, require_deploy_pass

REMOTE = r'''
python3 - <<'PY'
import json, os, glob, time
from datetime import datetime, timezone

print("UTC", datetime.now(timezone.utc).isoformat())
base = "/var/www/html"
data = f"{base}/data/crypto_exchange"

# 1) Wallet file
wpath = f"{data}/wallets/Sander_Sahk.json"
print("WALLET_PATH", wpath, "exists", os.path.isfile(wpath))
w = json.load(open(wpath, encoding="utf-8"))
print("WALLET", json.dumps(w, indent=2)[:2500])

# 2) Intents
intent = json.load(open(f"{data}/multi_wallet_deposit_intents.json", encoding="utf-8"))
for i in intent.get("intents") or []:
    if "Sander" in str(i.get("user_id")) or str(i.get("asset")) == "BTC":
        print("INTENT", json.dumps(i))

# 3) Credited txids + deposit ledger
for name in ("multi_wallet_credited.json", "multi_wallet_credited_txids.json", "credited_txids.json"):
    p = f"{data}/{name}"
    print("CREDITED_FILE", name, "exists", os.path.isfile(p))
    if os.path.isfile(p):
        print(open(p, encoding="utf-8", errors="replace").read()[:3000])

ledger = f"{data}/multi_wallet_deposits.jsonl"
print("DEPOSIT_LEDGER exists", os.path.isfile(ledger))
if os.path.isfile(ledger):
    hits = []
    with open(ledger, encoding="utf-8", errors="replace") as f:
        for line in f:
            if not line.strip():
                continue
            if "Sander" in line or '"BTC"' in line or '"btc"' in line.lower():
                hits.append(line.strip())
    print("DEPOSIT_LEDGER_HITS", len(hits))
    for h in hits[-30:]:
        print(h[:500])

# 4) Audit trails mentioning Sander / 30 BTC
for pat in [
    f"{base}/logs/**/*audit*",
    f"{data}/**/*audit*",
    f"{base}/logs/**/*.jsonl",
]:
    for p in glob.glob(pat, recursive=True)[:80]:
        if not os.path.isfile(p):
            continue
        try:
            if os.path.getsize(p) > 50_000_000:
                continue
        except Exception:
            continue
        try:
            with open(p, encoding="utf-8", errors="replace") as f:
                for i, line in enumerate(f):
                    if "Sander" in line and ("BTC" in line or "btc" in line or "30" in line):
                        print("AUDIT_HIT", os.path.basename(p), line[:400])
                        if i > 200000:
                            break
        except Exception:
            pass

# 5) Use app services on server for Binance deposit history + spot BTC
print("\n===== LIVE BINANCE CHECK VIA APP =====")
os.chdir(base)
import sys
sys.path.insert(0, base)
# load .env
for line in open(f"{base}/.env", encoding="utf-8", errors="replace"):
    line = line.strip()
    if not line or line.startswith("#") or "=" not in line:
        continue
    k, v = line.split("=", 1)
    os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))

try:
    from backend.services.exchange_binance_withdraw_service import (
        list_deposit_history,
        get_spot_asset_free,
        get_deposit_address,
        binance_withdraw_live_enabled,
        binance_withdraw_live_gate_reason,
        binance_credentials,
    )
except Exception as e:
    print("import_err", e)
    # try alternate module names
    try:
        from backend.services import exchange_binance_withdraw_service as bw
        print("bw attrs", [a for a in dir(bw) if "deposit" in a.lower() or "spot" in a.lower() or "cred" in a.lower()][:40])
    except Exception as e2:
        print("import2", e2)
    raise SystemExit(0)

creds = binance_credentials()
print("binance_creds_ok", bool(creds.get("api_key") if isinstance(creds, dict) else creds), type(creds))
print("withdraw_live", binance_withdraw_live_enabled(), "gate", binance_withdraw_live_gate_reason())

spot = get_spot_asset_free("BTC", skip_live_gate=True)
print("SPOT_BTC", json.dumps(spot, indent=2)[:1500])

hist = list_deposit_history("BTC", skip_live_gate=True)
print("DEPOSIT_HIST meta", {k: hist.get(k) for k in ("success", "simulated", "error", "binance_msg", "mode")})
deps = hist.get("deposits") or []
print("DEPOSIT_COUNT", len(deps))
# show recent BTC deposits
for d in deps[-20:]:
    print("DEP", json.dumps({
        "coin": d.get("coin"),
        "amount": d.get("amount"),
        "status": d.get("status"),
        "txId": (d.get("txId") or d.get("txid") or "")[:24],
        "insertTime": d.get("insertTime") or d.get("time"),
        "network": d.get("network"),
        "address": (str(d.get("address") or ""))[:20],
    }))

addr = get_deposit_address("BTC", "BTC", skip_live_gate=True)
print("DEPOSIT_ADDR", json.dumps({k: addr.get(k) for k in ("success", "address", "tag", "mode", "simulated", "error", "binance_msg")})[:1000])

# 6) Run scan_open_intents dry observation
from backend.services.exchange_multi_wallet_service import scan_open_intents, refresh_venue_balances
scan = scan_open_intents(force=True)
print("SCAN", json.dumps(scan, indent=2)[:2000])
venue = refresh_venue_balances()
btc_v = (venue.get("balances") or {}).get("BTC")
print("VENUE_BTC", json.dumps(btc_v, indent=2)[:1000])

# 7) All venue free balances non-zero
nonzero = {k: v for k, v in (venue.get("balances") or {}).items() if float((v or {}).get("free") or 0) > 0}
print("VENUE_NONZERO", json.dumps(nonzero, indent=2)[:3000])

print("DONE")
PY
'''


def main() -> int:
    ssh, auth, _ = connect_deploy_ssh(require_deploy_pass())
    print(f"connected ({auth})")
    try:
        _, stdout, stderr = ssh.exec_command(REMOTE, timeout=180)
        print((stdout.read() or b"").decode("utf-8", errors="replace"))
        err = (stderr.read() or b"").decode("utf-8", errors="replace")
        if err.strip():
            print("STDERR:", err[:3000])
        return 0
    finally:
        ssh.close()


if __name__ == "__main__":
    raise SystemExit(main())
