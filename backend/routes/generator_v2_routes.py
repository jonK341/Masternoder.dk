"""
Generator v2 HTTP API (registered on generator_bp, see generator_routes.register_generator_routes).

  GET  /api/generator/v2/config            public: modes, presets, readiness, pricing, who am I
  POST /api/generator/v2/estimate          public: cost + ETA for the given parameters
  POST /api/generator/v2/jobs              session: start a job (credits / MN2 / limits enforced)
  GET  /api/generator/v2/jobs              session: my jobs
  GET  /api/generator/v2/jobs/<id>         session: one of my jobs (404 for anyone else's)
  POST /api/generator/v2/jobs/<id>/diagnose  session: troubleshoot one of my jobs

Identity is the signed-in session user only; a body or query user_id naming someone else is a 403.
"""
from __future__ import annotations

from flask import jsonify, request

from backend.services.points_api_auth import session_uid


def _json():
    return request.get_json(silent=True) or {}


def _session_or_401(data=None):
    """(user_id, error_response). error_response is None when signed in and the claim matches."""
    uid = session_uid()
    if not uid:
        return "", (jsonify({"success": False, "error": "Sign in first.", "code": "SESSION_REQUIRED"}), 401)
    claimed = str((data or {}).get("user_id") or request.args.get("user_id") or "").strip()
    if claimed and claimed.lower() != "default_user" and claimed != uid:
        return uid, (jsonify({"success": False, "error": "user_id does not match the signed-in account.",
                              "code": "USER_MISMATCH"}), 403)
    return uid, None


def v2_config():
    from backend.services import generator_v2_service as svc

    try:
        from backend.services.video_generator_service import CREATIVE_TWISTS, STYLE_PRESETS, THEME_TONES
    except Exception:
        STYLE_PRESETS, THEME_TONES, CREATIVE_TWISTS = [], [], []
    pricing = {}
    try:
        from backend.services.generator_mn2_service import get_public_pricing

        pricing = get_public_pricing()
    except Exception:
        pass
    uid = session_uid()
    return jsonify({
        "success": True,
        "version": 2,
        "signed_in": bool(uid),
        "user_id": uid or None,
        "modes": list(svc.MODES),
        "qualities": list(svc.QUALITIES),
        "style_presets": STYLE_PRESETS,
        "theme_tones": THEME_TONES,
        "creative_twists": CREATIVE_TWISTS,
        "limits": {
            "max_active_jobs": svc.MAX_ACTIVE_JOBS_PER_USER,
            "max_creates_per_window": svc.MAX_CREATES_PER_WINDOW,
            "window_sec": svc.CREATE_WINDOW_SEC,
        },
        "readiness": svc.readiness(),
        "pricing": pricing,
    }), 200


def v2_estimate():
    from backend.services import generator_v2_service as svc

    data = _json()
    params, errors = svc.normalize_params(data)
    if errors:
        return jsonify({"success": False, "code": "INVALID_INPUT", "error": "; ".join(errors), "errors": errors}), 400
    est = svc.estimate(params, session_uid())
    est["success"] = True
    return jsonify(est), 200


def v2_create():
    from backend.services import generator_v2_service as svc

    data = _json()
    uid, err = _session_or_401(data)
    if err:
        return err
    try:
        payload, status = svc.create_job(uid, data)
    except Exception as exc:  # never leak a traceback to the page
        return jsonify({"success": False, "code": "INTERNAL", "error": f"Generator error: {exc}"}), 500
    return jsonify(payload), status


def v2_jobs():
    from backend.services import generator_v2_service as svc

    uid, err = _session_or_401()
    if err:
        return err
    try:
        limit = int(request.args.get("limit", 20))
    except (TypeError, ValueError):
        limit = 20
    jobs = svc.my_jobs(uid, limit)
    return jsonify({"success": True, "jobs": jobs, "count": len(jobs)}), 200


def v2_job(job_id):
    from backend.services import generator_v2_service as svc

    uid, err = _session_or_401()
    if err:
        return err
    payload, status = svc.job_view(job_id, uid)
    return jsonify(payload), status


def v2_diagnose(job_id):
    from backend.services import generator_v2_service as svc

    data = _json()
    uid, err = _session_or_401(data)
    if err:
        return err
    payload, status = svc.diagnose(job_id, uid, str(data.get("notes") or "")[:500])
    return jsonify(payload), status


def register_v2_routes(bp):
    """Attach the v2 rules to a blueprint (called once from generator_routes)."""
    rules = (
        ("/api/generator/v2/config", "generator_v2_config", v2_config, ["GET"]),
        ("/api/generator/v2/estimate", "generator_v2_estimate", v2_estimate, ["POST"]),
        ("/api/generator/v2/jobs", "generator_v2_create", v2_create, ["POST"]),
        ("/api/generator/v2/jobs", "generator_v2_jobs", v2_jobs, ["GET"]),
        ("/api/generator/v2/jobs/<job_id>", "generator_v2_job", v2_job, ["GET"]),
        ("/api/generator/v2/jobs/<job_id>/diagnose", "generator_v2_diagnose", v2_diagnose, ["POST"]),
    )
    for rule, endpoint, view, methods in rules:
        bp.add_url_rule(rule, endpoint=endpoint, view_func=view, methods=methods)
