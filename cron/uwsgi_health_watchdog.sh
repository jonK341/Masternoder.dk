#!/bin/bash
# Compatibility wrapper — production backends are Gunicorn (see gunicorn_health_watchdog.sh).
exec /var/www/html/cron/gunicorn_health_watchdog.sh "$@"
