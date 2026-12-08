#!/bin/bash
# System logbook check — errors + service changes.
# Install: chmod +x /var/www/html/cron/system_log_check.sh
# Cron: */5 * * * * root /var/www/html/cron/system_log_check.sh >/dev/null 2>&1
set +e
ROOT="${MASTERNODER_ROOT:-/var/www/html}"
cd "$ROOT" || exit 0
PY="$ROOT/.venv/bin/python"
[ -x "$PY" ] || PY=python3
LOG_DIR="$ROOT/logs/system"
mkdir -p "$LOG_DIR"
OUT="$LOG_DIR/cron_last.txt"
"$PY" "$ROOT/scripts/system_log_check.py" >"$OUT" 2>&1
rc=$?
# Keep a short trail of non-zero checks
if [ "$rc" -ne 0 ]; then
  TS=$(date -u +%Y-%m-%dT%H:%M:%SZ)
  echo "$TS exit=$rc" >>"$LOG_DIR/cron_failures.log"
  tail -n 40 "$OUT" >>"$LOG_DIR/cron_failures.log"
fi
exit 0
