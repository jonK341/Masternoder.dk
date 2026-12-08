#!/bin/bash
# MN2 deposit scanner — triggered by cron.
# If MN2_SCAN_SECRET is set, send it; if unset, call open scan endpoint (dev/prod without secret).
set +e
ENV="${MN2_ENV_FILE:-/var/www/html/.env}"
LOG_DIR="${MN2_SCAN_LOG_DIR:-/var/www/html/logs}"
LOG="${LOG_DIR}/mn2_scan_cron.log"
mkdir -p "$LOG_DIR" 2>/dev/null || true
TOKEN=""
if [ -f "$ENV" ]; then
  TOKEN=$(grep '^MN2_SCAN_SECRET=' "$ENV" 2>/dev/null | cut -d= -f2- | tr -d '\r"' | head -1) || true
fi
URL="http://127.0.0.1:5000/api/mn2/scan-deposits"
BODY="$(mktemp /tmp/mn2_scan_body.XXXXXX 2>/dev/null || echo /tmp/mn2_scan_body.$$)"
if [ -n "${TOKEN:-}" ]; then
  CODE=$(curl -s -S -m 90 -o "$BODY" -w '%{http_code}' -X POST -H "X-Scanner-Token: $TOKEN" "$URL" 2>/tmp/mn2_scan_curl.err)
else
  CODE=$(curl -s -S -m 90 -o "$BODY" -w '%{http_code}' -X POST "$URL" 2>/tmp/mn2_scan_curl.err)
fi
TS=$(date -u +%Y-%m-%dT%H:%M:%SZ)
SNIP=$(tr '\n' ' ' <"$BODY" 2>/dev/null | cut -c1-180)
if [ -n "${TOKEN:-}" ]; then HAS_TOKEN=yes; else HAS_TOKEN=no; fi
echo "$TS http=$CODE token=$HAS_TOKEN body=$SNIP" >>"$LOG" 2>/dev/null
rm -f "$BODY" 2>/dev/null || true
# Non-2xx should surface to cron mail / watchdog
case "$CODE" in
  2??) exit 0 ;;
  *) exit 1 ;;
esac
