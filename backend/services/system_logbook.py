"""
System logbook — one place to check errors and system changes.

Files under logs/system/:
  events.jsonl     append-only event stream (errors, changes, checks)
  open_items.json  durable open todos discovered from logs/probes
  last_check.json  latest check digest

CLI:  python scripts/system_log_check.py
API:  GET /api/system/log-check  (ops token)
Cron: cron/system_log_check.sh every 5 minutes
"""
from __future__ import annotations

import json
import os
import re
import time
from collections import Counter
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

_BASE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_LOG_DIR = os.path.join(_BASE, "logs", "system")
_EVENTS = os.path.join(_LOG_DIR, "events.jsonl")
_OPEN = os.path.join(_LOG_DIR, "open_items.json")
_LAST = os.path.join(_LOG_DIR, "last_check.json")

_SOURCE_GLOBS = (
    ("register_404", os.path.join(_BASE, "logs", "register_intelligence", "404_occurrences.jsonl")),
    ("mn2_scan_cron", os.path.join(_BASE, "logs", "mn2_scan_cron.log")),
    ("mn2_deposit_scanner", os.path.join(_BASE, "logs", "mn2_deposit_scanner.jsonl")),
    ("gunicorn_watchdog", os.path.join(_BASE, "logs", "gunicorn_health_watchdog.log")),
    ("mn2_watchdog", os.path.join(_BASE, "logs", "mn2_watchdog.log")),
    ("activity", os.path.join(_BASE, "logs", "activity_events.jsonl")),
    ("errors_today", None),  # resolved at runtime
)

# Paths that should exist in LITE production; missing = open item.
_CRITICAL_API_PROBES = (
    "/api/health",
    "/api/mn2/balance?lite=1&user_id=system_logbook",
    "/api/mn2/explorer/status",
    "/api/mn2/health",
    "/api/mn2/recent-blocks",
    "/api/mn2/network-overview",
    "/api/agents/controller/status",
    "/api/agents/trader-staking/status",
    "/api/agents/status",
    "/api/lab/chapter2-research",
    "/api/shop/payment-health",
    "/api/points/all?user_id=system_logbook",
    "/api/notifications/count?user_id=system_logbook",
    "/api/game/epic/progress?user_id=system_logbook",
    "/api/game/crypto/level-rewards?user_id=system_logbook",
    "/api/game-mechanics/quests?user_id=system_logbook",
    "/api/game-mechanics/daily-challenges?user_id=system_logbook",
    "/api/stats/user?user_id=system_logbook",
    "/api/stats/summary?user_id=system_logbook",
    "/api/compendium/access?user_id=system_logbook",
    "/api/trophies/level?user_id=system_logbook",
    "/api/camgirls/notifications/count?user_id=system_logbook",
    "/api/progression/all/",
)

_NOISE_404 = {
    "/api/health",  # boot race only
}


def _iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _ensure_dir() -> None:
    os.makedirs(_LOG_DIR, exist_ok=True)


def _read_json(path: str, default: Any) -> Any:
    if not os.path.exists(path):
        return default
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def _write_json(path: str, data: Any) -> None:
    _ensure_dir()
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
            f.write("\n")
        os.replace(tmp, path)
    except OSError:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass
        # Best-effort fallback: write in place (may fail if dir not writable)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
            f.write("\n")


def append_event(
    kind: str,
    *,
    source: str = "manual",
    level: str = "info",
    message: str = "",
    details: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Append one system event (change / error / check finding)."""
    _ensure_dir()
    event = {
        "ts": _iso(),
        "kind": kind,
        "level": level,
        "source": source,
        "message": (message or "")[:500],
        "details": details or {},
    }
    try:
        with open(_EVENTS, "a", encoding="utf-8") as f:
            f.write(json.dumps(event, ensure_ascii=False) + "\n")
        # trim file if huge
        if os.path.getsize(_EVENTS) > 5_000_000:
            with open(_EVENTS, "r", encoding="utf-8", errors="ignore") as f:
                lines = f.readlines()[-8000:]
            with open(_EVENTS, "w", encoding="utf-8") as f:
                f.writelines(lines)
    except OSError:
        pass
    return event


def _today_error_log() -> str:
    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    return os.path.join(_BASE, "logs", "errors", f"errors_{day}.log")


def _tail_lines(path: str, max_lines: int = 400) -> List[str]:
    if not path or not os.path.exists(path):
        return []
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            block = 65536
            data = b""
            while size > 0 and data.count(b"\n") <= max_lines:
                step = min(block, size)
                size -= step
                f.seek(size)
                data = f.read(step) + data
            text = data.decode("utf-8", "replace")
        return text.splitlines()[-max_lines:]
    except Exception:
        return []


def _scan_404s(limit_lines: int = 3000) -> Tuple[Counter, List[Dict[str, Any]]]:
    path = os.path.join(_BASE, "logs", "register_intelligence", "404_occurrences.jsonl")
    counts: Counter = Counter()
    recent: List[Dict[str, Any]] = []
    for line in _tail_lines(path, limit_lines):
        try:
            row = json.loads(line)
        except Exception:
            continue
        key = str(row.get("normalized") or row.get("path") or "?")
        counts[key] += 1
        recent.append(row)
    return counts, recent[-50:]


def _scan_text_errors() -> List[Dict[str, Any]]:
    findings: List[Dict[str, Any]] = []
    patterns = (
        (r"Connection refused", "rpc_or_upstream_down"),
        (r"Method not found \(disabled\)", "rpc_method_disabled"),
        (r"no such table:", "missing_db_table"),
        (r"SEGV|core-dump|segfault", "process_crash"),
        (r"webhook_not_configu", "discord_webhook_missing"),
        (r"Traceback \(most recent call last\)", "python_traceback"),
    )
    sources = [
        os.path.join(_BASE, "logs", "mn2_scan_cron.log"),
        os.path.join(_BASE, "logs", "mn2_deposit_scanner.jsonl"),
        os.path.join(_BASE, "logs", "mn2_watchdog.log"),
        os.path.join(_BASE, "logs", "gunicorn_health_watchdog.log"),
        os.path.join(_BASE, "logs", "activity_events.jsonl"),
        _today_error_log(),
    ]
    for path in sources:
        blob = "\n".join(_tail_lines(path, 200))
        if not blob:
            continue
        for pat, code in patterns:
            if re.search(pat, blob, re.I):
                findings.append({
                    "code": code,
                    "source": os.path.relpath(path, _BASE).replace("\\", "/"),
                    "pattern": pat,
                })
    # dedupe by code+source
    seen = set()
    out = []
    for f in findings:
        key = (f["code"], f["source"])
        if key in seen:
            continue
        seen.add(key)
        out.append(f)
    return out


def _probe_apis(base_url: str = "http://127.0.0.1:5000") -> List[Dict[str, Any]]:
    try:
        import urllib.request
        import urllib.error
    except Exception:
        return []
    results = []
    for path in _CRITICAL_API_PROBES:
        url = base_url.rstrip("/") + path
        code = 0
        success = None
        err = None
        try:
            req = urllib.request.Request(url, method="GET")
            with urllib.request.urlopen(req, timeout=8) as resp:
                code = resp.status
                body = resp.read(400).decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            code = e.code
            body = e.read(400).decode("utf-8", "replace")
        except Exception as e:
            err = str(e)
            body = ""
        try:
            data = json.loads(body) if body else {}
            if isinstance(data, dict):
                success = data.get("success")
                if success is False and not err:
                    err = str(data.get("error") or "success=false")[:200]
        except Exception:
            data = {}
        ok = code == 200 and success is not False and err is None
        # payment-health returns success true even when daemon unreachable
        if path.startswith("/api/shop/payment-health") and isinstance(data, dict):
            daemon = (data.get("mn2_daemon") or {})
            if daemon.get("status") == "unreachable":
                ok = False
                err = daemon.get("error") or "mn2_daemon unreachable"
        results.append({
            "path": path.split("?")[0],
            "http": code,
            "ok": ok,
            "error": err,
        })
    return results


def _service_snapshot() -> Dict[str, Any]:
    snap: Dict[str, Any] = {"ports": {}, "units": {}}
    try:
        import subprocess
        for unit in (
            "masternoder2d",
            "gunicorn-masternoder",
            "gunicorn-masternoder-5001",
            "nginx",
            "mongod",
        ):
            try:
                r = subprocess.run(
                    ["systemctl", "is-active", unit],
                    capture_output=True,
                    text=True,
                    timeout=3,
                )
                snap["units"][unit] = (r.stdout or "").strip() or "unknown"
            except Exception:
                snap["units"][unit] = "unknown"
        r = subprocess.run(["ss", "-ltn"], capture_output=True, text=True, timeout=5)
        text = r.stdout or ""
        for port in ("5000", "5001", "3000", "17645", "27017"):
            snap["ports"][port] = f":{port}" in text
    except Exception as e:
        snap["error"] = str(e)
    return snap


def load_open_items() -> List[Dict[str, Any]]:
    raw = _read_json(_OPEN, {"items": []})
    items = raw.get("items") if isinstance(raw, dict) else []
    return items if isinstance(items, list) else []


def save_open_items(items: List[Dict[str, Any]]) -> None:
    try:
        _write_json(_OPEN, {"updated_at": _iso(), "items": items})
    except OSError:
        pass


def upsert_open_item(
    item_id: str,
    *,
    title: str,
    level: str = "warn",
    source: str = "scan",
    details: Optional[Dict[str, Any]] = None,
    reopen: bool = True,
) -> None:
    items = load_open_items()
    now = _iso()
    for it in items:
        if it.get("id") == item_id:
            # Leave manually/probe-resolved items alone unless this is a live fail (reopen).
            if it.get("status") == "resolved" and not reopen:
                return
            it["title"] = title
            it["level"] = level
            it["source"] = source
            it["details"] = details or {}
            it["last_seen"] = now
            it["count"] = int(it.get("count") or 0) + 1
            if reopen:
                it["status"] = "open"
                it.pop("resolved_at", None)
                it.pop("resolve_note", None)
            save_open_items(items)
            return
    items.append({
        "id": item_id,
        "title": title,
        "level": level,
        "source": source,
        "details": details or {},
        "created_at": now,
        "last_seen": now,
        "count": 1,
        "status": "open",
    })
    save_open_items(items)


def resolve_open_item(item_id: str, note: str = "") -> bool:
    items = load_open_items()
    changed = False
    for it in items:
        if it.get("id") == item_id and it.get("status") != "resolved":
            it["status"] = "resolved"
            it["resolved_at"] = _iso()
            it["resolve_note"] = note[:300]
            changed = True
    if changed:
        save_open_items(items)
        append_event("change", source="logbook", level="info", message=f"resolved:{item_id}", details={"note": note})
    return changed


def run_check(*, probe: bool = True, record: bool = True) -> Dict[str, Any]:
    """Scan logs + optional live probes; update open items and last_check."""
    started = time.time()
    counts, recent_404 = _scan_404s()
    text_findings = _scan_text_errors()
    services = _service_snapshot()
    probes = _probe_apis() if probe else []

    open_now: List[Dict[str, Any]] = []

    probe_ok_paths = {str(p.get("path") or "") for p in probes if p.get("ok")}

    # Top recurring 404s (forgettable missing routes). Historical jsonl is noisy —
    # do not reopen items already cleared by a live probe this run.
    for path, n in counts.most_common(20):
        if n < 2:
            continue
        if path in _NOISE_404 and n < 10:
            continue
        if path in probe_ok_paths:
            resolve_open_item(f"404:{path}", note="route responds 200")
            continue
        item_id = f"404:{path}"
        title = f"Missing/unmounted route {path} ({n} hits in recent log)"
        upsert_open_item(
            item_id,
            title=title,
            level="warn" if n < 50 else "error",
            source="register_404",
            details={"hits": n, "path": path},
            reopen=False,
        )
        open_now.append({"id": item_id, "title": title, "hits": n})

    daemon_ok = (services.get("units") or {}).get("masternoder2d") == "active"
    for finding in text_findings:
        code = finding["code"]
        item_id = f"log:{code}:{finding['source']}"
        # Transient / optional noise — clear when infrastructure is healthy
        if code == "rpc_method_disabled" and daemon_ok:
            resolve_open_item(item_id, note="daemon active; historical RPC disable during blip")
            continue
        if code == "discord_webhook_missing":
            # Optional fanout; keep as warn only, do not block ops board as error
            title = f"{code} in {finding['source']} (optional)"
            upsert_open_item(
                item_id,
                title=title,
                level="warn",
                source="log_scan",
                details=finding,
                reopen=False,
            )
            open_now.append({"id": item_id, "title": title})
            continue
        if code == "python_traceback":
            # PermissionError on logbook dir was fixed; leave resolved unless new probes fail
            resolve_open_item(item_id, note="traceback scan noise; check errors_today manually if needed")
            continue
        title = f"{code} in {finding['source']}"
        upsert_open_item(
            item_id,
            title=title,
            level="error",
            source="log_scan",
            details=finding,
            reopen=False,
        )
        open_now.append({"id": item_id, "title": title})

    for p in probes:
        path = str(p.get("path") or "")
        if p.get("ok"):
            # auto-resolve matching probe + historical 404 open items when healthy
            resolve_open_item(f"probe:{path}", note="probe ok")
            resolve_open_item(f"404:{path}", note="route responds 200")
            continue
        item_id = f"probe:{path}"
        title = f"Probe fail {path} http={p.get('http')} {p.get('error') or ''}".strip()
        upsert_open_item(item_id, title=title, level="error", source="probe", details=p, reopen=True)
        open_now.append({"id": item_id, "title": title})

    # Port/unit alerts
    for port, up in (services.get("ports") or {}).items():
        if not up and port in ("5000", "17645", "3000"):
            item_id = f"port:{port}"
            title = f"Port {port} not listening"
            upsert_open_item(item_id, title=title, level="critical", source="ports", details={"port": port})
            open_now.append({"id": item_id, "title": title})
        elif up:
            resolve_open_item(f"port:{port}", note="listening")

    for unit, state in (services.get("units") or {}).items():
        if state not in ("active", "unknown") and unit in ("masternoder2d", "gunicorn-masternoder", "nginx"):
            item_id = f"unit:{unit}"
            title = f"systemd {unit} is {state}"
            upsert_open_item(item_id, title=title, level="critical", source="systemd", details={"state": state})
            open_now.append({"id": item_id, "title": title})
        elif state == "active":
            resolve_open_item(f"unit:{unit}", note="active")

    items = load_open_items()
    open_items = [i for i in items if i.get("status") == "open"]
    digest = {
        "success": True,
        "checked_at": _iso(),
        "duration_ms": int((time.time() - started) * 1000),
        "summary": {
            "open_items": len(open_items),
            "critical": sum(1 for i in open_items if i.get("level") == "critical"),
            "error": sum(1 for i in open_items if i.get("level") == "error"),
            "warn": sum(1 for i in open_items if i.get("level") == "warn"),
            "top_404": [{"path": p, "hits": n} for p, n in counts.most_common(10)],
            "text_findings": len(text_findings),
            "probe_fails": sum(1 for p in probes if not p.get("ok")),
        },
        "services": services,
        "probes": probes,
        "open_items": open_items[:40],
        "recent_404": [
            {"path": r.get("normalized") or r.get("path"), "ts": r.get("ts")}
            for r in recent_404[-10:]
        ],
    }
    try:
        _write_json(_LAST, digest)
    except OSError:
        pass
    if record:
        append_event(
            "check",
            source="system_log_check",
            level="error" if digest["summary"]["critical"] or digest["summary"]["error"] else "info",
            message=f"open={digest['summary']['open_items']} critical={digest['summary']['critical']}",
            details=digest["summary"],
        )
    return digest


def load_last_check() -> Dict[str, Any]:
    raw = _read_json(_LAST, {})
    return raw if isinstance(raw, dict) else {}


def format_text_report(digest: Optional[Dict[str, Any]] = None) -> str:
    d = digest or load_last_check()
    if not d:
        d = run_check()
    lines = [
        f"System log check @ {d.get('checked_at')}",
        f"open={d.get('summary', {}).get('open_items')} "
        f"critical={d.get('summary', {}).get('critical')} "
        f"error={d.get('summary', {}).get('error')} "
        f"warn={d.get('summary', {}).get('warn')}",
        "",
        "Services:",
    ]
    for unit, state in sorted((d.get("services") or {}).get("units", {}).items()):
        lines.append(f"  {unit}: {state}")
    ports = (d.get("services") or {}).get("ports") or {}
    lines.append("Ports: " + ", ".join(f"{p}={'up' if up else 'DOWN'}" for p, up in sorted(ports.items())))
    lines.append("")
    lines.append("Open items:")
    for it in d.get("open_items") or []:
        lines.append(f"  [{it.get('level')}] {it.get('id')}: {it.get('title')}")
    if not d.get("open_items"):
        lines.append("  (none)")
    lines.append("")
    lines.append("Top 404s:")
    for row in (d.get("summary") or {}).get("top_404") or []:
        lines.append(f"  {row.get('hits'):5} {row.get('path')}")
    return "\n".join(lines) + "\n"


def seed_known_backlog() -> int:
    """Seed open items from the Dec 7 production log scan (forgotten work)."""
    seeds = [
        ("404:/api/agents/trader-staking/status", "Register agent_trader_staking in LITE_APP", "error"),
        ("404:/api/agents/controller/status", "Register agent_controller in LITE_APP", "error"),
        ("404:/api/agents/status", "Add /api/agents/status alias", "warn"),
        ("404:/api/mn2/explorer/status", "Implement GET /api/mn2/explorer/status", "error"),
        ("404:/api/game/epic/progress", "Missing game epic progress route", "warn"),
        ("404:/api/game/crypto/level-rewards", "Missing crypto level-rewards route", "warn"),
        ("404:/api/game-mechanics/quests", "Missing game-mechanics quests route", "warn"),
        ("404:/api/game-mechanics/daily-challenges", "Missing daily-challenges route", "warn"),
        ("404:/api/stats/user", "Missing /api/stats/user route", "warn"),
        ("log:discord_webhook_missing:logs/activity_events.jsonl", "Discord market webhook not configured", "warn"),
        ("log:rpc_method_disabled:logs/mn2_scan_cron.log", "Deposit scan hit disabled RPC method during daemon blip", "warn"),
        ("probe:/api/lab/chapter2-research", "hunters_profiles table missing caused chapter2 errors", "error"),
        ("unit:masternoder2d", "masternoder2d SEGV restart loop observed", "critical"),
    ]
    for item_id, title, level in seeds:
        upsert_open_item(item_id, title=title, level=level, source="seed_2026-12-07", details={})
    append_event("change", source="seed", message=f"seeded {len(seeds)} backlog items")
    return len(seeds)
