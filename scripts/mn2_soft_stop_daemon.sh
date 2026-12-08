#!/usr/bin/env bash
# Soft-stop masternoder2d: CLI stop → wait → systemd stop → killall -9 only as last resort.
# Never use `pkill -f masternoder2d` (matches remote/shell command lines containing that path).
#
# Usage:
#   ./scripts/mn2_soft_stop_daemon.sh
#   MN2_DATADIR=/var/www/html/config ./scripts/mn2_soft_stop_daemon.sh

set -euo pipefail

DATADIR="${MN2_DATADIR:-/var/www/html/config}"
UNIT="${MN2_DAEMON_UNIT:-masternoder2d}"
CLI="${MN2_CLI:-/opt/masternoder2d/masternoder2-cli}"
WAIT_SEC="${MN2_SOFT_STOP_WAIT:-45}"

log() { echo "[mn2-soft-stop] $*" >&2; }

if [[ -x "$CLI" ]]; then
  log "cli stop -datadir=$DATADIR"
  "$CLI" -datadir="$DATADIR" stop >/dev/null 2>&1 || true
  for ((i = 0; i < WAIT_SEC; i++)); do
    if ! pidof masternoder2d >/dev/null 2>&1; then
      log "daemon exited after cli stop (${i}s)"
      break
    fi
    sleep 1
  done
fi

if pidof masternoder2d >/dev/null 2>&1; then
  log "systemctl stop $UNIT"
  systemctl stop "$UNIT" 2>/dev/null || true
  sleep 3
fi

if pidof masternoder2d >/dev/null 2>&1; then
  log "killall -9 masternoder2d (last resort)"
  killall -9 masternoder2d 2>/dev/null || true
  sleep 1
fi

if pidof masternoder2d >/dev/null 2>&1; then
  log "ERROR: daemon still running"
  pidof masternoder2d || true
  exit 1
fi

# Clear stale lock only when no process
LOCK="${DATADIR}/.lock"
if [[ -f "$LOCK" ]]; then
  log "removing stale lock $LOCK"
  rm -f "$LOCK"
fi
rm -f "${DATADIR}/masternoder2d.pid" 2>/dev/null || true
log "stopped"
exit 0
