# MasterNoder.dk - podcast + news briefing, twice a day (morning 06:00 and evening 18:00 Copenhagen time).
# DISABLED by default. To turn on:
#   1) set PODCAST_NEWS_PIPELINE_ENABLED=1 in the app environment (/var/www/html/.env) and reload gunicorn,
#   2) uncomment the cron line below.
# Both are needed; with only the cron line the job skips itself ({"skipped": "disabled"}).
# The edition (morning/evening) comes from the actual time of the run, not from this schedule, and each edition
# is published once (slot-based idempotency), so a repeated or late run never creates a duplicate episode.
SHELL=/bin/bash
PATH=/usr/local/sbin:/usr/local/bin:/sbin:/bin:/usr/sbin:/usr/bin
CRON_TZ=Europe/Copenhagen
#5 6,18 * * * root AGENTS_CRON_ENV_FILE=/var/www/html/.env /var/www/html/cron/podcast_news_pipeline.sh
