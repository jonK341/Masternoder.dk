# Flush unified-points JSON → ledger, ensure platform schemas, archive error_logs.
# Install: sudo cp cron/masternoder-platform-db.cron.d /etc/cron.d/masternoder-platform-db
SHELL=/bin/bash
PATH=/usr/local/sbin:/usr/local/bin:/sbin:/bin:/usr/sbin:/usr/bin
MN2_ROOT=/var/www/html

# Every 15 minutes
*/15 * * * * root /var/www/html/cron/platform_db_enhance.sh >> /var/log/masternoder-platform-db.log 2>&1
