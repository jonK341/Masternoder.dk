#!/bin/bash
# Restart Gunicorn backends when local health stops answering.
# Install: chmod +x /var/www/html/cron/gunicorn_health_watchdog.sh
# Cron: * * * * * root /var/www/html/cron/gunicorn_health_watchdog.sh >/dev/null 2>&1

set -u
LOG=/var/www/html/logs/gunicorn_health_watchdog.log
LOCK=/var/www/html/logs/gunicorn_health_watchdog.lock
mkdir -p "$(dirname "$LOG")"

exec 9>"$LOCK"
if ! flock -n 9; then
  exit 0
fi

ts() { date -u +"%Y-%m-%dT%H:%M:%SZ"; }

probe() {
  local port="$1"
  curl -s -m 4 -o /dev/null -w "%{http_code}" "http://127.0.0.1:${port}/api/health" || echo "000"
}

restart_unit() {
  local unit="$1"
  echo "$(ts) restart ${unit}" >>"$LOG"
  systemctl restart "$unit" || true
}

c0="$(probe 5000)"
c1="$(probe 5001)"

if [ "$c0" != "200" ]; then
  sleep 3
  c0="$(probe 5000)"
fi
if [ "$c0" != "200" ]; then
  restart_unit gunicorn-masternoder
fi

if systemctl is-enabled --quiet gunicorn-masternoder-5001 2>/dev/null || systemctl is-active --quiet gunicorn-masternoder-5001; then
  if [ "$c1" != "200" ]; then
    sleep 3
    c1="$(probe 5001)"
  fi
  if [ "$c1" != "200" ]; then
    restart_unit gunicorn-masternoder-5001
  fi
fi

if [ -f "$LOG" ] && [ "$(wc -c <"$LOG")" -gt 200000 ]; then
  tail -n 400 "$LOG" >"${LOG}.tmp" && mv "${LOG}.tmp" "$LOG"
fi
