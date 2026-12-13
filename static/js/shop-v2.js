/**
 * Shop v2 — catalog / PayPal / MN2 / stall with safer confirm + password verification.
 */
(function (global) {
  'use strict';

  var state = {
    tab: 'catalog',
    items: [],
    packs: [],
    apiOffers: [],
    apiManifest: null,
    category: 'all',
    query: '',
    verificationToken: '',
    verificationExpires: '',
    pending: null,
  };

  function $(id) { return document.getElementById(id); }

  function usable(id) {
    if (global.MnUserId && typeof global.MnUserId.isUsable === 'function') {
      return global.MnUserId.isUsable(id);
    }
    if (typeof id !== 'string') return false;
    var v = id.trim().toLowerCase();
    return !!v && v !== 'default_user' && v !== 'guest' && v !== 'null' && v !== 'undefined';
  }

  function userId() {
    if (global.MnUserId && typeof global.MnUserId.get === 'function') {
      var id = global.MnUserId.get();
      if (usable(id)) return id;
    }
    try {
      var raw = localStorage.getItem('game_user_id') || localStorage.getItem('user_id') || '';
      return usable(raw) ? raw : '';
    } catch (e) {
      return '';
    }
  }

  function isGuest() {
    return !usable(userId());
  }

  function toast(msg) {
    var el = $('shop2-toast');
    if (!el) return;
    el.textContent = msg;
    el.classList.add('show');
    clearTimeout(toast._t);
    toast._t = setTimeout(function () { el.classList.remove('show'); }, 4200);
  }

  function esc(s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  function readJson(url, options) {
    return fetch(url, Object.assign({ credentials: 'same-origin', cache: 'no-store' }, options || {}))
      .then(function (r) {
        return r.json().then(function (data) {
          return { ok: r.ok, status: r.status, data: data || {} };
        }).catch(function () {
          return { ok: r.ok, status: r.status, data: {} };
        });
      });
  }

  function priceLabel(item) {
    if (item.price_usd != null) return '$' + Number(item.price_usd).toFixed(2);
    if (item.coins_granted != null && item.price_usd != null) return '$' + Number(item.price_usd).toFixed(2);
    var p = item.price;
    if (typeof p === 'number') return p + ' coins';
    if (p && typeof p === 'object') {
      if (p.coins != null) return p.coins + ' coins';
      if (p.game_points != null) return p.game_points + ' GP';
      if (p.usd != null) return '$' + p.usd;
    }
    if (item.price_coins != null) return item.price_coins + ' coins';
    return 'See details';
  }

  function blurb(item) {
    return item.short_description || item.description || '';
  }

  function setTab(tab) {
    state.tab = tab;
    document.querySelectorAll('.shop2-tab').forEach(function (btn) {
      btn.setAttribute('aria-selected', btn.getAttribute('data-tab') === tab ? 'true' : 'false');
    });
    document.querySelectorAll('.shop2-panel').forEach(function (panel) {
      panel.classList.toggle('active', panel.getAttribute('data-panel') === tab);
    });
    if (tab === 'catalog') renderCatalog();
    if (tab === 'buy') renderPacks();
    if (tab === 'api') {
      loadApiOffers();
      renderApiPanel();
    }
  }

  function syncAccountRail() {
    var nameEl = $('shop2-account-name');
    var hintEl = $('shop2-account-hint');
    var uid = userId();
    if (nameEl) nameEl.textContent = usable(uid) ? uid : 'Guest';
    if (hintEl) {
      hintEl.textContent = usable(uid)
        ? 'Purchases credit this account only.'
        : 'Create or log in before PayPal / MN2 checkout.';
    }
  }

  function loadPaymentHealth() {
    var el = $('shop2-pay-health');
    if (!el) return;
    readJson('/api/shop/payment-health').then(function (res) {
      var d = res.data || {};
      var paypal = d.paypal || {};
      var mn2 = d.mn2 || d.mn2_node || {};
      var paypalOk = !!(paypal.configured || paypal.ok || paypal.mode);
      var mn2Ok = !!(mn2.ok || mn2.reachable || mn2.healthy);
      el.innerHTML =
        '<strong>' + (paypalOk ? 'PayPal ready' : 'PayPal check') + '</strong>' +
        '<p>' + esc(paypal.mode || paypal.status || (paypalOk ? 'Live credentials present' : 'Not configured')) +
        ' · MN2 ' + (mn2Ok ? 'node ok' : 'node check') + '</p>';
    }).catch(function () {
      el.innerHTML = '<strong>Payment rails</strong><p>Health check unavailable</p>';
    });
  }

  function loadCatalog() {
    return readJson('/api/game/shop/items').then(function (res) {
      var d = res.data || {};
      state.items = d.items || d.shop_items || [];
      if (!state.items.length && Array.isArray(d)) state.items = d;
      renderCategoryChips();
      renderCatalog();
    });
  }

  function loadPacks() {
    return readJson('/api/shop/coin-packs').then(function (res) {
      var d = res.data || {};
      state.packs = d.packs || d.items || [];
      renderPacks();
    });
  }

  function loadApiOffers() {
    return Promise.all([
      readJson('/api/shop/api-offers?limit=24'),
      readJson('/api/shop/api-commerce/hits?tail=0'),
    ]).then(function (pair) {
      var d = (pair[0] && pair[0].data) || {};
      state.apiOffers = d.offers || [];
      state.apiManifest = d.manifest || null;
      state.apiHits = (pair[1] && pair[1].data) || null;
      renderApiPanel();
      var qb = $('shop2-api-quickbuy');
      if (qb) qb.disabled = !state.apiOffers.length || isGuest();
    });
  }

  function curlForOffer(offer) {
    var path = (offer && offer.buy && offer.buy.coins && offer.buy.coins.path) || '/api/shop/api-purchase';
    var body = JSON.stringify({
      item_id: offer && offer.id,
      quantity: 1,
      payment_method: 'coins',
      user_id: userId() || '<signed_in_user>',
    });
    return 'curl -X POST "' + path + '" -H "Content-Type: application/json" -b cookies.txt -d \'' + body + '\'';
  }

  function renderApiPanel() {
    var manifestEl = $('shop2-api-manifest');
    var grid = $('shop2-api-offers');
    if (manifestEl) {
      var m = state.apiManifest || {};
      var hitLines = [
        'GET  ' + (m.offers || '/api/shop/api-offers'),
        'POST ' + (m.purchase || '/api/shop/api-purchase'),
        'POST ' + (m.batch || '/api/shop/api-purchase/batch'),
        'POST ' + (m.agent_execute || '/api/agent/shop/execute-mn2-purchase'),
        'POST ' + (m.agent_tick || '/api/agent/shop/tick'),
        'GET  ' + (m.hits || '/api/shop/api-commerce/hits'),
        'logs: logs/shop_api_sells/hits.jsonl + counters.json',
      ];
      var hits = state.apiHits || {};
      var endpoints = hits.endpoints || {};
      var offerHits = (endpoints['/api/shop/api-offers'] || {}).hits || 0;
      var buyHits = (endpoints['/api/shop/api-purchase'] || {}).hits || 0;
      var batchHits = (endpoints['/api/shop/api-purchase/batch'] || {}).hits || 0;
      hitLines.push('hits: offers=' + offerHits + ' purchase=' + buyHits + ' batch=' + batchHits);
      manifestEl.textContent = hitLines.join('\n');
    }
    if (!grid) return;
    if (!state.apiOffers.length) {
      grid.innerHTML = '<p class="shop2-hint">No API-sellable offers yet.</p>';
      return;
    }
    grid.innerHTML = state.apiOffers.map(function (offer) {
      var coins = offer.price_coins != null ? (offer.price_coins + ' coins') : '';
      var usd = offer.price_usd != null ? ('$' + Number(offer.price_usd).toFixed(2)) : '';
      return '<article class="shop2-card" data-api-id="' + esc(offer.id) + '">' +
        '<h4>' + esc(offer.name || offer.id) + '</h4>' +
        '<p class="shop2-card-meta">' + esc(coins) + (usd ? ' · ' + esc(usd) : '') +
        ' · score ' + esc(offer.api_score) + '</p>' +
        '<p class="shop2-card-desc">' + esc(offer.short_description || offer.description || '') + '</p>' +
        '<pre class="shop2-api-curl">' + esc(curlForOffer(offer)) + '</pre>' +
        '<div class="shop2-card-actions">' +
        '<button type="button" class="shop2-btn shop2-btn-primary" data-api-buy="' + esc(offer.id) + '">API buy</button>' +
        '<button type="button" class="shop2-btn" data-api-copy="' + esc(offer.id) + '">Copy curl</button>' +
        '</div></article>';
    }).join('');
  }

  function apiBuyOffer(offer) {
    if (!offer) return;
    if (!ensureAccount()) return;
    openConfirm({
      kind: 'api_coins',
      itemId: offer.id,
      label: offer.name || offer.id,
      amountLabel: offer.price_coins != null ? (offer.price_coins + ' coins') : priceLabel(offer),
      rail: 'API coins',
      offer: offer,
    });
  }

  function renderCategoryChips() {
    var wrap = $('shop2-chips');
    if (!wrap) return;
    var cats = {};
    state.items.forEach(function (item) {
      var c = item.category || 'other';
      cats[c] = (cats[c] || 0) + 1;
    });
    var html = '<button type="button" class="shop2-chip' + (state.category === 'all' ? ' active' : '') + '" data-cat="all">All</button>';
    Object.keys(cats).sort().forEach(function (cat) {
      html += '<button type="button" class="shop2-chip' + (state.category === cat ? ' active' : '') + '" data-cat="' +
        esc(cat) + '">' + esc(cat) + ' (' + cats[cat] + ')</button>';
    });
    wrap.innerHTML = html;
    wrap.querySelectorAll('.shop2-chip').forEach(function (btn) {
      btn.addEventListener('click', function () {
        state.category = btn.getAttribute('data-cat') || 'all';
        renderCategoryChips();
        renderCatalog();
      });
    });
  }

  function filteredItems() {
    var q = (state.query || '').toLowerCase();
    return state.items.filter(function (item) {
      if (state.category !== 'all' && (item.category || '') !== state.category) return false;
      if (!q) return true;
      var hay = ((item.name || '') + ' ' + (item.description || '') + ' ' + (item.id || '')).toLowerCase();
      return hay.indexOf(q) !== -1;
    });
  }

  function renderCatalog() {
    var grid = $('shop2-catalog-grid');
    if (!grid) return;
    var items = filteredItems();
    if (!items.length) {
      grid.innerHTML = '<p class="shop2-hint">No items match this filter.</p>';
      return;
    }
    grid.innerHTML = items.map(function (item) {
      var full = item.description || '';
      var short = blurb(item);
      var needsMore = full && full.length > (short.length || 0) + 5;
      return '<article class="shop2-card" data-item-id="' + esc(item.id) + '">' +
        '<div class="shop2-card-icon">' + esc(item.icon || '🛍️') + '</div>' +
        '<div class="shop2-card-name">' + esc(item.name || item.id) + '</div>' +
        '<div class="shop2-card-price">' + esc(priceLabel(item)) + '</div>' +
        '<p class="shop2-card-desc" data-full="' + esc(full) + '" data-short="' + esc(short) + '">' + esc(short) + '</p>' +
        (needsMore ? '<button type="button" class="shop2-more" data-expand="1">More</button>' : '') +
        '<div class="shop2-card-actions">' +
        '<button type="button" class="shop2-btn shop2-btn-primary" data-buy-coins="1">Buy with coins</button>' +
        (item.price_usd ? '<button type="button" class="shop2-btn shop2-btn-paypal" data-buy-paypal="1">PayPal</button>' : '') +
        '<button type="button" class="shop2-btn" data-buy-mn2="1">MN2</button>' +
        '</div></article>';
    }).join('');
  }

  function renderPacks() {
    var grid = $('shop2-pack-grid');
    if (!grid) return;
    if (!state.packs.length) {
      grid.innerHTML = '<p class="shop2-hint">Coin packs unavailable right now.</p>';
      return;
    }
    grid.innerHTML = state.packs.map(function (pack) {
      return '<article class="shop2-card">' +
        '<div class="shop2-card-icon">' + esc(pack.icon || '🪙') + '</div>' +
        '<div class="shop2-card-name">' + esc(pack.name || pack.id) + '</div>' +
        '<div class="shop2-card-price">$' + Number(pack.price_usd || 0).toFixed(2) +
        ' · ' + esc(String(pack.coins_granted || '')) + ' coins</div>' +
        '<p class="shop2-card-desc">' + esc(pack.description || '') + '</p>' +
        '<div class="shop2-card-actions">' +
        '<button type="button" class="shop2-btn shop2-btn-paypal" data-pack-id="' + esc(pack.id) + '">Buy with PayPal</button>' +
        '</div></article>';
    }).join('');
  }

  function openConfirm(pending) {
    state.pending = pending;
    var backdrop = $('shop2-confirm');
    if (!backdrop) return;
    $('shop2-confirm-title').textContent = 'Confirm purchase';
    $('shop2-confirm-item').textContent = pending.label || pending.itemId || 'Item';
    $('shop2-confirm-amount').textContent = pending.amountLabel || '—';
    $('shop2-confirm-rail').textContent = pending.rail || '—';
    $('shop2-confirm-account').textContent = userId() || 'Guest (blocked)';
    $('shop2-confirm-status').textContent = '';
    backdrop.classList.add('show');
  }

  function closeConfirm() {
    var backdrop = $('shop2-confirm');
    if (backdrop) backdrop.classList.remove('show');
    state.pending = null;
  }

  function ensureAccount() {
    if (!isGuest()) return true;
    toast('Create or log in before paying with PayPal or MN2.');
    setTab('stall');
    return false;
  }

  function verificationValid() {
    if (!state.verificationToken) return false;
    if (!state.verificationExpires) return true;
    try {
      return Date.parse(state.verificationExpires) > Date.now();
    } catch (e) {
      return false;
    }
  }

  function promptVerification() {
    return new Promise(function (resolve) {
      var pwd = global.prompt ? global.prompt('Enter your account password to authorize this payment:') : '';
      if (!pwd) {
        resolve(null);
        return;
      }
      var uid = userId();
      readJson('/api/user/security/verify?user_id=' + encodeURIComponent(uid), {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ user_id: uid, password: pwd }),
      }).then(function (res) {
        var d = res.data || {};
        if (d.success && d.verification_token) {
          state.verificationToken = d.verification_token;
          state.verificationExpires = d.expires_at || '';
          try {
            localStorage.setItem('shop_security_token', state.verificationToken);
            localStorage.setItem('shop_security_expires', state.verificationExpires);
          } catch (e) { /* ignore */ }
          resolve(state.verificationToken);
        } else {
          toast(d.error || 'Password verification failed');
          resolve(null);
        }
      }).catch(function () {
        toast('Verification request failed');
        resolve(null);
      });
    });
  }

  function withVerification(body) {
    if (verificationValid()) body.verification_token = state.verificationToken;
    return body;
  }

  function handlePayResponse(res, retryFn) {
    var d = res.data || {};
    var code = d.code || '';
    if (code === 'PASSWORD_VERIFICATION_REQUIRED' || code === 'SECURITY_VERIFICATION_REQUIRED' || d.requires_verification) {
      return promptVerification().then(function (token) {
        if (!token) return { aborted: true };
        return retryFn(token);
      });
    }
    return Promise.resolve({ res: res });
  }

  function purchaseCoins(item) {
    if (!ensureAccount() && (item.price_usd || false)) return;
    openConfirm({
      kind: 'coins',
      itemId: item.id,
      label: item.name || item.id,
      amountLabel: priceLabel(item),
      rail: 'Coins / points',
      item: item,
    });
  }

  function purchasePaypalItem(item) {
    if (!ensureAccount()) return;
    openConfirm({
      kind: 'paypal_item',
      itemId: item.id,
      label: item.name || item.id,
      amountLabel: priceLabel(item),
      rail: 'PayPal',
      item: item,
    });
  }

  function purchasePaypalPack(pack) {
    if (!ensureAccount()) return;
    openConfirm({
      kind: 'paypal_pack',
      itemId: pack.id,
      label: pack.name || pack.id,
      amountLabel: '$' + Number(pack.price_usd || 0).toFixed(2) + ' → ' + (pack.coins_granted || '') + ' coins',
      rail: 'PayPal',
      pack: pack,
    });
  }

  function purchaseMn2(item) {
    if (!ensureAccount()) return;
    openConfirm({
      kind: 'mn2',
      itemId: item.id,
      label: item.name || item.id,
      amountLabel: priceLabel(item),
      rail: 'MN2 wallet',
      item: item,
    });
  }

  function executePending() {
    var pending = state.pending;
    if (!pending) return;
    var status = $('shop2-confirm-status');
    var btn = $('shop2-confirm-go');
    if (btn) btn.disabled = true;
    if (status) status.textContent = 'Processing…';

    function fail(msg) {
      if (status) status.textContent = msg;
      if (btn) btn.disabled = false;
      toast(msg);
    }

    function doneOk(msg) {
      closeConfirm();
      if (btn) btn.disabled = false;
      toast(msg || 'Purchase complete');
      syncAccountRail();
    }

    if (pending.kind === 'coins' || pending.kind === 'api_coins') {
      var purchasePath = pending.kind === 'api_coins' ? '/api/shop/api-purchase' : '/api/game/shop/purchase';
      var send = function () {
        return readJson(purchasePath, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(withVerification({
            user_id: userId(),
            item_id: pending.itemId,
            quantity: 1,
            payment_method: 'coins',
          })),
        });
      };
      send().then(function (res) {
        return handlePayResponse(res, function () { return send(); }).then(function (out) {
          if (out.aborted) { fail('Verification cancelled'); return; }
          var r = out.res || res;
          var d = r.data || {};
          if (d.success || r.ok) doneOk(pending.kind === 'api_coins' ? 'API purchase complete' : 'Purchased with coins');
          else fail(d.error || 'Purchase failed');
        });
      }).catch(function () { fail('Purchase failed'); });
      return;
    }

    if (pending.kind === 'paypal_pack' || pending.kind === 'paypal_item') {
      var amount = pending.kind === 'paypal_pack'
        ? Number((pending.pack && pending.pack.price_usd) || 0)
        : Number((pending.item && pending.item.price_usd) || 0);
      var payload = withVerification({
        user_id: userId(),
        amount: amount,
        item_id: pending.itemId,
        description: pending.label,
      });
      var create = function () {
        return readJson('/api/paypal/create-order', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(withVerification({
            user_id: userId(),
            amount: amount,
            item_id: pending.itemId,
            description: pending.label,
          })),
        });
      };
      create().then(function (res) {
        return handlePayResponse(res, function () { return create(); }).then(function (out) {
          if (out.aborted) { fail('Verification cancelled'); return; }
          var r = out.res || res;
          var d = r.data || {};
          if (d.approve_url || d.approval_url) {
            try {
              sessionStorage.setItem('paypal_order_id', d.order_id || d.id || '');
              sessionStorage.setItem('paypal_item_id', pending.itemId || '');
            } catch (e) { /* ignore */ }
            global.location.href = d.approve_url || d.approval_url;
            return;
          }
          fail(d.error || 'PayPal order failed');
        });
      }).catch(function () { fail('PayPal request failed'); });
      return;
    }

    if (pending.kind === 'mn2') {
      var mn2Body = withVerification({
        user_id: userId(),
        item_id: pending.itemId,
        payment_method: 'mn2',
      });
      var buyMn2 = function () {
        return readJson('/api/shop-v3/purchase', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(withVerification({
            user_id: userId(),
            item_id: pending.itemId,
            payment_method: 'mn2',
          })),
        });
      };
      buyMn2().then(function (res) {
        return handlePayResponse(res, function () { return buyMn2(); }).then(function (out) {
          if (out.aborted) { fail('Verification cancelled'); return; }
          var r = out.res || res;
          var d = r.data || {};
          if (d.success || r.ok) doneOk('Purchased with MN2');
          else fail(d.error || 'MN2 purchase failed');
        });
      }).catch(function () { fail('MN2 purchase failed'); });
    }
  }

  function loadNews() {
    var feed = $('shop2-news-feed');
    var status = $('shop2-news-status');
    if (!feed) return;
    readJson('/api/news/platform?limit=6').then(function (res) {
      var items = (res.data && res.data.news) || [];
      if (!items.length) {
        feed.innerHTML = '<div class="shop2-news-card"><p>No news yet.</p></div>';
        if (status) status.textContent = '0 items';
        return;
      }
      feed.innerHTML = items.map(function (item) {
        return '<article class="shop2-news-card"><a href="' + esc(item.href || '/news/') + '">' +
          esc(item.title || 'Update') + '</a><p>' + esc(item.summary || item.date || '') + '</p></article>';
      }).join('');
      if (status) status.textContent = items.length + ' updates';
    }).catch(function () {
      if (status) status.textContent = 'News unavailable';
    });
  }

  function loadIntelligence() {
    if (!global.IntelligenceWidget) return;
    global.IntelligenceWidget.load({
      panelsSelector: 'intelligence-panels',
      loadingSelector: '.intel-loading',
    });
    if (typeof global.IntelligenceWidget.startAutoRefresh === 'function') {
      global.IntelligenceWidget.startAutoRefresh({
        panelsSelector: 'intelligence-panels',
        loadingSelector: '.intel-loading',
      });
    }
  }

  function bindUi() {
    document.querySelectorAll('.shop2-tab').forEach(function (btn) {
      btn.addEventListener('click', function () {
        setTab(btn.getAttribute('data-tab') || 'catalog');
      });
    });
    var search = $('shop2-search');
    if (search) {
      search.addEventListener('input', function () {
        state.query = search.value || '';
        renderCatalog();
      });
    }
    var catalog = $('shop2-catalog-grid');
    if (catalog) {
      catalog.addEventListener('click', function (ev) {
        var t = ev.target;
        if (!t) return;
        if (t.getAttribute('data-expand')) {
          var card = t.closest('.shop2-card');
          var desc = card && card.querySelector('.shop2-card-desc');
          if (!desc) return;
          var expanded = desc.classList.toggle('expanded');
          desc.textContent = expanded ? desc.getAttribute('data-full') : desc.getAttribute('data-short');
          t.textContent = expanded ? 'Less' : 'More';
          return;
        }
        var article = t.closest('.shop2-card');
        if (!article) return;
        var id = article.getAttribute('data-item-id');
        var item = state.items.find(function (x) { return String(x.id) === String(id); });
        if (!item) return;
        if (t.getAttribute('data-buy-coins')) purchaseCoins(item);
        if (t.getAttribute('data-buy-paypal')) purchasePaypalItem(item);
        if (t.getAttribute('data-buy-mn2')) purchaseMn2(item);
      });
    }
    var packs = $('shop2-pack-grid');
    if (packs) {
      packs.addEventListener('click', function (ev) {
        var t = ev.target;
        if (!t || !t.getAttribute('data-pack-id')) return;
        var pack = state.packs.find(function (p) { return String(p.id) === String(t.getAttribute('data-pack-id')); });
        if (pack) purchasePaypalPack(pack);
      });
    }
    var goCatalog = $('shop2-cta-catalog');
    if (goCatalog) goCatalog.addEventListener('click', function () { setTab('catalog'); });
    var goBuy = $('shop2-cta-buy');
    if (goBuy) goBuy.addEventListener('click', function () { setTab('buy'); });
    var goApi = $('shop2-cta-api');
    if (goApi) goApi.addEventListener('click', function () { setTab('api'); });
    var apiRefresh = $('shop2-api-refresh');
    if (apiRefresh) apiRefresh.addEventListener('click', function () { loadApiOffers(); });
    var apiQuick = $('shop2-api-quickbuy');
    if (apiQuick) {
      apiQuick.addEventListener('click', function () {
        if (state.apiOffers[0]) apiBuyOffer(state.apiOffers[0]);
      });
    }
    var apiGrid = $('shop2-api-offers');
    if (apiGrid) {
      apiGrid.addEventListener('click', function (ev) {
        var t = ev.target;
        if (!t) return;
        var buyId = t.getAttribute('data-api-buy');
        var copyId = t.getAttribute('data-api-copy');
        if (buyId) {
          var offer = state.apiOffers.find(function (x) { return String(x.id) === String(buyId); });
          apiBuyOffer(offer);
          return;
        }
        if (copyId) {
          var row = state.apiOffers.find(function (x) { return String(x.id) === String(copyId); });
          var text = curlForOffer(row);
          if (global.navigator && navigator.clipboard && navigator.clipboard.writeText) {
            navigator.clipboard.writeText(text).then(function () { toast('Curl copied'); });
          } else {
            toast(text);
          }
        }
      });
    }
    var cancel = $('shop2-confirm-cancel');
    if (cancel) cancel.addEventListener('click', closeConfirm);
    var go = $('shop2-confirm-go');
    if (go) go.addEventListener('click', executePending);
    var backdrop = $('shop2-confirm');
    if (backdrop) {
      backdrop.addEventListener('click', function (ev) {
        if (ev.target === backdrop) closeConfirm();
      });
    }
  }

  function maybeCapturePayPal() {
    var params = new URLSearchParams(global.location.search || '');
    if (params.get('paypal') !== 'success') return;
    var orderId = params.get('token') || '';
    try { orderId = orderId || sessionStorage.getItem('paypal_order_id') || ''; } catch (e) { /* ignore */ }
    if (!orderId) return;
    readJson('/api/paypal/capture', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ order_id: orderId, user_id: userId() }),
    }).then(function (res) {
      var d = res.data || {};
      toast(d.success ? 'PayPal payment captured' : (d.error || 'PayPal capture failed'));
      syncAccountRail();
    });
  }

  function initAuthButtons() {
    var createBtn = $('shop2-create');
    var loginBtn = $('shop2-login');
    var logoutBtn = $('shop2-logout');
    if (createBtn) {
      createBtn.addEventListener('click', function () {
        if (!global.MnUserAuth) { toast('Auth module missing'); return; }
        var uid = (global.prompt && global.prompt('Choose a user id:')) || '';
        if (!uid) return;
        global.MnUserAuth.create(uid, {}).then(function (out) {
          toast(out.ok ? ('Welcome ' + (out.user_id || uid)) : (out.error || 'Create failed'));
          syncAccountRail();
        });
      });
    }
    if (loginBtn) {
      loginBtn.addEventListener('click', function () {
        if (!global.MnUserAuth) { toast('Auth module missing'); return; }
        var uid = (global.prompt && global.prompt('User id to log in:')) || '';
        if (!uid) return;
        global.MnUserAuth.login(uid, {}).then(function (out) {
          toast(out.ok ? ('Logged in as ' + (out.user_id || uid)) : (out.error || 'Login failed'));
          syncAccountRail();
        });
      });
    }
    if (logoutBtn) {
      logoutBtn.addEventListener('click', function () {
        if (!global.MnUserAuth) { toast('Auth module missing'); return; }
        global.MnUserAuth.logout().then(function () {
          toast('Signed out');
          syncAccountRail();
        });
      });
    }
  }

  function init() {
    try {
      state.verificationToken = localStorage.getItem('shop_security_token') || '';
      state.verificationExpires = localStorage.getItem('shop_security_expires') || '';
    } catch (e) { /* ignore */ }
    bindUi();
    initAuthButtons();
    syncAccountRail();
    loadPaymentHealth();
    loadCatalog();
    loadPacks();
    loadApiOffers();
    loadNews();
    loadIntelligence();
    maybeCapturePayPal();
    var hash = (global.location.hash || '').replace('#', '');
    var params = new URLSearchParams(global.location.search || '');
    var tab = params.get('tab') || hash || 'catalog';
    if (['buy', 'catalog', 'api', 'wallet', 'stall'].indexOf(tab) === -1) tab = 'catalog';
    setTab(tab);
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }

  global.ShopV2 = {
    setTab: setTab,
    reload: function () { loadCatalog(); loadPacks(); loadApiOffers(); syncAccountRail(); },
  };
})(window);
