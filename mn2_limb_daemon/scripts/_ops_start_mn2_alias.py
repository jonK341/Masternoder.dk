"""Start MN2_Masternode_2 after QT reload (was ENABLED before restart)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from mn2_limb_daemon.rpc.client import Mn2RpcClient, RpcError  # noqa: E402

ALIAS = "MN2_Masternode_2"


def main() -> int:
    cfg = json.loads((ROOT / "mn2_limb_daemon" / "config.json").read_text(encoding="utf-8"))
    rpc = Mn2RpcClient(
        url=str(cfg.get("mn2_rpc_url") or "http://127.0.0.1:17645"),
        user=str(cfg.get("mn2_rpc_user") or ""),
        password=str(cfg.get("mn2_rpc_password") or ""),
        timeout_sec=30,
    )
    try:
        result = rpc.call("startmasternode", ["alias", "false", ALIAS])
    except RpcError as exc:
        print("error", exc)
        return 1
    print(json.dumps(result, indent=2, default=str)[:2000])
    rows = rpc.call("listmasternodeconf", []) or []
    print(json.dumps(rows, indent=2, default=str)[:2000])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
