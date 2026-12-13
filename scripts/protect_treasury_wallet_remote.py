#!/usr/bin/env python3
"""Apply treasury wallet password protection on production.

Usage:
  TREASURY_WALLET_PASSWORD='...' python scripts/protect_treasury_wallet_remote.py

Loads DEPLOY_* from .env / environment. Uploads the protect helpers, then runs
them on the server. Does not print the password.
"""
from __future__ import annotations

import json
import os
import shlex
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

def _load_env_file(path: str) -> None:
    if not os.path.isfile(path):
        return
    try:
        with open(path, "r", encoding="utf-8") as f:
            for raw in f:
                line = raw.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, val = line.split("=", 1)
                key = key.strip()
                if key not in ("DEPLOY_PASS", "DEPLOY_HOST", "DEPLOY_USER", "DEPLOY_KEY_PATH"):
                    continue
                if (os.environ.get(key) or "").strip():
                    continue
                os.environ[key] = val.strip().strip('"').strip("'")
    except OSError:
        pass


_load_env_file(os.path.join(ROOT, ".env"))
_load_env_file(os.path.join(os.path.dirname(ROOT), "Masternoder.dk", ".env"))

import paramiko  # noqa: E402

from deploy_ssh_env import connect_deploy_ssh, deploy_host, deploy_user  # noqa: E402

REMOTE_BASE = "/var/www/html"
UPLOADS = [
    "backend/services/password_protection_service.py",
    "backend/services/account_security_service.py",
    "scripts/protect_treasury_wallet.py",
]


def sh(ssh, cmd: str, timeout: int = 180) -> tuple[int, str]:
    _, stdout, stderr = ssh.exec_command(cmd, timeout=timeout)
    out = stdout.read().decode(errors="replace")
    err = stderr.read().decode(errors="replace")
    code = stdout.channel.recv_exit_status()
    text = (out + ("\n[stderr]\n" + err if err.strip() else "")).strip()
    return code, text


def main() -> int:
    password = (os.environ.get("TREASURY_WALLET_PASSWORD") or "").strip()
    if not password:
        print("Set TREASURY_WALLET_PASSWORD in the environment.", file=sys.stderr)
        return 2

    ssh, _auth, _ = connect_deploy_ssh()
    sftp = ssh.open_sftp()
    print(f"Connected {deploy_user()}@{deploy_host()}")

    for rel in UPLOADS:
        local = os.path.join(ROOT, rel.replace("/", os.sep))
        remote = f"{REMOTE_BASE}/{rel}"
        ssh.exec_command(f"mkdir -p '{os.path.dirname(remote)}'", timeout=10)
        sftp.put(local, remote)
        print(f"uploaded {rel}")

    # Pass password only as a remote env var for one command; avoid shell history via python -c stdin.
    remote_py = f"{REMOTE_BASE}/.venv/bin/python"
    # Write a short runner that reads password from fd 3
    runner = (
        "import os,sys\n"
        f"sys.path.insert(0,{json.dumps(REMOTE_BASE)})\n"
        "pw=os.environ.get('TREASURY_WALLET_PASSWORD','')\n"
        "from backend.services.password_protection_service import protect_treasury_wallet, get_password_status, verify_password\n"
        "from backend.services.account_security_service import get_security_settings\n"
        "r=protect_treasury_wallet(pw)\n"
        "print({'success': r.get('success'), 'count': r.get('count')})\n"
        "for row in r.get('protected') or []:\n"
        " uid=row['user_id']\n"
        " st=get_password_status(uid); sec=get_security_settings(uid)\n"
        " print({'user_id': uid, 'has_password': bool(st.get('has_password')), "
        "'verify': bool(verify_password(uid, pw).get('success')), "
        "'preset': sec.get('security_preset'), "
        "'login': sec.get('require_password_login'), "
        "'bind': sec.get('require_password_bind_session')})\n"
        "sys.exit(0 if r.get('success') else 1)\n"
    )
    remote_runner = f"{REMOTE_BASE}/scripts/_protect_treasury_once.py"
    with sftp.file(remote_runner, "w") as f:
        f.write(runner)

    # Export env for the remote command without echoing password locally in process list much —
    # still visible briefly; acceptable for one-shot ops.
    cmd = (
        f"cd {REMOTE_BASE} && "
        f"TREASURY_WALLET_PASSWORD={shlex.quote(password)} "
        f"{remote_py} {remote_runner}; "
        f"ec=$?; rm -f {remote_runner}; exit $ec"
    )
    code, out = sh(ssh, cmd, timeout=300)
    # Filter noisy blueprint registration if any
    lines = [ln for ln in out.splitlines() if "Registered" not in ln and "Auto-registered" not in ln]
    print("\n".join(lines[-40:]))
    try:
        sftp.remove(remote_runner)
    except Exception:
        pass
    sftp.close()
    ssh.close()
    return code


if __name__ == "__main__":
    raise SystemExit(main())
