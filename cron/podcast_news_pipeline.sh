#!/bin/bash
# Morning + evening news report and podcast briefing (06:00 and 18:00 Copenhagen) (agent cron job podcast_news_pipeline).
# Does nothing unless PODCAST_NEWS_PIPELINE_ENABLED=1 is set in the app environment:
# the job answers {"skipped": "disabled"} otherwise. Reads AGENT_CRON_SECRET from the app .env.
ENV="${AGENTS_CRON_ENV_FILE:-/var/www/html/.env}"
[ -f "$ENV" ] || exit 0
TOKEN=$(grep '^AGENT_CRON_SECRET=' "$ENV" 2>/dev/null | cut -d= -f2- | tr -d '\r"') || true
[ -n "${TOKEN:-}" ] || exit 0
curl -s -S -m 600 -X POST -H "X-Agent-Cron-Token: $TOKEN" \
  "http://127.0.0.1:5000/api/agents/cron/run?jobs=podcast_news" >/dev/null
