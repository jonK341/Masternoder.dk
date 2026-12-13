# MasterNoder.dk — daily news report + podcast briefing. DISABLED by default.
# To turn on: 1) set PODCAST_NEWS_PIPELINE_ENABLED=1 in the app environment (.env),
#             2) uncomment the line below. Both are needed; with only the cron line the job skips itself.
SHELL=/bin/bash
PATH=/usr/local/sbin:/usr/local/bin:/sbin:/bin:/usr/sbin:/usr/bin
#30 6 * * * root AGENTS_CRON_ENV_FILE=/var/www/html/.env /var/www/html/cron/podcast_news_pipeline.sh
