"""Create a fresh 5000 MN2 collateral UTXO on local QT and rewrite MN1 conf line."""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from mn2_limb_daemon.rpc.client import Mn2RpcClient, RpcError  # noqa: E402

MN1_ALIAS = "MN2_Masternode_1"
MN1_IP_PORT = "250.225.100.75:17646"
# Existing privkey from commented conf (reuse if still the intended key).
MN1_PRIVKEY = "6kVz6XSh9eSzvyQzw5RPoqfUkBPPLx3jDSzeyfFUTzRSRJMurdd"
COLLATERAL = 5000.0


def _load_local_rpc() -> Mn2RpcClient:
    # Prefer limb daemon config.json, else QT default cookie/conf under AppData.
    cfg_path = ROOT / "mn2_limb_daemon" / "config.json"
    if cfg_path.is_file():
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        return Mn2RpcClient(
            url=str(cfg.get("mn2_rpc_url") or "http://127.0.0.1:17645"),
            user=str(cfg.get("mn2_rpc_user") or ""),
            password=str(cfg.get("mn2_rpc_password") or ""),
            timeout_sec=30,
        )
    conf = Path(os.environ.get("APPDATA", "")) / "MasterNoder2" / "masternoder2.conf"
    rpc: dict[str, str] = {}
    if conf.is_file():
        for line in conf.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            rpc[k.strip()] = v.strip()
    port = rpc.get("rpcport") or "17645"
    return Mn2RpcClient(
        url=f"http://127.0.0.1:{port}",
        user=rpc.get("rpcuser", ""),
        password=rpc.get("rpcpassword", ""),
        timeout_sec=30,
    )


def _find_exact_collateral(rpc: Mn2RpcClient, *, minconf: int = 0) -> dict | None:
    utxos = rpc.call("listunspent", [minconf, 9999999]) or []
    exact = [
        u
        for u in utxos
        if abs(float(u.get("amount") or 0) - COLLATERAL) < 1e-8
        and bool(u.get("spendable", True))
    ]
    # Prefer confirmed
    exact.sort(key=lambda u: (-int(u.get("confirmations") or 0), str(u.get("txid"))))
    return exact[0] if exact else None


def _create_collateral(rpc: Mn2RpcClient) -> dict:
    existing = _find_exact_collateral(rpc, minconf=0)
    if existing:
        print("reusing_existing_5000", existing.get("txid"), existing.get("vout"))
        return existing
    bal = float(rpc.getbalance() or 0)
    if bal + 1e-8 < COLLATERAL:
        raise RuntimeError(f"insufficient_balance:{bal}<{COLLATERAL}")
    addr = rpc.getnewaddress()
    print("collateral_address", addr)
    # Prefer sendtoaddress for exact 5000 UTXO.
    txid = rpc.sendtoaddress(addr, COLLATERAL)
    print("collateral_txid", txid)
    # Wait briefly for wallet to see the change output.
    for _ in range(20):
        time.sleep(1)
        hits = [
            u
            for u in (rpc.call("listunspent", [0, 9999999, [addr]]) or [])
            if abs(float(u.get("amount") or 0) - COLLATERAL) < 1e-8
        ]
        if hits:
            return hits[0]
        # fallback without address filter
        hit = _find_exact_collateral(rpc, minconf=0)
        if hit and hit.get("txid") == txid:
            return hit
    raise RuntimeError(f"collateral_utxo_not_visible:{txid}")


def _rewrite_masternode_conf(txid: str, vout: int) -> Path:
    conf_path = Path(os.environ.get("APPDATA", "")) / "MasterNoder2" / "masternode.conf"
    if not conf_path.is_file():
        raise RuntimeError(f"missing_masternode_conf:{conf_path}")
    lines = conf_path.read_text(encoding="utf-8", errors="replace").splitlines()
    out: list[str] = []
    skipping_comment_block = False
    wrote = False
    new_line = f"{MN1_ALIAS} {MN1_IP_PORT} {MN1_PRIVKEY} {txid} {vout}"
    i = 0
    while i < len(lines):
        raw = lines[i]
        stripped = raw.strip()
        # Drop old commented MN1 block variants
        if stripped.startswith("#MN2_Masternode_1") or stripped.startswith(f"{MN1_ALIAS} "):
            # skip this and following commented continuation lines for MN1
            i += 1
            while i < len(lines):
                s = lines[i].strip()
                if not s:
                    break
                if s.startswith("#") and (
                    "250.225.100.75" in s
                    or "6kVz6XSh9eSzvyQzw" in s
                    or "ae9fd51a11b2005f" in s
                    or s.startswith("#{")
                ):
                    i += 1
                    continue
                if s.startswith(f"{MN1_ALIAS} "):
                    i += 1
                    continue
                break
            if not wrote:
                out.append(new_line)
                wrote = True
            continue
        out.append(raw)
        i += 1
    if not wrote:
        out.append("")
        out.append(new_line)
    text = "\n".join(out).rstrip() + "\n"
    backup = conf_path.with_suffix(".conf.bak_mn1")
    backup.write_text(conf_path.read_text(encoding="utf-8", errors="replace"), encoding="utf-8")
    conf_path.write_text(text, encoding="utf-8")
    print("wrote", conf_path)
    print("backup", backup)
    print("line", new_line)
    return conf_path


def _start_masternode(rpc: Mn2RpcClient) -> dict:
    # Many forks: startmasternode "alias" false "MN2_Masternode_1"
    try:
        result = rpc.call("startmasternode", ["alias", False, MN1_ALIAS])
        return {"ok": True, "result": result}
    except RpcError as exc:
        # alternate signatures
        try:
            result = rpc.call("startmasternode", ["alias", "false", MN1_ALIAS])
            return {"ok": True, "result": result, "via": "string_false"}
        except RpcError as exc2:
            return {"ok": False, "error": str(exc), "error2": str(exc2)}


def main() -> int:
    rpc = _load_local_rpc()
    print("rpc_ping", rpc.ping())
    print("balance", rpc.getbalance())
    utxo = _create_collateral(rpc)
    txid = str(utxo["txid"])
    vout = int(utxo["vout"])
    confs = int(utxo.get("confirmations") or 0)
    print("collateral", {"txid": txid, "vout": vout, "confirmations": confs, "amount": utxo.get("amount")})
    _rewrite_masternode_conf(txid, vout)
    # Reload conf if supported
    for method, params in (
        ("masternode", ["reloadconfig"]),
        ("masternode", ["list-conf"]),
        ("listmasternodeconf", []),
    ):
        try:
            print(method, params, rpc.call(method, params))
        except Exception as exc:  # noqa: BLE001
            print(method, "skip", exc)
    started = _start_masternode(rpc)
    print("start", json.dumps(started, indent=2, default=str)[:1500])
    try:
        status = rpc.call("masternode", ["status"])
        print("masternode_status", json.dumps(status, indent=2, default=str)[:1200])
    except Exception as exc:  # noqa: BLE001
        print("masternode_status_err", exc)
    try:
        outputs = rpc.call("masternode", ["outputs"])
        print("masternode_outputs", json.dumps(outputs, indent=2, default=str)[:1200])
    except Exception as exc:  # noqa: BLE001
        print("masternode_outputs_err", exc)
    if confs < 1:
        print(
            "NOTE: collateral is unconfirmed; start may need 1+ confirms. "
            "Re-run startmasternode after confirmations."
        )
    return 0 if started.get("ok") or confs >= 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
