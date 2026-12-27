# Ubuntu 24.04 deployment: `site_v2`

This guide prepares `masternoder.dk` and `www.masternoder.dk` for a new Django
deployment beside `masternoder2d`. It does not deploy to a server, change DNS,
or enable live wallet payments. Use an approved release and validate in staging
before production.

## 1. DNS, packages, firewall, and service accounts

Point both domain A/AAAA records at the server first. SSH in as an authorized
sudo user, then install the OS packages:

```bash
sudo apt update
sudo apt install -y git nginx certbot python3-certbot-nginx \
  python3-venv python3-dev build-essential libpq-dev postgresql \
  ufw
```

Permit only SSH, HTTP/HTTPS, and the MN2 P2P port. Do **not** open RPC port
17645 on the public firewall:

```bash
sudo ufw allow OpenSSH
sudo ufw allow 80/tcp
sudo ufw allow 443/tcp
sudo ufw allow 17646/tcp
sudo ufw default deny incoming
sudo ufw default allow outgoing
sudo ufw enable
sudo ufw status verbose
```

Create separate unprivileged daemon and web accounts and protected directories:

```bash
sudo useradd --system --home-dir /var/lib/masternoder2 --shell /usr/sbin/nologin masternoder
sudo useradd --system --home-dir /var/lib/masternoder-web --shell /usr/sbin/nologin masternoder-web
sudo usermod -a -G www-data masternoder-web
sudo install -d -o root -g masternoder -m 0750 /etc/masternoder2
sudo install -d -o masternoder -g masternoder -m 0750 /var/lib/masternoder2
sudo install -d -o masternoder-web -g masternoder-web -m 0750 /var/lib/masternoder-web
sudo install -d -o root -g masternoder-web -m 0750 /srv/masternoder
sudo install -d -o root -g masternoder-web -m 0750 /srv/masternoder/site_v2
sudo install -d -o masternoder-web -g www-data -m 2750 /var/www/masternoder-static
```

Install a verified MN2 release binary as
`/usr/local/bin/masternoder2d` (and make it executable). Do not run the daemon
as root. Transfer a reviewed release of `site_v2/` to
`/srv/masternoder/site_v2/`; exclude `.env`, `db.sqlite3`, local uploads, and
other development state. Keep source owned by `root:masternoder-web`, readable
but not writable by the web account:

```bash
sudo chown -R root:masternoder-web /srv/masternoder/site_v2
sudo find /srv/masternoder/site_v2 -type d -exec chmod 0750 {} +
sudo find /srv/masternoder/site_v2 -type f -exec chmod 0640 {} +
```

## 2. Configure and start `masternoder2d`

Create `/etc/masternoder2/masternoder2.conf` with `sudoedit`. Generate a unique
RPC password and protect the file; do not reuse the sample credential in any
repository config. At minimum configure:

```ini
server=1
rpcuser=mn2rpc
rpcpassword=REPLACE_WITH_A_NEW_RANDOM_VALUE
rpcport=17645
rpcbind=127.0.0.1
rpcallowip=127.0.0.1
listen=1
port=17646
```

Add any network-specific masternode/wallet settings separately. The systemd
unit also pins both ports and the RPC bind address on the command line. Match
`RPC_USER` and `RPC_PASSWORD` in the web environment file to this protected
daemon config.

```bash
sudo chown masternoder:masternoder /etc/masternoder2/masternoder2.conf
sudo chmod 0600 /etc/masternoder2/masternoder2.conf
sudo install -m 0644 site_v2/deploy/masternoder2d.service \
  /etc/systemd/system/masternoder2d.service
sudo systemctl daemon-reload
sudo systemctl enable --now masternoder2d
sudo systemctl status masternoder2d --no-pager
sudo ss -lntp
```

Confirm RPC listens only on `127.0.0.1:17645`; P2P should use port `17646`.
Back up the wallet and daemon data directory before enabling any payment or
withdrawal feature.

## 3. Python environment, database, and Django environment

Create a dedicated virtual environment and install only the new-site
requirements:

```bash
sudo python3 -m venv /srv/masternoder/venv
sudo /srv/masternoder/venv/bin/python -m pip install --upgrade pip
sudo /srv/masternoder/venv/bin/pip install -r /srv/masternoder/requirements-newsite.txt
sudo chown -R root:masternoder-web /srv/masternoder/venv
sudo chmod -R g+rX /srv/masternoder/venv
```

Transfer the reviewed repository's root `requirements-newsite.txt` to
`/srv/masternoder/requirements-newsite.txt` along with the site app.

PostgreSQL is preferred for production. Create a dedicated role and database,
then configure a URL-encoded password in `DATABASE_URL`:

```bash
sudo -u postgres createuser --pwprompt masternoder_web
sudo -u postgres createdb --owner=masternoder_web masternoder2
```

Alternatively, leave `DATABASE_URL` empty and use
`DJANGO_SQLITE_PATH=/var/lib/masternoder-web/db.sqlite3`; the systemd state
directory is writable by the web service account.

Copy and edit the environment template:

```bash
sudo install -o root -g masternoder-web -m 0640 \
  /srv/masternoder/site_v2/.env.example /etc/masternoder2/web.env
sudoedit /etc/masternoder2/web.env
```

Generate a new Django secret key with the deployment virtualenv's Python and
set `DJANGO_SECRET_KEY` to the result. Set `DJANGO_ALLOWED_HOSTS`,
`DJANGO_CSRF_TRUSTED_ORIGINS`, `DATABASE_URL` or `DJANGO_SQLITE_PATH`,
`DJANGO_STATIC_ROOT`, RPC credentials, and AI provider variables. Keep
`MN2_PAYMENTS_ENABLED=false` and `MN2_WITHDRAWALS_ENABLED=false` until
independently approved.

Generate shell-safe random values without printing them into a shared log:

```bash
/srv/masternoder/venv/bin/python -c 'import secrets; print(secrets.token_urlsafe(64))'
/srv/masternoder/venv/bin/python -c 'import secrets; print(secrets.token_hex(32))'
```

Use the first value for `DJANGO_SECRET_KEY` and the second for
`RPC_PASSWORD`. Store the same RPC password in the daemon config. Treat both
outputs as secrets.

Before the certificate exists, temporarily set
`DJANGO_SECURE_SSL_REDIRECT=false`, secure cookie flags to `false`, and HSTS
seconds to `0`; otherwise the initial HTTP ACME challenge/site access will be
redirected to HTTPS. Restore the secure values after Certbot succeeds.

## 4. Migrate, collect static files, create an admin, and start Gunicorn

Install the web unit. For one-off management commands, load the root-owned
environment file into a non-privileged shell; keep generated keys/passwords
shell-safe (alphanumeric) and URL-encode database password characters:

```bash
sudo install -m 0644 site_v2/deploy/masternoder-web.service \
  /etc/systemd/system/masternoder-web.service
sudo systemctl daemon-reload

sudo -u masternoder-web bash -c \
  'set -a; . /etc/masternoder2/web.env; set +a; cd /srv/masternoder/site_v2; exec /srv/masternoder/venv/bin/python manage.py migrate --noinput'

sudo -u masternoder-web bash -c \
  'set -a; . /etc/masternoder2/web.env; set +a; cd /srv/masternoder/site_v2; exec /srv/masternoder/venv/bin/python manage.py collectstatic --noinput'

sudo -u masternoder-web bash -c \
  'set -a; . /etc/masternoder2/web.env; set +a; cd /srv/masternoder/site_v2; exec /srv/masternoder/venv/bin/python manage.py createsuperuser'

sudo systemctl enable --now masternoder-web
sudo systemctl status masternoder-web --no-pager
curl --fail -H 'Host: masternoder.dk' http://127.0.0.1:8000/
```

Use the reviewed catalog import command only when the root-level legacy seed
module (`backend/services/shop_catalog_seed.py`) and
`data/monetization_config.json` have also been deployed and reviewed. This
command takes no input-file argument:

```bash
sudo -u masternoder-web bash -c \
  'set -a; . /etc/masternoder2/web.env; set +a; cd /srv/masternoder/site_v2; exec /srv/masternoder/venv/bin/python manage.py import_legacy_catalog'
```

## 5. Nginx and Certbot

Install the HTTP virtual host, test it, and reload Nginx:

```bash
sudo install -m 0644 site_v2/deploy/nginx-masternoder.dk.conf \
  /etc/nginx/sites-available/masternoder.dk
sudo ln -sfn /etc/nginx/sites-available/masternoder.dk \
  /etc/nginx/sites-enabled/masternoder.dk
sudo nginx -t
sudo systemctl reload nginx
```

The Nginx config aliases `/static/` to `DJANGO_STATIC_ROOT` and proxies app
requests to Gunicorn on loopback `127.0.0.1:8000`. Issue certificates for both
hostnames and allow Certbot to add the TLS server block:

```bash
sudo certbot --nginx -d masternoder.dk -d www.masternoder.dk
```

After confirming both names serve valid HTTPS, set
`DJANGO_SECURE_SSL_REDIRECT=true`, `DJANGO_SESSION_COOKIE_SECURE=true`,
`DJANGO_CSRF_COOKIE_SECURE=true`, and `DJANGO_SECURE_HSTS_SECONDS=31536000` in
`/etc/masternoder2/web.env`, then restart the app. Set
`DJANGO_SECURE_HSTS_INCLUDE_SUBDOMAINS=true` only when every subdomain is
HTTPS-capable; preload remains an explicit separate decision.

Run Django's production deployment check with the same environment file:

```bash
sudo -u masternoder-web bash -c \
  'set -a; . /etc/masternoder2/web.env; set +a; DJANGO_SECURE_HSTS_INCLUDE_SUBDOMAINS=true; DJANGO_SECURE_HSTS_PRELOAD=true; export DJANGO_SECURE_HSTS_INCLUDE_SUBDOMAINS DJANGO_SECURE_HSTS_PRELOAD; cd /srv/masternoder/site_v2; exec /srv/masternoder/venv/bin/python manage.py check --deploy'
```

Those command-line HSTS overrides simulate the strictest deployment policy for
the check; do not persist either setting unless all subdomains are HTTPS-only
and the preload policy is approved. Otherwise keep the template's conservative
values and treat Django's HSTS deployment warnings as explicit review items.

## 6. Pre-flight and operations

- Verify HTTPS on both hostnames, secure cookies, CSRF, Nginx static responses,
  and Gunicorn/systemd restart behavior.
- Confirm RPC access from the web service succeeds locally and that port 17645
  is not externally reachable. Do not add a public UFW rule for RPC.
- Run migrations from a backup and test PostgreSQL backup/restore before
  production cutover.
- Keep wallet features off until testnet and staff approval workflows have been
  exercised. Reconcile partial deposits, reorgs, and `unknown` withdrawals
  manually; the application deliberately does not auto-refund or retry an
  ambiguous wallet send.
- Before a release, run the installed app test suite with testing-only HTTPS
  overrides, for example:

  ```bash
  sudo -u masternoder-web bash -c \
    'set -a; . /etc/masternoder2/web.env; set +a; DJANGO_DEBUG=true; export DJANGO_DEBUG; cd /srv/masternoder/site_v2; exec /srv/masternoder/venv/bin/python manage.py test mn2_user_auth mn2_rpc mn2_shop mn2_game mn2_ai_tools'
  ```

- `collectstatic --noinput --dry-run` can be used to verify static collection
  without modifying the configured static root.
- Do not deploy, alter DNS, or enable real-fund flows solely by following this
  guide; obtain explicit operational approval and a rollback window.
