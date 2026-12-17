/**
 * Profile hub — focused tabs, overview summary, deep links (#mn2-wallet).
 */
(function (global) {
  'use strict';

  function escapeHtml(value) {
    if (global.profileEscapeHtml) return global.profileEscapeHtml(value);
    return String(value ?? '').replace(/[&<>"']/g, function (ch) {
      return ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[ch];
    });
  }

  function hubUserId() {
    var fromProfile = global.profileManager && global.profileManager.userId;
    if (global.MnUserId && global.MnUserId.isUsable(fromProfile)) return String(fromProfile).trim();
    if (global.MnUserId && typeof global.MnUserId.read === 'function') return global.MnUserId.read();
    return '';
  }

  var SCROLL_MAP = {
    overview: 'profile-hub-overview',
    avatar: 'profile-section-avatar',
    account: 'profile-section-account',
    skills: 'profile-section-skills',
    trophies: 'profile-trophies-card',
    points: 'profile-section-points',
    leaderboard: 'profile-section-leaderboard',
    shop: 'profile-section-shop',
    wallet: 'mn2-wallet',
    settings: 'account-privacy-card',
    security: 'profile-section-security-layer',
    agents: 'my-agents-card',
    activity: 'profile-section-activity',
    lab: 'profile-section-lab-logbook',
    pictures: 'profile-section-profiler-pictures',
    battle: 'quick-battle-profile-card',
    progress: 'profile-section-achievements',
  };

  function fmtNum(n) {
    var x = Number(n);
    if (!isFinite(x)) return '—';
    if (x >= 1000000) return (x / 1000000).toFixed(1).replace(/\.0$/, '') + 'M';
    if (Math.abs(x) >= 10000) return Math.round(x).toLocaleString();
    if (Number.isInteger(x)) return String(x);
    return x.toFixed(x < 10 ? 2 : 1);
  }

  function setElText(id, text) {
    var el = document.getElementById(id);
    if (el) el.textContent = text;
  }

  function pulseGlanceStrip() {
    var strip = document.getElementById('profile-glance-stats');
    if (!strip) return;
    strip.classList.remove('profile-stats-pulse');
    void strip.offsetWidth;
    strip.classList.add('profile-stats-pulse');
  }

  function updateMn2Glow(balance) {
    var stat = document.getElementById('profile-glance-mn2-stat');
    if (!stat) return;
    var glow = isFinite(balance) && balance > 0;
    stat.classList.toggle('profile-glance-mn2-glow', glow);
  }

  function animateStat(id, target, opts) {
    opts = opts || {};
    var el = document.getElementById(id);
    if (!el) return;
    var targetNum = Number(target);
    if (!isFinite(targetNum)) {
      el.textContent = '—';
      delete el.dataset.rawValue;
      return;
    }
    var start = Number(el.dataset.rawValue);
    if (!isFinite(start)) start = 0;
    if (opts.instant || Math.abs(targetNum - start) < 0.0001) {
      el.dataset.rawValue = String(targetNum);
      el.textContent = fmtNum(targetNum);
      return;
    }
    var duration = opts.duration != null ? opts.duration : 720;
    var t0 = global.performance ? performance.now() : Date.now();
    el.dataset.rawValue = String(targetNum);
    function frame(now) {
      var t = global.performance ? now : Date.now();
      var p = Math.min(1, (t - t0) / duration);
      var eased = 1 - Math.pow(1 - p, 3);
      var cur = start + (targetNum - start) * eased;
      el.textContent = fmtNum(cur);
      if (p < 1) requestAnimationFrame(frame);
      else el.textContent = fmtNum(targetNum);
    }
    requestAnimationFrame(frame);
  }

  var HUB_GROUPS = {
    home: {
      label: 'Home',
      routes: ['overview', 'leaderboard', 'avatar', 'pictures'],
      scroll: 'profile-hub-overview',
    },
    wallet: {
      label: 'Wallet',
      routes: ['wallet'],
      scroll: 'mn2-wallet',
    },
    account: {
      label: 'Account',
      routes: ['account', 'security', 'settings'],
      scroll: 'profile-section-account',
    },
    progress: {
      label: 'Progress',
      routes: ['points', 'trophies', 'activity', 'skills', 'progress'],
      scroll: 'profile-section-points',
    },
    play: {
      label: 'Play',
      routes: ['shop', 'agents', 'lab', 'battle'],
      scroll: 'profile-section-shop',
    },
  };

  var ROUTE_TO_GROUP = {};
  Object.keys(HUB_GROUPS).forEach(function (group) {
    HUB_GROUPS[group].routes.forEach(function (route) {
      ROUTE_TO_GROUP[route] = group;
    });
  });

  var TAB_ALIASES = {
    overview: 'home',
    dashboard: 'home',
    home: 'home',
    leaderboard: 'home',
    avatar: 'home',
    pictures: 'home',
    wallet: 'wallet',
    account: 'account',
    user: 'account',
    security: 'account',
    settings: 'account',
    progress: 'progress',
    points: 'progress',
    trophies: 'progress',
    activity: 'progress',
    skills: 'progress',
    play: 'play',
    shop: 'play',
    inventory: 'play',
    agents: 'play',
    lab: 'play',
    battle: 'play',
  };

  var state = { group: 'home' };

  var SUMMARY_STATS = [
    { key: 'level', label: 'Level' },
    { key: 'xp_total', label: 'XP' },
    { key: 'coins', label: 'Coins' },
    { key: 'game_points', label: 'Game' },
    { key: 'battle_points', label: 'Battle' },
    { key: 'trophy_points', label: 'Trophies' },
  ];

  var profileGlanceInitialized = false;

  function renderProfileGlance(data, uid, opts) {
    opts = opts || {};
    var pts =
      data && data.unified_points && data.unified_points.points ? data.unified_points.points : {};
    var profile = (data && data.profile) || {};
    var prefs = profile.preferences || {};
    var display = prefs.display_name || profile.display_name || profile.username || uid;
    var level = pts.level != null ? pts.level : 1;
    var animate = opts.animate === true || (opts.animate !== false && profileGlanceInitialized);
    profileGlanceInitialized = true;
    if (animate) pulseGlanceStrip();
    var statOpts = animate ? {} : { instant: true };
    animateStat('profile-glance-level', level, statOpts);
    animateStat('profile-glance-xp', pts.xp_total != null ? pts.xp_total : 0, statOpts);
    animateStat('profile-glance-coins', pts.coins != null ? pts.coins : 0, statOpts);
    animateStat('profile-glance-battle', pts.battle_points != null ? pts.battle_points : 0, statOpts);
    animateStat('profile-glance-game', pts.game_points != null ? pts.game_points : 0, statOpts);
    animateStat('profile-core-level', level, statOpts);
    var pill = document.getElementById('profile-hero-user-pill');
    if (pill) {
      var shortId = uid.length > 18 ? uid.slice(0, 8) + '…' + uid.slice(-4) : uid;
      pill.textContent = String(display).slice(0, 24) + (String(display).length > 24 ? '…' : '') + ' · ' + shortId;
    }
    var glanceFetch = (global.Mn2SiteBridge && global.Mn2SiteBridge.loadFastBalance)
      ? global.Mn2SiteBridge.loadFastBalance()
      : fetch('/api/mn2/balance/fast?user_id=' + encodeURIComponent(uid), { credentials: 'same-origin' }).then(function (r) { return r.json(); });
    glanceFetch
      .then(function (b) {
        var bal = b && b.mn2_balance != null ? Number(b.mn2_balance) : NaN;
        updateMn2Glow(bal);
        if (isFinite(bal)) setElText('profile-glance-mn2', window.MnWallet ? window.MnWallet.fmt.mn2(bal) : String(bal));
        else setElText('profile-glance-mn2', '—');
        if (window.MnWallet && !window.__profileHubWalletSub) {
          window.__profileHubWalletSub = true;
          window.MnWallet.subscribe(function (s) {
            if (s && s.success) { updateMn2Glow(Number(s.mn2_balance)); setElText('profile-glance-mn2', window.MnWallet.fmt.mn2(s.mn2_balance)); }
          });
        }
      })
      .catch(function () { if (window.ErrorManager && window.ErrorManager.logJSError) { window.ErrorManager.logJSError(new Error('caught'), { source: 'profile-hub.js', context: 'catch' }); }
        updateMn2Glow(NaN);
        setElText('profile-glance-mn2', '—');
      });
  }

  function renderPointsPanel(data) {
    var el = document.getElementById('profile-points-panel');
    if (!el) return;
    var panel = (data && data.points_panel) || {};
    var core = panel.core || [];
    var useful = panel.useful || [];
    if (!core.length && !useful.length) {
      el.textContent = 'No points data yet.';
      return;
    }
    function row(items, title) {
      if (!items.length) return '';
      return (
        '<div class="profile-points-block"><div class="profile-points-block-title">' +
        escapeHtml(title) +
        '</div><div class="profile-points-grid">' +
        items
          .map(function (it) {
            return (
              '<div class="profile-points-cell"><div class="v">' +
              escapeHtml(fmtNum(it.value)) +
              '</div><div class="l">' +
              escapeHtml(it.label || it.key) +
              '</div></div>'
            );
          })
          .join('') +
        '</div></div>'
      );
    }
    el.innerHTML = row(core, 'Core') + row(useful, 'Useful');
  }

  function renderHubSummary(data) {
    var pts =
      data && data.unified_points && data.unified_points.points ? data.unified_points.points : {};
    var sum = document.getElementById('profile-hub-summary');
    renderPointsPanel(data);
    if (sum) {
      sum.innerHTML =
        '<div class="fp-stats profile-hub-fp-stats">' +
        SUMMARY_STATS.map(function (item) {
          var v = pts[item.key] != null ? pts[item.key] : 0;
          return (
            '<div class="fp-stat"><div class="v">' +
            escapeHtml(fmtNum(v)) +
            '</div><div class="l">' +
            escapeHtml(item.label) +
            '</div></div>'
          );
        }).join('') +
        '</div>';
      var shop = (data && data.shop_summary) || {};
      var inv = shop.inventory && shop.inventory.length ? shop.inventory.length : 0;
      var pur = shop.purchases && shop.purchases.length ? shop.purchases.length : 0;
      sum.innerHTML +=
        '<p class="profile-hub-shop-line">Shop inventory <strong>' +
        inv +
        '</strong> · recent purchases <strong>' +
        pur +
        '</strong></p>';
    }
    var lb = document.getElementById('profile-hub-leaderboard-snippet');
    if (lb && data && data.leaderboard_snippet && data.leaderboard_snippet.length) {
      lb.innerHTML =
        '<ol class="profile-leaderboard-list">' +
        data.leaderboard_snippet
          .map(function (row, i) {
            return (
              '<li><span class="profile-lb-rank">' +
              (i + 1) +
              '</span><code>' +
              escapeHtml(row.user_id || 'user') +
              '</code><span class="profile-lb-xp">' +
              escapeHtml(fmtNum(row.xp_total || 0)) +
              ' XP</span></li>'
            );
          })
          .join('') +
        '</ol>';
    } else if (lb) {
      lb.innerHTML = '<p class="fp-muted">No leaderboard data yet.</p>';
    }
  }

  global.refreshProfileHubSummary = function (userId, opts) {
    var uid = userId || hubUserId();
    if (!uid || (global.MnUserId && !global.MnUserId.isUsable(uid))) return Promise.resolve(null);
    return fetch('/api/user/profile/' + encodeURIComponent(uid) + '/aggregated')
      .then(function (r) {
        return r.json();
      })
      .then(function (data) {
        if (data && data.success) {
          renderHubSummary(data);
          renderProfileGlance(data, uid, { animate: opts && opts.animate });
        }
        return data;
      })
      .catch(function () { if (window.ErrorManager && window.ErrorManager.logJSError) { window.ErrorManager.logJSError(new Error('caught'), { source: 'profile-hub.js', context: 'catch' }); }
        var sum = document.getElementById('profile-hub-summary');
        if (sum) sum.textContent = 'Could not load unified overview.';
        return null;
      });
  };

  function resolveGroup(key) {
    if (!key) return 'home';
    key = String(key).toLowerCase();
    if (HUB_GROUPS[key]) return key;
    if (TAB_ALIASES[key]) return TAB_ALIASES[key];
    if (ROUTE_TO_GROUP[key]) return ROUTE_TO_GROUP[key];
    return 'home';
  }

  function syncGroupButtons(group) {
    document.querySelectorAll('#profile-hub-nav [data-hub-group], #profile-hub-dock [data-hub-group]').forEach(function (btn) {
      var on = btn.getAttribute('data-hub-group') === group;
      btn.classList.toggle('is-active', on);
      btn.classList.toggle('active', on);
      if (btn.getAttribute('role') === 'tab') btn.setAttribute('aria-selected', on ? 'true' : 'false');
    });
  }

  function buildJumpChips(group) {
    var jump = document.getElementById('profile-hub-jump');
    if (!jump) return;
    var meta = HUB_GROUPS[group];
    if (!meta) {
      jump.hidden = true;
      jump.innerHTML = '';
      return;
    }
    var chips = [];
    document.querySelectorAll('[data-profile-route]').forEach(function (el) {
      if (el.hidden || !el.id) return;
      var routes = (el.getAttribute('data-profile-route') || '').split(/\s+/).filter(Boolean);
      var match = routes.some(function (r) { return meta.routes.indexOf(r) !== -1; });
      if (!match) return;
      var titleEl = el.querySelector('.section-title, h2, h3');
      var label = titleEl ? titleEl.textContent.replace(/\s+/g, ' ').trim() : el.id;
      if (label.length > 28) label = label.slice(0, 26) + '…';
      if (!label) return;
      chips.push({ id: el.id, label: label });
    });
    if (chips.length < 2) {
      jump.hidden = true;
      jump.innerHTML = '';
      return;
    }
    jump.hidden = false;
    jump.innerHTML = chips
      .map(function (c) {
        return (
          '<button type="button" class="profile-hub-jump-chip" data-hub-jump="' +
          escapeHtml(c.id) +
          '">' +
          escapeHtml(c.label) +
          '</button>'
        );
      })
      .join('');
  }

  function runGroupSideEffects(group) {
    if (group === 'wallet' && global.ProfileMn2Wallet && typeof global.ProfileMn2Wallet.load === 'function') {
      global.ProfileMn2Wallet.load();
    }
    if (group === 'play' && global.profileManager && typeof global.profileManager.loadShopInventoryV9 === 'function') {
      global.profileManager.loadShopInventoryV9();
    }
    if (group === 'account' && global.profileManager) {
      if (typeof global.profileManager.loadPasswordProtection === 'function') {
        global.profileManager.loadPasswordProtection();
      }
      if (typeof global.profileManager.loadAccountSecurity === 'function') {
        global.profileManager.loadAccountSecurity();
      }
      if (global.Mn2WithdrawalSecurity && typeof global.Mn2WithdrawalSecurity.refresh === 'function') {
        global.Mn2WithdrawalSecurity.refresh();
      }
    }
  }

  global.applyFocusedProfileRoute = function (routeOrGroup) {
    var group = resolveGroup(routeOrGroup);
    var meta = HUB_GROUPS[group] || HUB_GROUPS.home;
    state.group = group;
    document.body.classList.add('profile-route-focused', 'profile-route-ready');
    document.body.setAttribute('data-profile-group', group);
    document.querySelectorAll('[data-profile-route]').forEach(function (el) {
      var routes = (el.getAttribute('data-profile-route') || '').split(/\s+/).filter(Boolean);
      el.hidden = !routes.some(function (r) { return meta.routes.indexOf(r) !== -1; });
    });
    syncGroupButtons(group);
    var hubStatus = document.getElementById('profile-hub-status');
    if (hubStatus) hubStatus.textContent = meta.label;
    buildJumpChips(group);
    runGroupSideEffects(group);
  };

  function navigateHubTab(key, scroll) {
    var group = resolveGroup(key);
    global.applyFocusedProfileRoute(group);
    try {
      var url = new URL(global.location.href);
      if (group === 'home') url.searchParams.delete('tab');
      else url.searchParams.set('tab', group);
      global.history.replaceState({}, document.title, url.pathname + url.search + url.hash);
    } catch (e) { if (window.ErrorManager && window.ErrorManager.logJSError) { window.ErrorManager.logJSError(e instanceof Error ? e : new Error(String(e)), { source: 'profile-hub.js', context: 'catch' }); }
      /* ignore */
    }
    if (scroll !== false) {
      var meta = HUB_GROUPS[group] || HUB_GROUPS.home;
      var id = meta.scroll || 'profile-hub-overview';
      var el = document.getElementById(id);
      if (el && !el.hidden) el.scrollIntoView({ behavior: 'smooth', block: 'start' });
      else {
        var wrap = document.querySelector('.profile-hub-tabs-wrap');
        if (wrap) wrap.scrollIntoView({ behavior: 'smooth', block: 'start' });
      }
    }
  }

  function resolveInitialTab() {
    var tab = new URLSearchParams(global.location.search).get('tab');
    var hashRoute = (global.location.hash || '').replace(/^#/, '').toLowerCase();
    if (!tab && (hashRoute === 'mn2-wallet' || hashRoute === 'profile-mn2-wallet-card' || hashRoute === 'wallet')) {
      tab = 'wallet';
    }
    if (!tab) return 'home';
    return resolveGroup(tab);
  }

  function wireHeroRefresh() {
    var heroRefresh = document.getElementById('profile-hero-refresh');
    if (!heroRefresh || heroRefresh._bound) return;
    heroRefresh._bound = true;
    heroRefresh.addEventListener('click', function () {
      heroRefresh.disabled = true;
      heroRefresh.textContent = 'Refreshing…';
      var jobs = [global.refreshProfileHubSummary(undefined, { animate: true })];
      if (global.profileManager && typeof global.profileManager.loadProfile === 'function') {
        jobs.push(global.profileManager.loadProfile());
      }
      Promise.all(jobs).finally(function () {
        heroRefresh.disabled = false;
        heroRefresh.textContent = 'Refresh data';
        heroRefresh.removeAttribute('disabled');
      });
    });
  }

  function wireOverviewShortcuts() {
    document.querySelectorAll('[data-profile-go-tab]').forEach(function (btn) {
      if (btn._hubGoBound) return;
      btn._hubGoBound = true;
      btn.addEventListener('click', function () {
        var key = btn.getAttribute('data-profile-go-tab');
        if (!key) return;
        navigateHubTab(key);
      });
    });
  }

  function wireHubNavigation() {
    function onGroupClick(ev) {
      var b = ev.target.closest('[data-hub-group]');
      if (!b) return;
      navigateHubTab(b.getAttribute('data-hub-group'));
    }
    var nav = document.getElementById('profile-hub-nav');
    if (nav && !nav._hubNavBound) {
      nav._hubNavBound = true;
      nav.addEventListener('click', onGroupClick);
    }
    var dock = document.getElementById('profile-hub-dock');
    if (dock && !dock._hubDockBound) {
      dock._hubDockBound = true;
      dock.addEventListener('click', onGroupClick);
    }
    var jump = document.getElementById('profile-hub-jump');
    if (jump && !jump._hubJumpBound) {
      jump._hubJumpBound = true;
      jump.addEventListener('click', function (ev) {
        var chip = ev.target.closest('[data-hub-jump]');
        if (!chip) return;
        jump.querySelectorAll('.profile-hub-jump-chip').forEach(function (c) {
          c.classList.toggle('is-active', c === chip);
        });
        var el = document.getElementById(chip.getAttribute('data-hub-jump'));
        if (el && !el.hidden) {
          el.classList.remove('profile-card-flash');
          void el.offsetWidth;
          el.classList.add('profile-card-flash');
          el.scrollIntoView({ behavior: 'smooth', block: 'start' });
        }
      });
    }
  }

  function initProfileHub() {
    var uid = hubUserId();
    wireHubNavigation();
    if (uid) global.refreshProfileHubSummary(uid);
    var initial = resolveInitialTab();
    setTimeout(function () {
      navigateHubTab(initial, initial !== 'home');
    }, 300);
    wireHeroRefresh();
    wireOverviewShortcuts();
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', initProfileHub);
  } else {
    initProfileHub();
  }
})(typeof window !== 'undefined' ? window : globalThis);
