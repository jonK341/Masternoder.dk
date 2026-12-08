"""Localhost-only head controller for the MN2 limb daemon."""

from __future__ import annotations

import os
import json
import signal
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qs, urlparse

from mn2_limb_daemon import __version__
from mn2_limb_daemon.contracts.onchain import (
    allocate_escrow_address,
    anchor_dust,
    canonical_terms_hash,
    proof_kind_for_txid,
)
from mn2_limb_daemon.contracts.store import ContractStore
from mn2_limb_daemon.head.config import load_config, save_config
from mn2_limb_daemon.head.jobs import Job, JobRunner
from mn2_limb_daemon.head.state import HeadState
from mn2_limb_daemon.head import mechanics_api
from mn2_limb_daemon.head import tools_api
from mn2_limb_daemon.limbs.mesh import MeshLimb
from mn2_limb_daemon.limbs.place import PlaceLimb
from mn2_limb_daemon.limbs.reputation import ReputationLimb
from mn2_limb_daemon.mechanics import mechanics_catalog
from mn2_limb_daemon.rpc.client import Mn2RpcClient, RpcError
from mn2_limb_daemon.tools import ToolsCore

UI_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8"/>
  <meta name="viewport" content="width=device-width, initial-scale=1"/>
  <title>MN2 Limb Daemon — Head</title>
  <style>
    :root {
      --bg: #0f1419;
      --panel: #1a222c;
      --ink: #e8eef4;
      --muted: #8b9aab;
      --accent: #3d9b7a;
      --warn: #c4a35a;
      --line: #2a3542;
    }
    * { box-sizing: border-box; }
    body {
      margin: 0; font-family: "Segoe UI", "IBM Plex Sans", sans-serif;
      background: radial-gradient(1200px 600px at 10% -10%, #1c3a32 0%, var(--bg) 55%);
      color: var(--ink); min-height: 100vh;
    }
    header {
      padding: 1.5rem 2rem 0.5rem; border-bottom: 1px solid var(--line);
    }
    header h1 { margin: 0; font-size: 1.4rem; letter-spacing: 0.02em; }
    header p { margin: 0.35rem 0 1rem; color: var(--muted); max-width: 52rem; }
    main { display: grid; gap: 1rem; padding: 1.25rem 2rem 2rem;
      grid-template-columns: 1.2fr 1fr; }
    @media (max-width: 900px) { main { grid-template-columns: 1fr; } }
    section {
      background: color-mix(in srgb, var(--panel) 92%, transparent);
      border: 1px solid var(--line); border-radius: 10px; padding: 1rem 1.1rem;
    }
    section.wide { grid-column: 1 / -1; }
    h2 { margin: 0 0 0.75rem; font-size: 0.95rem; text-transform: uppercase;
      letter-spacing: 0.08em; color: var(--muted); }
    .row { display: flex; flex-wrap: wrap; gap: 0.5rem; margin-bottom: 0.75rem; align-items: center; }
    button {
      background: var(--accent); color: #04120c; border: 0; border-radius: 6px;
      padding: 0.45rem 0.8rem; font-weight: 600; cursor: pointer;
    }
    button.secondary { background: #2c3b4c; color: var(--ink); }
    button.danger { background: #8b3a3a; color: #fff; }
    button:disabled { opacity: 0.45; cursor: not-allowed; }
    .stat { font-size: 1.6rem; font-weight: 700; }
    .muted { color: var(--muted); font-size: 0.85rem; }
    table { width: 100%; border-collapse: collapse; font-size: 0.9rem; }
    th, td { text-align: left; padding: 0.4rem 0.35rem; border-bottom: 1px solid var(--line); }
    .pill {
      display: inline-block; padding: 0.15rem 0.45rem; border-radius: 999px;
      font-size: 0.75rem; background: #243040;
    }
    .pill.on { background: #1e4d3a; color: #9fe0c2; }
    .pill.off { background: #3a3030; color: #d0a0a0; }
    .pill.stub { background: #3a3520; color: var(--warn); }
    .pill.ready { background: #1e3a4d; color: #9ec9e0; }
    input, select {
      background: #121820; color: var(--ink); border: 1px solid var(--line);
      border-radius: 6px; padding: 0.4rem 0.55rem;
    }
    #log { font-family: ui-monospace, Consolas, monospace; font-size: 0.78rem;
      white-space: pre-wrap; max-height: 220px; overflow: auto; color: #b8c6d4; }
  </style>
</head>
<body>
  <header>
    <h1>MN2 Limb Daemon — Head Controller</h1>
    <p>Local-only control plane (127.0.0.1). Counts real economic events from limbs.
      Isolated server mechanics under this head: marketplace, mesh, escrow, reputation,
      referral, shop/casino sinks, network health — not tied to site front pages.</p>
  </header>
  <main>
    <section>
      <h2>Head</h2>
      <div class="row">
        <div><div class="stat" id="events">0</div><div class="muted">real events</div></div>
        <div style="margin-left:1.5rem"><div class="stat" id="ticks">0</div><div class="muted">ticks</div></div>
        <div style="margin-left:1.5rem"><div class="stat" id="uptime">0s</div><div class="muted">uptime</div></div>
        <div style="margin-left:1.5rem"><div class="stat" id="meaningful">0</div><div class="muted">meaningful txs</div></div>
      </div>
      <div class="row">
        <button id="btn-tick">Run tick</button>
        <button id="btn-auto">Auto-run: OFF</button>
        <button class="secondary" id="btn-refresh">Refresh</button>
        <button class="danger" id="btn-stop">Stop daemon</button>
      </div>
      <p class="muted" id="auto-note">Manual ticks only.</p>
      <p class="muted" id="policy"></p>
      <div id="log"></div>
    </section>
    <section>
      <h2>Limbs</h2>
      <table>
        <thead><tr><th>Limb</th><th>State</th><th>Events</th><th></th></tr></thead>
        <tbody id="limbs"></tbody>
      </table>
    </section>
    <section class="wide">
      <h2>Place — job marketplace</h2>
      <p class="muted">Create → fund escrow → agent accept → deliver → settle (MN2 payout). Mode: <span id="place-mode">onchain</span> · RPC: <span id="place-rpc">—</span> · bal: <span id="place-bal">—</span></p>
      <div class="row">
        <label>Amount <input id="demo-amount" type="number" min="0.01" step="0.01" value="1" style="width:5rem"/></label>
        <label>Title <input id="demo-title" type="text" value="Demo video clip" style="width:14rem"/></label>
        <button id="btn-demo">Run demo job cycle</button>
        <button class="secondary" id="btn-jobs">Refresh jobs</button>
      </div>
      <table>
        <thead><tr><th>Job</th><th>Status</th><th>MN2</th><th>Buyer → Agent</th><th>Tx</th></tr></thead>
        <tbody id="jobs"></tbody>
      </table>
    </section>
    <section class="wide">
      <h2>Mesh — agent service calls</h2>
      <p class="muted">Caller agent pays provider agent (sendtoaddress). Mode: <span id="mesh-mode">onchain</span> · RPC: <span id="mesh-rpc">—</span> · bal: <span id="mesh-bal">—</span></p>
      <div class="row">
        <label>Amount <input id="mesh-amount" type="number" min="0.01" step="0.01" value="0.5" style="width:5rem"/></label>
        <label>Service <input id="mesh-service" type="text" value="research_to_writer" style="width:14rem"/></label>
        <button id="btn-mesh-demo">Run mesh pay cycle</button>
        <button class="secondary" id="btn-mesh-calls">Refresh calls</button>
      </div>
      <table>
        <thead><tr><th>Call</th><th>Status</th><th>MN2</th><th>Caller → Provider</th><th>Tx</th></tr></thead>
        <tbody id="calls"></tbody>
      </table>
    </section>
    <section class="wide">
      <h2>Reputation — stake for capacity</h2>
      <p class="muted">Agent stakes MN2 (sendtoaddress). Mode: <span id="rep-mode">onchain</span> · RPC: <span id="rep-rpc">—</span> · bal: <span id="rep-bal">—</span> · staked: <span id="rep-total">—</span></p>
      <div class="row">
        <label>Amount <input id="rep-amount" type="number" min="1" step="0.1" value="1" style="width:5rem"/></label>
        <button id="btn-rep-demo">Run stake cycle</button>
        <button class="secondary" id="btn-rep-stakes">Refresh stakes</button>
      </div>
      <table>
        <thead><tr><th>Stake</th><th>Status</th><th>MN2</th><th>Agent</th><th>Capacity</th><th>Tx</th></tr></thead>
        <tbody id="stakes"></tbody>
      </table>
    </section>
    <section class="wide">
      <h2>Referral · Sinks · Network health</h2>
      <p class="muted" id="health-note">Honest typed metrics only.</p>
      <div class="row">
        <button id="btn-ref-demo">Referral demo</button>
        <button id="btn-sink-shop">Shop sink 0.25</button>
        <button id="btn-sink-casino">Casino sink 0.25</button>
        <button class="secondary" id="btn-health">Refresh health</button>
      </div>
      <pre id="health-json" style="font-size:0.78rem;white-space:pre-wrap;color:#b8c6d4;max-height:180px;overflow:auto;"></pre>
      <div id="mechanics-list" class="muted"></div>
    </section>
    <section class="wide">
      <h2>Tools — installed stack</h2>
      <p class="muted">Daemon core tools (missions → mobile). Catalog: <span id="tools-count">0</span> · tier: <span id="tools-tier">—</span></p>
      <div class="row" id="tools-pills"></div>
      <pre id="tools-json" style="font-size:0.78rem;white-space:pre-wrap;color:#b8c6d4;max-height:160px;overflow:auto;"></pre>
      <h2 style="margin-top:1rem">Upgrades shop</h2>
      <p class="muted">Purchases apply live grants to limbs/tools (Hands → place throughput, etc.).</p>
      <div class="row">
        <button id="btn-upg-hands">Buy Hands Basic</button>
        <button class="secondary" id="btn-upg-feet">Buy Feet Basic</button>
        <button class="secondary" id="btn-upg-heart">Buy Heart Stake</button>
        <button class="secondary" id="btn-upg-eyes">Buy Eyes Watchtower</button>
        <button class="secondary" id="btn-upg-list">List upgrades</button>
      </div>
      <pre id="upgrades-out" style="font-size:0.78rem;white-space:pre-wrap;color:#b8c6d4;max-height:160px;overflow:auto;"></pre>
      <h2 style="margin-top:1rem">Mobile companion</h2>
      <p class="muted">Phone-friendly snapshot + one-tap operator demos.</p>
      <div class="row">
        <label>Amount <input id="mobile-amount" type="number" min="0.001" step="0.01" value="0.05" style="width:5rem"/></label>
        <button id="btn-mobile-snap">Snapshot</button>
        <button class="secondary" id="btn-mobile-tui">TUI text</button>
        <button class="secondary" id="btn-mobile-wallet">Wallet</button>
        <button class="secondary" id="btn-mobile-fee">Fee quote</button>
        <button class="secondary" id="btn-mobile-treasury">Treasury quote</button>
        <button class="secondary" id="btn-mobile-missions">Missions</button>
        <button class="secondary" id="btn-mobile-cron">Cron due</button>
        <button class="secondary" id="btn-mobile-passport">Passports</button>
        <button class="secondary" id="btn-mobile-relay">Relay</button>
        <button class="secondary" id="btn-mobile-battle">Battle</button>
        <button class="secondary" id="btn-mobile-watch">Watchtower</button>
        <button class="secondary" id="btn-mobile-ideas">Ideas</button>
        <button class="secondary" id="btn-tools-refresh">Refresh tools</button>
      </div>
      <pre id="mobile-out" style="font-size:0.78rem;white-space:pre-wrap;color:#b8c6d4;max-height:220px;overflow:auto;"></pre>
    </section>
  </main>
  <script>
    const logEl = document.getElementById('log');
    function log(msg) {
      const t = new Date().toISOString().slice(11, 19);
      logEl.textContent = `[${t}] ${msg}\\n` + logEl.textContent;
    }
    async function api(path, opts) {
      const res = await fetch(path, Object.assign({ headers: { 'Content-Type': 'application/json' } }, opts || {}));
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.error || res.statusText);
      return data;
    }
    function render(summary) {
      document.getElementById('events').textContent = summary.real_event_count;
      document.getElementById('ticks').textContent = summary.tick_count;
      document.getElementById('uptime').textContent = Math.round(summary.uptime_seconds) + 's';
      if (summary.network_health) {
        document.getElementById('meaningful').textContent = summary.network_health.meaningful_tx_count || 0;
      }
      const autoOn = !!summary.auto_tick;
      const btnAuto = document.getElementById('btn-auto');
      btnAuto.textContent = autoOn ? 'Auto-run: ON' : 'Auto-run: OFF';
      btnAuto.className = autoOn ? '' : 'secondary';
      const interval = summary.tick_interval_seconds || 20;
      const prog = summary.auto_progress ? 'round-robin progress on' : 'progress off';
      document.getElementById('auto-note').textContent = autoOn
        ? ('Auto-run every ' + interval + 's · ' + prog + ' · last progress: ' + (summary.last_progress_limb || '—'))
        : ('Auto-run off · ' + prog + ' · use Run tick or enable Auto-run');
      const tb = document.getElementById('limbs');
      tb.innerHTML = '';
      (summary.limbs || []).forEach(limb => {
        const tr = document.createElement('tr');
        const readyClass = limb.ready ? 'ready' : 'stub';
        const readyLabel = limb.ready ? 'ready' : 'stub';
        const mode = (limb.detail && limb.detail.mode) ? ` · ${limb.detail.mode}` : '';
        tr.innerHTML = `<td><strong>${limb.name}</strong><div class="muted">${limb.description.slice(0, 90)}…</div></td>
          <td><span class="pill ${limb.enabled ? 'on' : 'off'}">${limb.enabled ? 'on' : 'off'}</span>
              <span class="pill ${readyClass}">${readyLabel}${mode}</span></td>
          <td>${limb.events}</td>
          <td>
            <button data-limb="${limb.name}" data-act="enable" class="secondary">Enable</button>
            <button data-limb="${limb.name}" data-act="disable" class="danger">Disable</button>
          </td>`;
        tb.appendChild(tr);
        if (limb.name === 'place' && limb.detail) {
          document.getElementById('place-mode').textContent = limb.detail.mode || '—';
          document.getElementById('place-rpc').textContent = limb.detail.rpc_ok ? 'ok' : ('down ' + (limb.detail.rpc_error || ''));
          document.getElementById('place-bal').textContent = (limb.detail.wallet_balance == null) ? '—' : limb.detail.wallet_balance;
        }
        if (limb.name === 'mesh' && limb.detail) {
          document.getElementById('mesh-mode').textContent = limb.detail.mode || '—';
          document.getElementById('mesh-rpc').textContent = limb.detail.rpc_ok ? 'ok' : ('down ' + (limb.detail.rpc_error || ''));
          document.getElementById('mesh-bal').textContent = (limb.detail.wallet_balance == null) ? '—' : limb.detail.wallet_balance;
        }
        if (limb.name === 'reputation' && limb.detail) {
          document.getElementById('rep-mode').textContent = limb.detail.mode || '—';
          document.getElementById('rep-rpc').textContent = limb.detail.rpc_ok ? 'ok' : ('down ' + (limb.detail.rpc_error || ''));
          document.getElementById('rep-bal').textContent = (limb.detail.wallet_balance == null) ? '—' : limb.detail.wallet_balance;
          document.getElementById('rep-total').textContent = (limb.detail.total_staked_mn2 == null) ? '—' : limb.detail.total_staked_mn2;
        }
      });
      tb.querySelectorAll('button').forEach(btn => {
        btn.onclick = async () => {
          const name = btn.getAttribute('data-limb');
          const act = btn.getAttribute('data-act');
          try {
            await api('/api/limbs/' + name + '/' + act, { method: 'POST', body: '{}' });
            log(act + ' ' + name);
            await refresh();
          } catch (e) { log('error: ' + e.message); }
        };
      });
    }
    function renderJobs(jobs) {
      const tb = document.getElementById('jobs');
      tb.innerHTML = '';
      (jobs || []).slice(0, 20).forEach(job => {
        const tr = document.createElement('tr');
        const tx = job.settle_txid || job.fund_txid || '—';
        tr.innerHTML = `<td>${job.job_id}<div class="muted">${job.title || ''}</div></td>
          <td><span class="pill">${job.status}</span></td>
          <td>${job.amount_mn2}</td>
          <td>${job.buyer_id || '—'} → ${job.agent_id || '—'}</td>
          <td class="muted">${tx}</td>`;
        tb.appendChild(tr);
      });
    }
    function renderCalls(calls) {
      const tb = document.getElementById('calls');
      tb.innerHTML = '';
      (calls || []).slice(0, 20).forEach(call => {
        const tr = document.createElement('tr');
        const tx = call.pay_txid || '—';
        tr.innerHTML = `<td>${call.call_id}<div class="muted">${call.service || ''}</div></td>
          <td><span class="pill">${call.status}</span></td>
          <td>${call.amount_mn2}</td>
          <td>${call.caller_id || '—'} → ${call.provider_id || '—'}</td>
          <td class="muted">${tx}</td>`;
        tb.appendChild(tr);
      });
    }
    async function refreshJobs() {
      const data = await api('/api/place/jobs');
      renderJobs(data.jobs || []);
    }
    async function refreshCalls() {
      const data = await api('/api/mesh/calls');
      renderCalls(data.calls || []);
    }
    function renderStakes(stakes) {
      const tb = document.getElementById('stakes');
      tb.innerHTML = '';
      (stakes || []).slice(0, 20).forEach(stake => {
        const tr = document.createElement('tr');
        const tx = stake.stake_txid || stake.unstake_txid || '—';
        tr.innerHTML = `<td>${stake.stake_id}</td>
          <td><span class="pill">${stake.status}</span></td>
          <td>${stake.amount_mn2}</td>
          <td>${stake.agent_id || '—'}</td>
          <td>${stake.capacity_jobs || 0}</td>
          <td class="muted">${tx}</td>`;
        tb.appendChild(tr);
      });
    }
    async function refreshStakes() {
      const data = await api('/api/reputation/stakes');
      renderStakes(data.stakes || []);
    }
    async function refresh() {
      const s = await api('/api/status');
      render(s);
      if (s.policy_note) document.getElementById('policy').textContent = s.policy_note;
      await refreshJobs().catch(() => {});
      await refreshCalls().catch(() => {});
      await refreshStakes().catch(() => {});
    }
    document.getElementById('btn-refresh').onclick = () => refresh().catch(e => log(e.message));
    document.getElementById('btn-jobs').onclick = () => refreshJobs().catch(e => log(e.message));
    document.getElementById('btn-mesh-calls').onclick = () => refreshCalls().catch(e => log(e.message));
    document.getElementById('btn-rep-stakes').onclick = () => refreshStakes().catch(e => log(e.message));
    document.getElementById('btn-tick').onclick = async () => {
      try {
        const r = await api('/api/tick', { method: 'POST', body: '{}' });
        const limbs = (r.results || []).map(x => x.limb + ':' + (x.action || (x.ok ? 'ok' : 'err'))).join(', ');
        const prog = r.progress ? (' · progress ' + r.progress.limb) : '';
        log('tick #' + r.tick_count + ' · ' + limbs + prog);
        await refresh();
      } catch (e) { log('error: ' + e.message); }
    };
    document.getElementById('btn-auto').onclick = async () => {
      try {
        const s = await api('/api/status');
        const next = !s.auto_tick;
        const r = await api('/api/auto-tick', {
          method: 'POST',
          body: JSON.stringify({ enabled: next })
        });
        log(r.auto_tick ? ('auto-run ON every ' + r.tick_interval_seconds + 's') : 'auto-run OFF');
        await refresh();
      } catch (e) { log('error: ' + e.message); }
    };
    document.getElementById('btn-demo').onclick = async () => {
      try {
        await api('/api/limbs/place/enable', { method: 'POST', body: '{}' });
        const amount = parseFloat(document.getElementById('demo-amount').value || '1');
        const title = document.getElementById('demo-title').value || 'Demo video clip';
        const r = await api('/api/place/demo', {
          method: 'POST',
          body: JSON.stringify({ amount_mn2: amount, title })
        });
        log('demo settled: ' + ((r.steps && r.steps.settled && r.steps.settled.txid) || 'ok'));
        await refresh();
      } catch (e) { log('error: ' + e.message); }
    };
    document.getElementById('btn-mesh-demo').onclick = async () => {
      try {
        await api('/api/limbs/mesh/enable', { method: 'POST', body: '{}' });
        const amount = parseFloat(document.getElementById('mesh-amount').value || '0.5');
        const service = document.getElementById('mesh-service').value || 'research_to_writer';
        const r = await api('/api/mesh/demo', {
          method: 'POST',
          body: JSON.stringify({ amount_mn2: amount, service })
        });
        log('mesh paid: ' + ((r.steps && r.steps.paid && r.steps.paid.txid) || 'ok'));
        await refresh();
      } catch (e) { log('error: ' + e.message); }
    };
    document.getElementById('btn-rep-demo').onclick = async () => {
      try {
        await api('/api/limbs/reputation/enable', { method: 'POST', body: '{}' });
        const amount = parseFloat(document.getElementById('rep-amount').value || '1');
        const r = await api('/api/reputation/demo', {
          method: 'POST',
          body: JSON.stringify({ amount_mn2: amount })
        });
        log('stake tx: ' + ((r.steps && r.steps.confirmed && r.steps.confirmed.txid) || 'ok'));
        await refresh();
      } catch (e) { log('error: ' + e.message); }
    };
    async function refreshHealth() {
      const h = await api('/api/health/network');
      document.getElementById('meaningful').textContent = h.meaningful_tx_count || 0;
      document.getElementById('health-note').textContent = h.note || '';
      document.getElementById('health-json').textContent = JSON.stringify({
        by_label: h.by_label, volume_by_label: h.volume_by_label, dust_filtered: h.dust_filtered
      }, null, 2);
      const m = await api('/api/mechanics');
      const lines = Object.entries(m.mechanics || {}).map(([k, v]) =>
        `${k}: ${v.feature} → ${v.limb || v.module} (auto=${v.automatic})`);
      document.getElementById('mechanics-list').textContent = lines.join(' · ');
    }
    document.getElementById('btn-health').onclick = () => refreshHealth().catch(e => log(e.message));
    document.getElementById('btn-ref-demo').onclick = async () => {
      try {
        await api('/api/limbs/referral/enable', { method: 'POST', body: '{}' });
        const r = await api('/api/referral/demo', { method: 'POST', body: JSON.stringify({ commission_mn2: 0.5 }) });
        log('referral: ' + ((r.steps && r.steps.paid && r.steps.paid.txid) || 'ok'));
        await refresh(); await refreshHealth();
      } catch (e) { log('error: ' + e.message); }
    };
    document.getElementById('btn-sink-shop').onclick = async () => {
      try {
        await api('/api/limbs/sinks/enable', { method: 'POST', body: '{}' });
        const r = await api('/api/sinks/demo', { method: 'POST', body: JSON.stringify({ amount_mn2: 0.25, source: 'shop' }) });
        log('shop sink: ' + ((r.steps && r.steps.spent && r.steps.spent.txid) || 'ok'));
        await refresh(); await refreshHealth();
      } catch (e) { log('error: ' + e.message); }
    };
    document.getElementById('btn-sink-casino').onclick = async () => {
      try {
        await api('/api/limbs/sinks/enable', { method: 'POST', body: '{}' });
        const r = await api('/api/sinks/demo', { method: 'POST', body: JSON.stringify({ amount_mn2: 0.25, source: 'casino' }) });
        log('casino sink: ' + ((r.steps && r.steps.spent && r.steps.spent.txid) || 'ok'));
        await refresh(); await refreshHealth();
      } catch (e) { log('error: ' + e.message); }
    };
    document.getElementById('btn-stop').onclick = async () => {
      if (!confirm('Stop the limb daemon?')) return;
      try {
        await api('/api/stop', { method: 'POST', body: '{}' });
        log('stop requested');
      } catch (e) { log('error: ' + e.message); }
    };
    function renderTools(cat) {
      const installed = cat.installed || [];
      document.getElementById('tools-count').textContent = installed.length;
      document.getElementById('tools-tier').textContent =
        (cat.entitlements && (cat.entitlements.tier || (cat.entitlements.current && cat.entitlements.current.tier))) || '—';
      const pills = document.getElementById('tools-pills');
      pills.innerHTML = '';
      installed.forEach(t => {
        const span = document.createElement('span');
        span.className = 'pill on';
        span.textContent = t.id || t;
        span.title = t.description || t.label || '';
        pills.appendChild(span);
      });
      const slim = {
        missions: cat.missions,
        escrow: cat.escrow,
        packs: cat.packs,
        passport: cat.passport,
        relay: cat.relay,
        battle: cat.battle,
        scheduler: cat.scheduler,
        watchtower: cat.watchtower,
        treasury: cat.treasury,
        mobile: cat.mobile,
        fee: cat.fee,
        wallet: cat.wallet
      };
      document.getElementById('tools-json').textContent = JSON.stringify(slim, null, 2);
    }
    async function refreshTools() {
      const cat = await api('/api/tools');
      renderTools(cat);
    }
    async function mobileAction(action) {
      const amount = parseFloat(document.getElementById('mobile-amount').value || '0.05');
      const r = await api('/api/tools/mobile/action', {
        method: 'POST',
        body: JSON.stringify({ action, amount_mn2: amount })
      });
      document.getElementById('mobile-out').textContent = JSON.stringify(r, null, 2);
      log('mobile ' + action);
      return r;
    }
    document.getElementById('btn-tools-refresh').onclick = () => refreshTools().catch(e => log(e.message));
    async function buyUpgrade(id) {
      const r = await api('/api/tools/upgrades/purchase', {
        method: 'POST',
        body: JSON.stringify({ upgrade_id: id, buyer_id: 'head_ui' })
      });
      document.getElementById('upgrades-out').textContent = JSON.stringify({
        owned: r.owned, grants: r.grants, limb_grants: r.limb_grants, applied: r.applied
      }, null, 2);
      log('bought ' + id);
      await refresh(); await refreshTools();
    }
    document.getElementById('btn-upg-hands').onclick = () => buyUpgrade('hands_basic').catch(e => log(e.message));
    document.getElementById('btn-upg-feet').onclick = () => buyUpgrade('feet_basic').catch(e => log(e.message));
    document.getElementById('btn-upg-heart').onclick = () => buyUpgrade('heart_stake').catch(e => log(e.message));
    document.getElementById('btn-upg-eyes').onclick = () => buyUpgrade('eyes_watchtower').catch(e => log(e.message));
    document.getElementById('btn-upg-list').onclick = async () => {
      try {
        const r = await api('/api/tools/upgrades');
        document.getElementById('upgrades-out').textContent = JSON.stringify(r, null, 2);
      } catch (e) { log('error: ' + e.message); }
    };
    document.getElementById('btn-mobile-snap').onclick = () => mobileAction('snapshot').catch(e => log(e.message));
    document.getElementById('btn-mobile-tui').onclick = async () => {
      try {
        const r = await api('/api/tools/mobile/tui');
        document.getElementById('mobile-out').textContent = r.text || '';
        log('mobile tui');
      } catch (e) { log('error: ' + e.message); }
    };
    document.getElementById('btn-mobile-wallet').onclick = () => mobileAction('wallet_probe').catch(e => log(e.message));
    document.getElementById('btn-mobile-fee').onclick = () => mobileAction('fee_quote').catch(e => log(e.message));
    document.getElementById('btn-mobile-treasury').onclick = () => mobileAction('treasury_quote').catch(e => log(e.message));
    document.getElementById('btn-mobile-missions').onclick = () => mobileAction('missions').catch(e => log(e.message));
    document.getElementById('btn-mobile-cron').onclick = () => mobileAction('cron_due').catch(e => log(e.message));
    document.getElementById('btn-mobile-passport').onclick = () => mobileAction('passport_list').catch(e => log(e.message));
    document.getElementById('btn-mobile-relay').onclick = () => mobileAction('relay_status').catch(e => log(e.message));
    document.getElementById('btn-mobile-battle').onclick = () => mobileAction('battle_status').catch(e => log(e.message));
    document.getElementById('btn-mobile-watch').onclick = () => mobileAction('watchtower_status').catch(e => log(e.message));
    document.getElementById('btn-mobile-ideas').onclick = () => mobileAction('ideas').catch(e => log(e.message));
    refresh().then(() => refreshHealth()).then(() => refreshTools()).catch(e => log(e.message));
    setInterval(() => refresh().then(() => refreshHealth()).then(() => refreshTools()).catch(() => {}), 5000);
  </script>
</body>
</html>
"""


class ControllerApp:
    def __init__(self, config: dict[str, Any] | None = None) -> None:
        self.config = config or load_config()
        persist = bool(self.config.get("persist_events", True))
        persist_path = None
        if persist:
            data_dir = Path(__file__).resolve().parent.parent / "data"
            persist_path = data_dir / "head_events.jsonl"
        self.state = HeadState(persist_path=persist_path)
        self._server: ThreadingHTTPServer | None = None
        self._tick_thread: threading.Thread | None = None
        self._stop_event = threading.Event()
        # One lock per limb: serialises that limb's job thread with manual ticks / progress.
        self._limb_locks: dict[str, threading.RLock] = {
            name: threading.RLock() for name in self.state.limbs.names()
        }
        self.jobs: JobRunner | None = None
        self._progress_rr = 0
        self._last_progress_limb: str | None = None
        data_dir = Path(__file__).resolve().parent.parent / "data"
        self.contracts = ContractStore(data_dir / "limb_contracts.json")
        # Tools before limbs so upgrade grants overlay limb configure().
        self.tools = ToolsCore(data_dir / "tools", self.config)
        self._wire_limbs()
        self._check_rpc(rewire_on_change=False)

    def _place(self) -> PlaceLimb | None:
        limb = self.state.limbs.get("place")
        return limb if isinstance(limb, PlaceLimb) else None

    def _mesh(self) -> MeshLimb | None:
        limb = self.state.limbs.get("mesh")
        return limb if isinstance(limb, MeshLimb) else None

    def _reputation(self) -> ReputationLimb | None:
        limb = self.state.limbs.get("reputation")
        return limb if isinstance(limb, ReputationLimb) else None

    def _limb_settings(self, name: str) -> dict[str, Any]:
        settings = dict((self.config.get("limbs") or {}).get(name) or {})
        if name in ("place", "mesh", "reputation", "referral", "sinks"):
            settings["rpc"] = {
                "url": self.config.get("mn2_rpc_url"),
                "user": self.config.get("mn2_rpc_user"),
                "password": self.config.get("mn2_rpc_password"),
                "wallet_passphrase": self.config.get("mn2_wallet_passphrase"),
                "wallet_unlock_seconds": self.config.get("mn2_wallet_unlock_seconds", 60),
            }
            data_dir = Path(__file__).resolve().parent.parent / "data"
            settings.setdefault("data_dir", str(data_dir))
        tools = getattr(self, "tools", None)
        if tools is not None:
            # Entitlement: free tier forces auto_progress off on limbs.
            try:
                profile = tools.entitlements.current().get("profile") or {}
                if tools.entitlements.enabled and not profile.get("auto_progress", True):
                    settings["auto_progress"] = False
            except Exception:  # noqa: BLE001
                pass
            grants = tools.upgrades.grants_for_limb(name)
            if grants:
                settings.update(grants)
                settings["upgrade_grants"] = dict(grants)
        return settings

    def apply_upgrade_effects(self) -> dict[str, Any]:
        """Re-apply owned upgrade grants to tools + limbs after a purchase."""
        if getattr(self, "tools", None) is not None:
            self.tools.apply_owned_tool_grants()
        self._wire_limbs()
        return {
            "ok": True,
            "owned": self.tools.upgrades.owned_ids() if self.tools else [],
            "grants": self.tools.upgrades.grants_merged() if self.tools else {},
        }

    def _wire_limbs(self) -> None:
        limbs_cfg = {
            name: self._limb_settings(name)
            for name in self.state.limbs.names()
        }
        self.state.limbs.configure_all(limbs_cfg)
        mechanics_api.wire_recorders(self)

    def _check_rpc(self, *, rewire_on_change: bool = True) -> bool:
        """Probe MN2 RPC; re-wire limbs when connectivity flips back up; run watchdog recovery."""
        from mn2_limb_daemon.rpc.client import Mn2RpcClient, RpcError

        url = str(self.config.get("mn2_rpc_url") or "")
        user = str(self.config.get("mn2_rpc_user") or "")
        password = str(self.config.get("mn2_rpc_password") or "")
        prev = self.state.rpc_ok
        try:
            client = Mn2RpcClient(url=url, user=user, password=password, timeout_sec=5)
            client.ping()
            self.state.rpc_ok = True
            self.state.rpc_error = None
            self.state.rpc_fail_streak = 0
        except (RpcError, OSError, Exception) as exc:  # noqa: BLE001
            self.state.rpc_ok = False
            self.state.rpc_error = str(exc)
            if str(exc).startswith("daemon_starting"):
                # Daemon is alive but still warming up: wait and retry; this is not a
                # failure, so it must not count toward the watchdog recovery threshold.
                pass
            else:
                self.state.rpc_fail_streak = int(self.state.rpc_fail_streak or 0) + 1
                self._maybe_rpc_recovery(str(exc))
        self.state.last_rpc_check_at = time.time()
        if rewire_on_change and prev is False and self.state.rpc_ok is True:
            self._wire_limbs()
        return bool(self.state.rpc_ok)

    def _maybe_rpc_recovery(self, error: str) -> None:
        """After consecutive RPC failures, optionally run a recovery command once per cooldown."""
        wd = self.config.get("rpc_watchdog") or {}
        if not bool(wd.get("enabled", True)):
            return
        threshold = max(1, int(wd.get("fail_threshold") or 3))
        if int(self.state.rpc_fail_streak or 0) < threshold:
            return
        cooldown = max(30.0, float(wd.get("cooldown_seconds") or 120))
        last = self.state.rpc_watchdog_last_recovery_at
        now = time.time()
        if last is not None and (now - float(last)) < cooldown:
            return
        cmd = str(wd.get("recovery_cmd") or "").strip()
        err_l = (error or "").lower()
        queue_depth = "work queue" in err_l or "queue depth" in err_l
        if not cmd and queue_depth:
            candidate = (
                Path(__file__).resolve().parents[2]
                / "mn2_limb_daemon"
                / "scripts"
                / "_ops_fix_mn2d.py"
            )
            if candidate.is_file():
                cmd = f"{sys.executable} {candidate}"
        if not cmd:
            self.state.rpc_watchdog_last_action = f"skip_no_cmd streak={self.state.rpc_fail_streak}"
            return
        self.state.rpc_watchdog_last_recovery_at = now
        try:
            proc = subprocess.run(
                cmd,
                shell=True,
                capture_output=True,
                text=True,
                timeout=180,
                check=False,
            )
            self.state.rpc_watchdog_last_action = (
                f"ran exit={proc.returncode} streak={self.state.rpc_fail_streak}"
            )
        except Exception as exc:  # noqa: BLE001
            self.state.rpc_watchdog_last_action = f"recovery_failed:{exc}"

    def maybe_open_contract(
        self,
        *,
        kind: str,
        limb: str,
        parties: list[dict[str, str]],
        amount_mn2: float,
        terms: dict[str, Any] | None = None,
        linked: dict[str, str] | None = None,
        txid: str | None = None,
        status: str = "settled",
        sink_address: str | None = None,
    ) -> dict[str, Any] | None:
        cfg = self.config.get("contracts") or {}
        if not bool(cfg.get("enabled", True)):
            return None
        if not bool(cfg.get("auto_open_on_ingest", True)):
            return None
        try:
            onchain = self._build_onchain_meta(
                kind=kind,
                limb=limb,
                parties=parties,
                amount_mn2=amount_mn2,
                terms=terms,
                txid=txid,
                sink_address=sink_address,
            )
            row = self.contracts.open_contract(
                kind=kind,
                limb=limb,
                parties=parties,
                amount_mn2=amount_mn2,
                terms=terms,
                linked=linked,
                status=status,
                txid=txid,
                onchain=onchain,
            )
            return self._maybe_apply_onchain_actions(row)
        except Exception:  # noqa: BLE001
            return None

    def _build_onchain_meta(
        self,
        *,
        kind: str,
        limb: str,
        parties: list[dict[str, str]],
        amount_mn2: float,
        terms: dict[str, Any] | None,
        txid: str | None,
        sink_address: str | None,
    ) -> dict[str, Any]:
        cfg = (self.config.get("contracts") or {}).get("onchain") or {}
        enabled = bool(cfg.get("enabled", True))
        preferred = str(cfg.get("mode") or "settlement").strip().lower() or "settlement"
        terms_hash = canonical_terms_hash(
            kind=kind,
            limb=limb,
            parties=parties,
            amount_mn2=amount_mn2,
            terms=terms,
        )
        txid_n = (txid or "").strip() or None
        meta: dict[str, Any] = {
            "enabled": enabled,
            "mode": preferred if enabled else "off",
            "terms_hash": terms_hash,
            "mn2_op_return": False,
            "note": (
                "MN2 has no OP_RETURN; settlement txid + terms_hash is the on-chain proof. "
                "Optional escrow allocates getnewaddress; optional anchor dusts treasury."
            ),
        }
        if txid_n:
            meta["txid"] = txid_n
            meta["proof_kind"] = proof_kind_for_txid(txid_n)
            if preferred in ("settlement", "anchor", "escrow"):
                meta["mode"] = "settlement"
        else:
            meta["proof_kind"] = "none"
            if preferred == "escrow" and kind in ("job", "bond"):
                meta["mode"] = "escrow"
            elif preferred == "anchor":
                meta["mode"] = "anchor"
            else:
                meta["mode"] = "offchain"
        if sink_address:
            meta["sink_address"] = sink_address
        return meta

    def _rpc_client(self) -> Mn2RpcClient | None:
        url = str(self.config.get("mn2_rpc_url") or "").strip()
        if not url:
            return None
        return Mn2RpcClient(
            url=url,
            user=str(self.config.get("mn2_rpc_user") or ""),
            password=str(self.config.get("mn2_rpc_password") or ""),
            timeout_sec=15,
        )

    def _maybe_apply_onchain_actions(self, row: dict[str, Any]) -> dict[str, Any]:
        """Allocate escrow or send dust anchor when configured and still needed."""
        cfg = (self.config.get("contracts") or {}).get("onchain") or {}
        if not bool(cfg.get("enabled", True)):
            return row
        oc = dict(row.get("onchain") or {})
        mode = str(oc.get("mode") or "")
        rpc = self._rpc_client()
        if rpc is None:
            return row

        if mode == "escrow" and not oc.get("escrow_address"):
            try:
                addr = allocate_escrow_address(rpc)
                oc["escrow_address"] = addr
                oc["allocated"] = True
                row = self.contracts.update_status(
                    row["contract_id"],
                    status=str(row.get("status") or "active"),
                    onchain=oc,
                )
            except (RpcError, Exception):  # noqa: BLE001
                oc["escrow_error"] = "allocate_failed"
                row["onchain"] = oc
            return row

        if mode == "anchor" and not row.get("txid"):
            target = str(oc.get("sink_address") or "").strip()
            if not target:
                return row
            amount = float(cfg.get("anchor_amount_mn2") or 0.0001)
            try:
                sent = anchor_dust(
                    rpc,
                    address=target,
                    contract_id=str(row["contract_id"]),
                    amount_mn2=amount,
                    wallet_passphrase=str(self.config.get("mn2_wallet_passphrase") or ""),
                    unlock_seconds=int(self.config.get("mn2_wallet_unlock_seconds") or 60),
                )
                oc.update(
                    {
                        "mode": "anchor",
                        "txid": sent.get("txid"),
                        "anchor_amount_mn2": amount,
                        "proof_kind": "chain",
                        "comment": sent.get("comment"),
                    }
                )
                row = self.contracts.update_status(
                    row["contract_id"],
                    status="settled",
                    txid=str(sent.get("txid") or ""),
                    onchain=oc,
                )
            except (RpcError, Exception):  # noqa: BLE001
                oc["anchor_error"] = "send_failed"
                row["onchain"] = oc
        return row

    def _ops_secret(self) -> str:
        """ops_secret from config, else MN2_LIMB_OPS_SECRET / LIMB_OPS_SECRET env (keeps it out of git)."""
        secret = (self.config.get("ops_secret") or "").strip()
        if not secret:
            secret = (os.environ.get("MN2_LIMB_OPS_SECRET") or os.environ.get("LIMB_OPS_SECRET") or "").strip()
        return secret

    def _auth_ok(self, handler: BaseHTTPRequestHandler) -> bool:
        """Fail closed: with no ops secret configured every gated endpoint is refused."""
        import hmac

        secret = self._ops_secret()
        if not secret:
            return False
        provided = handler.headers.get("X-Ops-Secret", "") or ""
        if provided and hmac.compare_digest(provided.strip().encode(), secret.encode()):
            return True
        parsed = urlparse(handler.path)
        qs = parse_qs(parsed.query)
        q = (qs.get("ops_secret") or [""])[0]
        return bool(q) and hmac.compare_digest(q.encode(), secret.encode())

    def _events_last_minute(self) -> int:
        cutoff = time.time() - 60.0
        return sum(1 for ev in self.state.events if ev.ts >= cutoff)

    def _seed_progress(self) -> dict[str, Any] | None:
        """Round-robin one auto_progress limb per tick (no confirmation waits)."""
        if not self.config.get("auto_progress", True):
            return None
        policy = self.config.get("policy") or {}
        max_per_min = int(policy.get("max_events_per_minute") or 25)
        if self._events_last_minute() >= max_per_min:
            return {
                "ok": False,
                "skipped": True,
                "reason": "max_events_per_minute",
                "events_last_minute": self._events_last_minute(),
            }
        names = [n for n in self.state.limbs.names() if (self.state.limbs.get(n) and self.state.limbs.get(n).enabled)]
        if not names:
            return None
        for _ in range(len(names)):
            name = names[self._progress_rr % len(names)]
            self._progress_rr += 1
            limb = self.state.limbs.get(name)
            if limb is None or not getattr(limb, "auto_progress", False):
                continue
            if not hasattr(limb, "progress_once"):
                continue
            try:
                with self._limb_locks[name]:
                    result = limb.progress_once()
                self._last_progress_limb = name
                return {"ok": True, "limb": name, "result": result}
            except Exception as exc:  # noqa: BLE001
                limb.last_error = str(exc)
                self._last_progress_limb = name
                return {"ok": False, "limb": name, "error": str(exc)}
        return None

    def _scheduler_handlers(self) -> dict[str, Any]:
        """Bind limb actions for cron jobs (referral flush, stake heartbeat)."""
        handlers: dict[str, Any] = {}

        def referral_flush(schedule: dict[str, Any]) -> dict[str, Any]:
            referral = self.state.limbs.get("referral")
            if referral is None or not hasattr(referral, "tick"):
                return {"ok": True, "handled": False, "note": "referral_limb_missing"}
            params = schedule.get("params") or {}
            # Limb tick pays pending when auto_pay is on.
            out = referral.tick()
            return {
                "ok": True,
                "handled": True,
                "action": "referral_flush",
                "limb": out,
                "max_pays": params.get("max_pays"),
                "txid": f"ledger:cron:referral_flush:{schedule.get('schedule_id')}",
            }

        def stake_topup(schedule: dict[str, Any]) -> dict[str, Any]:
            params = schedule.get("params") or {}
            mode = str(params.get("mode") or "heartbeat")
            amount = float(params.get("amount_mn2") or 0)
            # Default is ledger heartbeat only — never auto-spend vault MN2.
            txid = f"ledger:cron:stake_{mode}:{schedule.get('schedule_id')}:{int(time.time())}"
            if amount > 0 and mode == "stake":
                reputation = self.state.limbs.get("reputation")
                if reputation is not None and hasattr(reputation, "open_stake"):
                    try:
                        opened = reputation.open_stake(
                            agent_id=str(params.get("agent_id") or schedule.get("owner_id") or "cron"),
                            agent_address=str(params.get("agent_address") or "cron_addr"),
                            amount_mn2=amount,
                        )
                        return {
                            "ok": True,
                            "handled": True,
                            "action": "stake_topup",
                            "stake": opened,
                            "txid": (opened.get("stake") or opened).get("stake_txid")
                            or (opened.get("stake") or opened).get("txid")
                            or txid,
                        }
                    except Exception as exc:  # noqa: BLE001
                        return {"ok": False, "handled": True, "error": str(exc)[:200], "txid": txid}
            if hasattr(self.state, "record_limb_event"):
                try:
                    self.state.record_limb_event(
                        kind="cron_stake_heartbeat",
                        limb="reputation",
                        amount_mn2=max(0.0, amount),
                        from_agent=str(schedule.get("owner_id") or "cron"),
                        to_agent="reputation",
                        txid=txid,
                        note=f"cron stake {mode}",
                    )
                except ValueError:
                    pass
            return {
                "ok": True,
                "handled": True,
                "action": "stake_topup",
                "mode": mode,
                "amount_mn2": amount,
                "txid": txid,
            }

        def heartbeat(schedule: dict[str, Any]) -> dict[str, Any]:
            txid = f"ledger:cron:heartbeat:{schedule.get('schedule_id')}:{int(time.time())}"
            return {"ok": True, "handled": True, "action": "heartbeat", "txid": txid}

        def mission_nudge(schedule: dict[str, Any]) -> dict[str, Any]:
            if getattr(self, "tools", None) is None:
                return {"ok": True, "handled": False, "note": "tools_missing"}
            board = self.tools.missions.list_board()
            open_count = len(board.get("missions") or [])
            return {
                "ok": True,
                "handled": True,
                "action": "mission_nudge",
                "open_missions": open_count,
                "txid": f"ledger:cron:mission_nudge:{schedule.get('schedule_id')}",
            }

        handlers["referral_flush"] = referral_flush
        handlers["stake_topup"] = stake_topup
        handlers["heartbeat"] = heartbeat
        handlers["mission_nudge"] = mission_nudge
        return handlers

    def _tick_limb(self, name: str, *, wait_seconds: float | None = None) -> dict[str, Any]:
        """Tick one limb under its own lock (job thread and manual /api/tick share it)."""
        limb = self.state.limbs.get(name)
        if limb is None:
            return {"ok": False, "limb": name, "error": "unknown_limb"}
        lock = self._limb_locks[name]
        if wait_seconds is None:
            with lock:
                return limb.tick()
        if not lock.acquire(timeout=wait_seconds):
            return {"ok": True, "limb": name, "action": "busy", "reason": "tick_in_progress"}
        try:
            return limb.tick()
        finally:
            lock.release()

    def _record_limb_tick(self, name: str, result: dict[str, Any]) -> None:
        with self.state.lock:
            self.state.tick_count += 1
            self.state.last_tick_at = time.time()
            rows = [r for r in (self.state.last_tick_results or []) if r.get("limb") != name]
            rows.append(result)
            self.state.last_tick_results = rows

    def _run_scheduler(self) -> dict[str, Any] | None:
        if getattr(self, "tools", None) is None or getattr(self.tools, "scheduler", None) is None:
            return None
        try:
            cron = self.tools.scheduler.run_due(handlers=self._scheduler_handlers())
            return {
                "ok": cron.get("ok"),
                "count": cron.get("count"),
                "ran": [
                    {
                        "schedule_id": (r.get("schedule") or r.get("run") or {}).get("schedule_id")
                        or r.get("schedule_id"),
                        "ok": r.get("ok"),
                        "action": ((r.get("run") or {}).get("action")),
                    }
                    for r in (cron.get("ran") or [])
                ],
            }
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc)[:200]}

    def run_tick(self) -> dict[str, Any]:
        """Manual one-shot tick of every enabled limb + progress + scheduler (POST /api/tick).

        The background loop does NOT call this: each job has its own thread (see build_jobs).
        """
        results = []
        for name in self.state.limbs.names():
            limb = self.state.limbs.get(name)
            if limb is not None and limb.enabled:
                results.append(self._tick_limb(name, wait_seconds=2.0))
        progress = self._seed_progress()
        with self.state.lock:
            self.state.tick_count += 1
            self.state.last_tick_at = time.time()
            self.state.last_tick_results = results
            tick_count = self.state.tick_count
        payload: dict[str, Any] = {
            "ok": True,
            "tick_count": tick_count,
            "results": results,
            "auto_tick": bool(self.config.get("auto_tick")),
            "auto_progress": bool(self.config.get("auto_progress", True)),
        }
        if progress is not None:
            payload["progress"] = progress
        sched = self._run_scheduler()
        if sched is not None:
            payload["scheduler"] = sched
        return payload

    def status_payload(self) -> dict[str, Any]:
        summary = self.state.summary()
        summary["version"] = __version__
        summary["bind"] = {
            "host": self.config.get("bind_host", "127.0.0.1"),
            "port": self.config.get("bind_port", 8765),
        }
        summary["auto_tick"] = bool(self.config.get("auto_tick"))
        summary["auto_progress"] = bool(self.config.get("auto_progress", True))
        summary["tick_interval_seconds"] = self.config.get("tick_interval_seconds", 60)
        summary["last_progress_limb"] = self._last_progress_limb
        summary["jobs"] = self.jobs.status() if self.jobs is not None else []
        summary["policy_note"] = (self.config.get("policy") or {}).get("note", "")
        summary["policy"] = self.config.get("policy", {})
        summary["last_tick_results"] = self.state.last_tick_results
        dust = float((self.config.get("health") or {}).get("dust_mn2") or 0.0001)
        summary["network_health"] = self.state.health(dust_mn2=dust)
        summary["mechanics"] = mechanics_catalog()
        if getattr(self, "tools", None) is not None:
            summary["tools"] = {
                "installed": [t["id"] for t in self.tools.catalog().get("installed") or []],
                "entitlements": self.tools.entitlements.current().get("tier"),
                "upgrades_owned": self.tools.upgrades.owned_ids(),
                "upgrade_grants": self.tools.upgrades.grants_merged(),
                "missions": self.tools.missions.status(),
                "escrow": self.tools.escrow.status(),
                "packs": self.tools.packs.status(),
                "passport": self.tools.passport.status(),
                "relay": self.tools.relay.status(),
                "battle": self.tools.battle.status(),
                "scheduler": self.tools.scheduler.status(),
                "watchtower": self.tools.watchtower.status(),
                "treasury": self.tools.treasury.status(),
                "mobile": self.tools.mobile.status(),
                "fee": self.tools.fee.status(),
                "rate_limit": self.tools.rate_limit.status(),
            }
        return summary

    def _place_error(self, exc: Exception) -> tuple[int, dict[str, Any]]:
        if isinstance(exc, KeyError):
            return 404, {"ok": False, "error": "job_not_found"}
        if isinstance(exc, ValueError):
            return 400, {"ok": False, "error": str(exc)}
        return 500, {"ok": False, "error": str(exc)}

    def _mesh_error(self, exc: Exception) -> tuple[int, dict[str, Any]]:
        if isinstance(exc, KeyError):
            return 404, {"ok": False, "error": "call_not_found"}
        if isinstance(exc, ValueError):
            return 400, {"ok": False, "error": str(exc)}
        return 500, {"ok": False, "error": str(exc)}

    def _reputation_error(self, exc: Exception) -> tuple[int, dict[str, Any]]:
        if isinstance(exc, KeyError):
            return 404, {"ok": False, "error": "stake_not_found"}
        if isinstance(exc, ValueError):
            return 400, {"ok": False, "error": str(exc)}
        return 500, {"ok": False, "error": str(exc)}

    def _make_handler(self) -> type[BaseHTTPRequestHandler]:
        app = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, fmt: str, *args: Any) -> None:
                return

            def _json(self, code: int, payload: dict[str, Any]) -> None:
                body = json.dumps(payload).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)

            def _read_json(self) -> dict[str, Any]:
                length = int(self.headers.get("Content-Length") or 0)
                if length <= 0:
                    return {}
                raw = self.rfile.read(length)
                try:
                    data = json.loads(raw.decode("utf-8"))
                except json.JSONDecodeError:
                    return {}
                return data if isinstance(data, dict) else {}

            def do_GET(self) -> None:  # noqa: N802
                parsed = urlparse(self.path)
                path = parsed.path.rstrip("/") or "/"
                if path == "/":
                    body = UI_HTML.encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                if path == "/api/health":
                    # Liveness only (no state): stays open for local probes.
                    self._json(200, {"status": "healthy", "version": __version__})
                    return
                if not app._auth_ok(self):
                    self._json(403, {"ok": False, "error": "ops_secret_required"})
                    return
                if path == "/api/status":
                    self._json(200, app.status_payload())
                elif path == "/api/events":
                    qs = parse_qs(parsed.query)
                    limit = int((qs.get("limit") or ["50"])[0])
                    self._json(200, {"events": app.state.recent_events(limit)})
                elif path == "/api/config":
                    safe = dict(app.config)
                    if safe.get("mn2_rpc_password"):
                        safe["mn2_rpc_password"] = "***"
                    if safe.get("ops_secret"):
                        safe["ops_secret"] = "***"
                    self._json(200, safe)
                elif path == "/api/place/jobs":
                    place = app._place()
                    if place is None:
                        self._json(500, {"ok": False, "error": "place_missing"})
                    else:
                        self._json(200, {"ok": True, "jobs": place.list_jobs()})
                elif path == "/api/mesh/calls":
                    mesh = app._mesh()
                    if mesh is None:
                        self._json(500, {"ok": False, "error": "mesh_missing"})
                    else:
                        self._json(200, {"ok": True, "calls": mesh.list_calls()})
                elif path == "/api/mesh/rpc":
                    mesh = app._mesh()
                    if mesh is None:
                        self._json(500, {"ok": False, "error": "mesh_missing"})
                    else:
                        self._json(200, mesh.rpc_status())
                elif path == "/api/reputation/stakes":
                    reputation = app._reputation()
                    if reputation is None:
                        self._json(500, {"ok": False, "error": "reputation_missing"})
                    else:
                        self._json(200, {"ok": True, "stakes": reputation.list_stakes()})
                elif path == "/api/reputation/rpc":
                    reputation = app._reputation()
                    if reputation is None:
                        self._json(500, {"ok": False, "error": "reputation_missing"})
                    else:
                        self._json(200, reputation.rpc_status())
                elif path == "/api/place/rpc":
                    place = app._place()
                    if place is None:
                        self._json(500, {"ok": False, "error": "place_missing"})
                    else:
                        self._json(200, place.rpc_status())
                elif path == "/api/place/deposit-address":
                    place = app._place()
                    if place is None:
                        self._json(500, {"ok": False, "error": "place_missing"})
                        return
                    try:
                        place._require_rpc()
                        assert place.rpc is not None
                        addr = place.rpc.getnewaddress()
                        status = place.rpc_status()
                        self._json(
                            200,
                            {
                                "ok": True,
                                "address": addr,
                                "wallet_balance": status.get("wallet_balance"),
                                "note": "Send MN2 here, then run /api/place/demo",
                            },
                        )
                    except Exception as exc:  # noqa: BLE001
                        code, payload = app._place_error(exc)
                        self._json(code, payload)
                else:
                    routed = tools_api.handle_get(app, path)
                    if routed is None:
                        routed = mechanics_api.handle_get(app, path)
                    if routed is not None:
                        self._json(routed[0], routed[1])
                    else:
                        self._json(404, {"ok": False, "error": "not_found"})

            def do_POST(self) -> None:  # noqa: N802
                parsed = urlparse(self.path)
                path = parsed.path.rstrip("/") or "/"
                if not app._auth_ok(self):
                    self._json(403, {"ok": False, "error": "ops_secret_required"})
                    return
                body = self._read_json()
                if path == "/api/tick":
                    self._json(200, app.run_tick())
                elif path == "/api/auto-tick":
                    enabled = bool(body.get("enabled", True))
                    app.config["auto_tick"] = enabled
                    if body.get("tick_interval_seconds") is not None:
                        app.config["tick_interval_seconds"] = max(
                            5, int(body.get("tick_interval_seconds"))
                        )
                    if body.get("auto_progress") is not None:
                        app.config["auto_progress"] = bool(body.get("auto_progress"))
                    save_config(app.config)
                    self._json(
                        200,
                        {
                            "ok": True,
                            "auto_tick": bool(app.config.get("auto_tick")),
                            "auto_progress": bool(app.config.get("auto_progress", True)),
                            "tick_interval_seconds": app.config.get("tick_interval_seconds", 20),
                        },
                    )
                elif path == "/api/stop":
                    app.state.running = False
                    app._stop_event.set()
                    threading.Thread(target=app._shutdown_soon, daemon=True).start()
                    self._json(200, {"ok": True, "stopping": True})
                elif path == "/api/config":
                    app.config.update(body)
                    app._wire_limbs()
                    if getattr(app, "tools", None) is not None:
                        app.tools.reconfigure(app.config)
                    save_config(app.config)
                    self._json(200, {"ok": True, "saved": True})
                elif path.startswith("/api/limbs/") and path.endswith("/enable"):
                    name = path.split("/")[3]
                    tools = getattr(app, "tools", None)
                    if (
                        tools is not None
                        and tools.entitlements.enabled
                        and not tools.entitlements.allows_limb(name)
                    ):
                        self._json(
                            403,
                            {
                                "ok": False,
                                "error": "entitlement_limb_locked",
                                "limb": name,
                                "tier": tools.entitlements.current().get("tier"),
                            },
                        )
                        return
                    status = app.state.limbs.enable(name)
                    if status is None:
                        self._json(404, {"ok": False, "error": "unknown_limb"})
                    else:
                        app.config.setdefault("limbs", {}).setdefault(name, {})["enabled"] = True
                        save_config(app.config)
                        self._json(200, {"ok": True, "limb": status.to_dict()})
                elif path.startswith("/api/limbs/") and path.endswith("/disable"):
                    name = path.split("/")[3]
                    status = app.state.limbs.disable(name)
                    if status is None:
                        self._json(404, {"ok": False, "error": "unknown_limb"})
                    else:
                        app.config.setdefault("limbs", {}).setdefault(name, {})["enabled"] = False
                        save_config(app.config)
                        self._json(200, {"ok": True, "limb": status.to_dict()})
                elif path == "/api/place/demo":
                    place = app._place()
                    if place is None:
                        self._json(500, {"ok": False, "error": "place_missing"})
                        return
                    if not place.enabled:
                        place.enable()
                    try:
                        result = place.demo_cycle(
                            amount_mn2=float(body.get("amount_mn2") or 1.0),
                            title=str(body.get("title") or "Demo video clip"),
                        )
                        self._json(200, result)
                    except Exception as exc:  # noqa: BLE001
                        code, payload = app._place_error(exc)
                        self._json(code, payload)
                elif path == "/api/mesh/demo":
                    mesh = app._mesh()
                    if mesh is None:
                        self._json(500, {"ok": False, "error": "mesh_missing"})
                        return
                    if not mesh.enabled:
                        mesh.enable()
                    try:
                        result = mesh.demo_cycle(
                            amount_mn2=float(body.get("amount_mn2") or 0.5),
                            service=str(body.get("service") or "research_to_writer"),
                        )
                        self._json(200, result)
                    except Exception as exc:  # noqa: BLE001
                        code, payload = app._mesh_error(exc)
                        self._json(code, payload)
                elif path == "/api/reputation/demo":
                    reputation = app._reputation()
                    if reputation is None:
                        self._json(500, {"ok": False, "error": "reputation_missing"})
                        return
                    if not reputation.enabled:
                        reputation.enable()
                    try:
                        result = reputation.demo_cycle(
                            amount_mn2=float(body.get("amount_mn2") or 1.0),
                        )
                        self._json(200, result)
                    except Exception as exc:  # noqa: BLE001
                        code, payload = app._reputation_error(exc)
                        self._json(code, payload)
                elif path == "/api/reputation/stakes":
                    reputation = app._reputation()
                    if reputation is None:
                        self._json(500, {"ok": False, "error": "reputation_missing"})
                        return
                    try:
                        result = reputation.open_stake(
                            agent_id=str(body.get("agent_id") or ""),
                            agent_address=str(body.get("agent_address") or ""),
                            amount_mn2=float(body.get("amount_mn2") or 0),
                        )
                        self._json(200, result)
                    except Exception as exc:  # noqa: BLE001
                        code, payload = app._reputation_error(exc)
                        self._json(code, payload)
                elif path.startswith("/api/reputation/stakes/") and path.endswith("/confirm"):
                    stake_id = path.split("/")[4]
                    reputation = app._reputation()
                    if reputation is None:
                        self._json(500, {"ok": False, "error": "reputation_missing"})
                        return
                    try:
                        self._json(200, reputation.confirm_stake(stake_id))
                    except Exception as exc:  # noqa: BLE001
                        code, payload = app._reputation_error(exc)
                        self._json(code, payload)
                elif path.startswith("/api/reputation/stakes/") and path.endswith("/unstake"):
                    stake_id = path.split("/")[4]
                    reputation = app._reputation()
                    if reputation is None:
                        self._json(500, {"ok": False, "error": "reputation_missing"})
                        return
                    try:
                        amount = body.get("amount_mn2")
                        self._json(
                            200,
                            reputation.unstake(
                                stake_id,
                                amount_mn2=float(amount) if amount is not None else None,
                            ),
                        )
                    except Exception as exc:  # noqa: BLE001
                        code, payload = app._reputation_error(exc)
                        self._json(code, payload)
                elif path.startswith("/api/reputation/stakes/") and path.endswith("/slash"):
                    stake_id = path.split("/")[4]
                    reputation = app._reputation()
                    if reputation is None:
                        self._json(500, {"ok": False, "error": "reputation_missing"})
                        return
                    try:
                        self._json(
                            200,
                            reputation.slash(
                                stake_id,
                                amount_mn2=float(body.get("amount_mn2") or 0),
                                reason=str(body.get("reason") or ""),
                            ),
                        )
                    except Exception as exc:  # noqa: BLE001
                        code, payload = app._reputation_error(exc)
                        self._json(code, payload)
                elif path == "/api/mesh/calls":
                    mesh = app._mesh()
                    if mesh is None:
                        self._json(500, {"ok": False, "error": "mesh_missing"})
                        return
                    try:
                        result = mesh.create_call(
                            caller_id=str(body.get("caller_id") or ""),
                            caller_address=str(body.get("caller_address") or ""),
                            provider_id=str(body.get("provider_id") or ""),
                            provider_address=str(body.get("provider_address") or ""),
                            amount_mn2=float(body.get("amount_mn2") or 0),
                            service=str(body.get("service") or ""),
                            payload=str(body.get("payload") or ""),
                        )
                        self._json(200, result)
                    except Exception as exc:  # noqa: BLE001
                        code, payload = app._mesh_error(exc)
                        self._json(code, payload)
                elif path.startswith("/api/mesh/calls/") and path.endswith("/pay"):
                    call_id = path.split("/")[4]
                    mesh = app._mesh()
                    if mesh is None:
                        self._json(500, {"ok": False, "error": "mesh_missing"})
                        return
                    try:
                        self._json(200, mesh.pay_call(call_id))
                    except Exception as exc:  # noqa: BLE001
                        code, payload = app._mesh_error(exc)
                        self._json(code, payload)
                elif path.startswith("/api/mesh/calls/") and path.endswith("/complete"):
                    call_id = path.split("/")[4]
                    mesh = app._mesh()
                    if mesh is None:
                        self._json(500, {"ok": False, "error": "mesh_missing"})
                        return
                    try:
                        self._json(
                            200,
                            mesh.complete_call(
                                call_id,
                                result_note=str(body.get("result_note") or ""),
                            ),
                        )
                    except Exception as exc:  # noqa: BLE001
                        code, payload = app._mesh_error(exc)
                        self._json(code, payload)
                elif path == "/api/place/jobs":
                    place = app._place()
                    if place is None:
                        self._json(500, {"ok": False, "error": "place_missing"})
                        return
                    try:
                        result = place.create_job(
                            buyer_id=str(body.get("buyer_id") or ""),
                            buyer_address=str(body.get("buyer_address") or ""),
                            title=str(body.get("title") or ""),
                            amount_mn2=float(body.get("amount_mn2") or 0),
                            description=str(body.get("description") or ""),
                            milestones=body.get("milestones"),
                        )
                        self._json(200, result)
                    except Exception as exc:  # noqa: BLE001
                        code, payload = app._place_error(exc)
                        self._json(code, payload)
                elif path.startswith("/api/place/jobs/") and path.endswith("/fund"):
                    job_id = path.split("/")[4]
                    place = app._place()
                    if place is None:
                        self._json(500, {"ok": False, "error": "place_missing"})
                        return
                    try:
                        self._json(200, place.fund_job(job_id, fund_txid=body.get("fund_txid")))
                    except Exception as exc:  # noqa: BLE001
                        code, payload = app._place_error(exc)
                        self._json(code, payload)
                elif path.startswith("/api/place/jobs/") and path.endswith("/accept"):
                    job_id = path.split("/")[4]
                    place = app._place()
                    if place is None:
                        self._json(500, {"ok": False, "error": "place_missing"})
                        return
                    try:
                        self._json(
                            200,
                            place.accept_job(
                                job_id,
                                agent_id=str(body.get("agent_id") or ""),
                                agent_address=str(body.get("agent_address") or ""),
                            ),
                        )
                    except Exception as exc:  # noqa: BLE001
                        code, payload = app._place_error(exc)
                        self._json(code, payload)
                elif path.startswith("/api/place/jobs/") and path.endswith("/deliver"):
                    job_id = path.split("/")[4]
                    place = app._place()
                    if place is None:
                        self._json(500, {"ok": False, "error": "place_missing"})
                        return
                    try:
                        self._json(200, place.deliver_job(job_id, note=str(body.get("note") or "")))
                    except Exception as exc:  # noqa: BLE001
                        code, payload = app._place_error(exc)
                        self._json(code, payload)
                elif path.startswith("/api/place/jobs/") and path.endswith("/settle"):
                    job_id = path.split("/")[4]
                    place = app._place()
                    if place is None:
                        self._json(500, {"ok": False, "error": "place_missing"})
                        return
                    try:
                        self._json(200, place.settle_job(job_id))
                    except Exception as exc:  # noqa: BLE001
                        code, payload = app._place_error(exc)
                        self._json(code, payload)
                elif path.startswith("/api/place/jobs/") and path.endswith("/refund"):
                    job_id = path.split("/")[4]
                    place = app._place()
                    if place is None:
                        self._json(500, {"ok": False, "error": "place_missing"})
                        return
                    try:
                        self._json(200, place.refund_job(job_id))
                    except Exception as exc:  # noqa: BLE001
                        code, payload = app._place_error(exc)
                        self._json(code, payload)
                else:
                    routed = tools_api.handle_post(app, path, body)
                    if routed is None:
                        routed = mechanics_api.handle_post(app, path, body)
                    if routed is not None:
                        self._json(routed[0], routed[1])
                    else:
                        self._json(404, {"ok": False, "error": "not_found"})

        return Handler

    def _shutdown_soon(self) -> None:
        time.sleep(0.2)
        if self._server is not None:
            self._server.shutdown()

    def _job_cfg(self, name: str) -> dict[str, Any]:
        return dict((self.config.get("jobs") or {}).get(name) or {})

    def _job_interval(self, name: str) -> float:
        """Per-job ``jobs.<name>.interval_seconds`` else the global tick_interval_seconds."""
        raw = self._job_cfg(name).get("interval_seconds")
        if raw is None:
            raw = self.config.get("tick_interval_seconds", 60)
        try:
            return max(5.0, float(raw))
        except (TypeError, ValueError):
            return 60.0

    def _job_flag(self, name: str) -> bool:
        """Optional ``jobs.<name>.enabled`` kill switch (default on; ANDed with existing flags)."""
        return bool(self._job_cfg(name).get("enabled", True))

    def _daemon_ready(self) -> bool:
        return self.state.rpc_ok is True

    def build_jobs(self) -> JobRunner:
        """One independent job per function; each keeps its existing enabled flag."""
        runner = JobRunner(
            stop_event=self._stop_event,
            log_ticks=bool(self.config.get("job_log_ticks", True)),
        )

        def rpc_interval() -> float:
            base = self._job_interval("rpc_check")
            # While the daemon is starting/down, probe faster so jobs resume quickly.
            return base if self.state.rpc_ok is True else min(base, 10.0)

        # rpc_check always runs (not gated on auto_tick), as the old loop did.
        runner.add(
            Job(
                name="rpc_check",
                fn=lambda: {"ok": True, "rpc_ok": self._check_rpc(rewire_on_change=True)},
                interval=rpc_interval,
                enabled=lambda: self.state.running and self._job_flag("rpc_check"),
            )
        )

        def limb_enabled(name: str) -> Callable[[], bool]:
            def check() -> bool:
                limb = self.state.limbs.get(name)
                return bool(
                    self.config.get("auto_tick")
                    and self._job_flag(f"limb_{name}")
                    and limb is not None
                    and limb.enabled
                )

            return check

        def limb_fn(name: str) -> Callable[[], dict[str, Any]]:
            def run() -> dict[str, Any]:
                result = self._tick_limb(name)
                self._record_limb_tick(name, result)
                return result

            return run

        for name in self.state.limbs.names():
            runner.add(
                Job(
                    name=f"limb_{name}",
                    fn=limb_fn(name),
                    interval=lambda n=name: self._job_interval(f"limb_{n}"),
                    enabled=limb_enabled(name),
                    ready=self._daemon_ready,
                )
            )

        runner.add(
            Job(
                name="progress",
                fn=lambda: self._seed_progress() or {"ok": True, "skipped": True},
                interval=lambda: self._job_interval("progress"),
                enabled=lambda: bool(
                    self.config.get("auto_tick")
                    and self.config.get("auto_progress", True)
                    and self._job_flag("progress")
                ),
                ready=self._daemon_ready,
            )
        )

        def scheduler_enabled() -> bool:
            sched = getattr(getattr(self, "tools", None), "scheduler", None)
            return bool(
                self.config.get("auto_tick")
                and self._job_flag("scheduler")
                and sched is not None
                and getattr(sched, "enabled", False)
                and getattr(sched, "run_on_tick", False)
            )

        runner.add(
            Job(
                name="scheduler",
                fn=lambda: self._run_scheduler() or {"ok": True, "skipped": True},
                interval=lambda: self._job_interval("scheduler"),
                enabled=scheduler_enabled,
                ready=self._daemon_ready,
            )
        )
        return runner

    def _install_sigterm_handler(self) -> None:
        if threading.current_thread() is not threading.main_thread():
            return

        def handle(signum: int, _frame: Any) -> None:
            print(f"signal {signum}: shutting down limb daemon", flush=True)
            # server.shutdown() blocks until serve_forever exits, so call it off the main thread.
            threading.Thread(target=self._shutdown_soon, daemon=True).start()

        try:
            signal.signal(signal.SIGTERM, handle)
        except (ValueError, OSError):  # pragma: no cover
            pass

    def serve_forever(self) -> None:
        host = self.config.get("bind_host", "127.0.0.1")
        port = int(self.config.get("bind_port", 8765))
        if host not in ("127.0.0.1", "localhost", "::1"):
            raise RuntimeError("controller_must_bind_localhost_only")
        handler = self._make_handler()
        self._server = ThreadingHTTPServer((host, port), handler)
        self.jobs = self.build_jobs()
        self.jobs.start()
        self._install_sigterm_handler()
        print(f"MN2 Limb Daemon head listening on http://{host}:{port}/")
        if not self._ops_secret():
            print("WARNING: no ops_secret / MN2_LIMB_OPS_SECRET set; all API calls except /api/health are refused.")
        print(
            "Vital mechanics: place, mesh, reputation, referral, sinks + health "
            "(onchain when RPC up; auto_tick for unattended server runs)."
        )
        try:
            self._server.serve_forever()
        finally:
            self.state.running = False
            self._stop_event.set()
            if self.jobs is not None:
                self.jobs.stop(timeout=5.0)
            self._server.server_close()


def run_controller(config_path: Path | None = None) -> None:
    config = load_config(config_path)
    app = ControllerApp(config)
    app.serve_forever()
