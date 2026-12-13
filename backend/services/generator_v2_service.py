"""
Generator v2 service: the signed-in, cost-aware, observable generator behind /generator.

Ported from the Ops/debugger "Video pipeline & editing" panel (jobs, progress, estimate, troubleshoot)
and built on the existing pipeline (generator_shared, video_generator_service, encoder v2 tuning).

- Auth: every spending call runs as the *session* user (never a body user_id).
- Costs: generation credits are reserved/settled through generator_entitlement_service
  (unified points spend_points); MN2 tiers go through generator_mn2_service.
- Limits: per-user active-job cap and a rolling create window, shared by all workers via a
  small JSONL index (also the source of "my jobs" when the SQL migration has not been run).
"""
from __future__ import annotations

import json
import os
import re
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

_BASE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

MODES = ("documentary", "clip", "magic")
QUALITIES = ("auto", "fast", "high", "premium", "ultra")
ACTIVE_STATUSES = ("pending", "processing", "queued")
TERMINAL_OK = ("completed",)
TERMINAL_BAD = ("failed", "error")

MAX_ACTIVE_JOBS_PER_USER = int(os.environ.get("GENERATOR_V2_MAX_ACTIVE", "2") or 2)
MAX_CREATES_PER_WINDOW = int(os.environ.get("GENERATOR_V2_MAX_CREATES", "8") or 8)
CREATE_WINDOW_SEC = int(os.environ.get("GENERATOR_V2_WINDOW_SEC", "600") or 600)


def _index_path() -> str:
    return os.environ.get("GENERATOR_V2_INDEX") or os.path.join(_BASE, "data", "generator_v2_jobs.jsonl")


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


# ---------------------------------------------------------------------------
# Readiness / ideas
# ---------------------------------------------------------------------------

def readiness() -> Dict[str, Any]:
    """Pipeline readiness. No LLM key is a *degraded* mode (template scenes), not a blocker."""
    detail: Dict[str, Any] = {}
    problems: List[str] = []
    warnings: List[str] = []
    disk_ok = True
    llm_ok = False
    ffmpeg_ok = True
    providers: List[str] = []
    try:
        from backend.services.video_generator_service import _check_generation_services

        _ok, _msg, detail = _check_generation_services()
        disk_ok = bool((detail.get("disk") or {}).get("ok", True))
        llm_ok = bool((detail.get("llm") or {}).get("ok"))
        ffmpeg_ok = bool((detail.get("ffmpeg") or {}).get("ok", True))
        if not disk_ok:
            problems.append((detail.get("disk") or {}).get("error") or "Not enough disk space for encoding")
    except Exception as exc:  # pipeline module missing/broken
        problems.append(f"Video pipeline unavailable: {exc}")
        disk_ok = False
    try:
        from backend.services.llm_service import configured_providers

        providers = list(configured_providers())[:20]
    except Exception:
        providers = []
    if not llm_ok:
        warnings.append("AI planning is not configured, so videos use built-in template scenes.")
    if not ffmpeg_ok:
        warnings.append("ffmpeg was not found on PATH; the bundled encoder will be used if available.")
    return {
        "can_generate": disk_ok and not problems,
        "degraded": not llm_ok,
        "llm_ok": llm_ok,
        "disk_ok": disk_ok,
        "ffmpeg_ok": ffmpeg_ok,
        "providers": providers,
        "problems": problems,
        "warnings": warnings,
    }


_IDEA_TEMPLATES = (
    "The hidden story behind {t}: a 60-second documentary",
    "{t} explained in five surprising facts",
    "A day in the life of {t}",
    "How {t} changed the world, told as a mini-series pilot",
    "{t}: myths versus reality",
    "The future of {t} in 2036 - a cinematic look ahead",
    "What nobody tells you about {t}",
    "{t} from above: a visual journey",
    "The people who built {t}",
    "Ten minutes to understand {t}",
)


def template_ideas(topic: str, count: int = 5) -> List[str]:
    topic = re.sub(r"\s+", " ", str(topic or "").strip())[:80] or "your topic"
    count = max(1, min(10, int(count or 5)))
    return [t.format(t=topic) for t in _IDEA_TEMPLATES[:count]]


# ---------------------------------------------------------------------------
# Parameters + estimate
# ---------------------------------------------------------------------------

def _clean(value: Any, limit: int) -> str:
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", str(value or ""))
    return text.strip()[:limit]


def normalize_params(data: Dict[str, Any]) -> Tuple[Dict[str, Any], List[str]]:
    """Validate and clamp client input. Returns (params, errors)."""
    data = data if isinstance(data, dict) else {}
    errors: List[str] = []
    mode = _clean(data.get("mode") or "documentary", 20).lower()
    if mode not in MODES:
        errors.append("mode must be one of: " + ", ".join(MODES))
        mode = "documentary"
    title = _clean(data.get("title"), 200)
    prompt = _clean(data.get("prompt") or data.get("description"), 5000)
    if mode != "magic" and not (title or prompt):
        errors.append("Title or description is required")
    try:
        duration = int(data.get("duration") or (60 if mode != "documentary" else 120))
    except (TypeError, ValueError):
        errors.append("duration must be a number of seconds")
        duration = 60
    lo, hi = (30, 120) if mode == "magic" else (10, 300)
    duration = max(lo, min(hi, duration))
    quality = _clean(data.get("quality") or data.get("quality_mode") or "auto", 20).lower()
    if quality not in QUALITIES:
        errors.append("quality must be one of: " + ", ".join(QUALITIES))
        quality = "auto"
    try:
        clip_count = max(1, min(8, int(data.get("clip_count") or 3)))
    except (TypeError, ValueError):
        clip_count = 3
    try:
        from backend.services.video_generator_service import STYLE_PRESETS, THEME_TONES
    except Exception:
        STYLE_PRESETS, THEME_TONES = [], []
    style = _clean(data.get("style_preset") or data.get("style"), 40).lower()
    tone = _clean(data.get("theme_tone") or data.get("tone"), 40).lower()
    if style and STYLE_PRESETS and style not in STYLE_PRESETS:
        errors.append("unknown style_preset")
        style = ""
    if tone and THEME_TONES and tone not in THEME_TONES:
        errors.append("unknown theme_tone")
        tone = ""
    params = {
        "mode": mode,
        "title": title or prompt[:100],
        "prompt": prompt or title,
        "duration": duration,
        "short_clip": mode == "clip" or bool(data.get("short_clip")) or duration < 90,
        "quality": quality,
        "clip_count": clip_count,
        "style_preset": style or None,
        "theme_tone": tone or None,
        "creative_twist": _clean(data.get("creative_twist"), 200) or None,
        "theme": _clean(data.get("theme"), 50) or None,
        "content_category": (_clean(data.get("content_category"), 40) or "general").lower(),
        "audio_enabled": bool(data.get("audio_enabled", True)),
        "narration_enabled": bool(data.get("narration_enabled", False)),
        "use_context": bool(data.get("use_context", True)),
        "pay_with_mn2": bool(data.get("pay_with_mn2", False)),
        "mn2_tier": _clean(data.get("mn2_tier"), 12).lower() or None,
    }
    return params, errors


def _tier_for(params: Dict[str, Any]) -> str:
    from backend.services.generator_mn2_service import _tier_from_config

    body = {"pay_with_mn2": params.get("pay_with_mn2"), "mn2_tier": params.get("mn2_tier")}
    return _tier_from_config({"quality_mode": params.get("quality")}, body)


def estimate(params: Dict[str, Any], user_id: str = "") -> Dict[str, Any]:
    """What this job would cost and roughly how long it takes. Pure read, no side effects."""
    from backend.services.generator_entitlement_service import _estimate_credits, _user_generation_credits
    from backend.services.generator_mn2_service import quote_generation

    tier = _tier_for(params)
    duration = int(params["duration"])
    short = bool(params["short_clip"])
    credits = _estimate_credits(duration, short)
    if params["mode"] == "clip":
        credits = round(credits * max(1, int(params.get("clip_count") or 1)) * 0.5, 2)
    quote = quote_generation(duration=duration, short_clip=short, tier=tier)
    # Rough wall-clock estimate: encoding is ~0.8s per output second, plus planning overhead.
    eta = int(20 + duration * (0.8 if tier == "standard" else 1.2))
    if params["mode"] == "clip":
        eta = int(20 + 25 * max(1, int(params.get("clip_count") or 1)))
    ready = readiness()
    available = None
    if user_id:
        try:
            available = round(float(_user_generation_credits(user_id)), 2)
            if available >= 999999.0:
                available = None  # unmetered / not set up
        except Exception:
            available = None
    return {
        "mode": params["mode"],
        "duration": duration,
        "tier": tier,
        "credits_required": credits,
        "credits_available": available,
        "mn2_price": quote.get("price_mn2", 0),
        "mn2_earn_on_finish": quote.get("earn_on_finish_mn2", 0),
        "eta_seconds": eta,
        "degraded": ready["degraded"],
        "can_generate": ready["can_generate"],
        "problems": ready["problems"],
        "warnings": ready["warnings"],
    }


# ---------------------------------------------------------------------------
# Job index (cross-worker, append-only)
# ---------------------------------------------------------------------------

def _read_index() -> List[Dict[str, Any]]:
    path = _index_path()
    rows: List[Dict[str, Any]] = []
    if not os.path.isfile(path):
        return rows
    try:
        with open(path, "r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except Exception:
                    continue
                if isinstance(row, dict) and row.get("job_id"):
                    rows.append(row)
    except Exception:
        return rows
    return rows


def record_job(row: Dict[str, Any]) -> None:
    path = _index_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    line = json.dumps(row, separators=(",", ":")) + "\n"
    # O_APPEND writes of one short line are atomic enough across gunicorn workers.
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
    try:
        os.write(fd, line.encode("utf-8"))
    finally:
        os.close(fd)


def user_jobs(user_id: str, limit: int = 20) -> List[Dict[str, Any]]:
    rows = [r for r in _read_index() if r.get("user_id") == user_id]
    rows.sort(key=lambda r: r.get("created_at") or "", reverse=True)
    return rows[: max(1, min(100, limit))]


def job_owner(job_id: str) -> Optional[str]:
    for row in reversed(_read_index()):
        if row.get("job_id") == job_id:
            return row.get("user_id")
    return None


def _job_row(job_id: str) -> Optional[Dict[str, Any]]:
    for row in reversed(_read_index()):
        if row.get("job_id") == job_id:
            return row
    return None


def _status_of(job_id: str) -> str:
    try:
        from backend.routes.generator_shared import get_video_job

        job = get_video_job(job_id) or {}
        return str(job.get("status") or "").strip().lower()
    except Exception:
        return ""


def check_limits(user_id: str) -> Optional[Dict[str, Any]]:
    """None when the user may start another job, else an error payload (HTTP 429)."""
    rows = user_jobs(user_id, limit=100)
    cutoff = time.time() - CREATE_WINDOW_SEC
    recent = [r for r in rows if float(r.get("created_ts") or 0) >= cutoff]
    if len(recent) >= MAX_CREATES_PER_WINDOW:
        return {
            "success": False,
            "code": "RATE_LIMITED",
            "error": f"Too many generations. Try again in a few minutes (limit {MAX_CREATES_PER_WINDOW} per {CREATE_WINDOW_SEC // 60} min).",
            "retry_after_sec": CREATE_WINDOW_SEC,
        }
    active = [r for r in recent if _status_of(r["job_id"]) in ACTIVE_STATUSES]
    if len(active) >= MAX_ACTIVE_JOBS_PER_USER:
        return {
            "success": False,
            "code": "TOO_MANY_ACTIVE",
            "error": f"You already have {len(active)} jobs running. Wait for one to finish first.",
            "active_job_ids": [r["job_id"] for r in active],
            "retry_after_sec": 30,
        }
    return None


# ---------------------------------------------------------------------------
# Create
# ---------------------------------------------------------------------------

def _release(reservation_id: Optional[str]) -> None:
    if not reservation_id:
        return
    try:
        from backend.services.generator_entitlement_service import settle

        settle(reservation_id, abort=True)
    except Exception:
        pass


def create_job(user_id: str, data: Dict[str, Any]) -> Tuple[Dict[str, Any], int]:
    """Validate, check limits, reserve credits, charge MN2 tiers, start the job."""
    from backend.routes import generator_shared as gs

    params, errors = normalize_params(data)
    if errors:
        return {"success": False, "code": "INVALID_INPUT", "error": "; ".join(errors), "errors": errors}, 400
    ready = readiness()
    if not ready["can_generate"]:
        return {"success": False, "code": "GENERATOR_UNAVAILABLE",
                "error": "; ".join(ready["problems"]) or "Generator is unavailable",
                "problems": ready["problems"]}, 503
    limit_err = check_limits(user_id)
    if limit_err:
        return limit_err, 429

    est = estimate(params, user_id)
    job_id = str(uuid.uuid4())
    reservation_id = None
    try:
        from backend.services.generator_entitlement_service import check_and_reserve

        ent = check_and_reserve(user_id, params["duration"], params["short_clip"])
        if not ent.get("success"):
            return {"success": False, **ent}, 402
        reservation_id = ent.get("reservation_id")
    except ImportError:
        ent = {}

    quality_mode = params["quality"] if params["quality"] in ("fast", "high", "premium", "ultra") else "auto"
    config: Dict[str, Any] = {
        "prompt": params["prompt"],
        "title": params["title"],
        "description": params["prompt"],
        "user_id": user_id,
        "duration": params["duration"],
        "short_clip": params["short_clip"],
        "resolution": "1280x768",
        "use_context": params["use_context"],
        "include_points_in_clip": True,
        "template": "default",
        "content_category": params["content_category"],
        "style_preset": params["style_preset"],
        "theme_tone": params["theme_tone"],
        "creative_twist": params["creative_twist"],
        "quality_mode": quality_mode,
        "audio_enabled": params["audio_enabled"],
        "narration_enabled": params["narration_enabled"],
        "generator_version": 2,
        "generator_mode": params["mode"],
    }
    if params["theme"]:
        config["theme"] = params["theme"]
    if reservation_id:
        config["entitlement_reservation_id"] = reservation_id
    if params["mode"] == "magic":
        config["magic"] = True

    try:
        from backend.services.generator_mn2_service import charge_if_requested

        body = {"pay_with_mn2": params["pay_with_mn2"], "mn2_tier": params["mn2_tier"], "quality_mode": quality_mode}
        mn2_res = charge_if_requested(user_id, job_id, config, body)
        if not mn2_res.get("success"):
            _release(reservation_id)
            return {"success": False, **mn2_res}, 402
    except ImportError:
        pass

    is_clip = params["mode"] == "clip"
    job_type = "ai_clips" if is_clip else "documentary"
    try:
        gs.ensure_video_job(job_id, "processing")
        job = gs.get_video_job(job_id) or {"id": job_id}
        job.update({"type": job_type, "config": config, "status": "processing", "progress": 0,
                    "user_id": user_id, "message": "Starting...",
                    "updated_at": datetime.utcnow().isoformat()})
        if is_clip:
            config["clip_count"] = params["clip_count"]
            job["prompt"] = params["prompt"]
        gs.set_video_job(job_id, job)
        record_job({
            "job_id": job_id, "user_id": user_id, "mode": params["mode"], "title": params["title"][:120],
            "duration": params["duration"], "tier": est["tier"], "reservation_id": reservation_id,
            "created_at": _now_iso(), "created_ts": time.time(),
        })
        if is_clip:
            gs.start_ai_clips_generation(job_id, config)
            queue_meta: Dict[str, Any] = {"queued": False}
        else:
            try:
                from backend.services.video_generator_service import _write_status_sidecar

                _write_status_sidecar(doc_id=job_id, status="processing", message="Starting...", progress=0,
                                      title=config.get("title"), prompt=config.get("prompt"))
            except Exception:
                pass
            try:
                from backend.services.video_job_queue import enqueue

                q = enqueue(job_id, config, runner=gs.start_video_generation)
                queue_meta = {"queued": q.get("queued"), "position": q.get("position")}
            except ImportError:
                gs.start_video_generation(job_id, config)
                queue_meta = {"queued": False}
    except Exception as exc:
        _release(reservation_id)
        try:
            from backend.services.generator_mn2_service import refund_on_failure

            refund_on_failure(job_id, reason="start_failed")
        except Exception:
            pass
        return {"success": False, "code": "START_FAILED", "error": f"Could not start the job: {exc}"}, 500

    return {
        "success": True,
        "job_id": job_id,
        "documentary_id": job_id,
        "mode": params["mode"],
        "status": "processing",
        "estimate": est,
        "degraded": est["degraded"],
        "reservation_id": reservation_id,
        **queue_meta,
    }, 202


# ---------------------------------------------------------------------------
# Status / diagnostics
# ---------------------------------------------------------------------------

def _settle_if_terminal(row: Optional[Dict[str, Any]], status: str) -> None:
    rid = (row or {}).get("reservation_id")
    if not rid:
        return
    try:
        from backend.services.generator_entitlement_service import settle

        if status in TERMINAL_OK:
            settle(rid, abort=False)
        elif status in TERMINAL_BAD:
            settle(rid, abort=True)
    except Exception:
        pass


def job_view(job_id: str, user_id: str) -> Tuple[Dict[str, Any], int]:
    """Owner-scoped status of one job. 404 for unknown ids and for other users' jobs."""
    row = _job_row(job_id)
    if row is None or row.get("user_id") != user_id:
        return {"success": False, "code": "NOT_FOUND", "error": "Job not found"}, 404
    from backend.routes import generator_shared as gs

    job = gs.get_video_job(job_id) or {}
    sidecar = gs.get_video_status_sidecar(job_id) or {}
    status = str(job.get("status") or sidecar.get("status") or "processing").strip().lower()
    if status in ("error",):
        status = "failed"
    path = gs.get_video_file_path(job_id)
    if status in ACTIVE_STATUSES and path:
        try:
            if os.path.getsize(path) >= 1024 and row.get("mode") != "clip":
                status = "completed"
        except Exception:
            pass
    _settle_if_terminal(row, status)
    progress = int(job.get("progress") or sidecar.get("progress") or 0)
    if status == "completed":
        progress = 100
    clips = job.get("clips") or []
    video_url = job.get("video_url") or (f"/api/documentary/video/{job_id}" if status == "completed" and row.get("mode") != "clip" else None)
    # Stale detection: an "active" job with no sidecar update for a long time is stuck.
    stuck = False
    try:
        ts = gs._parse_job_timestamp(sidecar.get("updated_at") or job.get("updated_at"))
        if status in ACTIVE_STATUSES and ts and time.time() - ts > max(600, int(row.get("duration") or 60) * 6):
            stuck = True
    except Exception:
        pass
    view = {
        "success": True,
        "job_id": job_id,
        "mode": row.get("mode"),
        "title": row.get("title"),
        "status": status,
        "progress": progress,
        "stage": sidecar.get("stage") or job.get("encode_stage"),
        "message": sidecar.get("message") or job.get("message") or "",
        "error": (sidecar.get("error_message") or job.get("error_message") or "") if status in TERMINAL_BAD else "",
        "video_url": video_url,
        "clips": clips if isinstance(clips, list) else [],
        "degraded": sidecar.get("degraded") or (job.get("config") or {}).get("_degraded"),
        "points_earned": job.get("points_earned"),
        "stuck": stuck,
        "created_at": row.get("created_at"),
        "updated_at": sidecar.get("updated_at") or job.get("updated_at"),
    }
    return view, 200


def my_jobs(user_id: str, limit: int = 20) -> List[Dict[str, Any]]:
    out = []
    for row in user_jobs(user_id, limit):
        view, code = job_view(row["job_id"], user_id)
        if code == 200:
            out.append({k: view.get(k) for k in ("job_id", "mode", "title", "status", "progress", "video_url",
                                                 "created_at", "degraded", "error", "stuck")})
    return out


_ERROR_HINTS = (
    ("disk", "The server is low on disk space. Try again later or pick a shorter duration."),
    ("no ai provider", "No AI provider key is configured. Videos still render with template scenes."),
    ("timeout", "The render timed out. Retry with a shorter duration or the 'fast' quality."),
    ("ffmpeg", "The encoder is missing or crashed. Retry with 'fast' quality."),
    ("memory", "The render ran out of memory. Retry with a shorter duration."),
    ("insufficient", "Not enough generation credits. Buy coins in the shop or use the standard tier."),
)


def diagnose(job_id: str, user_id: str, notes: str = "") -> Tuple[Dict[str, Any], int]:
    """Rule-based troubleshooting for one of the caller's jobs (the debugger's pipeline panel)."""
    view, code = job_view(job_id, user_id)
    if code != 200:
        return view, code
    ready = readiness()
    findings: List[Dict[str, str]] = []
    err = f"{view.get('error') or ''} {view.get('message') or ''} {notes or ''}".lower()
    for needle, fix in _ERROR_HINTS:
        if needle in err:
            findings.append({"issue": needle, "fix": fix, "severity": "medium"})
    for problem in ready["problems"]:
        findings.append({"issue": problem, "fix": "The generator is blocked until this is resolved.", "severity": "high"})
    if view["status"] in TERMINAL_BAD:
        findings.append({"issue": "Job failed", "fix": "Start a new job; failed jobs are refunded automatically.", "severity": "low"})
    if view.get("stuck"):
        findings.append({"issue": "No progress for a long time", "fix": "Start a new job; this one will be refunded when it fails.", "severity": "medium"})
    if view.get("degraded"):
        findings.append({"issue": "AI planning unavailable", "fix": "Rendered with template scenes. Output is plainer but valid.", "severity": "low"})
    if not findings:
        findings.append({"issue": "No problems found", "fix": "Job looks healthy.", "severity": "low"})
    return {"success": True, "job": view, "readiness": ready, "findings": findings,
            "can_continue": view["status"] not in TERMINAL_BAD and not view.get("stuck")}, 200
