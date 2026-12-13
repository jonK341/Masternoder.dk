/**
 * Ops console — status, network, API probes, open items, research essentials.
 */
(function (global) {
  'use strict';

  var PROBES = [
    '/api/health',
    '/api/mn2/health',
    '/api/mn2/network-overview',
    '/api/mn2/recent-blocks',
    '/api/mn2/explorer/status',
    '/api/mn2/balance?lite=1&user_id=ops',
    '/api/points/all?user_id=ops',
    '/api/lab/chapter2-research?user_id=ops',
    '/api/lab/progression?user_id=ops',
    '/api/game/epic/progress?user_id=ops',
    '/api/game/crypto/level-rewards?user_id=ops',
    '/api/game-mechanics/quests?user_id=ops',
    '/api/stats/user?user_id=ops',
    '/api/compendium/access?user_id=ops',
    '/api/trophies/level?user_id=ops',
    '/api/agents/status',
    '/api/agents/trader-staking/status',
    '/api/notifications/count?user_id=ops',
  ];

  function uid() {
    try {
      if (global.MnUserId && typeof global.MnUserId.read === 'function') {
        var m = global.MnUserId.read();
        if (m) return m;
      }
    } catch (e) { /* ignore */ }
    return localStorage.getItem('game_user_id') || localStorage.getItem('user_id') || 'ops_guest';
  }

  function opsToken() {
    return (localStorage.getItem('mn2_ops_token') || '').trim();
  }

  function setOpsToken(v) {
    localStorage.setItem('mn2_ops_token', (v || '').trim());
  }

  function esc(s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  function $(id) {
    return document.getElementById(id);
  }

  function showTab(name) {
    var tabs = document.querySelectorAll('.ops-tab');
    var panels = document.querySelectorAll('.ops-panel');
    tabs.forEach(function (t) {
      t.classList.toggle('active', t.getAttribute('data-tab') === name);
    });
    panels.forEach(function (p) {
      p.classList.toggle('active', p.id === 'ops-panel-' + name);
    });
    if (location.hash.replace(/^#/, '') !== name) {
      try {
        history.replaceState(null, '', '#' + name);
      } catch (e) { /* ignore */ }
    }
    if (name === 'network') loadNetwork();
    if (name === 'apis') runProbes();
    if (name === 'open') loadOpenItems();
    if (name === 'research') loadResearch();
    if (name === 'status') loadStatus();
    if (name === 'aggregator') loadAggregator();
  }

  function loadAggregator() {
    var q = encodeURIComponent(uid());
    var note = $('ops-agg-note');
    if (note) note.textContent = 'Refreshing aggregator glance…';

    fetch('/api/mn2/balance?lite=1&user_id=' + q, { credentials: 'same-origin' })
      .then(function (r) { return r.json(); })
      .then(function (d) {
        var el = $('ops-agg-mn2');
        if (el && d && d.success) el.textContent = d.mn2_balance != null ? (window.MnWallet ? window.MnWallet.fmt.mn2(d.mn2_balance) : String(d.mn2_balance)) : '—';
      })
      .catch(function () { /* ignore */ });

    fetch('/api/points/all?user_id=' + q, { credentials: 'same-origin' })
      .then(function (r) { return r.json(); })
      .then(function (d) {
        var pts = (d && d.points) || d || {};
        if (pts.points && typeof pts.points === 'object') pts = pts.points;
        var el = $('ops-agg-session');
        if (el) {
          el.textContent = String(
            pts.activity_points != null ? pts.activity_points : pts.xp_total != null ? pts.xp_total : '—'
          );
        }
      })
      .catch(function () { /* ignore */ });

    fetch('/api/aggregators/hub/links', { credentials: 'same-origin' })
      .then(function (r) { return r.json(); })
      .then(function (d) {
        var panels = (d && d.panels) || [];
        var count = $('ops-agg-links-count');
        if (count) count.textContent = String(panels.length || 0);
        var box = $('ops-agg-links');
        if (!box) return;
        if (!panels.length) {
          box.innerHTML = '<p class="ops-muted">No hub links.</p>';
          return;
        }
        box.innerHTML =
          '<div class="ops-actions" style="margin:0;flex-wrap:wrap;">' +
          panels
            .map(function (p) {
              var href = esc(p.href || '#');
              var label = esc(p.label || p.id || 'link');
              return '<a class="ops-btn secondary" href="' + href + '">' + label + '</a>';
            })
            .join('') +
          '</div>';
      })
      .catch(function () {
        var box = $('ops-agg-links');
        if (box) box.innerHTML = '<p class="ops-muted">Hub links unavailable.</p>';
      });

    fetch('/api/aggregators/intelligence/test', { credentials: 'same-origin' })
      .then(function (r) { return r.json(); })
      .then(function (d) {
        var intel = $('ops-agg-intel');
        var body = $('ops-agg-intel-body');
        if (intel) intel.textContent = d && d.success ? 'OK' : '—';
        if (body) body.textContent = JSON.stringify(d || {}, null, 2).slice(0, 4000);
        if (note) note.textContent = 'Aggregator glance ready.';
      })
      .catch(function () {
        var intel = $('ops-agg-intel');
        if (intel) intel.textContent = 'err';
        if (note) note.textContent = 'Intel probe failed.';
      });

    var refreshBtn = $('ops-agg-refresh');
    if (refreshBtn && !refreshBtn._bound) {
      refreshBtn._bound = true;
      refreshBtn.addEventListener('click', function () {
        loadAggregator();
      });
    }
    var toggle = $('ops-agg-embed-toggle');
    if (toggle && !toggle._bound) {
      toggle._bound = true;
      toggle.addEventListener('click', function () {
        var wrap = $('ops-agg-embed-wrap');
        var frame = $('ops-agg-frame');
        if (!wrap) return;
        var show = wrap.hasAttribute('hidden');
        if (show) {
          wrap.removeAttribute('hidden');
          if (frame && (!frame.getAttribute('src') || frame.getAttribute('src') === 'about:blank')) {
            frame.setAttribute('src', '/aggregator/?embedded=1');
          }
          toggle.textContent = 'Hide embedded hub';
        } else {
          wrap.setAttribute('hidden', '');
          toggle.textContent = 'Show embedded hub';
        }
      });
    }
  }

  function tile(key, value, cls) {
    return (
      '<div class="ops-tile ' +
      (cls || '') +
      '"><span class="k">' +
      esc(key) +
      '</span><span class="v">' +
      esc(value) +
      '</span></div>'
    );
  }

  function fetchJson(url, opts) {
    opts = opts || {};
    var headers = opts.headers || {};
    var tok = opsToken();
    if (tok) {
      headers['X-Ops-Token'] = tok;
      headers['X-Scanner-Token'] = tok;
    }
    return fetch(url, {
      credentials: 'same-origin',
      headers: headers,
      method: opts.method || 'GET',
      body: opts.body,
    }).then(function (r) {
      return r.json().then(function (d) {
        return { http: r.status, data: d };
      }).catch(function () {
        return { http: r.status, data: null };
      });
    });
  }

  function loadStatus() {
    var host = $('ops-status-strip');
    if (!host) return;
    host.innerHTML = '<p class="ops-muted">Loading status…</p>';
    Promise.all([
      fetchJson('/api/mn2/health'),
      fetchJson('/api/mn2/explorer/status'),
      fetchJson('/api/system/log-check?fresh=0&probe=0').catch(function () {
        return { http: 0, data: null };
      }),
    ]).then(function (rows) {
      var health = rows[0].data || {};
      var explorer = rows[1].data || {};
      var logbook = rows[2].data || {};
      var summary = logbook.summary || {};
      var services = (logbook.services || {}).units || {};
      var ports = (logbook.services || {}).ports || {};
      var hStatus = health.status || 'unknown';
      var hCls = hStatus === 'healthy' ? 'ok' : hStatus === 'degraded' ? 'warn' : 'err';
      var eStatus = explorer.status || 'unknown';
      var eCls = eStatus === 'healthy' ? 'ok' : eStatus === 'degraded' ? 'warn' : 'err';
      var openN = summary.open_items != null ? summary.open_items : '—';
      var html = '';
      html += tile('MN2 health', hStatus, hCls);
      html += tile('Explorer', eStatus + ' · ' + (explorer.explorer_kind || '—'), eCls);
      html += tile('Open items', openN, Number(openN) > 0 ? 'warn' : 'ok');
      html += tile('Critical', summary.critical != null ? summary.critical : '—', Number(summary.critical) > 0 ? 'err' : 'ok');
      ['masternoder2d', 'gunicorn-masternoder', 'nginx'].forEach(function (u) {
        var st = services[u] || 'n/a';
        html += tile(u, st, st === 'active' ? 'ok' : st === 'unknown' ? 'warn' : 'err');
      });
      Object.keys(ports).forEach(function (p) {
        html += tile(':' + p, ports[p] ? 'up' : 'DOWN', ports[p] ? 'ok' : 'err');
      });
      host.innerHTML = html;
      var note = $('ops-status-note');
      if (note) {
        note.textContent =
          'Checked ' +
          (logbook.checked_at || health.timestamp || new Date().toISOString()) +
          (rows[2].http === 403 ? ' · set ops token to load full logbook' : '');
      }
    }).catch(function () {
      host.innerHTML = '<p class="ops-muted">Status unavailable.</p>';
    });
  }

  function loadNetwork() {
    var tiles = $('ops-network-tiles');
    var blocks = $('ops-network-blocks');
    if (tiles) tiles.innerHTML = '<p class="ops-muted">Loading network…</p>';
    Promise.all([
      fetchJson('/api/mn2/network-overview'),
      fetchJson('/api/mn2/recent-blocks?limit=8'),
      fetchJson('/api/mn2/explorer/status?fresh=1'),
    ]).then(function (rows) {
      var ov = rows[0].data || {};
      var bl = rows[1].data || {};
      var ex = rows[2].data || {};
      if (tiles) {
        var html = '';
        html += tile('Height', ov.block_height != null ? ov.block_height : ov.blocks || '—', 'ok');
        html += tile('Difficulty', ov.difficulty != null ? ov.difficulty : '—');
        html += tile('Supply', ov.circulating_supply != null ? ov.circulating_supply : '—');
        html += tile('Pool staked', ov.pool_total_staked != null ? ov.pool_total_staked : '—');
        html += tile('APR %', ov.pool_apr_percent != null ? ov.pool_apr_percent : '—');
        html += tile('Explorer', (ex.status || '—') + ' / ' + (ex.explorer_kind || ''), ex.status === 'healthy' ? 'ok' : 'warn');
        var rich = ((ex.checks || {}).rich_list) || {};
        html += tile('Rich list sync', rich.index_synced === false ? 'syncing' : 'ok', rich.index_synced === false ? 'warn' : 'ok');
        tiles.innerHTML = html;
      }
      if (blocks) {
        var list = bl.blocks || [];
        if (!list.length) {
          blocks.innerHTML = '<p class="ops-muted">No recent blocks.</p>';
        } else {
          blocks.innerHTML =
            '<div class="ops-blocks">' +
            list
              .map(function (b) {
                return (
                  '<div class="ops-block-row"><span>#' +
                  esc(b.height != null ? b.height : b.block_height) +
                  '</span><span class="ops-mono">' +
                  esc((b.hash || b.blockhash || '').toString().slice(0, 16)) +
                  '…</span><span>' +
                  esc(b.time || b.timestamp || '') +
                  '</span></div>'
                );
              })
              .join('') +
            '</div>';
        }
      }
    }).catch(function () {
      if (tiles) tiles.innerHTML = '<p class="ops-muted">Network overview failed.</p>';
    });
  }

  function runProbes() {
    var tbody = $('ops-probe-body');
    if (!tbody) return;
    tbody.innerHTML = '<tr><td colspan="3" class="ops-muted">Probing…</td></tr>';
    var uidQ = encodeURIComponent(uid());
    var paths = PROBES.map(function (p) {
      return p.replace(/user_id=ops/g, 'user_id=' + uidQ);
    });
    var results = [];
    var i = 0;
    function next() {
      if (i >= paths.length) {
        tbody.innerHTML = results
          .map(function (r) {
            return (
              '<tr class="' +
              (r.ok ? 'ok' : 'fail') +
              '"><td><code>' +
              esc(r.path) +
              '</code></td><td>' +
              esc(r.ms) +
              ' ms</td><td>' +
              esc(r.ok ? 'OK ' + r.http : 'FAIL ' + r.http + (r.err ? ' · ' + r.err : '')) +
              '</td></tr>'
            );
          })
          .join('');
        return;
      }
      var path = paths[i++];
      var t0 = performance.now();
      fetch(path, { credentials: 'same-origin' })
        .then(function (r) {
          return r
            .json()
            .catch(function () {
              return {};
            })
            .then(function (d) {
              var ok = r.status === 200 && d && d.success !== false;
              results.push({
                path: path.split('?')[0],
                http: r.status,
                ms: Math.round(performance.now() - t0),
                ok: ok,
                err: d && d.error ? String(d.error).slice(0, 80) : '',
              });
              next();
            });
        })
        .catch(function (e) {
          results.push({
            path: path.split('?')[0],
            http: 0,
            ms: Math.round(performance.now() - t0),
            ok: false,
            err: String(e).slice(0, 80),
          });
          next();
        });
    }
    next();
  }

  function loadOpenItems() {
    var host = $('ops-open-list');
    if (!host) return;
    host.innerHTML = '<p class="ops-muted">Loading open items…</p>';
    fetchJson('/api/system/open-items?status=open')
      .then(function (res) {
        if (res.http === 403) {
          host.innerHTML =
            '<p class="ops-muted">Ops token required. Paste MN2_OPS_SECRET / MN2_SCAN_SECRET above, then refresh.</p>';
          return;
        }
        var items = (res.data && res.data.items) || [];
        if (!items.length) {
          host.innerHTML = '<p class="ops-muted">No open items.</p>';
          return;
        }
        host.innerHTML =
          '<table class="ops-table"><thead><tr><th>Level</th><th>Id</th><th>Title</th></tr></thead><tbody>' +
          items
            .map(function (it) {
              return (
                '<tr class="' +
                (it.level === 'critical' || it.level === 'error' ? 'fail' : '') +
                '"><td>' +
                esc(it.level) +
                '</td><td><code>' +
                esc(it.id) +
                '</code></td><td>' +
                esc(it.title) +
                '</td></tr>'
              );
            })
            .join('') +
          '</tbody></table>';
      })
      .catch(function () {
        host.innerHTML = '<p class="ops-muted">Could not load open items.</p>';
      });
  }

  function loadResearch() {
    var user = uid();
    var progress = $('ops-research-progress');
    var grid = $('ops-research-grid');
    if (progress) progress.textContent = 'Loading research for ' + user + '…';
    Promise.all([
      fetchJson('/api/lab/chapter2-research?user_id=' + encodeURIComponent(user)),
      fetchJson('/api/lab/progression?user_id=' + encodeURIComponent(user)),
    ]).then(function (rows) {
      var ch = rows[0].data || {};
      var prog = rows[1].data || {};
      var ids = ch.researched_ids || [];
      var catalog = prog.catalog || prog.nodes || [];
      if (progress) {
        progress.textContent =
          'Researched ' +
          (ch.research_count != null ? ch.research_count : ids.length) +
          ' / ' +
          (ch.research_total != null ? ch.research_total : catalog.length || '—') +
          ' · explore ready: ' +
          ((prog.explore_ready != null ? prog.explore_ready : prog.explore && prog.explore.ready) ? 'yes' : 'no');
      }
      if (!grid) return;
      if (!catalog.length) {
        // fallback tiles from researched ids only
        grid.innerHTML = ids.length
          ? ids
              .map(function (id) {
                return (
                  '<button type="button" class="ops-upgrade researched" data-id="' +
                  esc(id) +
                  '"><div class="name">' +
                  esc(id) +
                  '</div><div class="desc">Researched</div></button>'
                );
              })
              .join('')
          : '<p class="ops-muted">No catalog nodes returned. Try explore pulse or open systems audit.</p>';
        return;
      }
      var set = {};
      ids.forEach(function (id) {
        set[id] = true;
      });
      grid.innerHTML = catalog
        .slice(0, 48)
        .map(function (n) {
          var id = n.id || n.node_id || '';
          var done = !!set[id];
          return (
            '<button type="button" class="ops-upgrade' +
            (done ? ' researched' : '') +
            '" data-id="' +
            esc(id) +
            '"><div class="name">' +
            esc(n.name || n.title || id) +
            '</div><div class="desc">' +
            esc((n.description || n.desc || '').toString().slice(0, 120)) +
            '</div></button>'
          );
        })
        .join('');
      grid.querySelectorAll('.ops-upgrade').forEach(function (btn) {
        btn.addEventListener('click', function () {
          toggleResearch(btn.getAttribute('data-id'));
        });
      });
    }).catch(function () {
      if (progress) progress.textContent = 'Research APIs unavailable.';
    });

    var sysOut = $('ops-systems-output');
    if (sysOut && !sysOut.dataset.loaded) {
      sysOut.dataset.loaded = '1';
    }
  }

  function toggleResearch(nodeId) {
    if (!nodeId) return;
    var user = uid();
    fetchJson('/api/lab/chapter2-research?user_id=' + encodeURIComponent(user)).then(function (res) {
      var ids = ((res.data || {}).researched_ids || []).slice();
      var i = ids.indexOf(nodeId);
      if (i >= 0) ids.splice(i, 1);
      else ids.push(nodeId);
      return fetch('/api/lab/chapter2-research', {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ user_id: user, researched_ids: ids }),
      }).then(function () {
        loadResearch();
      });
    });
  }

  function explorePulse(deep) {
    var user = uid();
    var status = $('ops-explore-status');
    if (status) status.textContent = deep ? 'Deep scan…' : 'Exploration pulse…';
    fetch('/api/lab/explore', {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ user_id: user, mode: deep ? 'deep_scan' : 'pulse' }),
    })
      .then(function (r) {
        return r.json();
      })
      .then(function (d) {
        if (status) {
          status.textContent = d.success
            ? 'OK · ' + JSON.stringify(d.rewards || d).slice(0, 160)
            : 'Failed · ' + (d.error || d.message || '');
        }
        loadResearch();
      })
      .catch(function () {
        if (status) status.textContent = 'Explore request failed.';
      });
  }

  function runSystemsAudit() {
    var out = $('ops-systems-output');
    if (out) out.innerHTML = '<p class="ops-muted">Running systems audit…</p>';
    fetchJson('/api/lab/systems-check?user_id=' + encodeURIComponent(uid())).then(function (res) {
      var d = res.data || {};
      var checks = d.checks || [];
      if (!out) return;
      out.innerHTML =
        '<p class="ops-muted">' +
        esc((d.all_ok ? 'All ok · ' : 'Partial · ') + (d.passed || 0) + '/' + (d.total || checks.length)) +
        '</p><table class="ops-table"><thead><tr><th>Check</th><th>Status</th></tr></thead><tbody>' +
        checks
          .map(function (c) {
            return (
              '<tr class="' +
              (c.ok ? 'ok' : 'fail') +
              '"><td>' +
              esc(c.label || c.name) +
              '</td><td>' +
              (c.ok ? 'OK' : esc(String(c.status || c.error || 'fail'))) +
              '</td></tr>'
            );
          })
          .join('') +
        '</tbody></table>';
    });
  }

  function bind() {
    document.querySelectorAll('.ops-tab').forEach(function (btn) {
      btn.addEventListener('click', function () {
        showTab(btn.getAttribute('data-tab'));
      });
    });
    var saveTok = $('ops-save-token');
    if (saveTok) {
      saveTok.addEventListener('click', function () {
        var inp = $('ops-token-input');
        setOpsToken(inp ? inp.value : '');
        loadStatus();
        loadOpenItems();
      });
    }
    var tokInp = $('ops-token-input');
    if (tokInp) tokInp.value = opsToken();

    var b;
    b = $('ops-refresh-status');
    if (b) b.addEventListener('click', loadStatus);
    b = $('ops-refresh-network');
    if (b) b.addEventListener('click', loadNetwork);
    b = $('ops-run-probes');
    if (b) b.addEventListener('click', runProbes);
    b = $('ops-refresh-open');
    if (b) b.addEventListener('click', loadOpenItems);
    b = $('ops-explore');
    if (b) b.addEventListener('click', function () { explorePulse(false); });
    b = $('ops-deep-scan');
    if (b) b.addEventListener('click', function () { explorePulse(true); });
    b = $('ops-systems-check');
    if (b) b.addEventListener('click', runSystemsAudit);
    b = $('ops-refresh-research');
    if (b) b.addEventListener('click', loadResearch);

    function noteAction(msg) {
      var n = $('ops-action-note');
      if (n) n.textContent = msg || '';
    }
    function postOps(path) {
      noteAction('Working…');
      return fetchJson(path, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: '{}',
      }).then(function (res) {
        var d = res.data || {};
        noteAction(
          (d.success ? 'OK · ' : 'FAIL · ') +
            (d.message || d.error || d.mode || ('http ' + res.http))
        );
        loadStatus();
        return res;
      }).catch(function () {
        noteAction('Request failed');
      });
    }
    b = $('ops-soft-restart');
    if (b) b.addEventListener('click', function () {
      if (!opsToken() && !window.confirm('No ops token saved — continue soft-restart?')) return;
      postOps('/api/ops/daemon/soft-restart');
    });
    b = $('ops-unlock-staking');
    if (b) b.addEventListener('click', function () { postOps('/api/ops/daemon/unlock-staking'); });
    b = $('ops-maintain-ping');
    if (b) b.addEventListener('click', function () { postOps('/api/mn2/masternode/maintain-ping'); });
    b = $('ops-circuit-reset');
    if (b) b.addEventListener('click', function () { postOps('/api/ops/daemon/circuit-reset'); });

    var hash = (location.hash || '#status').replace(/^#/, '') || 'status';
    if (!document.getElementById('ops-panel-' + hash)) hash = 'status';
    showTab(hash);
  }

  global.OpsConsole = {
    showTab: showTab,
    loadStatus: loadStatus,
    loadNetwork: loadNetwork,
    runProbes: runProbes,
    uid: uid,
  };

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', bind);
  } else {
    bind();
  }
})(window);
