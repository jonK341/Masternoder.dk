"""Verify local + server limb heads after deploy."""

from __future__ import annotations

import json
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from deploy_ssh_env import connect_deploy_ssh  # noqa: E402


def local_status() -> dict:
    with urllib.request.urlopen("http://127.0.0.1:8765/api/status", timeout=5) as resp:
        return json.loads(resp.read().decode("utf-8"))


def main() -> int:
    loc = local_status()
    print(
        "local",
        {
            "ticks": loc.get("tick_count"),
            "rpc": loc.get("rpc_ok"),
            "persist": loc.get("events_persisted"),
            "events": loc.get("real_event_count"),
            "auto": loc.get("auto_tick"),
        },
    )
    ssh, method, _ = connect_deploy_ssh()
    print("ssh_auth", method)
    try:
        _, stdout, stderr = ssh.exec_command(
            "curl -sS --max-time 5 http://127.0.0.1:8765/api/status",
            timeout=30,
        )
        raw = stdout.read().decode("utf-8", errors="replace")
        err = stderr.read().decode("utf-8", errors="replace")
        if err.strip():
            print("stderr", err[:400])
        rem = json.loads(raw)
        print(
            "server",
            {
                "ticks": rem.get("tick_count"),
                "rpc": rem.get("rpc_ok"),
                "persist": rem.get("events_persisted"),
                "events": rem.get("real_event_count"),
                "auto": rem.get("auto_tick"),
                "limbs_ready": [(x.get("name"), x.get("ready")) for x in rem.get("limbs", [])],
            },
        )
        return 0 if loc.get("rpc_ok") and rem.get("rpc_ok") else 1
    finally:
        ssh.close()


if __name__ == "__main__":
    raise SystemExit(main())
