#!/usr/bin/env python3
"""Password-protect platform/agent treasury wallets.

Usage:
  TREASURY_WALLET_PASSWORD='...' python scripts/protect_treasury_wallet.py

Never pass the password as a committed default. Reads TREASURY_WALLET_PASSWORD only.
"""
from __future__ import annotations

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)


def main() -> int:
    password = (os.environ.get("TREASURY_WALLET_PASSWORD") or "").strip()
    if not password:
        print("Set TREASURY_WALLET_PASSWORD in the environment.", file=sys.stderr)
        return 2
    from backend.services.password_protection_service import (
        get_password_status,
        protect_treasury_wallet,
    )

    result = protect_treasury_wallet(password)
    print({"success": result.get("success"), "count": result.get("count")})
    for row in result.get("protected") or []:
        uid = row.get("user_id")
        status = get_password_status(uid)
        print({
            "user_id": uid,
            "has_password": bool(status.get("has_password")),
            "password_ok": (row.get("password") or {}).get("success"),
            "preset": ((row.get("security") or {}).get("settings") or {}).get("security_preset"),
        })
    return 0 if result.get("success") else 1


if __name__ == "__main__":
    raise SystemExit(main())
