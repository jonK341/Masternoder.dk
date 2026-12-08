#!/usr/bin/env python3
"""Binary SFTP upload for favicon assets (deploy.py corrupts binaries as UTF-8 text)."""
from __future__ import annotations

import hashlib
import os
import sys
import time

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)
os.chdir(_ROOT)

from deploy_ssh_env import connect_deploy_ssh, require_deploy_pass

FILES = [
    "favicon.ico",
    "static/img/favicon.ico",
    "static/img/favicon.gif",
    "static/img/favicon.png",
    "static/img/favicon-48.png",
    "static/img/favicon-256.png",
    "static/img/apple-touch-icon.png",
    "vidgenerator/src/web/static/img/favicon.ico",
    "vidgenerator/src/web/static/img/favicon.gif",
    "vidgenerator/src/web/static/img/favicon.png",
    "vidgenerator/src/web/static/static/img/favicon.ico",
    "vidgenerator/src/web/static/static/img/favicon.gif",
    "vidgenerator/src/web/static/static/img/favicon.png",
]

REMOTE = "/var/www/html"


def main() -> int:
    ssh, _, _ = connect_deploy_ssh(require_deploy_pass())
    sftp = ssh.open_sftp()
    try:
        for local in FILES:
            if not os.path.exists(local):
                print("SKIP missing", local)
                continue
            remote = f"{REMOTE}/{local.replace(os.sep, '/')}"
            remote_dir = os.path.dirname(remote)
            ssh.exec_command(f"mkdir -p '{remote_dir}'", timeout=5)
            time.sleep(0.1)
            with open(local, "rb") as fh:
                data = fh.read()
            with sftp.file(remote, "wb") as rf:
                rf.write(data)
            with sftp.open(remote, "rb") as fh:
                rem = fh.read()
            status = "OK" if data == rem else "FAIL"
            print(status, local, len(data), hashlib.md5(data).hexdigest()[:8])

        print("Restarting services...")
        ssh.exec_command(
            "systemctl restart uwsgi-vidgenerator uwsgi-vidgenerator-5001 python-proxy 2>&1 || true",
            timeout=40,
        )
        time.sleep(2)
        ssh.exec_command("systemctl reload nginx 2>&1 || true", timeout=15)
        print("Done")
    finally:
        sftp.close()
        ssh.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
