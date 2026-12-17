#!/usr/bin/env python3
"""Post-deploy smoke checks for camgirls catalog, agents, and page route."""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

WEB = "/var/www/html"


def _default_base() -> str:
    explicit = (os.environ.get("POST_DEPLOY_BASE_URL") or "").strip().rstrip("/")
    if explicit:
        return explicit
    # On the server, hit uWSGI directly — avoids slow/hanging public HTTPS from localhost.
    if os.path.isdir(WEB) and os.path.abspath(ROOT).startswith(WEB):
        return "http://127.0.0.1:5000"
    return "https://masternoder.dk"


def _ops_secret_prefix(web: str = WEB) -> str:
    return (
        f"source {web}/cron/mn2_read_ops_secret.sh 2>/dev/null; "
        "SECRET=$(mn2_read_ops_secret 2>/dev/null || true)"
    )


def _fetch(url: str, *, timeout: int | None = None) -> tuple[int, str]:
    if timeout is None:
        timeout = 25 if "127.0.0.1" in url or "localhost" in url else 60
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "camgirls-post-deploy-verify/1.0", "Connection": "close"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", errors="replace")
    except Exception as exc:
        return 0, str(exc)


def _json_success(body: str) -> bool:
    try:
        data = json.loads(body)
        return bool(data.get("success"))
    except json.JSONDecodeError:
        return False


def _curl_json_ok(body: str) -> bool:
    line = body.split("HTTP:")[0].strip()
    return _json_success(line)


def _performer_count_minimum() -> int:
    try:
        return max(5, int(os.environ.get("CAMGIRLS_MIN_PERFORMERS", "15")))
    except (TypeError, ValueError):
        return 15


def _milestone_minimum(milestone: int | None) -> int | None:
    """Map roster milestone (50 / 100 / 250) to minimum performer count."""
    if milestone is None:
        return None
    table = {50: 50, 100: 100, 250: 250}
    if milestone not in table:
        raise ValueError(f"unsupported milestone {milestone}; use 50, 100, or 250")
    return table[milestone]


def _status_roster_ok(body: str, minimum: int) -> bool:
    line = body.split("HTTP:")[0].strip() if "HTTP:" in body else body.strip()
    try:
        data = json.loads(line)
    except json.JSONDecodeError:
        return False
    if not data.get("success"):
        return False
    scale = data.get("roster_scale") if isinstance(data.get("roster_scale"), dict) else {}
    current = int(data.get("performers_count") or scale.get("current") or 0)
    return current >= minimum


def _spotcheck_wave2_media(body: str, *, sample_id: str = "performer_wave2_studio_host_a") -> bool:
    line = body.split("HTTP:")[0].strip() if "HTTP:" in body else body.strip()
    try:
        data = json.loads(line)
        performers = data.get("performers") if isinstance(data.get("performers"), list) else []
    except json.JSONDecodeError:
        return False
    for row in performers:
        if str(row.get("id") or "") == sample_id:
            avatar = str(row.get("avatar_url") or "")
            return avatar.endswith((".svg", ".webp", ".png", ".jpg"))
    return False


def _performer_count_ok(body: str, minimum: int | None = None) -> bool:
    if minimum is None:
        minimum = _performer_count_minimum()
    line = body.split("HTTP:")[0].strip() if "HTTP:" in body else body.strip()
    try:
        data = json.loads(line)
        return int(data.get("count") or 0) >= minimum
    except (json.JSONDecodeError, TypeError, ValueError):
        return False


def _check_json(label: str, url: str, *, expect_keys: list[str]) -> bool:
    status, body = _fetch(url)
    ok = True
    print(f"\n=== {label} ===")
    print(f"GET {url}")
    print(f"HTTP {status}")
    if status != 200:
        print(body[:500])
        return False
    try:
        data = json.loads(body)
    except json.JSONDecodeError:
        print("Invalid JSON")
        return False
    for key in expect_keys:
        if key not in data:
            print(f"Missing key: {key}")
            ok = False
    if data.get("success") is False:
        print(f"success=false error={data.get('error')}")
        ok = False
    print(json.dumps({k: data.get(k) for k in expect_keys if k in data}, indent=2)[:800])
    return ok


def verify_public(base: str, *, milestone: int | None = None) -> int:
    base = base.rstrip("/")
    min_count = _milestone_minimum(milestone) or _performer_count_minimum()
    checks = [
        ("performers", f"{base}/api/camgirls/performers?user_id=post_deploy_verify", ["success", "performers"]),
        ("agents", f"{base}/api/camgirls/agents", ["success", "agents"]),
        ("agent-tools", f"{base}/api/camgirls/agent-tools", ["success", "tools"]),
    ]
    page_status, page_body = _fetch(f"{base}/camgirls/")
    print("\n=== page /camgirls/ ===")
    print(f"GET {base}/camgirls/")
    print(f"HTTP {page_status}")
    page_ok = page_status == 200 and "Camgirls" in page_body

    status_status, status_body = _fetch(f"{base}/api/camgirls/status")
    roster_ok = False
    print("\n=== roster scale /status ===")
    print(f"GET {base}/api/camgirls/status")
    print(f"HTTP {status_status}")
    if status_status == 200:
        try:
            st = json.loads(status_body)
            scale = st.get("roster_scale") if isinstance(st.get("roster_scale"), dict) else {}
            current = int(st.get("performers_count") or scale.get("current") or 0)
            target = int(scale.get("target") or 250)
            print(json.dumps({"performers_count": current, "roster_scale": scale}, indent=2)[:600])
            roster_ok = current >= min_count
        except json.JSONDecodeError:
            print(status_body[:400])
    else:
        print(status_body[:400])

    results = [page_ok, roster_ok]
    for label, url, keys in checks:
        results.append(_check_json(label, url, expect_keys=keys))

    passed = sum(results)
    total = len(results)
    print(f"\nResult: {passed}/{total} checks passed")
    return 0 if passed == total else 1


def verify_remote(*, force_prompt: bool = False, milestone: int | None = None) -> int:
    try:
        import paramiko
    except ImportError:
        print("paramiko required for --remote", file=sys.stderr)
        return 1

    try:
        import dotenv

        dotenv.load_dotenv(os.path.join(ROOT, ".env"))
    except Exception:
        pass

    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    from deploy_ssh_env import connect_deploy_ssh

    if force_prompt:
        os.environ.pop("DEPLOY_PASS", None)
        os.environ["_DEPLOY_ASK_PASS"] = "1"
    ssh, auth_method, _pw = connect_deploy_ssh()
    print(f"[verify] SSH via {auth_method}")

    secret = _ops_secret_prefix()

    def sh(cmd: str, timeout: int = 90) -> tuple[int, str]:
        _, stdout, stderr = ssh.exec_command(cmd, timeout=timeout)
        code = stdout.channel.recv_exit_status()
        text = (stdout.read() + stderr.read()).decode(errors="replace").strip()
        return code, text

    min_count = _milestone_minimum(milestone) or _performer_count_minimum()

    # HTTP-only checks — uwsgi already proves routes; no Flask import on system python3.
    checks: list[tuple[str, str, object]] = [
        (
            "local performers",
            "curl -s -w '\\nHTTP:%{http_code}' 'http://127.0.0.1:5000/api/camgirls/performers?user_id=verify'",
            lambda body: _curl_json_ok(body),
        ),
        (
            "local agents",
            "curl -s -w '\\nHTTP:%{http_code}' http://127.0.0.1:5000/api/camgirls/agents",
            lambda body: _curl_json_ok(body),
        ),
        (
            "local page",
            "curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:5000/camgirls/",
            lambda body: body.strip() == "200",
        ),
        (
            "agent-tools route",
            "curl -s http://127.0.0.1:5000/api/camgirls/agent-tools",
            _json_success,
        ),
        (
            "chat route",
            "curl -s -o /dev/null -w '%{http_code}' -X POST "
            "http://127.0.0.1:5000/api/camgirls/chat -H 'Content-Type: application/json' -d '{}'",
            lambda body: body.strip() in ("400", "403", "200"),
        ),
        (
            "blueprint registered",
            f"grep -q camgirls {WEB}/backend/register_blueprints.py && echo registered",
            lambda body: "registered" in body,
        ),
        (
            "payout addresses",
            f"{secret}; curl -s -H \"X-Ops-Secret: $SECRET\" "
            "http://127.0.0.1:5000/api/camgirls/ops/payout-addresses",
            _json_success,
        ),
        (
            "payout provision",
            f"{secret}; curl -s -X POST -H \"X-Ops-Secret: $SECRET\" "
            "http://127.0.0.1:5000/api/camgirls/ops/payout-addresses",
            _json_success,
        ),
        (
            "studio catalog",
            "curl -s http://127.0.0.1:5000/api/camgirls/studio/catalog",
            lambda body: _json_success(body) and '"gifts"' in body,
        ),
        (
            "platform status",
            "curl -s http://127.0.0.1:5000/api/camgirls/status",
            lambda body: _json_success(body) and '"catalog_source"' in body,
        ),
        (
            "performer landing",
            "curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:5000/camgirls/p/performer_nova/",
            lambda body: body.strip() == "200",
        ),
        (
            "livekit status",
            "curl -s http://127.0.0.1:5000/api/camgirls/livekit/status",
            lambda body: _json_success(body) and '"mode"' in body and '"live"' in body,
        ),
        (
            "livekit token gate",
            "curl -s -w '\\nHTTP:%{http_code}' -X POST "
            "http://127.0.0.1:5000/api/camgirls/livekit/token "
            "-H 'Content-Type: application/json' "
            "-d '{\"user_id\":\"post_deploy_verify\",\"performer_id\":\"performer_nova\"}'",
            lambda body: "unlock_required" in body or "HTTP:403" in body or "HTTP:200" in body,
        ),
        (
            "performer count",
            "curl -s 'http://127.0.0.1:5000/api/camgirls/performers?user_id=verify'",
            lambda body: _performer_count_ok(body, min_count),
        ),
        (
            "roster scale status",
            "curl -s 'http://127.0.0.1:5000/api/camgirls/status'",
            lambda body: _status_roster_ok(body, min_count),
        ),
        (
            "favorite route",
            "curl -s -o /dev/null -w '%{http_code}' -X POST "
            "http://127.0.0.1:5000/api/camgirls/performers/performer_nova/favorite "
            "-H 'Content-Type: application/json' -d '{}'",
            lambda body: body.strip() == "200",
        ),
    ]
    if min_count >= 40:
        checks.append(
            (
                "wave2 avatar sample",
                "curl -s 'http://127.0.0.1:5000/api/camgirls/performers?user_id=verify'",
                _spotcheck_wave2_media,
            )
        )

    passed = 0
    for label, cmd, ok_fn in checks:
        print(f"\n=== remote {label} ===")
        code, body = sh(cmd)
        print(body)
        ok = ok_fn(body) if label in (
            "chat route",
            "blueprint registered",
            "local page",
            "favorite route",
            "performer landing",
        ) else (code == 0 and ok_fn(body))
        print(f"{'PASS' if ok else 'FAIL'} (exit {code})")
        if ok:
            passed += 1

    ssh.close()
    total = len(checks)
    print(f"\nRemote result: {passed}/{total} checks passed")
    return 0 if passed == total else 1


def verify_local_milestone(minimum: int) -> int:
    from backend.services.camgirls_status_service import roster_milestone

    report = roster_milestone(minimum)
    print(json.dumps({k: report.get(k) for k in (
        "ok", "minimum", "performers", "agents_linked", "media_ready", "payout_addresses",
        "missing_media", "missing_agent", "missing_payout",
    )}, indent=2))
    if report.get("ok"):
        print(f"Milestone {minimum}: roster ready")
        return 0
    print(f"Milestone {minimum}: not reached", file=sys.stderr)
    return 1


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify camgirls deploy")
    parser.add_argument("--base-url", default=_default_base(), help="API origin (auto 127.0.0.1:5000 on server)")
    parser.add_argument("--remote", action="store_true", help="SSH curl checks on server :5000")
    parser.add_argument("--remote-only", action="store_true", help="Skip public HTTPS checks")
    parser.add_argument("--ask-pass", action="store_true", help="Prompt for SSH password (remote checks)")
    parser.add_argument(
        "--milestone",
        type=int,
        choices=(50, 100, 250),
        help="Local roster check (count, agents, media). Does not call production.",
    )
    args = parser.parse_args()

    if args.milestone:
        return verify_local_milestone(args.milestone)

    codes = []
    if not args.remote_only:
        codes.append(verify_public(args.base_url, milestone=args.milestone))
    if args.remote or args.remote_only:
        codes.append(verify_remote(force_prompt=args.ask_pass, milestone=args.milestone))
    return 0 if all(c == 0 for c in codes) else 1


if __name__ == "__main__":
    raise SystemExit(main())
