/* NFT wallet v2 hub — catalog, resale, holdings, avatar equip, agent wallets */
(function () {
  'use strict';

  var root = document.getElementById('nft-hub-root');
  if (!root) return;

  function uid() {
    try {
      return localStorage.getItem('game_user_id') || localStorage.getItem('user_id') ||
        (window.MnUserId && window.MnUserId.read ? window.MnUserId.read() : '') || '';
    }
    catch (e) { if (window.ErrorManager && window.ErrorManager.logJSError) { window.ErrorManager.logJSError(e instanceof Error ? e : new Error(String(e)), { source: 'nft-hub.js', context: 'catch' }); } return ''; }
  }

  function q(id) { return document.getElementById(id); }

  /* Everything that comes from the API goes through esc()/safeUrl() before innerHTML. */
  function esc(v) {
    return String(v == null ? '' : v).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }

  function safeUrl(u) {
    u = String(u || '');
    return (u.charAt(0) === '/' && u.charAt(1) !== '/') || /^https:\/\//.test(u) ? esc(u) : '';
  }

  function fmtInt(n) { return Number(n || 0).toLocaleString('en-US'); }

  function fmtEta(sec) {
    sec = Math.max(0, Math.round(Number(sec) || 0));
    if (sec < 90) return sec + ' s';
    if (sec < 5400) return Math.round(sec / 60) + ' min';
    if (sec < 172800) return (sec / 3600).toFixed(1) + ' h';
    return (sec / 86400).toFixed(1) + ' days';
  }

  var busy = false;
  function withBusy(btn, fn) {
    if (busy) return;
    busy = true;
    if (btn) btn.disabled = true;
    Promise.resolve().then(fn).catch(function () { msg('Request failed — try again'); }).then(function () {
      busy = false;
      if (btn) btn.disabled = false;
    });
  }

  function explain(out, fallback) {
    if (!out) return fallback;
    if (out.code === 'SESSION_REQUIRED') return 'Sign in on your Profile first, then try again.';
    if (out.code === 'USER_MISMATCH') return 'This browser is signed in as a different account.';
    var map = {
      insufficient_coins: 'Not enough shop coins.',
      sold_out: 'Sold out.',
      already_claimed: 'Someone already claimed this one.',
      not_owner: 'You do not own this edition.',
      listing_not_found: 'That listing is gone.',
      cannot_buy_own_listing: 'You cannot buy your own listing.',
      price_below_minimum: 'Price is below the minimum.'
    };
    return map[out.error] || out.error || fallback;
  }

  function msg(text) {
    var el = q('nft-hub-msg');
    if (el) el.textContent = text || '';
  }

  function post(path, body) {
    body = body || {};
    body.user_id = uid();
    return fetch(path, {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body)
    }).then(function (r) {
      return r.json().catch(function () { return { success: false, error: 'Server error (' + r.status + ')' }; })
        .then(function (data) {
          data = data || {};
          data._status = r.status;
          return data;
        });
    }).catch(function () { return { success: false, error: 'Network error' }; });
  }

  function get(path) {
    var sep = path.indexOf('?') === -1 ? '?' : '&';
    return fetch(path + sep + 'user_id=' + encodeURIComponent(uid()), { credentials: 'same-origin' })
      .then(function (r) { return r.json(); })
      .catch(function () { return {}; });
  }

  function setText(id, text) {
    var el = q(id);
    if (el) el.textContent = text;
  }

  function renderCatalog(cat, deals) {
    var grid = q('nft-catalog-grid');
    if (!grid) return;
    var skus = (cat && cat.skus) || [];
    if (!skus.length) {
      grid.innerHTML = '<p class="nft-muted">No editions configured.</p>';
      return;
    }
    var fee = (cat && cat.secondary_fee_percent) || (deals && deals.secondary_fee_percent) || 5;
    setText('nft-settlement-note', (cat && cat.settlement) || 'Primary: PayPal or coins. Resale: coin book.');
    setText('nft-fee-note', fee + '% house fee on resale · min list ' + ((cat && cat.min_list_coins) || 20) + ' coins');

    grid.innerHTML = skus.map(function (sku) {
      var soldOut = sku.remaining != null && sku.remaining <= 0;
      var img = safeUrl(sku.avatar_url)
        ? '<img src="' + safeUrl(sku.avatar_url) + '" alt="" width="72" height="72">'
        : '<div style="width:72px;height:72px;border-radius:10px;background:rgba(255,255,255,0.06);display:flex;align-items:center;justify-content:center;font-size:2rem;">' + esc(sku.emblem_icon || '💎') + '</div>';
      return (
        '<article class="nft-sku-card">' +
        img +
        '<div class="nft-sku-title">' + esc(sku.emblem_icon || '') + ' ' + esc(sku.name || sku.sku) + '</div>' +
        '<div class="nft-sku-meta">' + esc(sku.rarity || '') + ' · ' + esc(sku.series || '') + ' · ' +
        (soldOut ? 'Sold out' : (esc(sku.remaining) + ' left')) + ' / ' + esc(sku.supply) + '</div>' +
        '<p class="nft-sku-desc">' + esc(sku.description || '') + '</p>' +
        '<div class="nft-sku-meta">$' + Number(sku.price_usd || 0).toFixed(2) + ' · ' + esc(sku.price_coins || 0) + ' coins</div>' +
        '<div class="nft-sku-actions">' +
        '<button type="button" class="nft-btn nft-btn--paypal" data-nft-paypal="' + esc(sku.sku) + '" ' + (soldOut ? 'disabled' : '') + '>PayPal</button>' +
        '<button type="button" class="nft-btn nft-btn--coins" data-nft-coins="' + esc(sku.sku) + '" ' + (soldOut ? 'disabled' : '') + '>Coins</button>' +
        '</div></article>'
      );
    }).join('');

    grid.querySelectorAll('[data-nft-paypal]').forEach(function (btn) {
      btn.addEventListener('click', function () { buyPaypal(btn.getAttribute('data-nft-paypal')); });
    });
    grid.querySelectorAll('[data-nft-coins]').forEach(function (btn) {
      btn.addEventListener('click', function () { buyCoins(btn.getAttribute('data-nft-coins')); });
    });
  }

  function renderBook(deals) {
    var el = q('nft-resale-book');
    if (!el) return;
    var rows = (deals && deals.open_listings) || [];
    var user = uid();
    if (!rows.length) {
      el.innerHTML = '<p class="nft-muted">No open asks yet. Mint a primary edition, then list it from your wallet.</p>';
      return;
    }
    el.innerHTML = rows.map(function (row) {
      var mine = user && row.seller_id === user;
      var actions = mine
        ? '<button type="button" class="nft-btn nft-btn--ghost" data-nft-cancel="' + esc(row.listing_id) + '">Cancel</button>'
        : '<button type="button" class="nft-btn nft-btn--paypal" data-nft-buy="' + esc(row.listing_id) + '">Buy</button>';
      return (
        '<div class="nft-book-row">' +
        '<div class="nft-book-main"><strong>' + esc(row.name || row.sku) + ' #' + esc(row.serial || '?') + '</strong>' +
        '<div class="nft-muted">' + esc(row.price_coins || 0) + ' coins · fee ' + esc(row.fee_coins || 0) +
        ' · seller ' + esc(row.seller_id || '') + '</div></div>' + actions + '</div>'
      );
    }).join('');

    el.querySelectorAll('[data-nft-buy]').forEach(function (btn) {
      btn.addEventListener('click', function () {
        withBusy(btn, function () {
          return post('/api/nft/buy', { listing_id: btn.getAttribute('data-nft-buy') }).then(function (out) {
            msg(out && out.success ? 'Bought ' + (out.edition && out.edition.edition_id) : explain(out, 'Buy failed'));
            load();
          });
        });
      });
    });
    el.querySelectorAll('[data-nft-cancel]').forEach(function (btn) {
      btn.addEventListener('click', function () {
        withBusy(btn, function () {
          return post('/api/nft/cancel', { listing_id: btn.getAttribute('data-nft-cancel') }).then(function (out) {
            msg(out && out.success ? 'Listing cancelled' : explain(out, 'Cancel failed'));
            load();
          });
        });
      });
    });
  }

  function renderWallet(wallet, holdings) {
    var el = q('nft-wallet-editions');
    if (!el) return;
    var equipped = (wallet && wallet.equipped_avatar_edition_id) || (holdings && holdings.equipped_avatar_edition_id) || '';
    var rows = (wallet && wallet.editions) || (holdings && holdings.editions) || [];
    if (!uid()) {
      el.innerHTML = '<p class="nft-muted">Set a profile id in <a href="/profile" style="color:#c08cff;">Profile</a> to hold editions.</p>';
      return;
    }
    if (!rows.length) {
      el.innerHTML = '<p class="nft-muted">No editions yet — pick a primary drop above.</p>';
      return;
    }
    el.innerHTML = rows.map(function (row) {
      var listed = row.status === 'listed';
      var isEquipped = row.edition_id === equipped;
      var equipBtn = row.avatar_url && !listed
        ? '<button type="button" class="nft-btn nft-btn--ghost' + (isEquipped ? ' nft-equipped' : '') + '" data-nft-equip="' + esc(row.edition_id) + '">' +
          (isEquipped ? 'Equipped' : 'Equip avatar') + '</button>'
        : '';
      var listUi = listed
        ? '<span class="nft-muted">On resale book</span>'
        : '<input class="nft-input-coins" data-nft-price="' + esc(row.edition_id) + '" type="number" min="20" placeholder="coins">' +
          '<button type="button" class="nft-btn nft-btn--coins" data-nft-list="' + esc(row.edition_id) + '">List</button>';
      var thumb = safeUrl(row.avatar_url)
        ? '<img src="' + safeUrl(row.avatar_url) + '" alt="" width="40" height="40" style="border-radius:8px;">'
        : '<span>' + esc(row.emblem_icon || '💎') + '</span>';
      var chainTag = row.rarity ? ' · ' + esc(row.rarity) + ' · block ' + esc(row.block_height) : '';
      return (
        '<div class="nft-wallet-row">' + thumb +
        '<div class="nft-book-main"><strong>' + esc(row.edition_id) + '</strong>' +
        '<div class="nft-muted">' + esc(row.name || row.sku) + ' #' + esc(row.serial || '') + ' · ' + esc(row.status || 'held') + chainTag + '</div></div>' +
        listUi + equipBtn + '</div>'
      );
    }).join('');

    el.querySelectorAll('[data-nft-list]').forEach(function (btn) {
      btn.addEventListener('click', function () {
        var id = btn.getAttribute('data-nft-list');
        var input = el.querySelector('[data-nft-price="' + id.replace(/"/g, '') + '"]');
        var price = parseInt(input && input.value, 10);
        if (!price || price < 1) { msg('Enter a price in coins first.'); return; }
        withBusy(btn, function () {
          return post('/api/nft/list', { edition_id: id, price_coins: price }).then(function (out) {
            msg(out && out.success ? 'Listed ' + id : explain(out, 'List failed'));
            load();
          });
        });
      });
    });
    el.querySelectorAll('[data-nft-equip]').forEach(function (btn) {
      btn.addEventListener('click', function () {
        withBusy(btn, function () {
          return post('/api/nft/equip-avatar', { edition_id: btn.getAttribute('data-nft-equip') }).then(function (out) {
            msg(out && out.success ? 'Avatar equipped on profile' : explain(out, 'Equip failed'));
            load();
          });
        });
      });
    });
  }

  function renderAgents(data) {
    var el = q('nft-agent-wallets');
    if (!el) return;
    var wallets = (data && data.wallets) || [];
    if (!wallets.length) {
      el.innerHTML = '<p class="nft-muted">No trader agent NFT wallets yet.</p>';
      return;
    }
    el.innerHTML = '<div class="nft-agent-grid">' + wallets.map(function (w) {
      var count = w.edition_count || (w.nft_editions && w.nft_editions.length) || 0;
      var preview = (w.nft_editions || []).slice(0, 2).map(function (ed) {
        return esc(ed.edition_id);
      }).join(', ');
      return (
        '<article class="nft-agent-card">' +
        '<strong>' + esc(w.agent_id || 'agent') + '</strong>' +
        '<div class="nft-muted">v' + esc(w.wallet_schema_version || 2) + ' · ' + esc(count) + ' edition(s)</div>' +
        (preview ? '<div class="nft-muted">' + preview + '</div>' : '') +
        '<a href="/agents" class="nft-muted" style="color:#7df9ff;">Open agents</a>' +
        '</article>'
      );
    }).join('') + '</div>';
  }

  function renderGlance(cat, deals, wallet) {
    var schema = (cat && cat.wallet_schema_version) || 2;
    setText('nft-glance-schema', 'v' + schema);
    var schemaPill = q('nft-glance-schema-pill');
    if (schemaPill) schemaPill.textContent = 'Wallet v' + schema;
    setText('nft-glance-minted', String((deals && deals.minted) || 0));
    setText('nft-glance-asks', String((deals && deals.open_count) || ((deals && deals.open_listings) || []).length));
    setText('nft-glance-primary', '$' + Number((deals && deals.primary_volume_usd) || 0).toFixed(2));
    setText('nft-glance-resale', String((deals && deals.resale_volume_coins) || 0));
    setText('nft-glance-held', String((wallet && wallet.edition_count) || ((wallet && wallet.editions) || []).length));
    setText('nft-glance-fee', String((deals && deals.house_fee_coins) || 0));
    var pill = q('nft-hero-user-pill');
    if (pill) pill.textContent = uid() || 'Guest collector';
    setText('nft-hero-status', 'Wallet schema v' + schema + ' · same shop coins as Exchange');
  }

  function buyCoins(sku) {
    withBusy(null, function () {
      return post('/api/nft/buy-coins', { sku: sku }).then(function (out) {
        msg(out && out.success ? 'Minted ' + (out.edition && out.edition.edition_id) : explain(out, 'Mint failed'));
        load();
      });
    });
  }

  function buyPaypal(sku) {
    if (!uid()) {
      msg('Create an account in Profile before paying with PayPal');
      return;
    }
    withBusy(null, function () {
      return post('/api/nft/buy-paypal', { sku: sku, return_to: 'nft' }).then(function (out) {
        if (out && out.success && out.approve_url) {
          window.location.href = out.approve_url;
          return;
        }
        msg(explain(out, 'PayPal checkout failed'));
      });
    });
  }

  var TAB_LABELS = {
    primary: 'Primary',
    chain: 'Chain mints',
    resale: 'Resale',
    wallet: 'Wallet',
    agents: 'Agents'
  };

  function applyNftTab(tab, opts) {
    opts = opts || {};
    var key = TAB_LABELS[tab] ? tab : 'primary';
    document.querySelectorAll('[data-nft-panel]').forEach(function (panel) {
      var on = panel.getAttribute('data-nft-panel') === key;
      panel.classList.toggle('active', on);
      if (on) panel.removeAttribute('hidden');
      else panel.setAttribute('hidden', '');
    });
    document.querySelectorAll('#nft-hub-nav [data-nft-tab]').forEach(function (btn) {
      var on = btn.getAttribute('data-nft-tab') === key;
      btn.classList.toggle('is-active', on);
      btn.setAttribute('aria-selected', on ? 'true' : 'false');
    });
    setText('nft-tab-status', TAB_LABELS[key] || key);
    var note = q('nft-route-note');
    if (note) {
      note.textContent =
        'Viewing: ' + (TAB_LABELS[key] || key) +
        '. Switch tabs above — inactive sections stay hidden.';
    }
    if (opts.updateUrl !== false) {
      try {
        var url = new URL(window.location.href);
        if (key === 'primary') url.searchParams.delete('tab');
        else url.searchParams.set('tab', key);
        var hash = key === 'primary' ? '' : '#nft-' + key;
        window.history.replaceState({}, document.title, url.pathname + url.search + hash);
      } catch (e) { if (window.ErrorManager && window.ErrorManager.logJSError) { window.ErrorManager.logJSError(e instanceof Error ? e : new Error(String(e)), { source: 'nft-hub.js', context: 'catch' }); } /* ignore */ }
    }
  }

  function resolveInitialTab() {
    var params = new URLSearchParams(window.location.search);
    var tab = params.get('tab');
    var hash = (window.location.hash || '').replace(/^#/, '').toLowerCase();
    if (!tab && hash.indexOf('nft-') === 0) tab = hash.replace(/^nft-/, '');
    if (tab === 'catalog' || tab === 'drops') tab = 'primary';
    if (tab === 'mints' || tab === 'blocks' || tab === 'gallery') tab = 'chain';
    if (tab === 'book' || tab === 'asks') tab = 'resale';
    if (tab === 'holdings' || tab === 'editions') tab = 'wallet';
    return TAB_LABELS[tab] ? tab : 'primary';
  }

  function wireNftTabs() {
    var nav = q('nft-hub-nav');
    if (nav && !nav._bound) {
      nav._bound = true;
      nav.addEventListener('click', function (ev) {
        var btn = ev.target.closest('[data-nft-tab]');
        if (!btn) return;
        applyNftTab(btn.getAttribute('data-nft-tab'));
      });
    }
    document.querySelectorAll('[data-nft-go]').forEach(function (el) {
      if (el._bound) return;
      el._bound = true;
      el.addEventListener('click', function () {
        applyNftTab(el.getAttribute('data-nft-go'));
      });
    });
  }

  function captureReturn() {
    if (!window.NftPayPalReturn) return;
    window.NftPayPalReturn.handle({
      onMessage: msg,
      focusHash: '#nft-wallet',
      onReload: load,
      onSuccess: function (data) {
        if (data && data.edition && data.edition.edition_id) {
          applyNftTab('wallet', { updateUrl: true });
        }
      }
    });
  }

  /* ---- chain-driven mints (/api/nft/chain/*) ---- */
  var chainState = { offset: 0, limit: 12, rarity: '', owner: '', total: 0, loaded: 0 };
  var CHAIN_POLL_MS = 30000;

  function chainCard(m, compact) {
    var art = safeUrl(m.art_url || m.avatar_url);
    var price = m.claim_price_coins || 0;
    var mine = !!m.mine || !!(uid() && m.owner_id === uid());
    var action = m.claimable
      ? '<button type="button" class="nft-btn nft-btn--coins" data-nft-claim="' + esc(m.edition_id) + '">Claim · ' + esc(price) + ' coins</button>'
      : '<span class="nft-muted">' + (mine ? 'Yours' : 'Owner ' + esc(m.owner_id || '')) + '</span>';
    var traits = m.traits || {};
    return (
      '<article class="nft-chain-card nft-rar-' + esc(m.rarity || 'common') + '">' +
      (art ? '<img src="' + art + '" alt="' + esc(m.name) + '" width="160" height="160" loading="lazy">' : '') +
      '<div class="nft-sku-title">' + esc(m.emblem_icon || '') + ' ' + esc(m.name) + '</div>' +
      '<div class="nft-sku-meta"><span class="nft-rar-pill nft-rar-' + esc(m.rarity || 'common') + '">' + esc(m.rarity || 'common') + '</span> · block ' + fmtInt(m.block_height) +
      (traits.milestone ? ' · ★ milestone' : '') + '</div>' +
      (compact ? '' : '<div class="nft-muted nft-chain-seed" title="seed from block hash">hash ' + esc(String(m.block_hash || '').slice(0, 12)) + '… · ' + esc(traits.pattern || '') + '</div>') +
      '<div class="nft-sku-actions">' + action + '</div></article>'
    );
  }

  function bindClaims(root) {
    root.querySelectorAll('[data-nft-claim]').forEach(function (btn) {
      btn.addEventListener('click', function () {
        withBusy(btn, function () {
          return post('/api/nft/chain/claim', { edition_id: btn.getAttribute('data-nft-claim') }).then(function (out) {
            msg(out && out.success ? 'Claimed ' + (out.edition && out.edition.name) + ' for ' + out.price_coins + ' coins' : explain(out, 'Claim failed'));
            load();
          });
        });
      });
    });
  }

  function renderChainStrip(st) {
    var cd = q('nft-chain-countdown');
    if (!st || !st.success || st.tip == null) {
      setText('nft-chain-countdown', '—');
      setText('nft-chain-detail', st && st.enabled === false ? 'Chain mints are switched off.' : 'Chain height unavailable right now — retrying.');
      return;
    }
    setText('nft-chain-countdown', fmtInt(st.blocks_remaining) + ' blocks');
    setText('nft-chain-detail',
      'Next mint at block ' + fmtInt(st.next_mint_height) + (st.next_is_milestone ? ' (milestone ★)' : '') +
      ' · about ' + fmtEta(st.eta_seconds) + ' · chain height ' + fmtInt(st.tip));
    if (cd) cd.setAttribute('data-blocks', String(st.blocks_remaining));
  }

  function renderChainPanel(st) {
    if (!st || !st.success) {
      setText('nft-chain-status-line', 'Chain mint status unavailable.');
      return;
    }
    setText('nft-chain-total', fmtInt(st.total_minted));
    setText('nft-chain-unclaimed', fmtInt(st.unclaimed));
    setText('nft-chain-interval', 'every ' + fmtInt(st.interval) + ' blocks');
    setText('nft-chain-tip', st.tip == null ? '—' : fmtInt(st.tip));
    setText('nft-chain-status-line',
      (st.enabled ? 'One NFT is minted every ' + fmtInt(st.interval) + ' blocks, after ' + st.confirmations + ' confirmations; every ' +
        fmtInt(st.milestone_interval) + 'th block is a milestone (epic or better). ' : 'Chain mints are switched off. ') +
      (st.last_error ? 'Last problem: ' + st.last_error + '.' : ''));
    var rc = st.rarity_counts || {};
    setText('nft-chain-rarities', Object.keys(rc).map(function (k) { return k + ' ' + rc[k]; }).join(' · '));
    var latest = q('nft-chain-latest');
    if (latest) {
      latest.innerHTML = (st.latest || []).length
        ? st.latest.map(function (m) { return chainCard(m, true); }).join('')
        : '<p class="nft-muted">No chain mints yet — the first one appears at the next eligible block.</p>';
      bindClaims(latest);
    }
  }

  function loadChainGallery(append) {
    var qs = '?limit=' + chainState.limit + '&offset=' + (append ? chainState.loaded : 0) +
      (chainState.rarity ? '&rarity=' + encodeURIComponent(chainState.rarity) : '') +
      (chainState.owner ? '&owner=' + encodeURIComponent(chainState.owner) : '');
    return get('/api/nft/chain/mints' + qs).then(function (data) {
      var el = q('nft-chain-gallery');
      if (!el) return;
      var rows = (data && data.mints) || [];
      if (!append) chainState.loaded = 0;
      chainState.loaded += rows.length;
      chainState.total = (data && data.total) || 0;
      var html = rows.map(function (m) { return chainCard(m, false); }).join('');
      if (append) el.insertAdjacentHTML('beforeend', html);
      else el.innerHTML = html || '<p class="nft-muted">Nothing matches this filter yet.</p>';
      bindClaims(el);
      var more = q('nft-chain-more');
      if (more) more.hidden = chainState.loaded >= chainState.total;
      setText('nft-chain-count', fmtInt(chainState.loaded) + ' of ' + fmtInt(chainState.total) + ' shown');
    });
  }

  function loadChain(opts) {
    return get('/api/nft/chain/status?latest=6').then(function (st) {
      renderChainStrip(st);
      renderChainPanel(st);
      if (!opts || opts.gallery !== false) return loadChainGallery(false);
    });
  }

  function wireChain() {
    var rar = q('nft-chain-filter');
    var own = q('nft-chain-owner');
    var more = q('nft-chain-more');
    if (rar) rar.addEventListener('change', function () { chainState.rarity = rar.value; loadChainGallery(false); });
    if (own) own.addEventListener('change', function () { chainState.owner = own.value; loadChainGallery(false); });
    if (more) more.addEventListener('click', function () { loadChainGallery(true); });
    setInterval(function () {
      if (document.hidden) return;
      get('/api/nft/chain/status?latest=6').then(function (st) {
        var before = Number((q('nft-chain-total') || {}).textContent.replace(/,/g, '')) || 0;
        renderChainStrip(st);
        renderChainPanel(st);
        if (st && st.success && st.total_minted > before) loadChainGallery(false);
      });
    }, CHAIN_POLL_MS);
  }

  var loading = false;
  function load() {
    if (loading) return;
    loading = true;
    setText('nft-hero-status', 'Refreshing NFT hub…');
    Promise.all([
      get('/api/nft/catalog'),
      get('/api/nft/deals'),
      get('/api/nft/wallet'),
      fetch('/api/agents/nft-wallets', { credentials: 'same-origin' }).then(function (r) { return r.json(); }).catch(function () { return {}; }),
      loadChain().catch(function () { return null; })
    ]).then(function (parts) {
      var cat = parts[0];
      var deals = parts[1];
      var wallet = parts[2];
      var agents = parts[3];
      var failed = [];
      if (!cat || !cat.success) failed.push('catalog');
      if (!deals || !deals.success) failed.push('market');
      renderGlance(cat, deals, wallet);
      renderCatalog(cat, deals);
      renderBook(deals);
      renderWallet(wallet, null);
      renderAgents(agents);
      if (failed.length) setText('nft-hero-status', 'Could not load: ' + failed.join(', ') + ' — press Refresh hub.');
    }).catch(function () {
      msg('Could not load NFT hub');
    }).then(function () { loading = false; });
  }

  document.addEventListener('DOMContentLoaded', function () {
    wireNftTabs();
    applyNftTab(resolveInitialTab(), { updateUrl: false });
    captureReturn();
    wireChain();
    load();
    var refresh = q('nft-hero-refresh');
    if (refresh) refresh.addEventListener('click', load);
  });
})();
