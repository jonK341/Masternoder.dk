# MasterNoder.dk — soft-delete retention hard-delete (daily 03:15 UTC)
SHELL=/bin/bash
PATH=/usr/local/sbin:/usr/local/bin:/sbin:/bin:/usr/sbin:/usr/bin
15 3 * * * root AGENTS_CRON_ENV_FILE=/var/www/html/.env /var/www/html/cron/account_hard_delete_cron.sh
