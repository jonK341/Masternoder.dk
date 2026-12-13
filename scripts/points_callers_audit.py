#!/usr/bin/env python3
"""Read-only static audit of every call site that credits or debits money-type points.

Money types: mn2_balance, coins, mn2_staked, shop_balance, casino_fiat_balance, credits.
For each call to add_points / spend_points (and wrappers) it reports file:line, the type, the sign of the
amount when it is a literal, and whether the metadata carries a durable `reference` / `idempotency_key`.

Usage:
    python scripts/points_callers_audit.py            # human table
    python scripts/points_callers_audit.py --json     # machine readable
    python scripts/points_callers_audit.py --strict   # exit 1 if a credit/debit has no reference (CI gate)

It never imports the app and never touches data/ or logs/.
"""
from __future__ import annotations

import ast
import json
import os
import sys
from typing import Any, Dict, List, Optional

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCAN_DIRS = ("backend", "src", "mn2_limb_daemon", "vidgenerator")
MONEY = {"mn2_balance", "coins", "mn2_staked", "shop_balance", "casino_fiat_balance", "credits"}
CALLS = {"add_points", "spend_points"}
REF_KEYS = {"reference", "idempotency_key"}
SKIP_PARTS = (os.sep + "tests" + os.sep, "unified_points_database", "unified_point_system_json_storage")


def _const_str(node: Optional[ast.AST]) -> Optional[str]:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def _sign(node: Optional[ast.AST]) -> str:
    if node is None:
        return "?"
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        return "debit"
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return "debit" if node.value < 0 else "credit"
    return "dynamic"


def _has_ref(node: Optional[ast.AST]) -> Optional[bool]:
    """True if the metadata expression visibly carries a reference; None when it cannot be told."""
    if node is None:
        return False
    if isinstance(node, ast.Dict):
        keys = {_const_str(k) for k in node.keys if k is not None}
        if keys & REF_KEYS:
            return True
        if any(k is None for k in node.keys):  # **spread
            return None
        return False
    if isinstance(node, ast.Constant) and node.value is None:
        return False
    return None  # a variable, call or other expression


def audit_file(path: str) -> List[Dict[str, Any]]:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            tree = ast.parse(fh.read(), filename=path)
    except Exception:
        return []
    rows: List[Dict[str, Any]] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        fn = node.func
        name = fn.attr if isinstance(fn, ast.Attribute) else (fn.id if isinstance(fn, ast.Name) else "")
        if name not in CALLS:
            continue
        kw = {k.arg: k.value for k in node.keywords if k.arg}
        args = list(node.args)
        ptype = _const_str(kw.get("point_type")) or (_const_str(args[1]) if len(args) > 1 else None)
        if ptype not in MONEY:
            continue
        amount = kw.get("amount") if "amount" in kw else (args[2] if len(args) > 2 else None)
        meta = kw.get("metadata") if "metadata" in kw else (args[4] if len(args) > 4 else None)
        rows.append({
            "file": os.path.relpath(path, ROOT).replace(os.sep, "/"),
            "line": node.lineno,
            "call": name,
            "type": ptype,
            "kind": "debit" if name == "spend_points" else _sign(amount),
            "has_reference": _has_ref(meta),
        })
    return rows


def run() -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for d in SCAN_DIRS:
        for dirpath, _dirs, files in os.walk(os.path.join(ROOT, d)):
            if any(p in dirpath + os.sep for p in (os.sep + "node_modules" + os.sep, os.sep + ".venv" + os.sep)):
                continue
            for f in files:
                if not f.endswith(".py"):
                    continue
                p = os.path.join(dirpath, f)
                if any(s in p for s in SKIP_PARTS):
                    continue
                out.extend(audit_file(p))
    out.sort(key=lambda r: (r["file"], r["line"]))
    return out


def main(argv: List[str]) -> int:
    rows = run()
    if "--json" in argv:
        print(json.dumps(rows, indent=2))
    else:
        for r in rows:
            ref = {True: "ref", False: "NO-REF", None: "ref?"}[r["has_reference"]]
            print(f"{r['file']}:{r['line']:<5} {r['call']:<12} {r['type']:<20} {r['kind']:<8} {ref}")
        missing = sum(1 for r in rows if r["has_reference"] is False)
        unknown = sum(1 for r in rows if r["has_reference"] is None)
        print(f"\n{len(rows)} money call sites; {missing} visibly without a reference; {unknown} not decidable statically.")
    if "--strict" in argv and any(r["has_reference"] is False for r in rows):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
