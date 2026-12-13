/**
 * Camgirls — performer catalog, age gate, unlock, tip.
 *
 * Loads one page of performers at a time (24 of 250), searches on the server, updates a card in
 * place after an action (open chats survive), and never lets two requests of the same kind
 * overlap or a button fire twice.
 */
(function () {
  'use strict';

  var PAGE = 24;
  var performers = [];
  var total = 0;
  var hasMore = false;
  var filter = 'all';
  var query = '';
  var viewer = { signed_in: false, user_id: '' };
  var listSeq = 0;
  var listLoading = false;
  var statusInFlight = false;
  var statusTimer = null;
  var lastStatus = null;
  var searchTimer = null;

  function api(path, opts) {
    return window.cgFetchJson(path, opts);
  }

  function explain(res, fallback) {
    return window.cgExplain(res, fallback);
  }

  function staticUrl(path) {
    return typeof window.cgStatic === 'function' ? window.cgStatic(path) : path;
  }

  function pageBase() {
    if (typeof window.cgPageBase === 'function') return window.cgPageBase();
    if (typeof window.cgIsAppMount === 'function' && window.cgIsAppMount()) return '/app/';
    return '/camgirls/';
  }

  function cgPerformerHref(id) {
    if (typeof window.cgPerformerPath === 'function') return window.cgPerformerPath(id);
    return '/camgirls/p/' + encodeURIComponent(id) + '/';
  }

  var CG_SHOP_BRAND_QUERY = 'category=digital_goods&tag=camgirls';

  function cgShopHref(q) {
    q = q || '';
    if (typeof window.cgShopUrl === 'function') return window.cgShopUrl(q);
    return '/shop/' + (q ? (q.charAt(0) === '?' ? q : '?' + q) : '');
  }

  function $(id) {
    return document.getElementById(id);
  }

  function esc(s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  /** Locally stored id (only used for favourites and legacy reads; spending uses the session). */
  function localUid() {
    try {
      return window.MnUserId ? window.MnUserId.read() : '';
    } catch (e) {
      return '';
    }
  }

  function userId() {
    return viewer.user_id || localUid();
  }

  function msg(text, isErr, html) {
    var el = $('cg-msg');
    if (!el) return;
    if (html) el.innerHTML = text || '';
    else el.textContent = text || '';
    el.style.color = isErr ? '#ff8866' : '#ffaa44';
  }

  function signInHtml(prefix) {
    return esc(prefix || 'Sign in first.') + ' <a href="/profile/" style="color:#00d4ff;">Sign in or create an account →</a>';
  }

  function failMsg(res, fallback) {
    var d = res.data || {};
    if (d.code === 'age_verification_required') {
      showAgeGate(true);
      msg('18+ verification required.', true);
      return;
    }
    if (res.status === 401 || d.code === 'SESSION_REQUIRED') {
      msg(signInHtml('Sign in to unlock, tip or chat.'), true, true);
      return;
    }
    msg(explain(res, fallback), true);
  }

  /** Run fn once at a time per button. */
  function guarded(btn, fn) {
    if (!btn || btn.getAttribute('data-busy') === '1') return;
    btn.setAttribute('data-busy', '1');
    btn.disabled = true;
    var done = function () {
      btn.removeAttribute('data-busy');
      btn.disabled = false;
    };
    var out;
    try {
      out = fn();
    } catch (e) {
      done();
      return;
    }
    Promise.resolve(out).then(done, done);
  }

  /* ---------- favourites ---------- */

  function favoritesKey() {
    return 'cg_favorites_' + userId();
  }

  function loadFavorites() {
    try {
      var v = JSON.parse(localStorage.getItem(favoritesKey()) || '[]');
      return Array.isArray(v) ? v : [];
    } catch (e) {
      return [];
    }
  }

  function saveFavorites(list) {
    try {
      localStorage.setItem(favoritesKey(), JSON.stringify(list));
    } catch (e) {
      /* storage full or blocked */
    }
  }

  function toggleFav(id) {
    var favs = loadFavorites();
    var i = favs.indexOf(id);
    if (i >= 0) favs.splice(i, 1);
    else favs.push(id);
    saveFavorites(favs);
    var perf = byId(id);
    if (perf && favs.indexOf(id) >= 0) trackProfilerPicture('camgirl_favorite', perf);
    if (viewer.signed_in) {
      api('/api/camgirls/performers/' + encodeURIComponent(id) + '/favorite', { method: 'POST', body: {} });
    }
    if (filter === 'favorites') {
      reloadList();
    } else {
      refreshCard(id);
    }
  }

  function mergeServerFavorites() {
    if (!viewer.signed_in) return Promise.resolve();
    return api('/api/camgirls/favorites').then(function (res) {
      if (!res.ok || !Array.isArray(res.data.favorites)) return;
      var local = loadFavorites();
      var merged = local.slice();
      res.data.favorites.forEach(function (f) {
        if (merged.indexOf(f) < 0) merged.push(f);
      });
      if (merged.length !== local.length) saveFavorites(merged);
    });
  }

  /* ---------- age gate ---------- */

  function showAgeGate(show) {
    var gate = $('cg-age-gate');
    if (gate) gate.style.display = show ? 'block' : 'none';
  }

  function verifyAge() {
    var btn = $('cg-age-btn');
    var input = $('cg-birth-year');
    var year = parseInt((input || {}).value, 10);
    if (!year) {
      msg('Enter your birth year.', true);
      return;
    }
    guarded(btn, function () {
      // confirm:true is required by the API; the page used to omit it, so every check failed.
      return api('/api/camgirls/age-verify', { method: 'POST', body: { birth_year: year, confirm: true } }).then(function (res) {
        if (res.ok && res.data.success) {
          showAgeGate(false);
          performers.forEach(function (p) {
            p.age_verified = true;
          });
          msg('Age verified — unlock and tip enabled.');
        } else {
          failMsg(res, 'Verification failed');
        }
      });
    });
  }

  function needAge() {
    showAgeGate(true);
    msg('18+ verification required.', true);
  }

  /* ---------- viewer banner ---------- */

  function renderViewer() {
    var el = $('cg-viewer');
    if (!el) return;
    if (viewer.signed_in) {
      el.innerHTML = 'Signed in as <strong>' + esc(viewer.user_id) + '</strong> — unlocks and tips use your MN2 wallet.';
    } else {
      el.innerHTML = 'Browsing as guest. ' + signInHtml('Sign in to unlock rooms, tip and chat.');
    }
    el.style.display = 'block';
  }

  function applyViewer(v) {
    if (!v) return;
    var changed = viewer.signed_in !== !!v.signed_in || viewer.user_id !== (v.user_id || '');
    viewer = { signed_in: !!v.signed_in, user_id: v.user_id || '' };
    if (changed) renderViewer();
  }

  /* ---------- tracking ---------- */

  function portraitUrl(p) {
    return p.picture_url || (p.media && (p.media.picture_url || p.media.avatar_hd_url)) || p.icon_url || p.avatar_url || '';
  }

  function trackProfilerPicture(action, p) {
    var pic = portraitUrl(p);
    var uid = userId();
    if (!pic || !uid) return;
    api('/api/profiler/track', {
      method: 'POST',
      body: { user_id: uid, action_type: action, metadata: { performer_id: p.id, picture_url: pic } },
    }).then(function () {
      return api('/api/profiler/pictures', { method: 'POST', body: { user_id: uid, url: pic, source: 'camgirls_' + action } });
    });
  }

  /* ---------- pills / media ---------- */

  function infobarPill(label, on) {
    return '<span class="cg-infobar-pill' + (on ? ' cg-infobar-on' : '') + '">' + esc(label) + '</span>';
  }

  var CG_UPGRADE_LABELS = { portrait_pictures: 'Portrait', close_up: 'Close-up', icon_webp: 'HD icon', gallery_hd: 'HD gallery' };

  function upgradeLabel(tag) {
    return CG_UPGRADE_LABELS[tag] || String(tag || '').replace(/_/g, ' ');
  }

  function performerUpgradeBar(p) {
    var tags = p.studio_upgrades || (p.media && p.media.studio_upgrades) || [];
    if (!tags.length) return '';
    return (
      '<div class="cg-infobar-upgrades">' +
      tags.map(function (tag) {
        return '<span class="cg-upgrade-pill">' + esc(upgradeLabel(tag)) + '</span>';
      }).join('') +
      '</div>'
    );
  }

  function performerMediaBlock(p) {
    var m = p.media;
    if (!m) {
      var pic = portraitUrl(p);
      return pic ? '<div class="cg-media-block"><img class="cg-card-portrait" src="' + esc(staticUrl(pic)) + '" alt="" loading="lazy"></div>' : '';
    }
    var gal = (m.gallery || []).slice(0, 4);
    var portrait = portraitUrl(p);
    var hero = portrait ? '<img class="cg-card-portrait" src="' + esc(staticUrl(portrait)) + '" alt="" loading="lazy">' : '';
    var thumbs = gal
      .map(function (url, idx) {
        var cls = 'cg-gallery-thumb' + (idx === gal.length - 1 ? ' cg-closeup-thumb' : '');
        return '<img class="' + cls + '" src="' + esc(staticUrl(url)) + '" alt="" loading="lazy">';
      })
      .join('');
    var preview = '';
    if (m.preview_video_url || m.preview_video_mp4_url) {
      var vsrc = '';
      if (m.preview_video_url) vsrc += '<source src="' + esc(staticUrl(m.preview_video_url)) + '" type="video/webm">';
      if (m.preview_video_mp4_url) vsrc += '<source src="' + esc(staticUrl(m.preview_video_mp4_url)) + '" type="video/mp4">';
      preview =
        '<video class="cg-preview-video" muted loop playsinline preload="none" poster="' +
        esc(staticUrl(m.preview_poster_url || '')) + '">' + vsrc + '</video>';
    } else if (m.preview_loop_svg_url) {
      preview = '<img class="cg-preview-video" src="' + esc(staticUrl(m.preview_loop_svg_url)) + '" alt="Preview loop" loading="lazy">';
    }
    var resell = '';
    if (p.resell && p.resell.logo_url) {
      var shopQ = p.resell.shop_query || (p.resell.shop_item_id ? 'highlight=' + encodeURIComponent(p.resell.shop_item_id) : CG_SHOP_BRAND_QUERY);
      resell =
        '<a class="cg-resell-link" href="' + esc(staticUrl(p.resell.logo_url)) + '" download title="Logo">Logo</a> · ' +
        '<a class="cg-resell-link" href="' + esc(cgShopHref(shopQ)) + '">Buy brand pack</a> · ' +
        '<a class="cg-resell-link" href="' + esc(window.cgApi('/api/camgirls/performers/' + encodeURIComponent(p.id) + '/media')) +
        '" target="_blank" rel="noopener">Manifest</a>';
    }
    return (
      '<div class="cg-media-block">' + hero + preview +
      '<div class="cg-gallery-row">' + thumbs + '</div>' +
      performerUpgradeBar(p) +
      (resell ? '<p class="cg-resell-row">' + resell + '</p>' : '') +
      '</div>'
    );
  }

  function performerInfobar(p) {
    var t = p.tech || {};
    var voice = t.voice_mode === 'live' ? 'Voice live' : 'Voice preview';
    var pay = (t.payments && t.payments.length ? t.payments.join(' + ') : 'MN2').toUpperCase();
    var agent = t.task_kind ? 'Agent · ' + t.task_kind : 'Agent';
    return (
      '<div class="cg-infobar">' +
      infobarPill('Live AI', !!t.online) +
      infobarPill(voice, true) +
      infobarPill(agent, !!t.agent_id) +
      infobarPill(pay, true) +
      infobarPill('Chat·Gifts·Dance', !!(t.features && t.features.length)) +
      (portraitUrl(p) ? infobarPill('Portrait', true) : '') +
      '</div>' + performerUpgradeBar(p)
    );
  }

  /* ---------- explorer bridge ---------- */

  function bindExplorerJump() {
    var form = $('cg-explorer-jump');
    if (!form || form.getAttribute('data-bound') === '1') return;
    form.setAttribute('data-bound', '1');
    form.addEventListener('submit', function (ev) {
      ev.preventDefault();
      var ex = (lastStatus && lastStatus.explorer) || null;
      var input = $('cg-explorer-query');
      var q = (input && input.value ? input.value : '').trim();
      var url;
      if (ex && ex.url) {
        if (!q) url = ex.url;
        else if (/^[a-fA-F0-9]{64}$/.test(q) && ex.tx_url) url = ex.tx_url.replace('{q}', encodeURIComponent(q));
        else if (ex.address_url) url = ex.address_url.replace('{q}', encodeURIComponent(q));
        else url = ex.url;
      } else {
        // Status not loaded yet: the main-site explorer always exists.
        url = 'https://masternoder.dk/explorer/';
      }
      window.open(url, '_blank', 'noopener');
    });
  }

  /* ---------- agents / status ---------- */

  function loadAgents() {
    var strip = $('cg-agents');
    var chips = $('cg-agent-chips');
    if (!strip || !chips) return;
    api('/api/camgirls/agents?limit=12').then(function (res) {
      var d = res.data || {};
      if (!res.ok || !d.agents || !d.agents.length) return;
      strip.style.display = 'block';
      var more = Math.max(0, (d.count || d.agents.length) - d.agents.length);
      chips.innerHTML =
        d.agents.map(function (a) {
          return '<span class="cg-agent-chip">' + esc(a.display_name || a.agent_id) + '</span>';
        }).join('') + (more ? '<span class="cg-agent-chip">+' + more + ' more</span>' : '');
    });
  }

  function todoLi(item) {
    var done = String(item.priority || '').toLowerCase() === 'done';
    return (
      '<li class="' + (done ? 'cg-todo-done' : 'cg-todo-open') + '"><span class="cg-todo-pri">' +
      esc(item.priority || '—') + '</span><strong>' + esc(item.title || '') + '</strong> — ' + esc(item.detail || '') + '</li>'
    );
  }

  function countOpen(items) {
    return (items || []).filter(function (item) {
      return String(item.priority || '').toLowerCase() !== 'done';
    }).length;
  }

  function loadStatus() {
    var strip = $('cg-status-strip');
    var chips = $('cg-info-chips');
    var text = $('cg-status-text');
    var todos = $('cg-next-todos');
    var needsStrip = strip && chips && text;
    if (statusInFlight) return;
    statusInFlight = true;
    api('/api/camgirls/status?compact=1').then(function (res) {
      statusInFlight = false;
      var d = res.data || {};
      if (!res.ok || !d.success) return;
      lastStatus = d;
      applyViewer(d.viewer);
      var hostCount = $('cg-host-count');
      if (hostCount && d.performers_count) hostCount.textContent = String(d.performers_count);
      if (!needsStrip) return;
      strip.style.display = 'block';
      var pays = (d.platform_tech && d.platform_tech.payments) || [];
      var ex = d.explorer || {};
      chips.innerHTML =
        infobarPill((d.performers_online || 0) + ' performers', true) +
        infobarPill((d.agents_linked || 0) + ' agents linked', true) +
        infobarPill(d.voice_live ? 'LiveKit live' : 'LiveKit preview', true) +
        infobarPill(d.paypal_configured ? 'PayPal on' : 'PayPal off', !!d.paypal_configured) +
        infobarPill('MN2 wallet', true) +
        infobarPill((pays.join(' + ') || 'mn2').toUpperCase(), true) +
        infobarPill('Catalog: ' + (d.catalog_source || 'json'), true) +
        (ex.degraded ? infobarPill('Explorer: fallback', false) : '');
      text.textContent = d.note || 'AI studio ready';
      if (todos) {
        var byCat = d.next_todos_by_category || [];
        if (byCat.length) {
          var openTotal = byCat.reduce(function (sum, cat) {
            return sum + countOpen(cat.items || []);
          }, 0);
          todos.innerHTML =
            '<p class="cg-todo-summary">' + openTotal + ' open</p>' +
            byCat.map(function (cat) {
              var catItems = cat.items || [];
              if (!catItems.length) return '';
              var head = '<div class="cg-todo-cat"><h4 class="cg-todo-cat-title">' + esc(cat.title || cat.id || '') + '</h4>';
              if (cat.description) head += '<p class="cg-todo-cat-desc">' + esc(cat.description) + '</p>';
              return head + '<ol>' + catItems.map(todoLi).join('') + '</ol></div>';
            }).join('');
        } else {
          var items = d.next_todos || [];
          todos.innerHTML = items.length ? '<ol>' + items.map(todoLi).join('') + '</ol>' : '<ol><li>All Phase 0 items shipped — see MN2_TODO for ops.</li></ol>';
        }
      }
    });
  }

  /** One status poll at a time, paused while the tab is hidden. */
  function startStatusPoll() {
    if (statusTimer) return;
    statusTimer = setInterval(function () {
      if (document.hidden) return;
      loadStatus();
    }, 60000);
  }

  /* ---------- PayPal ---------- */

  function paypalCheckout(action, performerId, extra) {
    extra = extra || {};
    var body = { user_id: userId(), action: action || 'unlock', performer_id: performerId };
    if (extra.amount_mn2 != null) body.amount_mn2 = extra.amount_mn2;
    if (extra.gift_id) body.gift_id = extra.gift_id;
    if (extra.minutes != null) body.minutes = extra.minutes;
    return api('/api/camgirls/paypal/create-order', { method: 'POST', body: body }).then(function (res) {
      var d = res.data || {};
      if (d.code === 'age_verification_required') {
        needAge();
        return;
      }
      if (d.approve_url) {
        try {
          sessionStorage.setItem('cg_paypal_order', d.order_id || '');
          sessionStorage.setItem(
            'cg_paypal_ctx',
            JSON.stringify({ action: action, performer_id: performerId, gift_id: extra.gift_id || '', minutes: extra.minutes || 0 })
          );
        } catch (e) {
          /* private mode */
        }
        window.location.href = d.approve_url;
      } else {
        failMsg(res, 'PayPal unavailable');
      }
    });
  }

  window.CamgirlsPaypal = { checkout: paypalCheckout };

  function handlePayPalReturn() {
    var params = new URLSearchParams(window.location.search);
    function clean() {
      if (window.history && window.history.replaceState) window.history.replaceState({}, '', pageBase());
    }
    if (params.get('paypal') === 'cancel') {
      try {
        sessionStorage.removeItem('cg_paypal_order');
        sessionStorage.removeItem('cg_paypal_ctx');
      } catch (e) {
        /* ignore */
      }
      clean();
      return;
    }
    var orderId = params.get('token') || '';
    var paypalCtx = {};
    try {
      orderId = orderId || sessionStorage.getItem('cg_paypal_order') || '';
      sessionStorage.removeItem('cg_paypal_order');
      paypalCtx = JSON.parse(sessionStorage.getItem('cg_paypal_ctx') || '{}');
      sessionStorage.removeItem('cg_paypal_ctx');
    } catch (e) {
      paypalCtx = {};
    }
    var approved = params.get('paypal') === 'success' || !!(params.get('PayerID') || params.get('PayerId'));
    if (!orderId || !approved) {
      if (params.get('paypal') === 'success' && !orderId) {
        msg('PayPal approved — capture will finish from the order webhook if unlock did not apply.');
      }
      return;
    }
    api('/api/camgirls/paypal/capture', { method: 'POST', body: { user_id: userId() || params.get('user_id') || '', order_id: orderId } }).then(function (res) {
      var d = res.data || {};
      var doneMsg = 'PayPal payment complete!';
      if (d.success) {
        if (paypalCtx.action === 'unlock') doneMsg = 'Room unlocked via PayPal!';
        else if (paypalCtx.action === 'tip') doneMsg = 'Tip sent via PayPal — thank you!';
        else if (paypalCtx.action === 'gift') doneMsg = 'Gift sent via PayPal!';
        else if (paypalCtx.action === 'fan_club') doneMsg = 'Fan club joined via PayPal!';
        else if (paypalCtx.action === 'private_show') doneMsg = 'Private show started via PayPal!';
      }
      msg(d.success ? doneMsg : explain(res, 'Capture failed'), !d.success);
      if (d.success) reloadList();
      clean();
    });
  }

  /* ---------- actions ---------- */

  function byId(id) {
    for (var i = 0; i < performers.length; i++) if (performers[i].id === id) return performers[i];
    return null;
  }

  function act(btn, path, body, okText, onOk) {
    guarded(btn, function () {
      return api(path, { method: 'POST', body: body || {} }).then(function (res) {
        if (res.ok && res.data.success) {
          msg(okText);
          if (onOk) onOk(res.data);
        } else {
          failMsg(res, 'Action failed');
        }
      });
    });
  }

  function onAction(btn) {
    var id;
    if ((id = btn.getAttribute('data-unlock'))) {
      act(btn, '/api/camgirls/performers/' + encodeURIComponent(id) + '/unlock', {}, 'Room unlocked!', function () {
        var p = byId(id);
        if (p) {
          p.unlocked = true;
          trackProfilerPicture('camgirl_unlock', p);
        }
        refreshCard(id);
      });
    } else if ((id = btn.getAttribute('data-tip'))) {
      var p = byId(id);
      act(btn, '/api/camgirls/performers/' + encodeURIComponent(id) + '/tip', { amount: (p && p.tip_min_mn2) || 5 }, 'Tip sent — thank you!', function () {
        if (p) {
          p.goal_raised_mn2 = Number(p.goal_raised_mn2 || 0) + Number((p && p.tip_min_mn2) || 5);
          p.goal_percent = p.goal_mn2 ? Math.min(100, Math.floor((p.goal_raised_mn2 / p.goal_mn2) * 100)) : 0;
          refreshCard(id);
        }
      });
    } else if ((id = btn.getAttribute('data-fanclub'))) {
      act(btn, '/api/camgirls/performers/' + encodeURIComponent(id) + '/fan-club', {}, 'Welcome to the fan club!', function () {
        var q = byId(id);
        if (q) q.fan_club = true;
        refreshCard(id);
      });
    } else if ((id = btn.getAttribute('data-private'))) {
      act(btn, '/api/camgirls/performers/' + encodeURIComponent(id) + '/private-show', { minutes: 5 }, 'Private show active for 5 min!');
    } else if ((id = btn.getAttribute('data-paypal-unlock'))) {
      guarded(btn, function () {
        return paypalCheckout('unlock', id);
      });
    } else if ((id = btn.getAttribute('data-paypal-tip'))) {
      var pp = byId(id);
      guarded(btn, function () {
        return paypalCheckout('tip', id, { amount_mn2: (pp && pp.tip_min_mn2) || 5 });
      });
    } else if ((id = btn.getAttribute('data-paypal-fanclub'))) {
      guarded(btn, function () {
        return paypalCheckout('fan_club', id);
      });
    } else if ((id = btn.getAttribute('data-paypal-private'))) {
      guarded(btn, function () {
        return paypalCheckout('private_show', id, { minutes: 5 });
      });
    } else if ((id = btn.getAttribute('data-fav'))) {
      toggleFav(id);
    } else if ((id = btn.getAttribute('data-chat'))) {
      var panel = $('cg-chat-' + id);
      if (!panel) return;
      var open = panel.style.display !== 'none';
      panel.style.display = open ? 'none' : 'block';
      if (!open && window.CamgirlsStudio) window.CamgirlsStudio.openChat(panel, id);
    }
  }

  /* ---------- rendering ---------- */

  function cardHtml(p) {
    var favs = loadFavorites();
    var avatar = p.icon_url || p.avatar_url || '/static/camgirls/avatar-demo.svg';
    var unlocked = p.unlocked ? '<span class="cg-badge">Unlocked</span>' : '';
    var fanBadge = p.fan_club ? ' <span class="cg-fc-badge">Fan club</span>' : '';
    var id = esc(p.id);
    var goal = window.CamgirlsStudio && window.CamgirlsStudio.goalHtml ? window.CamgirlsStudio.goalHtml(p) : '';
    return (
      '<article class="cg-card" data-id="' + id + '">' +
      performerInfobar(p) +
      performerMediaBlock(p) +
      '<div style="display:flex;gap:12px;align-items:center;">' +
      '<img class="cg-card-thumb" src="' + esc(staticUrl(avatar)) + '" alt="">' +
      '<div><strong><a href="' + esc(cgPerformerHref(p.id)) + '" style="color:inherit;text-decoration:none;">' + esc(p.display_name) + '</a></strong> ' +
      '<span class="cg-ai-badge">AI</span>' + unlocked + fanBadge +
      (p.floor
        ? '<p style="font-size:0.75rem;opacity:0.75;margin:4px 0 0;">' + esc(p.floor.nft_name || 'NFT') + ' · ' + esc(String(p.floor.hosting_spots || '')) + ' host spots · one MN2 wallet</p>'
        : '') +
      '<p style="font-size:0.85rem;opacity:0.8;margin:6px 0 0;">' + esc(p.bio || p.tagline || '') + '</p></div>' +
      '<button type="button" class="cg-studio-btn cg-fav-btn" data-fav="' + id + '" aria-label="Toggle favourite">' + (favs.indexOf(p.id) >= 0 ? '★' : '☆') + '</button></div>' +
      '<div class="cg-actions">' +
      (p.unlocked
        ? '<button type="button" class="cg-tip" data-tip="' + id + '">Tip ' + esc(p.tip_min_mn2) + '+ MN2</button>' +
          '<button type="button" class="cg-studio-btn" data-paypal-tip="' + id + '">PayPal tip</button>'
        : '<button type="button" class="cg-unlock" data-unlock="' + id + '">Unlock ' + esc(p.unlock_price_mn2) + ' MN2</button>' +
          '<button type="button" class="cg-studio-btn" data-paypal-unlock="' + id + '">PayPal unlock</button>') +
      (p.unlocked && !p.fan_club
        ? '<button type="button" class="cg-studio-btn" data-fanclub="' + id + '">Fan club MN2</button>' +
          '<button type="button" class="cg-studio-btn" data-paypal-fanclub="' + id + '">Fan club PayPal</button>'
        : '') +
      (p.unlocked
        ? '<button type="button" class="cg-studio-btn" data-private="' + id + '">Private 5m</button>' +
          '<button type="button" class="cg-studio-btn" data-paypal-private="' + id + '">Private PayPal</button>'
        : '') +
      '<button type="button" class="cg-chat-toggle" data-chat="' + id + '">Chat</button></div>' +
      '<div class="cg-wheel-result"></div>' +
      goal +
      '<div class="cg-chat-panel" id="cg-chat-' + id + '" style="display:none;"></div>' +
      '</article>'
    );
  }

  /** Replace one card but keep its open chat panel (and typed text) intact. */
  function refreshCard(id) {
    var grid = $('cg-grid');
    var p = byId(id);
    if (!grid || !p) return;
    var old = null;
    var cards = grid.querySelectorAll('.cg-card');
    for (var i = 0; i < cards.length; i++) if (cards[i].getAttribute('data-id') === id) old = cards[i];
    if (!old) return;
    var holder = document.createElement('div');
    holder.innerHTML = cardHtml(p);
    var fresh = holder.firstChild;
    var oldPanel = old.querySelector('.cg-chat-panel');
    var newPanel = fresh.querySelector('.cg-chat-panel');
    if (oldPanel && newPanel) fresh.replaceChild(oldPanel, newPanel);
    old.parentNode.replaceChild(fresh, old);
  }

  function setCount() {
    var el = $('cg-count');
    if (!el) return;
    if (window.CG_SINGLE_PERFORMER) {
      el.textContent = '';
      return;
    }
    el.textContent = total ? 'Showing ' + performers.length + ' of ' + total + (query ? ' matching “' + query + '”' : ' performers') : '';
  }

  function renderGrid(append) {
    var grid = $('cg-grid');
    if (!grid) return;
    if (!performers.length) {
      grid.innerHTML = '<p>' + (filter === 'favorites' ? 'No favourites yet — tap ☆ on a performer.' : 'No performers match.') + '</p>';
    } else if (append) {
      var start = grid.querySelectorAll('.cg-card').length;
      var html = performers.slice(start).map(cardHtml).join('');
      grid.insertAdjacentHTML('beforeend', html);
    } else {
      grid.innerHTML = performers.map(cardHtml).join('');
    }
    var more = $('cg-more');
    if (more) more.style.display = hasMore ? 'inline-block' : 'none';
    setCount();
  }

  function renderPerformerPageMedia(p) {
    var el = $('cg-performer-media');
    if (!el || !p.media) return;
    var m = p.media;
    el.innerHTML =
      performerMediaBlock(p) +
      '<div class="cg-brand-row">' +
      '<img src="' + esc(staticUrl(m.icon_url || p.avatar_url)) + '" alt="Icon">' +
      (m.logo_url ? '<img src="' + esc(staticUrl(m.logo_url)) + '" alt="Logo">' : '') +
      '<a href="' + esc(window.cgApi('/api/camgirls/performers/' + encodeURIComponent(p.id) + '/media')) + '" target="_blank" rel="noopener">Download resell manifest (JSON)</a>' +
      '</div>';
  }

  /* ---------- loading ---------- */

  function setLoading(on, replace) {
    listLoading = on;
    var more = $('cg-more');
    if (more) {
      more.disabled = on;
      more.textContent = on ? 'Loading…' : 'Load more';
    }
    var grid = $('cg-grid');
    if (on && replace && grid) grid.innerHTML = '<p class="cg-loading">Loading performers…</p>';
  }

  function showListError(text) {
    var grid = $('cg-grid');
    if (grid && !performers.length) {
      grid.innerHTML = '<p>' + esc(text) + ' <button type="button" class="cg-studio-btn" id="cg-retry">Retry</button></p>';
      var b = $('cg-retry');
      if (b) b.addEventListener('click', reloadList);
    } else {
      msg(text, true);
    }
  }

  function afterPage(d, append) {
    applyViewer(d.viewer);
    var page = d.performers || [];
    performers = append ? performers.concat(page) : page;
    total = d.count != null ? d.count : performers.length;
    hasMore = !!d.has_more;
    if (viewer.signed_in) {
      var needsAge = performers.some(function (p) {
        return !p.age_verified;
      });
      showAgeGate(needsAge);
    } else {
      showAgeGate(false);
    }
    renderGrid(append);
  }

  function loadSingle() {
    var seq = ++listSeq;
    setLoading(true, true);
    return api('/api/camgirls/performers/' + encodeURIComponent(window.CG_SINGLE_PERFORMER) + '?user_id=' + encodeURIComponent(localUid())).then(function (res) {
      if (seq !== listSeq) return;
      setLoading(false);
      var d = res.data || {};
      if (!res.ok || !d.performer) {
        showListError(res.status === 404 ? 'This performer is not available.' : explain(res, 'Could not load this performer.'));
        return;
      }
      applyViewer(d.viewer);
      afterPage({ performers: [d.performer], count: 1, has_more: false, viewer: d.viewer });
      renderPerformerPageMedia(d.performer);
      msg('');
    });
  }

  function listUrl(offset, limit) {
    var uid = localUid();
    var url = '/api/camgirls/performers?limit=' + limit + '&offset=' + offset;
    if (uid) url += '&user_id=' + encodeURIComponent(uid);
    if (query) url += '&q=' + encodeURIComponent(query);
    if (filter === 'favorites') {
      var favs = loadFavorites().slice(0, 100);
      url += '&ids=' + encodeURIComponent(favs.length ? favs.join(',') : '__none__');
    }
    return url;
  }

  /** Load the first page (replace) or the next page (append). A newer request wins over an older one. */
  function loadList(append, limit) {
    if (window.CG_SINGLE_PERFORMER) return loadSingle();
    if (append && listLoading) return Promise.resolve();
    var seq = ++listSeq;
    setLoading(true, !append && !performers.length);
    var offset = append ? performers.length : 0;
    return api(listUrl(offset, limit || PAGE), { timeoutMs: 45000 }).then(function (res) {
      if (seq !== listSeq) return;
      setLoading(false);
      var d = res.data || {};
      if (!res.ok || !d.success) {
        showListError(explain(res, 'Could not load performers.'));
        return;
      }
      afterPage(d, append);
      msg('');
    });
  }

  function reloadList() {
    // Re-fetch as many rows as are on screen (max 100) so "Load more" progress is kept.
    var keep = Math.max(PAGE, Math.min(100, performers.length));
    return loadList(false, keep);
  }

  /* ---------- boot ---------- */

  function applyAppExpandLayout() {
    if (typeof window.cgIsAppMount !== 'function' || !window.cgIsAppMount()) return;
    document.documentElement.classList.add('cg-app-expanded');
    var hdr = document.querySelector('.cg-header p');
    if (hdr && hdr.textContent.indexOf('MN2 block explorer') < 0 && !document.querySelector('.cg-app-subtitle')) {
      var sub = document.createElement('p');
      sub.className = 'cg-app-subtitle';
      sub.style.cssText = 'font-size:0.9rem;opacity:0.85;margin:8px 0 0;';
      sub.innerHTML =
        '<strong>camgirls.masternoder.dk studio</strong> · <a href="https://masternoder.dk/explorer/">MN2 block explorer</a> · <a href="' + esc(cgShopHref(CG_SHOP_BRAND_QUERY)) + '">Brand packs shop</a>';
      var header = document.querySelector('.cg-header');
      if (header) header.appendChild(sub);
    }
    document.querySelectorAll('.cg-shop-strip a[href], .cg-resell-link').forEach(function (a) {
      var href = a.getAttribute('href') || '';
      if (href.indexOf('/shop') >= 0 && href.indexOf('/app/shop') < 0) a.setAttribute('href', cgShopHref(href.split('?')[1] || CG_SHOP_BRAND_QUERY));
    });
    document.querySelectorAll('a[href^="/camgirls"]').forEach(function (a) {
      var h = a.getAttribute('href') || '';
      if (h.indexOf('/camgirls/p/') === 0) a.setAttribute('href', cgPerformerHref(h.split('/camgirls/p/')[1].replace(/\/?$/, '')));
      else if (h === '/camgirls/' || h === '/camgirls') a.setAttribute('href', pageBase());
    });
  }

  function setFilter(btn) {
    document.querySelectorAll('#cg-filter-bar button').forEach(function (b) {
      b.classList.remove('cg-filter-active');
    });
    btn.classList.add('cg-filter-active');
    filter = btn.getAttribute('data-filter') || 'all';
    loadList(false, PAGE);
  }

  document.addEventListener('DOMContentLoaded', function () {
    var ageInput = $('cg-birth-year');
    if (ageInput) ageInput.max = String(new Date().getFullYear() - 18);
    var ageBtn = $('cg-age-btn');
    if (ageBtn) ageBtn.addEventListener('click', verifyAge);
    document.querySelectorAll('#cg-filter-bar button').forEach(function (btn) {
      btn.addEventListener('click', function () {
        setFilter(btn);
      });
    });
    var grid = $('cg-grid');
    if (grid) {
      grid.addEventListener('click', function (ev) {
        var el = ev.target;
        while (el && el !== grid && el.tagName !== 'BUTTON') el = el.parentNode;
        if (!el || el === grid || el.closest('.cg-chat-panel')) return;
        onAction(el);
      });
    }
    var more = $('cg-more');
    if (more) more.addEventListener('click', function () {
      loadList(true, PAGE);
    });
    var refresh = $('cg-refresh');
    if (refresh) refresh.addEventListener('click', function () {
      guarded(refresh, function () {
        loadStatus();
        return reloadList();
      });
    });
    var search = $('cg-search');
    if (search) search.addEventListener('input', function () {
      clearTimeout(searchTimer);
      searchTimer = setTimeout(function () {
        var q = (search.value || '').trim();
        if (q === query) return;
        query = q;
        loadList(false, PAGE);
      }, 300);
    });
    applyAppExpandLayout();
    bindExplorerJump();
    loadAgents();
    loadStatus();
    startStatusPoll();
    handlePayPalReturn();
    loadList(false, PAGE)
      .then(mergeServerFavorites)
      .then(function () {
        if (viewer.signed_in && performers.length && !window.CG_SINGLE_PERFORMER) renderGrid(false);
      });
  });

  window.CamgirlsApp = { needAge: needAge, userId: userId, viewer: function () { return viewer; }, reload: reloadList };
})();
