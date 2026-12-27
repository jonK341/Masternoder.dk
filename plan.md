# Masternoder2 website upgrade plan

**Status:** Slices 1–3 implemented and tested locally; Slice 4 deployment bundle ready locally; not deployed  
**Target:** Ubuntu 24.04 LTS, `masternoder.dk`, new Django site plus `masternoder2d`

## What is already in this repository

- Flask is created through `src/app/__init__.py`; SQLAlchemy is initialized there.
  The current local default is SQLite at `instance/database.db`, and the app calls
  `db.create_all()` at startup. `src/db/models.py` already defines `UserAccount`,
  `UserProfile`, `PlayerLevel`, `UserPoints`, `XpHistory`, `ShopItem`,
  `UserInventory`, and `ShopPurchase`.
- Existing account creation/login/session routes are in
  `backend/routes/user_profile_routes.py` and use the project's session/identity
  helpers. `Flask-Login` is not present in the inspected requirements or code.
- The shop is already substantial: `shop/index.html`,
  `static/js/shop-v2.js`, `static/css/shop-v2.css`,
  `backend/routes/shop_routes.py`, and the `shop_*` services provide catalog,
  inventory, purchase, and multiple payment paths. It includes configurable
  digital goods and integrations; physical-item shipping/tax fulfillment needs
  separate confirmation before promising it.
- MN2 RPC is already implemented in `backend/services/mn2_rpc_client.py`, with
  credentials read from `MN2_RPC_URL`, `MN2_RPC_USER`, and `MN2_RPC_PASSWORD`.
  The mainnet loopback default port is 17645, but defaults are opt-in. The RPC
  client already wraps multiple calls, including `getnewaddress`,
  `getreceivedbyaddress`, and `sendtoaddress`.
- On-chain deposits/orders already have routes in `backend/routes/mn2_routes.py`,
  address generation in `backend/services/mn2_wallet_service.py`, order tracking
  in `backend/services/mn2_order_payment_service.py`, and confirmation scanning
  in `backend/services/mn2_deposit_scanner.py`. Order records currently use JSON
  files; production persistence and reconciliation need attention before relying
  on them for concurrent workers.
- There is an existing click-game API and browser client:
  `backend/routes/click_game_routes.py` and
  `static/js/click-through-game.js`. Its reward service currently credits MN2
  directly (`backend/services/click_mn2_rewards_service.py`), rather than the
  requested off-chain points model.
- Encoder/generation billing already exists in
  `backend/services/encoder_order_service.py` and
  `backend/services/generator_mn2_service.py`; COGS estimates are in
  `backend/services/cogs_metering_service.py`. No `tiktoken` dependency or
  prompt-token pricing path was found in the inspected files.
- `requirements.txt` is a broad development/full-stack list; the server-oriented
  `requirements-production.txt` is slimmer. Neither inspected manifest includes
  Flask-Login, `tiktoken`, a QR-code package, or the PostgreSQL driver.

## Selected approach and boundaries

1. Start a clean Django application under `site_v2/` and keep the legacy Flask
   app unchanged while the replacement is developed and verified. Do not
   cut over DNS or production traffic until replacement features pass staging.
2. Use Django's built-in password hashing, session authentication, CSRF
   middleware, forms, and migrations for new accounts. Do not import legacy
   accounts, passwords, sessions, or account identifiers. Existing product
   catalog/config data may be selectively imported after review.
3. Use SQLite for local development and PostgreSQL on the new server. Use
   Django migrations for all schema changes.
4. Keep the daemon RPC bound to `127.0.0.1:17645`; never publish RPC credentials
   or the RPC port to the Internet. Open P2P port 17646 only if the daemon needs
   public peers. Use a distinct, least-privilege app RPC account if the daemon
   supports it.
5. Put secrets in a root-owned, mode-600 server environment file (for example
   `/etc/masternoder2/web.env`), not Git, a browser, or a pasted chat message.
   Django reads this via systemd; the repository `.env` is for local work.
6. Use SSH keys and SCP/rsync over SSH for deployment. Do not use FTP; it exposes
   credentials and data. Do not deploy from this plan or use the supplied server
   address without a separately authorized, credentialed deployment session.
7. Treat browser clicks and balances as untrusted. Award points server-side with
   authenticated ownership, throttling, idempotency, daily limits, and audit
   records. An on-chain withdrawal is an irreversible financial action and must
   have explicit approval/limits and must not add an unguarded
   `sendtoaddress` endpoint.

## Slice 2 legacy shop findings and model proposal

The legacy seed function `backend/services/shop_catalog_seed.py` produces 436
stable catalog entries across 23 categories when dynamic offers are excluded.
378 entries have scalar legacy coin prices; 58 have structured prices across
separate currencies such as game, XP, generation, battle, social, and MN2.
`backend/routes/shop_routes.py` also merges configured digital goods, bundles,
and MN2 services from `data/monetization_config.json`. No physical product
catalog or shipping workflow was found.

The new catalog will preserve every original price and delivery value as legacy
metadata. It will **not** translate legacy coins or MN2 into new internal
points. Imported products start without an internal point price and cannot be
checked out until an administrator assigns one. New physical products are
supported by the schema but are not invented as legacy items.

Exact Django model responsibilities for this slice:

- `mn2_user_auth.UserProfile`: one-to-one with the new Django user; display
  name, `internal_balance` (`DecimalField`, 8 decimal places), XP, unique
  referral code, optional referring profile, and derived level/rank.
- `mn2_user_auth.Badge` / `UserBadge`: badge catalog and timestamped earned
  badge assignments.
- `mn2_user_auth.SocialSkill` / `UserSocialSkill`: skill catalog and each
  user's integer XP/level in a skill.
- `mn2_user_auth.BalanceTransaction`: signed decimal amount, before/after
  balances, source, and unique per-profile reference for audit/idempotency.
- `mn2_shop.ProductCategory`: normalized slug/name/sort order.
- `mn2_shop.Product`: stable slug and legacy ID, category, digital/physical
  type, description/icon, nullable point price, stock, active flag, and JSON
  fields preserving legacy price/delivery metadata.
- `mn2_shop.Order` / `OrderItem`: user, unique idempotency key, fixed
  `internal_points` payment rail, total and immutable per-line name/price
  snapshots, order/fulfillment states, and a shipping-address snapshot for
  physical purchases.
- `mn2_shop.UserProduct`: digital entitlements/inventory granted by completed
  orders. The cart itself is session-backed; it does not need a separate DB
  table for this single-site release.

## Proposed file structure

The new runtime lives separately from Flask. `(new)` items are the replacement
site; `legacy/` references below are integration points to inspect, not files to
modify during Phase 1.

```text
requirements-newsite.txt                   (new) isolated Django/PostgreSQL/Gunicorn dependencies
site_v2/
  .env.example                              (new) Django, RPC, database, wallet, and AI environment template
  manage.py                                (new) Django management entry point
  mn2site_config/
    settings.py                            (new) secure env-based config, SQLite dev/PostgreSQL prod
    urls.py                                (new) replacement-site route root
    wsgi.py                                (new) Gunicorn entry point
  mn2_user_auth/
    models.py                              (extend) account profile, points ledger, skills, badges
    forms.py                               (new) registration validation
    views.py                               (new) register/login/logout/profile
    urls.py                                (new) account route set
    admin.py                               (new) account/profile administration
    tests.py                               (new) auth, CSRF, password, session tests
    migrations/
      0001_initial.py                      (existing) fresh account/profile schema
      0002_badge_socialskill_userprofile_internal_balance_and_more.py
                                            (new) balance, XP, referral, badge, skill tables
  mn2_rpc/
    client.py                              (new) loopback-only RPC and guarded wallet methods
    services.py                            (new) dashboard network stats/offline fallback
    transactions.py                        (new) withdrawal reservation, approval and broadcast states
    tests.py                               (new) RPC allowlist, timeout and offline tests
    test_transactions.py                   (new) withdrawal validation, limits and failure tests
  mn2_shop/
    models.py                              (new) categories, products, orders, inventory
    forms.py                               (new) shipping details validation
    views.py                               (new) catalog, product, cart, checkout, receipt
    urls.py                                (new) shop routes
    admin.py                               (new) catalog and order management
    tests.py                               (new) internal-point checkout tests
    test_onchain.py                        (new) deposit address, confirmation and reorg tests
    management/commands/import_legacy_catalog.py (new) explicit, repeatable legacy catalog import
    migrations/
      0001_initial.py                      (new) catalog/order schema
      0002_alter_order_payment_method_alter_order_status.py
                                            (new) optional MN2 checkout state
  mn2_game/                                (new) batched, rate-limited off-chain rewards
  mn2_ai_tools/                            (new) token pricing, prompt quotes and generation
  templates/shop/
    catalog.html, product_detail.html, cart.html, checkout.html, order_detail.html
                                            (new) catalog and order flow UI
  templates/
    base.html                              (new) accessible shared shell
    accounts/
      register.html                        (new)
      login.html                           (new)
      profile.html                         (new)
  static/
    css/site.css                           (new)
  deploy/
    masternoder2d.service                  (new) unprivileged daemon, loopback RPC 17645, P2P 17646
    masternoder-web.service                (new) Gunicorn and protected EnvironmentFile
    nginx-masternoder.dk.conf              (new) static alias and Gunicorn reverse proxy
    DEPLOY.md                              (new) Ubuntu 24.04, firewall, PostgreSQL, Certbot runbook
  hosting/                                 (later) masternode hosting products
legacy/
  backend/services/mn2_rpc_client.py        (inspect/reuse behind a narrow adapter later)
  backend/services/mn2_deposit_scanner.py   (inspect/reuse or replace during payments phase)
  shop/index.html                           (catalog/design reference, not runtime dependency)
```

### Dependency choice notes

- The new site uses Django's built-in authentication rather than Flask-Login.
  Keep the legacy Flask dependency set isolated; do not add Django packages to
  `requirements.txt` used by the old app.
- Add `tiktoken` for selected-model token estimates, with an explicit fallback
  policy if a model has no matching tokenizer. Token counts are estimates, not
  provider invoices.
- Add a QR package only if server-side QR image generation is used. Encode the
  payment URI/address and amount; never put secrets in the QR.
- `requirements-newsite.txt` currently pins the supported Django minor line and
  includes `psycopg` for PostgreSQL and Gunicorn for Linux deployment. Keep
  optional/heavy ML requirements out of the new web server unless needed.

## Implementation and deployment steps

### 1. Server and daemon foundation

- Confirm server access and OS state without sharing passwords; create a
  non-root deployment/admin account, install an SSH public key, then disable
  password/root SSH after verifying key-based access.
- Install Python 3.12 tooling, build essentials as needed, PostgreSQL, Nginx,
  Certbot, Git, and daemon runtime dependencies from trusted project sources.
- Install `masternoder2d` as a dedicated unprivileged systemd service with a
  persistent data directory, wallet backup procedure, logs, restart policy,
  and explicit RPC/P2P binds. Confirm the daemon's actual configuration format
  and wallet RPC methods before enabling payments.
- Firewall: allow SSH, HTTP/HTTPS, and P2P 17646 only if required; do not allow
  inbound RPC 17645. Verify RPC responds only on loopback.

### 2. New-site foundation and fresh accounts

- Build and test the Django app separately; configure `SECRET_KEY`, allowed
  hosts, secure cookies, CSRF, PostgreSQL, static assets, and systemd.
- Create new accounts from the Django registration form. Never transfer old
  password hashes or active sessions. Add email verification/password reset
  before public account launch.
- Use Django migrations and test fresh database creation, migration, backup,
  and restore.
- Add profiles, progression, badges, and referral attribution in a later slice;
  verify ownership, anti-self-referral, and one-time rewards.

### 3. Shop and on-chain checkout

- Reuse the current catalog and fulfillment behavior. Identify physical goods
   and document shipping address, tax, inventory, delivery, returns, and privacy
   requirements before enabling them.
- Create a durable DB order before presenting payment instructions; assign a
  fresh daemon-generated address to each on-chain order. Show amount, expiry,
  status, and a QR code. Persist payment reference, txid, confirmations, and
  fulfillment state.
- Use the existing deposit scanner to match chain transactions and require the
  configured confirmation count. Make scanning and fulfillment idempotent;
  handle underpayment, overpayment, expiry, reorgs, and retryable fulfillment
  errors.
- Keep internal points and MN2 balances distinct. Debit shop points and write
  the order/ledger updates atomically; do not claim a browser balance as proof
  of payment.

### 4. Clicker points and withdrawals

- Replace client-authoritative reward amounts with server-validated actions,
  session-bound user identity, request throttling, per-user limits and
  idempotent reward records.
- Store off-chain points in a durable ledger and expose balance/history APIs.
  Do not convert a UI counter directly into spendable points.
- Implement minimum payout, fee, daily limit, address validation, password/2FA
  step-up, withdrawal queue/status, idempotency key and audit trail by
  integrating the existing protected MN2 withdrawal path. Test first on
  testnet or with send operations disabled.

### 5. Prompt token cost and generation

- Add a prompt quote endpoint that validates size/model, counts tokens with
  `tiktoken`, applies centrally configured per-model rates, and returns a
  versioned quote in MN2/points.
- On execution, revalidate the quote server-side and reserve/debit atomically;
  record generation/order ID and provider cost, then refund on a verified
  failure. Never accept client-supplied token counts or prices.
- Connect the prompt UI to the existing generation/encoder service where the
  requested generation type is supported; do not duplicate encoder billing.

### 6. Deploy and verify

- Deploy a reviewed Git revision over SSH to staging first. Run migrations from
  a database backup, start app and daemon services, and verify local health.
- Configure Nginx reverse proxy for Gunicorn, HTTPS via Certbot, security
  headers, access/error logs, backups and monitoring.
- Validate DNS/HTTPS, user login/profile, points/shop checkout in test mode,
  RPC loopback isolation, deposit confirmation scanner, withdrawal safeguards,
  and service restart/restore. Only then enable real-money flows.

## Acceptance checklist

- [ ] Existing accounts, session identity, shop catalog and inventory still work.
- [ ] RPC credentials are absent from Git, logs, HTML, and API responses; port
  17645 is not externally reachable.
- [ ] Each on-chain order has a unique address and is fulfilled once only after
  the configured confirmations.
- [ ] Point purchases and click rewards are authenticated, durable, atomic,
  rate-limited, and auditable.
- [ ] Withdrawals cannot be triggered with a forged user ID or repeated request.
- [ ] Prompt quotes are computed server-side and charge/refund outcomes are
  traceable.
- [ ] `masternoder2d` and Gunicorn restart after reboot; PostgreSQL and wallet
  backups have been restored successfully in a test.
- [ ] Tests, lint, migration checks, HTTPS, and external port scans pass before
  production funds are enabled.

## Slice 2: profiles, read-only RPC, and internal-points shop

The implementation adds decimal internal balances with an auditable,
idempotent ledger; XP-derived ranks, badges, skill XP/levels, and referral
attribution; a bounded loopback-only read RPC client and offline-safe dashboard;
and a session cart with atomic internal-point checkout, digital entitlements,
physical stock/address snapshots, and checkout idempotency. Imported legacy
prices are retained as metadata and never converted to points. Catalog items
remain unpurchasable until their new-site point price is set by an administrator.

The repeatable `import_legacy_catalog` management command reads the stable seed
and configured digital goods, bundles, and MN2 services. It creates categories
and products, preserves raw legacy price/delivery metadata, and does not
overwrite administrator-set point prices, stock, product type, or active state
when rerun. No physical legacy listings were discovered.

Slice 2 validation and remaining launch work:

- [x] Add profile progression/balance models and transactional ledger service.
- [x] Add profile display, referral attribution, and corresponding tests.
- [x] Add loopback-only read RPC, offline fallback, dashboard display, and tests.
- [x] Add shop/catalog/cart/checkout models, views, templates, and admin.
- [x] Add price-preserving, repeatable legacy catalog import command.
- [x] Add checkout tests for decimal debits, idempotency, stock, shipping, and
  unpriced/insufficient-balance rejection.
- [x] Generate migrations and run Django system/migration checks and the complete
  Slice 2 test suites.
- [ ] Configure production email verification, password reset, and operational
  hardening before public account launch.

## Slice 3: points game, prompt cost, and on-chain shop payments

Implemented in `site_v2`; all monetary routes remain server-authoritative.
On-chain deposits and withdrawals are disabled by default and have not been
connected to a live wallet.

### Models

- `mn2_game.GameSession`, `GameClaim`, and per-user `GameRateLimit`: UUID
  sessions, monotonically sequenced idempotent claim records, and a persisted
  token bucket shared across every session for that user.
- `mn2_ai_tools.ModelPricing`, `PromptQuote`, and `Generation`: configured
  per-model point prices, short-lived prompt-hash-bound quotes, tokenizer/cost
  snapshots, and one generation per quote.
- `mn2_shop.Order`: `pending_payment` status plus an internal-points or MN2
  payment method.
- `mn2_rpc.MN2Payment` and `WithdrawalRequest`: unique order deposit addresses,
  payment/confirmation state, and durable withdrawal approval/send/reconcile
  states.

### Endpoints

- `GET /game/`, `POST /game/api/session/start/`, `GET /game/api/status/`, and
  `POST /game/api/claim/`.
- `GET /ai-tools/`, `POST /ai-tools/api/quote/`, and
  `POST /ai-tools/api/generate/`.
- Existing `POST /shop/checkout/` now accepts the optional `mn2_onchain` rail;
  `GET /shop/orders/<id>/` displays the address and QR code, and
  `POST /shop/orders/<id>/verify-payment/` checks received and confirmed funds.
- `GET|POST /rpc/withdrawals/` creates/list requests;
  staff-only `POST /rpc/withdrawals/<uuid>/approve/` and
  `/rpc/withdrawals/<uuid>/reject/` approve/send or reject/refund large
  withdrawals.

### Safety and verification

- Game rewards ignore client-reported timing/reward values, cap batch size,
  rate-limit across sessions, enforce a daily ceiling, and use claim IDs plus
  ledger references for replay safety.
- AI quotes use `tiktoken` when available (with an explicit Unicode fallback),
  are bound to a prompt hash and expire after five minutes. Generation reserves
  the quoted maximum atomically, charges actual token usage, and refunds unused
  points or provider failures. `AI_PROVIDER=mock` is the safe local default.
- Shop payments use loopback-only RPC at the configured port, a unique
  `getnewaddress` address, `getreceivedbyaddress` confirmation checks, expiry,
  inventory reservation, idempotent fulfillment, and a reorg flag. Expired
  partial deposits and reorgs require wallet/admin reconciliation; automatic
  refunds are intentionally not attempted.
- Withdrawals validate the destination before reservation, enforce minimum,
  daily ceiling, cooldown, and staff approval threshold, then debit points
  transactionally before any `sendtoaddress` call. Ambiguous RPC send failures
  stay `unknown` with the debit reserved; never retry or refund automatically.
- Environment gates: `MN2_PAYMENTS_ENABLED=false` and
  `MN2_WITHDRAWALS_ENABLED=false` by default. Configure `POINTS_PER_MN2`,
  confirmation/cooldown/limit settings, loopback `RPC_USER`/`RPC_PASSWORD`,
  and AI provider settings before a controlled staging exercise.
- Mocked game, generation, shop-payment, and withdrawal tests cover claims,
  duplicate/replay behavior, cost/refund handling, confirmation/reorg states,
  insufficient funds, invalid addresses, approval, cooldown, and RPC outages.

## Slice 4: Production Ubuntu deployment and hardening

The local deployment bundle is ready; execute staging and production only
after Slice 3 has passed acceptance and an operator approves the deployment:

1. Provision Ubuntu 24.04 and a dedicated unprivileged Django service account;
   bind `masternoder2d` RPC to loopback only and restrict credentials/files.
2. Deploy Django behind Nginx and Gunicorn; configure systemd for least
   privilege, restart policy, environment-file permissions, bounded workers,
   timeouts, and graceful shutdown.
3. Configure HTTPS, secure cookies, CSRF trusted origins, allowed hosts,
   security headers, static assets, structured logs, and secret rotation.
4. Configure PostgreSQL backups and restore drills; run migrations as an
   explicit release step with rollback and health checks.
5. Add operational monitoring/reconciliation for pending deposits, expired
   partial payments, reorgs, and `unknown` withdrawals; validate alerting and
   incident procedures.
6. Exercise staging deploy/rollback, daemon outage behavior, Nginx/Gunicorn/
   systemd restart behavior, and payment/withdrawal testnet workflows before
   any production toggle or DNS cutover.

## Current progress and deployment boundary

- [x] Inspect legacy app, shop, account, RPC, clicker and encoder code.
- [x] Choose a parallel Django replacement with fresh accounts; keep Flask
  available until staged cutover.
- [x] Add isolated dependencies in `requirements-newsite.txt`.
- [x] Build fresh registration/login/profile flows and verify Slice 1.
- [x] Implement Slice 2; 17 targeted tests pass, migrations apply, and Django
  system/migration checks are clean.
- [x] Import all 472 legacy seed/configured listings; verify reruns update
  rather than duplicate and preserve an admin-set point price.
- [ ] Add production email verification, password reset, and hardening.
- [x] Implement Slice 3 features behind safe defaults and verify with mocked
  RPC and Django tests; live-wallet enablement remains a separate approval.
- [x] Prepare Slice 4 settings, environment template, Ubuntu systemd/Nginx
  artifacts, and deployment runbook.
- [x] Verify `check --deploy` with production security flags,
  `collectstatic --noinput --dry-run`, and all 43 site tests.
- [ ] Deploy Slice 4 to staging and validate restart, backup/restore, HTTPS,
  firewall isolation, and rollback.

No secrets were handled and no server connection/deployment was attempted. Keep
root passwords and private keys out of chat.

The production-mode Django `check --deploy` reports no issues when run with the
full HSTS policy flags. The example environment intentionally leaves HSTS
subdomain inclusion and browser preload disabled until every subdomain's HTTPS
coverage and the desired preload policy are confirmed; Django will warn about
those two settings if they remain disabled during a deployment check.
