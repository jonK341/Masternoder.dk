# Hosting page / fleet TODO

Date: 2026-12-08 (Europe/Copenhagen)  
Source: prod audit (`logs/hosting_audit_remote.txt`, `logs/hosting_daemon_fix.txt`)

## Done this session
- [x] Diagnose `/hosting/` (200) vs missing hub markup — page was marketing-only while `hosting-hub.js` + `hosting-ui.css` sat unused
- [x] Rebuild `/hosting/index.html` as full hub (Overview / Rent / Fleet / Network / Orders / FAQ) and deploy
- [x] Add public `GET /api/mn2/masternode/health` (hub status pill) — route registered
- [x] Fix provision script +x; upload soft-stop / BDB recover (CRLF-stripped)
- [x] Recover `masternoder2d` to healthy RPC (height ~1,115,966)
- [x] Run `bring_rented_masternodes_online` — moved `platform-mn-2..5` **queued → provisioning**
- [ ] **Cannot finish startmasternode** until collateral UTXOs exist (blocker below)

## P0 — Ops / fleet (blocks “start rented nodes”)
1. **Fund platform wallet for collateral** — live balance ~**3,600 MN2** vs **5,000 MN2 required per slot**. `list_collateral_outputs` count=0; four hosts stuck in `provisioning` with `no_collateral`. Need deposit/top-up (≥20,000 MN2 for all four, or at least 5,000 to start one) then create exact 5k UTXOs.
2. **Restore `masternode.conf` privkeys** — ping failed: `no privkey for primary_ping_alias platformmn2`. Without aliases+privkeys, multi-ping / activetime won’t stick after collateral attaches.
3. **Re-run bring-online + `mn2_start_masternode.py --all-from-conf`** once collateral + conf exist.
4. **Watch SEGV regression** — daemon had `bitcoin-httpworker` core dumps earlier; keep soft-stop/BDB recover ready.
5. **Provision cron** — historical Permission denied flood; re-check cron.d user + `MN2_OPS_SECRET` after collateral is ready.
6. **Keep uWSGI disabled** — it was still bound to `:5000`/`:5001` while Gunicorn “restarted”, so deploys never served (fixed this session: stop/disable `uwsgi-vidgenerator*`).

## P1 — Hosting page product
1. **Wire live daemon outage banner** — when health ≠ healthy, show “Fleet provisioning paused (daemon down)” on Overview + Rent (don’t imply instant go-live).
2. **Orders file path** — `data/mn2_masternode_orders.json` missing on prod; confirm checkout writers create it and My orders tab isn’t empty for real payers.
3. **Shop ↔ Hosting parity** — keep Rent tab rails in sync with Shop MN2 hosting checkout (price, sold-out, Tier B bundle).
4. **Auth gate copy** — guest users should see clear CTA to `/profile` before pay-coins / pay-mn2.
5. **Explorer deep-link** — `initExplorerUpgrades()` already enhances explorer; verify `/explorer?tab=masternodes` loads `hosting-hub.js`.

## P2 — Hardening / polish
1. Add provision jsonl structured log (`logs/mn2_masternode_provision.jsonl`) instead of only stdout append failures.
2. Surface `missing_host_rows` / paid-order sync on Ops hosting panel.
3. Capacity Discord alert already exists — verify threshold + cooldown after recover.
4. Document runbook: soft-stop → BDB recover → start → bring-online → startmasternode (link from `/ops`).
5. Consider Postgres later for host/order ledger (JSON registry is fine at current size).

## Known gaps from logs (not fixed by UI alone)
| Finding | Impact |
|---------|--------|
| `masternoder2d` SEGV core dumps | Cannot ping / start fleet |
| 4 queued hosts, no collateral txids | “Newly rented” slots stay offline |
| Provision cron Permission denied (historical) | Auto-provision never ran |
| Orders JSON missing | My orders / paid restore incomplete |
| Hub JS not mounted on `/hosting/` (until this rebuild) | Rent/Fleet/Orders tabs dead |
| Missing `/api/mn2/masternode/health` (until this session) | Health pill never updated |

## Verify checklist
```bash
curl -s https://masternoder.dk/hosting/ | head
curl -s http://127.0.0.1:5000/api/mn2/masternode/health
curl -s http://127.0.0.1:5000/api/mn2/masternode/service
systemctl is-active masternoder2d
/opt/masternoder2d/masternoder2-cli -datadir=/var/www/html/config getblockcount
/opt/masternoder2d/masternoder2-cli -datadir=/var/www/html/config getmasternodecount
```
