"""Verify live head: auto_progress off + contracts/onchain."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from deploy_ssh_env import connect_deploy_ssh  # noqa: E402


def main() -> int:
    ssh, method, _ = connect_deploy_ssh()
    print(f"ssh_auth={method}")
    try:
        _, stdout, stderr = ssh.exec_command(
            "curl -sS --max-time 5 http://127.0.0.1:8765/api/status; echo; "
            "curl -sS --max-time 5 http://127.0.0.1:8765/api/contracts; echo; "
            "python3 -c \"import json; from pathlib import Path; "
            "c=json.loads(Path('/var/www/html/mn2_limb_daemon/config.server.json').read_text()); "
            "print('cfg_auto_progress', c.get('auto_progress')); "
            "print('cfg_onchain', json.dumps(c.get('contracts',{}).get('onchain',{})))\"",
            timeout=30,
        )
        out = stdout.read().decode("utf-8", errors="replace")
        err = stderr.read().decode("utf-8", errors="replace")
        print(out)
        if err.strip():
            print("stderr:", err[:500], file=sys.stderr)
        # Parse first JSON blob for auto_progress
        chunks = [c for c in out.splitlines() if c.strip().startswith("{")]
        if chunks:
            status = json.loads(chunks[0])
            print(
                "parsed_auto_tick",
                status.get("auto_tick"),
                "parsed_auto_progress",
                status.get("auto_progress"),
            )
        return 0
    finally:
        ssh.close()


if __name__ == "__main__":
    raise SystemExit(main())
