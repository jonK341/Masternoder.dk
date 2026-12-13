# NFT chain mints

The NFT hub (/nft) mints one new NFT every N MN2 blocks. The mint is pulled by the site, not pushed by a daemon, and
it is idempotent: the same block never produces two NFTs. These are site-issued editions (off-chain metadata kept in
the same registry as the rest of /nft). Nothing is sent on the MN2 chain.

## When a block mints

- Cadence: every 500 blocks by default, about 7 hours at the current ~50 s block time (env `NFT_CHAIN_MINT_INTERVAL`, 10..1,000,000).
- A height H is eligible when `H % interval == 0` and the chain tip is at least H + 6 (env `NFT_CHAIN_MINT_CONFIRMATIONS`).
  Waiting for confirmations means a reorg cannot change the hash an NFT was seeded from.
- Milestones: every 10,000th block (env `NFT_CHAIN_MILESTONE_INTERVAL`) is at least epic; every 100,000th is legendary.
- First run: there is no back-fill of old blocks. The first sync mints the latest eligible height, then follows the chain.
  `NFT_CHAIN_MINT_START_HEIGHT` can start earlier (rounded up to the next multiple of the interval).
- Catch-up after downtime mints the missed heights oldest first, at most 5 per call, so the serials stay in block order.
- A missing block hash never skips a height: the cursor only moves past a height that was minted.
- `NFT_CHAIN_MINT_ENABLED=0` switches it off (the page then says so).

## What gets generated (generator v1)

```
seed   = sha256("mn2-nft-v1|<height>|<block hash>")
stream = sha256(seed + ":" + counter) read as 32-bit ints (no random module, stable across Python versions)
roll   = 0..9999  ->  legendary 1%, epic 4%, rare 13%, uncommon 27%, common 55%
traits = hue, accent hue, 8x4 mirrored pixel pattern, pattern style, name, aura
```

The art is an SVG rendered on request from the stored traits (/api/nft/chain/art/<height>.svg), cached for a day.
Anyone can re-derive an NFT from its block hash. Changing the generator means bumping `GENERATOR_VERSION`
(old editions keep the version they were minted with).

## Where it is stored

Chain NFTs are rows in `data/nft_exchange_state.json` (the existing registry) with `mint_source: "chain"`,
edition id `nft-chain-block#<height>` and the block hash, seed, rarity, traits and claim price. A `chain` object holds the
cursor (last minted height, count, last sync time and error). Because they live in the same registry, claimed chain
NFTs can be listed, resold, equipped as an avatar and shown in wallets like any other edition.

## Concurrency (several gunicorn workers)

Every read-modify-write of the registry now takes `_LOCK`, which is a thread lock plus an exclusive `flock` on
`data/nft_exchange_state.lock`. The edition id is unique per height and checked under the lock, so two workers calling sync
at the same moment mint once. Writes go through a per-writer temp file with fsync, keep the previous good file as
`.bak`, and a damaged file is copied to `.corrupt-<time>` and recovered from `.bak` instead of being treated as empty.

## How it is triggered (pull-based, no new daemon)

1. The /nft page calls GET `/api/nft/chain/status` on load and every 30 s while visible. That call runs `sync()`, which is
   throttled to once per 20 s across all workers (timestamp in the registry) and reads only `getblockcount` and `getblockhash`.
2. POST `/api/nft/chain/sync` runs the same idempotent sync (anyone may call it; it can only mint heights that are already final).
3. Optional cron: `python scripts/nft_chain_mint.py` (`--dry-run` only reports). Not installed by this change. If you want it:
   `*/10 * * * * root cd /var/www/html && .venv/bin/python scripts/nft_chain_mint.py >> /var/log/nft-chain-mint.log 2>&1`

If the daemon is unreachable the height falls back to chainz.cryptoid.info for the countdown only; nothing is minted
without a block hash from the daemon.

## API

| Route | Purpose |
| --- | --- |
| GET /api/nft/chain/status | tip, next mint height, blocks remaining, ETA, totals, rarity counts, latest mints (also pulls a sync) |
| GET /api/nft/chain/mints?limit&offset&rarity&owner=unclaimed | gallery |
| GET /api/nft/chain/mint/<height> | one mint with seed and traits |
| GET /api/nft/chain/art/<height>.svg | the art |
| POST /api/nft/chain/sync | idempotent pull-mint |
| POST /api/nft/chain/claim {edition_id} | buy a house-owned chain NFT with shop coins (signed-in session) |

## Ownership and coins

A fresh chain NFT is owned by `house:chain`. A signed-in user claims it for shop coins; claim prices are
common 150, uncommon 300, rare 600, epic 1200, legendary 3000 (`CLAIM_PRICE_COINS`). The debit is
`unified_points_db.spend_points` (atomic balance check and write). There are no direct balance writes. The claim is
recorded as a primary trade, then the NFT resells on the normal coin book with the usual 5% house fee.

## Other /nft fixes in the same change

- Coin-spending and ownership routes (buy-coins, buy, list, cancel, equip-avatar, claim) now use the signed-in session.
  Before, a `user_id` in the request body won over the session, so any visitor could spend another account's coins or
  list its editions. A body id that differs from the session is a 403; no session is a 401. Ids starting `house:` or `agent:` are refused.
- Primary and resale coin debits use atomic `spend_points` instead of a balance read followed by a negative add.
- The registry lock covers all workers (see above). Trader-agent wallet bootstrap is checked under the lock, so two
  workers cannot both mint the first edition for the same agent.
- `nft_bp` was only registered when `LITE_APP=1`; it is now also registered in the full blueprint list.
- A junk `?limit=` no longer returns a 500.
- The page escapes every API value before putting it in the DOM, tolerates one failing endpoint, guards double clicks,
  explains sign-in and coin errors, and finds the user id the same way as the rest of the site.

## Deploy

1. `git pull` on the server, then reload both gunicorn units (the nft page and `static/js/nft-hub.js`, `static/css/nft-hub.css`, `nft/index.html`
   are static files: nginx serves `/var/www/html/nft/index.html` directly, so the pull must update that file).
2. No migration, no nginx change, no daemon. The first page load (or the cron script) mints the latest eligible block.
3. Check: `curl -s https://masternoder.dk/api/nft/chain/status` shows `total_minted` 1 and a countdown.
4. Roll back by setting `NFT_CHAIN_MINT_ENABLED=0` and reloading gunicorn; minted NFTs stay in the registry.

## Tests

`tests/unit/test_nft_chain_mint.py` (generation, rarity, SVG, sync idempotency, confirmations, catch-up, missing hash,
throttle, countdown, six parallel processes, cross-process lock, corrupt-file recovery, claim, routes and session checks).
