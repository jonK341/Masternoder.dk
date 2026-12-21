"""
MN2 explorer data via daemon RPC (explorer Phase E5): latest blocks (#7) and
masternode list (#10). Self-hosted-explorer-independent — uses RPC methods the
MasterNoder2 daemon supports (getblockhash/getblock, listmasternodes).

All functions are best-effort, cached to bound RPC load, and never raise.
"""
import time
import threading
from typing import Any, Dict, List, Optional

from backend.services import mn2_rpc_client as rpc
from backend.services.mn2_explorer_urls import (
    explorer_address_url,
    explorer_block_url,
    explorer_tx_url,
)

_LOCK = threading.Lock()
_CACHE: Dict[str, Dict[str, Any]] = {}
_BLOCKS_TTL = 30
_MN_TTL = 60


def _cached(key: str, ttl: int):
    ent = _CACHE.get(key)
    if ent and (time.time() - ent.get("ts", 0)) < ttl:
        return ent.get("value")
    return None


def _store(key: str, value: Any) -> Any:
    _CACHE[key] = {"value": value, "ts": time.time()}
    return value


def _fetch_block(rpc, block_hash: str) -> Dict[str, Any]:
    """getblock with cross-daemon arg handling: PIVX-style wants a boolean `verbose`,
    Bitcoin-style wants an int `verbosity`. Try the common forms until one works."""
    for params in ([block_hash, True], [block_hash, 1], [block_hash]):
        r = rpc._call("getblock", params)
        if not r.get("error") and isinstance(r.get("result"), dict):
            return r
    return {"error": "getblock unsupported", "result": None}


def recent_blocks(limit: int = 10) -> List[Dict[str, Any]]:
    """Latest N blocks (height, time, tx count, size, hash) walked back from the tip via RPC.
    Cached ~30s. Returns [] if the daemon is unreachable."""
    limit = max(1, min(int(limit or 10), 25))
    key = "blocks_%d" % limit
    with _LOCK:
        cached = _cached(key, _BLOCKS_TTL)
        if cached is not None:
            return cached
        out: List[Dict[str, Any]] = []
        try:
            from backend.services import mn2_rpc_client as rpc
            tip = rpc.getblockcount(timeout_sec=5)
            if tip.get("error") or tip.get("result") is None:
                return _store(key, [])
            height = int(tip["result"])
            for h in range(height, max(-1, height - limit), -1):
                hh = rpc.getblockhash(h)
                if hh.get("error") or not hh.get("result"):
                    continue
                b = _fetch_block(rpc, str(hh["result"]))
                if b.get("error") or not isinstance(b.get("result"), dict):
                    continue
                blk = b["result"]
                txs = blk.get("tx")
                out.append({
                    "height": blk.get("height", h),
                    "hash": blk.get("hash"),
                    "time": blk.get("time"),
                    "tx_count": len(txs) if isinstance(txs, list) else None,
                    "size": blk.get("size"),
                })
        except Exception:
            return _store(key, out)
        return _store(key, out)


def masternodes(limit: int = 50, *, fresh: bool = False) -> Dict[str, Any]:
    """Masternode summary + list via listmasternodes. Cached ~60s.
    Returns {total, enabled, list:[{rank, addr, status, lastpaid, activetime, version}]}."""
    limit = max(1, min(int(limit or 50), 500))
    key = "mn_%d" % limit
    with _LOCK:
        if not fresh:
            cached = _cached(key, _MN_TTL)
            if cached is not None:
                return cached
        result: Dict[str, Any] = {"total": 0, "enabled": 0, "list": []}
        try:
            from backend.services import mn2_rpc_client as rpc
            r = rpc.listmasternodes(timeout_sec=12)
            rows = r.get("result")
            if r.get("error"):
                result["rpc_error"] = str(r.get("error"))
                if fresh:
                    _CACHE.pop(key, None)
                return result
            if not isinstance(rows, list):
                result["rpc_error"] = "listmasternodes returned non-list"
                if fresh:
                    _CACHE.pop(key, None)
                return result
            enabled = 0
            parsed: List[Dict[str, Any]] = []
            for mn in rows:
                if not isinstance(mn, dict):
                    continue
                status = str(mn.get("status") or "")
                if status.upper() == "ENABLED":
                    enabled += 1
                parsed.append({
                    "rank": mn.get("rank"),
                    "addr": mn.get("addr"),
                    "status": status,
                    "lastpaid": mn.get("lastpaid"),
                    "activetime": mn.get("activetime"),
                    "version": mn.get("version"),
                    "txhash": mn.get("txhash") or mn.get("proTxHash"),
                })
            parsed.sort(key=lambda m: (m.get("rank") is None, m.get("rank") or 0))
            result = {"total": len(parsed), "enabled": enabled, "list": parsed[:limit]}
        except Exception:
            return _store(key, result)
        return _store(key, result)


def _rpc_result(payload: Dict[str, Any]) -> Any:
    if not isinstance(payload, dict) or payload.get("error"):
        return None
    return payload.get("result")


def _as_addresses(value: Any) -> List[str]:
    if isinstance(value, list):
        return [str(item) for item in value if item]
    if value:
        return [str(value)]
    return []


def _normalize_vin(rows: Any) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    if not isinstance(rows, list):
        return out
    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            continue
        script = row.get("scriptSig") if isinstance(row.get("scriptSig"), dict) else {}
        coinbase = bool(row.get("coinbase") or script.get("coinbase"))
        out.append({
            "n": row.get("n", index),
            "coinbase": coinbase,
            "prev_txid": row.get("txid") or row.get("prev_txid"),
            "prev_vout": row.get("vout") if row.get("vout") is not None else row.get("prev_vout"),
            "value": row.get("value"),
            "addresses": _as_addresses(row.get("addresses") or row.get("address")),
        })
    return out


def _normalize_vout(rows: Any) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    if not isinstance(rows, list):
        return out
    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            continue
        script = row.get("scriptPubKey") if isinstance(row.get("scriptPubKey"), dict) else {}
        addresses = _as_addresses(row.get("addresses") or script.get("addresses") or script.get("address"))
        out.append({
            "n": row.get("n", index),
            "value": row.get("value"),
            "addresses": addresses,
            "scriptPubKey": script,
        })
    return out


def _decode_raw_tx(txid: str) -> Optional[Dict[str, Any]]:
    raw = rpc._call("getrawtransaction", [txid, 1], timeout_sec=6)
    decoded = _rpc_result(raw)
    if not isinstance(decoded, dict):
        raw = rpc._call("getrawtransaction", [txid, True], timeout_sec=6)
        decoded = _rpc_result(raw)
    if isinstance(decoded, dict):
        return decoded
    wallet = rpc.gettransaction(txid)
    result = _rpc_result(wallet)
    return result if isinstance(result, dict) else None


def get_transaction(txid: str) -> Dict[str, Any]:
    txid = (txid or "").strip()
    if not txid:
        return {"success": False, "error": "txid required"}
    decoded = _decode_raw_tx(txid)
    if not decoded:
        return {"success": False, "error": "Transaction not found or RPC unavailable"}
    vins = _normalize_vin(decoded.get("vin"))
    vouts = _normalize_vout(decoded.get("vout"))
    return {
        "success": True,
        "transaction": {
            "txid": decoded.get("txid") or txid,
            "confirmations": decoded.get("confirmations"),
            "fee": decoded.get("fee"),
            "time": decoded.get("time") or decoded.get("blocktime"),
            "blockhash": decoded.get("blockhash"),
            "vin": vins,
            "vout": vouts,
            "vin_count": len(vins),
            "vout_count": len(vouts),
            "source": "rpc",
            "explorer_tx_url": explorer_tx_url(txid),
        },
    }


def get_block(ref: str) -> Dict[str, Any]:
    ref = (ref or "").strip()
    if not ref:
        return {"success": False, "error": "block required"}
    block_hash = ref
    if ref.isdigit():
        hashed = rpc.getblockhash(int(ref))
        block_hash = str(_rpc_result(hashed) or "")
        if not block_hash:
            return {"success": False, "error": "Block not found or RPC unavailable"}
    fetched = _fetch_block(rpc, block_hash)
    blk = fetched.get("result") if isinstance(fetched, dict) else None
    if not isinstance(blk, dict):
        return {"success": False, "error": "Block not found or RPC unavailable"}
    txids = blk.get("tx") if isinstance(blk.get("tx"), list) else []
    previous = blk.get("previousblockhash")
    return {
        "success": True,
        "block": {
            "height": blk.get("height"),
            "hash": blk.get("hash") or block_hash,
            "time": blk.get("time"),
            "confirmations": blk.get("confirmations"),
            "txids": txids,
            "tx_count": len(txids),
            "size": blk.get("size"),
            "difficulty": blk.get("difficulty"),
            "block_reward": blk.get("reward") or blk.get("block_reward"),
            "previousblockhash": previous,
            "previous_block_path": f"/explorer/block/{previous}" if previous else None,
            "source": "rpc",
            "explorer_block_url": explorer_block_url(str(blk.get("hash") or block_hash)),
            "explorer_previous_block_url": explorer_block_url(str(previous)) if previous else None,
        },
    }


def get_address(address: str) -> Dict[str, Any]:
    address = (address or "").strip()
    if not address:
        return {"success": False, "error": "address required"}
    checked = rpc.validateaddress(address)
    info = _rpc_result(checked)
    if isinstance(info, dict) and info.get("isvalid") is False:
        return {"success": False, "error": "Address not found or invalid"}
    if checked.get("error") and not isinstance(info, dict):
        return {"success": False, "error": "Address lookup unavailable"}
    balance = None
    received = None
    txids: List[str] = []
    bal = rpc._call("getaddressbalance", [{"addresses": [address]}], timeout_sec=6)
    bal_result = _rpc_result(bal)
    if isinstance(bal_result, dict):
        raw_balance = bal_result.get("balance")
        raw_received = bal_result.get("received")
        try:
            balance = float(raw_balance) / 1e8 if raw_balance is not None else None
        except (TypeError, ValueError):
            balance = raw_balance
        try:
            received = float(raw_received) / 1e8 if raw_received is not None else None
        except (TypeError, ValueError):
            received = raw_received
    history = rpc._call("getaddresstxids", [{"addresses": [address]}], timeout_sec=6)
    hist_result = _rpc_result(history)
    if isinstance(hist_result, list):
        txids = [str(item) for item in hist_result if item]
    return {
        "success": True,
        "address": {
            "address": address,
            "balance": balance,
            "received": received,
            "sent": None,
            "tx_count": len(txids) if txids else None,
            "transactions": txids[:25],
            "source": "rpc",
            "explorer_address_url": explorer_address_url(address),
        },
    }


def get_address_txs(address: str, limit: int = 25) -> Dict[str, Any]:
    payload = get_address(address)
    if not payload.get("success"):
        return {"success": False, "error": payload.get("error"), "transactions": []}
    txids = ((payload.get("address") or {}).get("transactions") or [])[: max(1, min(int(limit or 25), 50))]
    return {
        "success": True,
        "address": address,
        "transactions": [{"txid": txid} for txid in txids],
        "count": len(txids),
    }


def discord_embed(block_ref: str) -> Dict[str, Any]:
    payload = get_block(block_ref)
    if not payload.get("success"):
        return payload
    block = payload.get("block") or {}
    title = f"MN2 Block #{block.get('height')}" if block.get("height") is not None else "MN2 Block"
    return {
        "success": True,
        "embed": {
            "title": title,
            "description": str(block.get("hash") or block_ref),
            "fields": [
                {"name": "Transactions", "value": str(block.get("tx_count") or 0), "inline": True},
                {"name": "Confirmations", "value": str(block.get("confirmations") or 0), "inline": True},
            ],
        },
        "block": block,
    }
