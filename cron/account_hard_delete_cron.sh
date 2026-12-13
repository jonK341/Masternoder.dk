#!/bin/bash
# Soft-delete retention → hard-delete identity purge (daily). Uses MN2_OPS_SECRET / ACCOUNT_OPS_SECRET.
set -euo pipefail
ENV="${AGENTS_CRON_ENV_FILE:-/var/www/html/.env}"
[ -f "$ENV" ] || exit 0
TOKEN=$(grep -E '^(ACCOUNT_OPS_SECRET|MN2_OPS_SECRET|ADMIN_OPS_SECRET)=' "$ENV" 2>/dev/null | head -1 | cut -d= -f2- | tr -d '\r"') || true
[ -n "${TOKEN:-}" ] || exit 0
curl -s -S -X POST \
  -H "X-Ops-Token: $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"limit":50,"dry_run":false}' \
  "http://127.0.0.1:5000/api/user/hard-delete/cron" \
  >/dev/null || echo "account hard-delete cron failed"
