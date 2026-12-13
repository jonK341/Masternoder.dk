"""
Hit counters and append-only logs for the shop selling API (api-offers / api-purchase / agent sells).

Writes:
  logs/shop_api_sells/hits.jsonl     — one JSON line per recorded call
  logs/shop_api_sells/counters.json  — rolled-up totals by endpoint and day
"""
from __future__ import annotations

import json
import os
import threading
from datetime import datetime, timezone
from typing import Any, Dict, Optional

_LOCK = threading.Lock()
_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_LOG_DIR = os.path.join(_ROOT, "logs", "shop_api_sells")
_HITS_PATH = os.path.join(_LOG_DIR, "hits.jsonl")
_COUNTERS_PATH = os.path.join(_LOG_DIR, "counters.json")


def _ensure_dir() -> None:
    os.makedirs(_LOG_DIR, exist_ok=True)


def _today_key() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _utc_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _load_counters() -> Dict[str, Any]:
    if not os.path.isfile(_COUNTERS_PATH):
        return {"success": True, "endpoints": {}, "days": {}, "updated_at": None}
    try:
        with open(_COUNTERS_PATH, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict):
            data.setdefault("endpoints", {})
            data.setdefault("days", {})
            return data
    except Exception:
        pass
    return {"success": True, "endpoints": {}, "days": {}, "updated_at": None}


def _save_counters(data: Dict[str, Any]) -> None:
    _ensure_dir()
    tmp = _COUNTERS_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, _COUNTERS_PATH)


def _bump(bucket: Dict[str, Any], key: str, *, ok: bool) -> None:
    row = bucket.get(key) if isinstance(bucket.get(key), dict) else None
    if not row:
        row = {"hits": 0, "ok": 0, "error": 0}
        bucket[key] = row
    row["hits"] = int(row.get("hits") or 0) + 1
    if ok:
        row["ok"] = int(row.get("ok") or 0) + 1
    else:
        row["error"] = int(row.get("error") or 0) + 1


def record_hit(
    endpoint: str,
    *,
    method: str = "GET",
    status: int = 200,
    success: Optional[bool] = None,
    user_id: Optional[str] = None,
    item_id: Optional[str] = None,
    payment_method: Optional[str] = None,
    agent_id: Optional[str] = None,
    meta: Optional[Dict[str, Any]] = None,
) -> None:
    """Append one sell-API hit and bump counters. Never raises to callers."""
    try:
        ep = (endpoint or "").strip() or "unknown"
        ok = bool(success) if success is not None else (200 <= int(status) < 400)
        event = {
            "ts": _utc_iso(),
            "endpoint": ep,
            "method": (method or "GET").upper(),
            "status": int(status),
            "success": ok,
        }
        if user_id:
            event["user_id"] = str(user_id)[:120]
        if item_id:
            event["item_id"] = str(item_id)[:120]
        if payment_method:
            event["payment_method"] = str(payment_method)[:40]
        if agent_id:
            event["agent_id"] = str(agent_id)[:80]
        if meta:
            event["meta"] = meta

        day = _today_key()
        with _LOCK:
            _ensure_dir()
            with open(_HITS_PATH, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(event, ensure_ascii=False) + "\n")
            counters = _load_counters()
            endpoints = counters.setdefault("endpoints", {})
            days = counters.setdefault("days", {})
            day_bucket = days.get(day) if isinstance(days.get(day), dict) else None
            if not day_bucket:
                day_bucket = {"hits": 0, "ok": 0, "error": 0, "by_endpoint": {}}
                days[day] = day_bucket
            _bump(endpoints, ep, ok=ok)
            day_bucket["hits"] = int(day_bucket.get("hits") or 0) + 1
            if ok:
                day_bucket["ok"] = int(day_bucket.get("ok") or 0) + 1
            else:
                day_bucket["error"] = int(day_bucket.get("error") or 0) + 1
            by_ep = day_bucket.setdefault("by_endpoint", {})
            _bump(by_ep, ep, ok=ok)
            counters["updated_at"] = event["ts"]
            counters["success"] = True
            _save_counters(counters)
    except Exception:
        # Hit logging must never break a purchase or offer response.
        pass


def get_hit_stats(*, day: Optional[str] = None, tail: int = 0) -> Dict[str, Any]:
    """Ops summary: counters plus optional recent jsonl lines."""
    with _LOCK:
        counters = _load_counters()
        recent = []
        if tail > 0 and os.path.isfile(_HITS_PATH):
            try:
                with open(_HITS_PATH, "r", encoding="utf-8") as fh:
                    lines = fh.readlines()[-max(1, min(int(tail), 200)):]
                for line in lines:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        recent.append(json.loads(line))
                    except Exception:
                        continue
            except Exception:
                recent = []
    payload = {
        "success": True,
        "log_dir": "logs/shop_api_sells",
        "hits_log": "logs/shop_api_sells/hits.jsonl",
        "counters_file": "logs/shop_api_sells/counters.json",
        "updated_at": counters.get("updated_at"),
        "endpoints": counters.get("endpoints") or {},
        "days": counters.get("days") or {},
    }
    if day:
        payload["day"] = day
        payload["day_stats"] = (counters.get("days") or {}).get(day) or {
            "hits": 0, "ok": 0, "error": 0, "by_endpoint": {},
        }
    if tail > 0:
        payload["recent"] = recent
    return payload
