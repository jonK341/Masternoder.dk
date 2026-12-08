"""Aggregate health for GET /api/mn2/explorer/status."""
from __future__ import annotations

import time
from typing import Any, Dict, List, Optional

import requests

from backend.services import mn2_rpc_client
from backend.services.mn2_explorer_urls import (
    explorer_base_url,
    explorer_kind,
    explorer_local_api_url,
    load_explorer_config,
)

_CACHE: Dict[str, Any] = {"ts": 0.0, "data": None}
_TTL = 20.0
_LOCAL_CACHE: Dict[str, Dict[str, Any]] = {}
_LOCAL_TTL = 45.0


def _local_get(path: str) -> Optional[Any]:
    base = explorer_local_api_url()
    if not base:
        return None
    key = f"{base}{path}"
    now = time.time()
    cached = _LOCAL_CACHE.get(key)
    if cached and now - float(cached.get("ts") or 0) < _LOCAL_TTL:
        return cached.get("value")
    try:
        r = requests.get(f"{base}{path}", timeout=3)
        if r.status_code != 200:
            return (cached or {}).get("value")
        text = (r.text or "").strip()
        value: Any = text
        if text.startswith("{") or text.startswith("["):
            try:
                value = r.json()
            except Exception:
                value = text
        elif text.replace(".", "", 1).isdigit() or (
            text.startswith("-") and text[1:].replace(".", "", 1).isdigit()
        ):
            try:
                value = float(text) if "." in text else int(text)
            except ValueError:
                value = text
        _LOCAL_CACHE[key] = {"value": value, "ts": now}
        return value
    except Exception:
        return (cached or {}).get("value")


def _parse_rich_rows(raw: Any, limit: int) -> List[Dict[str, Any]]:
    addresses: List[Dict[str, Any]] = []
    rows: Any = []
    if isinstance(raw, list):
        rows = raw
    elif isinstance(raw, dict):
        rows = raw.get("rich_list") or raw.get("addresses") or raw.get("result") or []
    if not isinstance(rows, list):
        return addresses
    for row in rows[:limit]:
        if isinstance(row, dict):
            addresses.append(row)
        elif isinstance(row, (list, tuple)) and len(row) >= 2:
            addresses.append({"address": str(row[0]), "balance": row[1]})
    return addresses


def _rich_list_check(limit: int = 5) -> Dict[str, Any]:
    raw = _local_get(f"/ext/getrichlist?limit={int(limit)}")
    addresses = _parse_rich_rows(raw, limit)
    index_synced = True
    note = None
    if raw is None:
        index_synced = False
        note = "local rich list unavailable"
    elif not addresses:
        index_synced = False
        note = "index not synced or empty rich list"
    return {
        "ok": True,
        "index_synced": index_synced,
        "count": len(addresses),
        "note": note,
        "sample": addresses[:3],
    }


def get_explorer_status(*, fresh: bool = False) -> Dict[str, Any]:
    now = time.time()
    if not fresh and _CACHE.get("data") is not None and now - float(_CACHE.get("ts") or 0) < _TTL:
        return dict(_CACHE["data"])

    cfg = load_explorer_config()
    kind = explorer_kind(cfg)
    base = explorer_base_url(cfg)
    local_api = explorer_local_api_url(cfg)

    rpc_check: Dict[str, Any] = {"ok": False}
    mempool_check: Dict[str, Any] = {"ok": False}
    chain_sync: Dict[str, Any] = {"ok": False}
    fork_check: Dict[str, Any] = {"ok": True, "forked": False}
    iquidus: Dict[str, Any] = {"configured": bool(local_api), "reachable": False}

    try:
        info = mn2_rpc_client.getinfo()
        if info.get("error"):
            rpc_check = {"ok": False, "error": str(info.get("error"))[:200]}
        else:
            rpc_check = {
                "ok": True,
                "blocks": info.get("blocks"),
                "connections": info.get("connections"),
                "version": info.get("version"),
            }
            chain_sync = {
                "ok": True,
                "blocks": info.get("blocks"),
                "difficulty": info.get("difficulty"),
            }
        mp = mn2_rpc_client.getmempoolinfo()
        if not mp.get("error"):
            mempool_check = {
                "ok": True,
                "size": mp.get("size"),
                "bytes": mp.get("bytes"),
            }
        else:
            mempool_check = {"ok": False, "error": str(mp.get("error"))[:160]}
    except Exception as exc:
        rpc_check = {"ok": False, "error": str(exc)[:200]}

    if local_api:
        height_raw = _local_get("/api/getblockcount")
        local_height = None
        if isinstance(height_raw, dict):
            height_raw = height_raw.get("result") or height_raw.get("blockcount") or height_raw.get("count")
        try:
            local_height = int(height_raw) if height_raw is not None else None
        except (TypeError, ValueError):
            local_height = None
        iquidus["reachable"] = local_height is not None
        iquidus["block_height"] = local_height
        iquidus["api"] = local_api
        daemon_blocks = rpc_check.get("blocks")
        if local_height is not None and daemon_blocks is not None:
            try:
                lag = int(daemon_blocks) - int(local_height)
            except (TypeError, ValueError):
                lag = 0
            iquidus["lag_blocks"] = lag
            if lag > 50:
                fork_check = {
                    "ok": False,
                    "forked": False,
                    "lag_blocks": lag,
                    "note": "explorer lagging daemon",
                }
            elif lag < -20:
                fork_check = {
                    "ok": False,
                    "forked": True,
                    "lag_blocks": lag,
                    "note": "explorer ahead of daemon",
                }

    rich = _rich_list_check(5)

    degraded_reasons = []
    if not rpc_check.get("ok"):
        degraded_reasons.append("rpc")
    if kind == "iquidus" and local_api and not iquidus.get("reachable"):
        degraded_reasons.append("iquidus")
    if rich.get("index_synced") is False and kind == "iquidus":
        degraded_reasons.append("rich_list")
    if fork_check.get("ok") is False:
        degraded_reasons.append("chain_sync")

    if not rpc_check.get("ok") and (kind != "iquidus" or not iquidus.get("reachable")):
        status = "unhealthy"
    elif degraded_reasons:
        status = "degraded"
    else:
        status = "healthy"

    payload = {
        "success": True,
        "status": status,
        "explorer_kind": kind,
        "explorer_base_url": base,
        "degraded_reasons": degraded_reasons,
        "checks": {
            "rpc": rpc_check,
            "rich_list": rich,
            "mempool": mempool_check,
            "chain_sync": chain_sync,
            "fork": fork_check,
        },
        "iquidus": iquidus,
        "checked_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    _CACHE["ts"] = now
    _CACHE["data"] = payload
    return dict(payload)


def get_rich_list(limit: int = 25) -> Dict[str, Any]:
    limit = max(1, min(int(limit or 25), 100))
    raw = _local_get(f"/ext/getrichlist?limit={limit}")
    addresses = _parse_rich_rows(raw, limit)
    index_synced = bool(addresses)
    if raw is None:
        index_synced = False
    return {
        "success": True,
        "rich_list": addresses,
        "addresses": addresses,
        "count": len(addresses),
        "index_synced": index_synced,
        "limit": limit,
    }
