# MN2 wallet and key security

Written 2026-12-13 after 7,400,200.30 MN2 was swept from about 780 staking addresses
into `JeAa4eNrashCYF2ufX4XXhKPS8rq5rcvs7` (Dec 7, 00:31–01:19 CET).

## What we know about that incident

* The coins were signed by one wallet, the same one behind the earlier 1M / 2.5M transfers (Jul 1, Oct 1).
* None of the 780 keys are in the current site wallet, any server wallet backup, or the
  QT wallet on Jon's PC (checked by public-key hash, never by loading wallets).
* The server was rebuilt on Dec 7 around 12:26 CET, so the server logs from the night of the sweep are gone.
  The exact way the keys were obtained cannot be proven from what is left.
* The site daemon wallet and the PC QT wallet are both **unencrypted**. A copy of an
  unencrypted `wallet.dat` is enough to spend everything in it.

## Rules (enforced in code / CI where possible)

1. **Never commit key material.** `tests/unit/test_no_committed_secrets.py` fails CI if a
   `wallet*.dat`, a wallet dump, a PEM private key or a WIF assigned to a key-like name is tracked.
   `.gitignore` blocks the common file names.
2. **No route exports keys.** There is no `dumpprivkey` / `dumpwallet` / `importprivkey` path in the app;
   keep it that way. Any new RPC wrapper for these must not be added.
3. **On-chain withdrawals need a signed-in session.** `/api/mn2/withdraw` no longer accepts
   IP/browser-fingerprint identification.
4. **The hot wallet holds only working float.** Keep it small (what the site needs for withdrawals and fees).
5. **RPC is localhost-only** (`rpcbind=127.0.0.1`, `rpcallowip=127.0.0.1`). Never open port 17645.
6. **Root never runs code that www-data can edit.** `/var/www/html/cron` is root-owned (fixed 2026-12-13).

## Steps only Jon can do (nobody else should know these secrets)

1. **Cold storage.** Move the bulk of your MN2 to a wallet that never touches the server:
   a fresh QT wallet on an offline/secondary machine, encrypted, with a paper/USB backup kept offline.
   Do not reuse any address from the old staking wallet (pool_13, JcGbZ, JdTc and the 780 sweep inputs).
2. **Encrypt every wallet** with a passphrase only you know:
   QT: *Settings → Encrypt Wallet*. Server daemon: `masternoder2-cli encryptwallet "<passphrase>"`
   (the daemon stops afterwards; restart it, then unlock staking-only with `walletpassphrase "<pass>" 0 true`).
   Do not store the passphrase in `.env`, cron files or the repo.
3. **Rotate credentials** (assume all were exposed):
   * `rpcuser`/`rpcpassword` in `/var/www/html/config/masternoder2.conf` and `/root/.masternoder2/masternoder2.conf`
     (update the site `.env` to match, then restart the daemon and gunicorn in a maintenance window).
   * The root/deploy SSH password (`DEPLOY_PASS`), then switch to SSH keys:
     add your public key to `/root/.ssh/authorized_keys`, test a new login, and only then set
     `PasswordAuthentication no` and `PermitRootLogin prohibit-password`.
   * Binance and every other exchange API key (withdrawal permission off; IP allow-list on).
   * Discord/OpenAI/other API keys in `.env` and `data/generator_api_keys.json`.
   * ihostmn, Vultr, GitHub and email passwords; turn on 2FA everywhere (especially Vultr: it can snapshot the disk).
4. **Check Vultr** for snapshots/backups of the server from before Dec 7 12:26 CET. They may contain the old logs
   and the old wallet. Restore them only to a separate, offline instance for investigation.
5. **Report the theft** to ihostmn (freeze request) and keep the txids/timeline from the forensic report.

## Server hardening done on 2026-12-13 (reversible)

* Removed world-write from everything under `/var/www/html` (11,408 paths).
* `/var/www/html/cron/*` now `root:root`, 755/644 (root-run cron scripts were writable by www-data).
* `chmod 600` on RPC config files under `/root`.
* Backups and an undo script: `/root/security-hardening-20261213/` (`restore.sh`).
* The `svc-agent` sudo account had already been removed before this pass (passwd/sudoers changed Dec 8 13:57 UTC).

## Still open (needs a decision)

* Grafana (port 3030) is open to the internet through ufw; put it behind nginx auth or close the rule.
* `rpccallowip=::1` in both configs is a typo (ignored by the daemon); fix to `rpcallowip=::1` at the next planned restart.
* Root-run services (`mn2-limb-daemon`, `masternoder-profit-daemon`) execute code from `/var/www/html`, owned by www-data.
  Move them to run as a dedicated user, or make their code root-owned.
