#!/usr/bin/env python3
"""Follow-up: MN2 deposits vs staking, RPC wallet, treasuries, intents."""
from __future__ import annotations

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from deploy_ssh_env import connect_deploy_ssh, require_deploy_pass

REMOTE = r'''
python3 - <<'PY'
import json, os, time, glob, base64, urllib.request
from datetime import datetime, timezone

now = time.time()
cut = now - 48 * 3600
print("UTC_NOW", datetime.now(timezone.utc).isoformat())

# 1) Scanner credits in 48h
path = "/var/www/html/logs/mn2_deposit_scanner.jsonl"
credits = []
with open(path, encoding="utf-8", errors="replace") as f:
    for line in f:
        line = line.strip()
        if not line:
            continue
        try:
            o = json.loads(line)
        except Exception:
            continue
        end = float(o.get("end") or 0)
        if end > 1e12:
            end /= 1000
        if end < cut:
            continue
        if int(o.get("credits_applied") or 0) > 0:
            credits.append(o)
print("SCANNER_CREDITS", json.dumps(credits, indent=2)[:4000])

# 2) Ledger splits
raw = json.load(open("/var/www/html/data/mn2_ledger.json", encoding="utf-8"))
if isinstance(raw, list):
    rows = raw
elif isinstance(raw, dict):
    rows = raw.get("entries") or raw.get("ledger") or raw.get("transactions") or []
    if not rows:
        for k, v in raw.items():
            if isinstance(v, list):
                rows = v
                print("using ledger key", k)
                break
else:
    rows = []

deposits, stakes, other = [], [], []
for r in rows if isinstance(rows, list) else []:
    if not isinstance(r, dict):
        continue
    kind = str(r.get("type") or r.get("kind") or "").lower()
    ts = r.get("ts") or r.get("timestamp") or r.get("created_at") or 0
    try:
        if isinstance(ts, str):
            t = datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp()
        else:
            t = float(ts)
            if t > 1e12:
                t /= 1000
    except Exception:
        continue
    if t < cut:
        continue
    item = {
        "type": kind,
        "amount": r.get("amount") or r.get("amount_mn2"),
        "user": r.get("user_id"),
        "txid": r.get("txid"),
        "ts": ts,
    }
    if kind == "deposit":
        deposits.append(item)
    elif "stake" in kind or kind == "staking_reward":
        stakes.append(item)
    else:
        other.append(item)

print("DEPOSIT_COUNT", len(deposits))
print(json.dumps(deposits[:50], indent=2)[:5000])
print("STAKE_COUNT", len(stakes), "sum", round(sum(float(x.get("amount") or 0) for x in stakes), 8))
print("OTHER_TYPES", sorted({x["type"] for x in other}))
print("OTHER_SAMPLE", json.dumps(other[:20], indent=2)[:2500])

# 3) MN2 RPC
env = {}
for line in open("/var/www/html/.env", encoding="utf-8", errors="replace"):
    line = line.strip()
    if not line or line.startswith("#") or "=" not in line:
        continue
    k, v = line.split("=", 1)
    env[k.strip()] = v.strip().strip('"').strip("'")
url = env.get("MN2_RPC_URL", "http://127.0.0.1:9332")
user = env.get("MN2_RPC_USER", "")
pw = env.get("MN2_RPC_PASSWORD", "")
print("RPC_URL", url, "user_set", bool(user), "pw_set", bool(pw))


def rpc(method, params=None):
    payload = json.dumps({"jsonrpc": "1.0", "id": "cap", "method": method, "params": params or []}).encode()
    req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"})
    if user or pw:
        token = base64.b64encode(f"{user}:{pw}".encode()).decode()
        req.add_header("Authorization", "Basic " + token)
    try:
        with urllib.request.urlopen(req, timeout=25) as r:
            return json.loads(r.read().decode())
    except Exception as e:
        return {"error": str(e)}


for m, p in [("getbalance", []), ("getwalletinfo", []), ("getstakingstatus", [])]:
    print(m, json.dumps(rpc(m, p))[:1500])

res = rpc("listtransactions", ["*", 80, 0])
arr = (res.get("result") if isinstance(res, dict) else None) or []
if isinstance(arr, list):
    recent = []
    for t in arr:
        cat = str(t.get("category") or "")
        tim = float(t.get("time") or t.get("timereceived") or 0)
        if tim >= cut:
            recent.append({
                "category": cat,
                "amount": t.get("amount"),
                "confirmations": t.get("confirmations"),
                "address": t.get("address"),
                "txid": (t.get("txid") or "")[:20],
                "time": datetime.fromtimestamp(tim, timezone.utc).isoformat(),
            })
    print("TX_48H_COUNT", len(recent))
    print("TX_48H", json.dumps(recent, indent=2)[:7000])
else:
    print("listtransactions", json.dumps(res)[:2000])

# 4) Treasuries
print("--- TREASURY WALLETS ---")
pt = json.load(open("/var/www/html/data/crypto_exchange/wallets/platform_treasury.json"))
try:
    with urllib.request.urlopen("http://127.0.0.1:5000/api/exchange/multi-wallet", timeout=20) as r:
        mw = json.loads(r.read().decode())
    prices = {c["symbol"]: float(c.get("price_usd") or 0) for c in mw.get("coins") or []}
except Exception as e:
    prices = {}
    print("price_err", e)
total = 0.0
for sym, bal in (pt.get("assets") or {}).items():
    px = prices.get(sym, 0.0)
    usd = float(bal or 0) * px
    if float(bal or 0) > 0:
        print(f"  {sym}: {bal} @ {px} = ${usd:.2f}")
        total += usd
print("platform_treasury_marked_usd", round(total, 2))

at = "/var/www/html/data/agent_treasury.json"
if os.path.isfile(at):
    print("agent_treasury", open(at, encoding="utf-8").read()[:1500])
print("fee_treasury", json.load(open("/var/www/html/data/crypto_exchange/fee_treasury.json")))

# wallet files with non-zero
wallet_dir = "/var/www/html/data/crypto_exchange/wallets"
nonzero = []
if os.path.isdir(wallet_dir):
    for fn in sorted(os.listdir(wallet_dir)):
        if not fn.endswith(".json"):
            continue
        try:
            w = json.load(open(os.path.join(wallet_dir, fn), encoding="utf-8"))
        except Exception:
            continue
        assets = w.get("assets") or {}
        mn2 = float(w.get("mn2_balance") or assets.get("MN2") or 0)
        usd = 0.0
        for sym, bal in assets.items():
            usd += float(bal or 0) * float(prices.get(sym) or 0)
        if mn2 or usd > 0.01 or any(float(v or 0) > 0 for v in assets.values()):
            nonzero.append({"wallet": fn, "mn2": mn2, "marked_usd": round(usd, 2), "nonzero_assets": {k: v for k, v in assets.items() if float(v or 0) > 0}})
print("NONZERO_WALLETS", len(nonzero))
print(json.dumps(nonzero[:40], indent=2)[:6000])

# 5) intents
intent = json.load(open("/var/www/html/data/crypto_exchange/multi_wallet_deposit_intents.json"))
ints = intent.get("intents") or []
print("INTENTS", len(ints))
for i in ints:
    print(json.dumps({k: i.get(k) for k in ("intent_id", "user_id", "asset", "amount", "status", "created_at", "txid", "credited_at")}))

# 6) stash 48h
live, paper = [], []
with open("/var/www/html/data/crypto_exchange/treasury_stash_ledger.jsonl", encoding="utf-8", errors="replace") as f:
    for line in f:
        if not line.strip():
            continue
        try:
            o = json.loads(line)
        except Exception:
            continue
        ts = o.get("ts")
        try:
            t = datetime.fromisoformat(str(ts).replace("Z", "+00:00")).timestamp()
        except Exception:
            continue
        if t < cut:
            continue
        (live if o.get("mode") == "live" else paper).append(o)
print("STASH_48H live", len(live), "usd", round(sum(float(x.get("amount_usd") or 0) for x in live), 4))
print("STASH_48H paper", len(paper), "usd", round(sum(float(x.get("amount_usd") or 0) for x in paper), 4))
print("LIVE_TAIL", json.dumps(live[-10:], indent=2)[:2500])

# 7) multi-wallet daemon + casino files
print("multi_wallet_daemon", open("/var/www/html/data/crypto_exchange/multi_wallet_daemon_state.json").read())
for pat in [
    "/var/www/html/data/**/*casino*",
    "/var/www/html/data/**/*sales*pool*",
    "/var/www/html/data/**/house*",
]:
    hits = glob.glob(pat, recursive=True)[:20]
    print("glob", pat, hits)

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
            print("STDERR:", err[:2500])
        return 0
    finally:
        ssh.close()


if __name__ == "__main__":
    raise SystemExit(main())
