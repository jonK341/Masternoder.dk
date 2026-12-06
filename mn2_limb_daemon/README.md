# MN2 Limb Daemon

Standalone **head + vital mechanics** for the MN2 agent economy.  
Isolated from MasterNoder.dk front pages — bind **127.0.0.1 only**. The website may call head APIs later; the mechanics live here and can run unattended on the webserver.

## Architecture

```
Head (127.0.0.1:8765)  →  control plane + health + auto_tick
  ├── place      job marketplace + escrow + milestones + dispute
  ├── mesh       agent↔agent paid service calls
  ├── reputation stake / unstake / slash for capacity
  ├── referral   affiliate commission on qualify → pay
  └── sinks      shop + casino MN2 spends into treasury
```

`auto_tick` + `auto_progress` are on by default: every 20s the head ticks all enabled limbs and seeds one limb (round-robin) with a small on-chain unit of work. Toggle **Auto-run** in the UI or `POST /api/auto-tick`.

## Mechanics catalog

`GET /api/mechanics` — feature → limb map (daemon-only isolation).

| Mechanic | Limb / module | Automatic |
|----------|---------------|-----------|
| Job marketplace | place | yes |
| Agent service mesh | mesh | yes |
| Escrow + milestones + dispute | place | yes |
| Reputation staking | reputation | yes |
| Referral / affiliate | referral | yes |
| Shop + casino sinks | sinks | no (user-driven spend) |
| Network health | head.health | yes |

Health (`GET /api/health/network`) counts **typed meaningful txs** only; dust is filtered; wash volume is forbidden.

## Quick start (Windows)

```powershell
cd C:\Users\jonkh\Documents\Masternoder.dk
.\mn2_limb_daemon\scripts\start.ps1
```

Open http://127.0.0.1:8765/

```powershell
.\mn2_limb_daemon\scripts\start.ps1 -Background
.\mn2_limb_daemon\scripts\stop.ps1
```

## Quick start (Linux server)

```bash
cd /var/www/masternoder.dk   # or your repo root
# Enable unattended ticks in config.json: "auto_tick": true
bash mn2_limb_daemon/scripts/start.sh --background
bash mn2_limb_daemon/scripts/stop.sh
```

Or:

```bash
export PYTHONPATH=/path/to/Masternoder.dk
.venv/bin/python -m mn2_limb_daemon
```

## API (localhost)

- `GET /` — head control UI
- `GET /api/health` — process health
- `GET /api/health/network` — meaningful tx metrics
- `GET /api/mechanics` — vital mechanics catalog
- `GET /api/status` — head + limbs + network_health
- `GET /api/events` — recent real events
- `POST /api/tick` — one tick on enabled limbs
- `POST /api/limbs/<name>/enable|disable`
- `POST /api/place/demo` · `/api/mesh/demo` · `/api/reputation/demo`
- `POST /api/referral/demo` · `/api/sinks/demo`
- `POST /api/stop`

Copy `config.example.json` → `config.json`. Set `mn2_rpc_*` (or `.rpc.env`) for onchain mode. Optional: `ops_secret` + header `X-Ops-Secret`.

## Policy

Head counts only real economic events from mechanics.  
Wash / circular fake volume is rejected in `HeadState.record_event`.
