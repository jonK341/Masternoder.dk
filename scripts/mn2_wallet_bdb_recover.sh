#!/usr/bin/env bash
# Soft-recover wallet BerkeleyDB env without wiping the chain.
# Quarantines database/ logs, keeps wallet.dat (+ optional salvage).
#
# Usage (daemon MUST be stopped first):
#   ./scripts/mn2_soft_stop_daemon.sh
#   ./scripts/mn2_wallet_bdb_recover.sh
#   ./scripts/mn2_wallet_bdb_recover.sh --salvage   # short foreground salvagewallet
#   systemctl start masternoder2d

set -euo pipefail

DATADIR="${MN2_DATADIR:-/var/www/html/config}"
BIN="${MN2_DAEMON_BIN:-/opt/masternoder2d/masternoder2d}"
SALVAGE=0
[[ "${1:-}" == "--salvage" ]] && SALVAGE=1

log() { echo "[mn2-bdb-recover] $*" >&2; }

if pidof masternoder2d >/dev/null 2>&1; then
  log "ERROR: stop the daemon first (./scripts/mn2_soft_stop_daemon.sh)"
  exit 1
fi

TS=$(date +%s)
BACKUP="${DATADIR}/backups/bdb-recovery-${TS}"
mkdir -p "$BACKUP"

if [[ -f "${DATADIR}/wallet.dat" ]]; then
  cp -a "${DATADIR}/wallet.dat" "${BACKUP}/wallet.dat"
  log "backed up wallet.dat → $BACKUP"
fi

if [[ -d "${DATADIR}/database" ]]; then
  mv "${DATADIR}/database" "${BACKUP}/database"
  log "quarantined database/ → $BACKUP/database"
fi
mkdir -p "${DATADIR}/database"

# Rotate stuck debug.log (extent-heavy / unwritable)
if [[ -f "${DATADIR}/debug.log" ]]; then
  SIZE=$(wc -c < "${DATADIR}/debug.log" | tr -d ' ')
  if [[ "${SIZE:-0}" -gt 52428800 ]]; then
    mv -f "${DATADIR}/debug.log" "${BACKUP}/debug.log.stuck" || truncate -s 0 "${DATADIR}/debug.log"
    : > "${DATADIR}/debug.log"
    chmod 600 "${DATADIR}/debug.log" || true
    log "rotated oversized debug.log (${SIZE} bytes)"
  fi
fi

rm -f "${DATADIR}/.lock" "${DATADIR}/masternoder2d.pid" "${DATADIR}/db.log" "${DATADIR}/database/__db."* 2>/dev/null || true

if [[ "$SALVAGE" -eq 1 && -x "$BIN" ]]; then
  log "foreground salvagewallet (60s cap)"
  timeout 60 "$BIN" -datadir="$DATADIR" -daemon=0 -salvagewallet -printtoconsole \
    >"${BACKUP}/salvage.log" 2>&1 || true
  killall -9 masternoder2d 2>/dev/null || true
  sleep 2
  rm -f "${DATADIR}/.lock" "${DATADIR}/masternoder2d.pid"
  # Reset BDB env again after salvage
  if [[ -d "${DATADIR}/database" ]]; then
    mv "${DATADIR}/database" "${BACKUP}/database-post-salvage" 2>/dev/null || rm -rf "${DATADIR}/database"
  fi
  mkdir -p "${DATADIR}/database"
fi

log "ready — start with: systemctl start masternoder2d"
log "backup at $BACKUP"
exit 0
