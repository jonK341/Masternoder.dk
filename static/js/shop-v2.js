/**
 * Shop v2 — catalog / deals / PayPal / MN2 / API sells / stall with safer confirm + password verification.
 */
(function (global) {
  'use strict';

  var state = {
    tab: 'catalog',
    items: [],
    packs: [],
    apiOffers: [],
    apiManifest: null,
    apiSelected: {},
    overview: null,
    battlePass: null,
    lastSpin: null,
    rtpLoaded: false,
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
    if (tab === 'deals') loadDeals();
    if (tab === 'stall') loadStall();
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
      syncBatchControls();
    });
  }

  var MAX_BATCH_LINES = 25;

  function selectedApiIds() {
    return Object.keys(state.apiSelected).filter(function (id) { return state.apiSelected[id]; });
  }

  function syncBatchControls() {
    var ids = selectedApiIds();
    var btn = $('shop2-api-batch');
    var count = $('shop2-api-batch-count');
    if (btn) btn.disabled = !ids.length || isGuest();
    if (count) count.textContent = ids.length + ' selected' + (isGuest() ? ' · sign in to buy' : '');
  }

  function renderBatchResults(data) {
    var el = $('shop2-api-batch-results');
    if (!el) return;
    var rows = (data && data.results) || [];
    if (!rows.length) {
      el.innerHTML = '';
      return;
    }
    el.innerHTML = '<p class="shop2-hint">Batch: ' + esc(data.purchased || 0) + ' purchased, ' +
      esc(data.failed || 0) + ' failed.</p>' + rows.map(function (row) {
      var ok = !!row.success;
      return '<div class="shop2-list-row ' + (ok ? 'ok' : 'err') + '">' +
        '<strong>' + esc(row.item_id || '—') + '</strong> ' +
        (ok ? ('purchased' + (row.price_paid != null ? ' · ' + esc(row.price_paid) + ' coins' : ''))
            : ('failed — ' + esc(row.error || row.code || 'error'))) +
        '</div>';
    }).join('');
  }

  function batchBuySelected() {
    var ids = selectedApiIds();
    if (!ids.length) { toast('Select at least one offer first.'); return; }
    if (ids.length > MAX_BATCH_LINES) {
      toast('Batch is limited to ' + MAX_BATCH_LINES + ' offers. Deselect some and retry.');
      return;
    }
    if (!ensureAccount()) return;
    openConfirm({
      kind: 'api_batch',
      itemId: ids.join(','),
      lines: ids.map(function (id) { return { item_id: id, quantity: 1 }; }),
      label: ids.length + ' API offers',
      amountLabel: 'Sum of ' + ids.length + ' offer prices',
      rail: 'API coins (batch)',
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
        '<label class="shop2-select"><input type="checkbox" data-api-select="' + esc(offer.id) + '"' +
        (state.apiSelected[offer.id] ? ' checked' : '') + (isGuest() ? ' disabled' : '') + '> Select for batch</label>' +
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

  // ---------------------------------------------------------------------------
  // Deals tab (V9.2 monetization: VIP, spin, boxes, loyalty, flash sales, Top 25, battle pass, gifts)
  // Every spend goes through the confirm modal and the signed-in session (no user_id is sent).
  // ---------------------------------------------------------------------------

  function guardSpend() {
    if (!isGuest()) return true;
    toast('Sign in to use Deals. Guests cannot spend or claim.');
    return false;
  }

  function postJson(path, body) {
    return readJson(path, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body || {}),
    });
  }

  function loadDeals() {
    return Promise.all([
      readJson('/api/shop/monetization/overview'),
      readJson('/api/shop/battle-pass'),
    ]).then(function (pair) {
      var ov = pair[0] && pair[0].data;
      state.overview = (ov && ov.success && ov.overview) ? ov.overview : null;
      var bp = pair[1] && pair[1].data;
      state.battlePass = (bp && bp.success) ? bp : null;
      renderDeals();
    }).catch(function () {
      state.overview = null;
      renderDeals();
    });
  }

  function setHtml(id, html) {
    var el = $(id);
    if (el) el.innerHTML = html;
  }

  function dealButton(label, attrs, primary) {
    return '<button type="button" class="shop2-btn' + (primary ? ' shop2-btn-primary' : '') + '" ' + attrs +
      (isGuest() ? ' disabled' : '') + '>' + esc(label) + '</button>';
  }

  function renderDeals() {
    var ov = state.overview;
    var guestNote = $('shop2-deals-guest');
    if (guestNote) guestNote.hidden = !isGuest();
    var balance = $('shop2-deals-balance');
    if (!ov) {
      if (balance) balance.textContent = 'Coins: —';
      var msg = '<p class="shop2-hint">Deals are unavailable right now. Try Refresh.</p>';
      ['vip', 'spin', 'loyalty', 'top25', 'battlepass'].forEach(function (k) { setHtml('shop2-deals-' + k, msg); });
      setHtml('shop2-deals-boxes', msg);
      setHtml('shop2-deals-flash', msg);
      return;
    }
    if (balance) balance.textContent = 'Coins: ' + (isGuest() ? '—' : (ov.coin_balance != null ? ov.coin_balance : '—'));
    renderVip(ov.vip || {});
    renderSpin(ov.spin || {});
    renderLoyalty(ov.loyalty || {});
    renderTop25(ov.top25 || {});
    renderBattlePass(state.battlePass);
    renderBoxes(ov.mystery_boxes || []);
    renderFlash(ov.flash_sales || {});
  }

  function vipCatalogItem() {
    var found = state.items.find(function (x) { return String(x.id) === 'vip-pass-monthly'; });
    return found || { id: 'vip-pass-monthly', name: 'VIP Pass (30 days)' };
  }

  function renderVip(vip) {
    var perks = (vip.perks || []).map(function (p) { return '<li>' + esc(p) + '</li>'; }).join('');
    var body;
    if (vip.active) {
      body = '<p class="shop2-card-price">Active · ' + esc(vip.days_remaining) + ' day(s) left</p>' +
        '<p class="shop2-card-desc">' + esc(vip.discount_pct) + '% off boxes and spins · ' + esc(vip.daily_coins) + ' coins daily.</p>' +
        '<div class="shop2-card-actions">' +
        dealButton(vip.can_claim_daily ? ('Claim daily +' + vip.daily_coins + ' coins') : 'Daily claimed',
          'data-deal="vip-claim"' + (vip.can_claim_daily ? '' : ' data-locked="1"'), true) +
        '</div>';
    } else {
      body = '<p class="shop2-card-desc">Daily coins, cheaper boxes and spins, extra free spins.</p>' +
        (perks ? '<ul class="shop2-odds">' + perks + '</ul>' : '') +
        '<div class="shop2-card-actions">' + dealButton('Get VIP Pass', 'data-deal="vip-buy"', true) + '</div>';
    }
    setHtml('shop2-deals-vip', '<div class="shop2-card-icon">👑</div><div class="shop2-card-name">VIP Pass</div>' + body);
  }

  function renderSpin(spin) {
    var freeNow = !!spin.free_available;
    var cost = Number(spin.spin_cost_coins || 0);
    var label = freeNow ? 'Spin (free)' : ('Paid spin — ' + cost + ' coins');
    var last = state.lastSpin ? '<p class="shop2-card-price">Last result: ' + esc(state.lastSpin.label || state.lastSpin.type || 'spin') + '</p>' : '';
    var next = (!freeNow && spin.next_free_at) ? '<p class="shop2-hint">Next free spin: ' + esc(spin.next_free_at) + '</p>' : '';
    var prizes = (spin.prizes || []).map(function (p) { return '<li>' + esc(p.label || p.type) + '</li>'; }).join('');
    setHtml('shop2-deals-spin',
      '<div class="shop2-card-icon">🎡</div><div class="shop2-card-name">Daily spin</div>' +
      '<p class="shop2-card-desc">' + (freeNow ? 'Your free spin is ready.' : 'Free spins used. Extra spins cost coins and need your confirmation.') + '</p>' +
      last + next +
      '<div class="shop2-card-actions">' +
      dealButton(label, 'data-deal="spin" data-paid="' + (freeNow ? '0' : '1') + '" data-cost="' + cost + '"', true) +
      '</div>' +
      (prizes ? '<details class="shop2-details"><summary>Wheel prizes</summary><ul class="shop2-odds">' + prizes + '</ul></details>' : ''));
  }

  function renderLoyalty(ly) {
    var tier = ly.tier;
    var tierName = (tier && typeof tier === 'object') ? (tier.name || tier.id) : (tier || '—');
    var rewards = (ly.rewards || []).map(function (r) {
      return '<li>' + esc(r.name || r.id) + ' — ' + esc(r.cost_points) + ' pts ' +
        dealButton('Redeem', 'data-deal="loyalty" data-id="' + esc(r.id) + '" data-cost="' + esc(r.cost_points) + '" data-name="' + esc(r.name || r.id) + '"') +
        '</li>';
    }).join('');
    setHtml('shop2-deals-loyalty',
      '<div class="shop2-card-icon">⭐</div><div class="shop2-card-name">Loyalty</div>' +
      '<p class="shop2-card-price">' + esc(ly.points || 0) + ' points · ' + esc(tierName) + '</p>' +
      '<p class="shop2-card-desc">Earn ' + esc(ly.earn_per_100_coins || 0) + ' points per 100 coins spent.</p>' +
      (rewards ? '<ul class="shop2-odds shop2-rewards">' + rewards + '</ul>' : ''));
  }

  function renderTop25(t) {
    var total = t.total || 25;
    var action = t.claimable
      ? dealButton('Claim completion reward', 'data-deal="top25-claim"', true)
      : (t.claimed ? '<span class="shop2-hint">Reward claimed</span>' : '');
    setHtml('shop2-deals-top25',
      '<div class="shop2-card-icon">🏆</div><div class="shop2-card-name">Top 25 Legends</div>' +
      '<p class="shop2-card-price">' + esc(t.owned_count || 0) + ' / ' + esc(total) + ' collected</p>' +
      '<p class="shop2-card-desc">Own all ' + esc(total) + ' to claim the collector reward.</p>' +
      '<div class="shop2-card-actions">' + action + '</div>');
  }

  function renderBattlePass(bp) {
    if (!bp) {
      setHtml('shop2-deals-battlepass', '<div class="shop2-card-name">Battle pass</div><p class="shop2-hint">Battle pass is not available right now.</p>');
      return;
    }
    var action = bp.premium_owned
      ? '<span class="shop2-hint">Premium owned</span>'
      : dealButton('Buy premium — ' + (bp.price_coins != null ? bp.price_coins + ' coins' : 'coins'),
        'data-deal="battlepass" data-cost="' + esc(bp.price_coins) + '"', true);
    setHtml('shop2-deals-battlepass',
      '<div class="shop2-card-icon">🎖️</div><div class="shop2-card-name">' + esc(bp.name || 'Battle pass') + '</div>' +
      '<p class="shop2-card-price">Tier ' + esc(bp.tier_level || 0) + ' · ' + esc(bp.xp || 0) + ' XP</p>' +
      '<p class="shop2-card-desc">Season ' + esc(bp.season_id || '') + '. Premium unlocks the premium reward lane.</p>' +
      '<div class="shop2-card-actions">' + action + '</div>');
  }

  function renderBoxes(boxes) {
    if (!boxes.length) { setHtml('shop2-deals-boxes', '<p class="shop2-hint">No mystery boxes right now.</p>'); return; }
    setHtml('shop2-deals-boxes', boxes.map(function (box) {
      var price = box.effective_price_coins != null ? box.effective_price_coins : box.price_coins;
      var odds = (box.odds || []).map(function (o) {
        return '<li>' + esc(o.label) + ' — ' + esc(o.chance_pct) + '%</li>';
      }).join('');
      return '<article class="shop2-card" data-box-id="' + esc(box.id) + '">' +
        '<div class="shop2-card-icon">' + esc(box.icon || '📦') + '</div>' +
        '<div class="shop2-card-name">' + esc(box.name) + '</div>' +
        '<div class="shop2-card-price">' + esc(price) + ' coins</div>' +
        '<p class="shop2-card-desc">' + esc(box.description || '') + '</p>' +
        '<details class="shop2-details"><summary>Published odds</summary><ul class="shop2-odds">' + odds + '</ul></details>' +
        '<div class="shop2-card-actions">' +
        dealButton('Open — ' + price + ' coins', 'data-deal="box" data-id="' + esc(box.id) + '" data-name="' + esc(box.name) + '" data-cost="' + esc(price) + '"', true) +
        '</div></article>';
    }).join(''));
  }

  function renderFlash(flash) {
    var sales = flash.sales || [];
    if (!sales.length) { setHtml('shop2-deals-flash', '<p class="shop2-hint">No flash sales in this window.</p>'); return; }
    setHtml('shop2-deals-flash', sales.map(function (s) {
      return '<article class="shop2-card">' +
        '<div class="shop2-card-icon">' + esc(s.icon || '🛍️') + '</div>' +
        '<div class="shop2-card-name">' + esc(s.name || s.item_id) + '</div>' +
        '<div class="shop2-card-price"><s>' + esc(s.original_price) + '</s> → ' + esc(s.deal_price) + ' coins (' + esc(s.discount_pct) + '% off)</div>' +
        '<div class="shop2-card-actions"><button type="button" class="shop2-btn" data-deal="flash-find" data-name="' + esc(s.name || s.item_id) + '">Find in catalog</button></div>' +
        '</article>';
    }).join('') + (flash.rotates_at ? '<p class="shop2-hint">Rotates at ' + esc(flash.rotates_at) + '</p>' : ''));
  }

  function loadRtp() {
    var el = $('shop2-deals-rtp');
    if (!el) return;
    el.textContent = 'Loading…';
    readJson('/api/shop/monetization/rtp-summary').then(function (res) {
      var d = res.data || {};
      if (!d.success) { el.textContent = 'Payout audit unavailable.'; return; }
      state.rtpLoaded = true;
      var rows = (d.boxes || []).map(function (b) { return { name: b.name || b.id, a: b }; });
      if (d.spin_wheel) rows.push({ name: 'Spin wheel (paid spin)', a: d.spin_wheel });
      el.innerHTML = '<p class="shop2-hint">Audit status: <strong>' + (d.ok ? 'ok' : 'review needed') + '</strong>. ' +
        'Configuration audit of published odds, not a fairness proof.</p>' +
        rows.map(function (r) {
          return '<div class="shop2-list-row"><strong>' + esc(r.name) + '</strong> · price ' + esc(r.a.price_coins) +
            ' coins · RTP ' + esc(r.a.rtp_valued_pct) + '% (coins only ' + esc(r.a.rtp_coin_only_pct) + '%) · unvalued ' +
            esc(r.a.unvalued_weight_pct) + '% of outcomes</div>';
        }).join('') +
        ((d.violations || []).length ? '<p class="shop2-status">' + esc(d.violations.join(', ')) + '</p>' : '');
    }).catch(function () { el.textContent = 'Payout audit unavailable.'; });
  }

  function confirmDeal(opts) {
    openConfirm({
      kind: 'deal',
      title: opts.title,
      itemId: opts.id || opts.label,
      label: opts.label,
      amountLabel: opts.amountLabel,
      rail: opts.rail || 'Coins',
      request: { path: opts.path, body: opts.body || {} },
      okMsg: opts.okMsg,
      onDone: opts.onDone,
    });
  }

  function rewardText(d) {
    var r = d && d.reward;
    return r ? (r.label || r.type || 'reward') : '';
  }

  function onDealsClick(ev) {
    var t = ev.target;
    var btn = t && t.closest ? t.closest('[data-deal]') : null;
    if (!btn || btn.disabled) return;
    var kind = btn.getAttribute('data-deal');
    if (kind === 'flash-find') {
      state.query = btn.getAttribute('data-name') || '';
      var search = $('shop2-search');
      if (search) search.value = state.query;
      setTab('catalog');
      return;
    }
    if (!guardSpend()) return;
    var id = btn.getAttribute('data-id');
    var name = btn.getAttribute('data-name');
    var cost = btn.getAttribute('data-cost');
    if (kind === 'vip-buy') { purchaseCoins(vipCatalogItem()); return; }
    if (kind === 'vip-claim') {
      if (btn.getAttribute('data-locked')) { toast('Daily reward already claimed today.'); return; }
      postJson('/api/shop/vip/claim-daily', {}).then(function (res) {
        var d = res.data || {};
        toast(d.success ? ('Claimed ' + d.coins_granted + ' coins') : (d.error || 'Claim failed'));
        loadDeals();
      });
      return;
    }
    if (kind === 'top25-claim') {
      postJson('/api/shop/top25/claim', {}).then(function (res) {
        var d = res.data || {};
        toast(d.success ? (d.message || 'Reward claimed') : (d.error || 'Claim failed'));
        loadDeals();
      });
      return;
    }
    if (kind === 'spin') {
      var paid = btn.getAttribute('data-paid') === '1';
      confirmDeal({
        title: 'Confirm spin',
        id: 'spin-wheel',
        label: paid ? 'Paid wheel spin' : 'Free wheel spin',
        amountLabel: paid ? (cost + ' coins') : 'Free',
        path: '/api/shop/spin-wheel/spin',
        body: { paid: paid, payment_method: 'coins' },
        onDone: function (d) { state.lastSpin = d.reward || null; },
        okMsg: function (d) { return 'Spin result: ' + (rewardText(d) || 'done'); },
      });
      return;
    }
    if (kind === 'box') {
      confirmDeal({
        title: 'Confirm box open',
        id: id,
        label: name || id,
        amountLabel: cost + ' coins',
        path: '/api/shop/mystery-box/open',
        body: { box_id: id, payment_method: 'coins' },
        okMsg: function (d) { return 'You got: ' + (rewardText(d) || 'a reward'); },
      });
      return;
    }
    if (kind === 'loyalty') {
      confirmDeal({
        title: 'Confirm redeem',
        id: id,
        label: name || id,
        amountLabel: cost + ' loyalty points',
        rail: 'Loyalty points',
        path: '/api/shop/loyalty/redeem',
        body: { reward_id: id },
        okMsg: 'Reward redeemed',
      });
      return;
    }
    if (kind === 'battlepass') {
      confirmDeal({
        title: 'Confirm battle pass',
        id: 'battle-pass-premium',
        label: 'Battle pass premium',
        amountLabel: cost + ' coins',
        path: '/api/shop/battle-pass/purchase',
        body: {},
        okMsg: 'Battle pass premium unlocked',
      });
      return;
    }
    if (kind === 'gift') {
      var recipient = (($('shop2-gift-recipient') || {}).value || '').trim();
      var coins = parseInt((($('shop2-gift-coins') || {}).value || ''), 10);
      var message = (($('shop2-gift-message') || {}).value || '').trim();
      if (!recipient) { toast('Enter a recipient profile id.'); return; }
      if (!coins || coins < 1) { toast('Enter a coin amount to gift.'); return; }
      confirmDeal({
        title: 'Confirm gift',
        id: 'gift-' + recipient,
        label: 'Gift to ' + recipient,
        amountLabel: coins + ' coins',
        path: '/api/shop/gift',
        body: { recipient_id: recipient, coins: coins, message: message },
        okMsg: 'Gift sent',
      });
    }
  }

  // ---------------------------------------------------------------------------
  // Stall tab: signed-in inventory + purchase history (session-bound, no user_id sent)
  // ---------------------------------------------------------------------------

  function dateLabel(value) {
    if (!value) return '';
    var ms = Date.parse(value);
    return isNaN(ms) ? String(value) : new Date(ms).toLocaleString();
  }

  function renderStall(inv, purchases) {
    var invEl = $('shop2-stall-inventory');
    var purEl = $('shop2-stall-purchases');
    if (invEl) {
      invEl.classList.remove('shop2-hint');
      invEl.innerHTML = !inv.length ? '<p class="shop2-hint">Nothing in your inventory yet.</p>' : inv.map(function (row) {
        var link = row.download_url
          ? ' <a class="shop2-btn" href="' + esc(row.download_url) + '" download>Download</a>' : '';
        return '<div class="shop2-list-row"><strong>' + esc(row.item_name || row.name || row.item_id) + '</strong> × ' +
          esc(row.quantity != null ? row.quantity : 1) + link + '</div>';
      }).join('');
    }
    if (purEl) {
      purEl.classList.remove('shop2-hint');
      purEl.innerHTML = !purchases.length ? '<p class="shop2-hint">No purchases yet.</p>' : purchases.map(function (row) {
        var paid = row.price_paid_coins != null ? (row.price_paid_coins + ' coins')
          : (row.price_paid_mn2 != null ? (row.price_paid_mn2 + ' MN2') : (row.price_paid != null ? row.price_paid : ''));
        return '<div class="shop2-list-row"><strong>' + esc(row.item_name || row.item_id || 'Purchase') + '</strong>' +
          (row.quantity != null ? ' × ' + esc(row.quantity) : '') +
          (paid ? ' · ' + esc(paid) : '') +
          (row.created_at || row.purchased_at ? ' · ' + esc(dateLabel(row.created_at || row.purchased_at)) : '') + '</div>';
      }).join('');
    }
  }

  function loadStall() {
    var invEl = $('shop2-stall-inventory');
    var purEl = $('shop2-stall-purchases');
    if (isGuest()) {
      var prompt = '<p class="shop2-hint">Sign in (Create or Log in above) to see your stall.</p>';
      if (invEl) invEl.innerHTML = prompt;
      if (purEl) purEl.innerHTML = prompt;
      return Promise.resolve();
    }
    return Promise.all([
      readJson('/api/shop/inventory'),
      readJson('/api/shop/purchases?limit=25'),
    ]).then(function (pair) {
      var inv = (pair[0].data && pair[0].data.inventory) || [];
      var purchases = (pair[1].data && pair[1].data.purchases) || [];
      renderStall(inv, purchases);
    }).catch(function () {
      var msg = '<p class="shop2-hint">Could not load your stall. Try Refresh.</p>';
      if (invEl) invEl.innerHTML = msg;
      if (purEl) purEl.innerHTML = msg;
    });
  }

  function openConfirm(pending) {
    state.pending = pending;
    var backdrop = $('shop2-confirm');
    if (!backdrop) return;
    $('shop2-confirm-title').textContent = pending.title || 'Confirm purchase';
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
      if (!isGuest()) loadStall();
      if (state.tab === 'deals') loadDeals();
    }

    if (pending.kind === 'deal') {
      var sendDeal = function () {
        return postJson(pending.request.path, withVerification(Object.assign({}, pending.request.body)));
      };
      sendDeal().then(function (res) {
        return handlePayResponse(res, function () { return sendDeal(); }).then(function (out) {
          if (out.aborted) { fail('Verification cancelled'); return; }
          var r = out.res || res;
          var d = r.data || {};
          if (d.success) {
            if (typeof pending.onDone === 'function') pending.onDone(d);
            doneOk(typeof pending.okMsg === 'function' ? pending.okMsg(d) : (pending.okMsg || 'Done'));
          } else {
            fail(d.error || 'Request failed');
          }
        });
      }).catch(function () { fail('Request failed'); });
      return;
    }

    if (pending.kind === 'api_batch') {
      var sendBatch = function () {
        return postJson('/api/shop/api-purchase/batch', withVerification({
          payment_method: 'coins',
          lines: pending.lines,
        }));
      };
      sendBatch().then(function (res) {
        return handlePayResponse(res, function () { return sendBatch(); }).then(function (out) {
          if (out.aborted) { fail('Verification cancelled'); return; }
          var r = out.res || res;
          var d = r.data || {};
          if (d.results) {
            renderBatchResults(d);
            (d.results || []).forEach(function (row) { if (row.success) delete state.apiSelected[row.item_id]; });
            renderApiPanel();
            syncBatchControls();
            doneOk('Batch: ' + (d.purchased || 0) + ' purchased, ' + (d.failed || 0) + ' failed');
          } else {
            fail(d.error || 'Batch purchase failed');
          }
        });
      }).catch(function () { fail('Batch purchase failed'); });
      return;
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
        return readJson('/api/shop/api-purchase', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(withVerification({
            user_id: userId(),
            item_id: pending.itemId,
            quantity: 1,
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
    var batchBtn = $('shop2-api-batch');
    if (batchBtn) batchBtn.addEventListener('click', batchBuySelected);
    if (apiGrid) {
      apiGrid.addEventListener('change', function (ev) {
        var t = ev.target;
        var id = t && t.getAttribute ? t.getAttribute('data-api-select') : null;
        if (!id) return;
        if (t.checked && selectedApiIds().length >= MAX_BATCH_LINES) {
          t.checked = false;
          toast('Batch is limited to ' + MAX_BATCH_LINES + ' offers.');
          return;
        }
        state.apiSelected[id] = !!t.checked;
        syncBatchControls();
      });
    }
    var dealsPanel = $('shop2-panel-deals');
    if (dealsPanel) dealsPanel.addEventListener('click', onDealsClick);
    var dealsRefresh = $('shop2-deals-refresh');
    if (dealsRefresh) dealsRefresh.addEventListener('click', function () { loadDeals(); });
    var rtpWrap = $('shop2-deals-rtp-wrap');
    if (rtpWrap) {
      rtpWrap.addEventListener('toggle', function () {
        if (rtpWrap.open && !state.rtpLoaded) loadRtp();
      });
    }
    var stallRefresh = $('shop2-stall-refresh');
    if (stallRefresh) stallRefresh.addEventListener('click', function () { loadStall(); });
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
    if (['buy', 'catalog', 'deals', 'api', 'wallet', 'stall'].indexOf(tab) === -1) tab = 'catalog';
    setTab(tab);
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }

  global.ShopV2 = {
    setTab: setTab,
    reload: function () { loadCatalog(); loadPacks(); loadApiOffers(); syncAccountRail(); if (state.tab === 'deals') loadDeals(); if (state.tab === 'stall') loadStall(); },
  };
})(window);
