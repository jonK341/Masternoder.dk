#!/bin/bash
set -euo pipefail
ROOT="${MN2_ROOT:-/var/www/html}"
cd "$ROOT"
export PYTHONPATH="$ROOT${PYTHONPATH:+:$PYTHONPATH}"
PY="${ROOT}/.venv/bin/python"
if [[ ! -x "$PY" ]]; then
  PY="python3"
fi
"$PY" "$ROOT/scripts/platform_db_enhance.py" --no-deferred
