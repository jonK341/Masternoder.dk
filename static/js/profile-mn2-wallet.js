/**
 * Profile MN2 wallet — independent section loading, deposit request, wallet sub-tabs.
 */
(function (global) {
  'use strict';

  var TIMEOUT_MS = 12000;

  function uid() {
    var fromProfile = global.profileManager && global.profileManager.userId;
    if (global.MnUserId && global.MnUserId.isUsable(fromProfile)) return String(fromProfile).trim();
    if (global.MnUserId && typeof global.MnUserId.read === 'function') return global.MnUserId.read();
    return '';
  }

  function base() {
    return global.location.origin;
  }

  function fetchJson(url, opts) {
    opts = opts || {};
    var ctrl = new AbortController();
    var timer = setTimeout(function () {
      ctrl.abort();
    }, opts.timeout || TIMEOUT_MS);
    var method = opts.method || 'GET';
    var headers = Object.assign({}, opts.headers || {});
    // Only set JSON Content-Type when sending a body. A GET with
    // Content-Type: application/json triggers middleware Bad Request.
    if (opts.body != null) {
      headers['Content-Type'] = headers['Content-Type'] || 'application/json';
    }
    return fetch(url, {
      method: method,
      credentials: 'same-origin',
      headers: headers,
      body: opts.body ? JSON.stringify(opts.body) : undefined,
      signal: ctrl.signal,
    })
      .then(function (r) {
        return r.json().then(function (j) {
          return { ok: r.ok, data: j };
        });
      })
      .catch(function (e) { if (window.ErrorManager && window.ErrorManager.logJSError) { window.ErrorManager.logJSError(new Error('caught'), { source: 'profile-mn2-wallet.js', context: 'catch' }); }
        return { ok: false, data: { success: false, error: e.name === 'AbortError' ? 'Request timed out' : 'Network error' } };
      })
      .finally(function () {
        clearTimeout(timer);
      });
  }

  function hasDepositAddress(addrEl) {
    var t = (addrEl && addrEl.textContent) ? addrEl.textContent.trim() : '';
    return t && t !== '--' && t !== '—' && t !== '…' && t !== 'Loading…';
  }

  function wireFiatToggle() {
    var tg = document.getElementById('mn2-fiat-toggle');
    if (!tg || tg._mn2Wired) return;
    tg._mn2Wired = true;
    tg.checked = localStorage.getItem('mn2_fiat_display') === '1';
    tg.addEventListener('change', function () {
      localStorage.setItem('mn2_fiat_display', tg.checked ? '1' : '0');
      var fast = (global.Mn2SiteBridge && global.Mn2SiteBridge.loadFastBalance)
        ? global.Mn2SiteBridge.loadFastBalance().then(function (d) { return { data: d }; })
        : fetchJson(base() + '/api/mn2/balance/fast?user_id=' + encodeURIComponent(uid()));
      fast.then(function (res) {
        renderBalance(res.data);
      });
      fetchJson(base() + '/api/mn2/balance?enrich=1&user_id=' + encodeURIComponent(uid()), { timeout: 10000 }).then(function (res) {
        if (res && res.data && res.data.success) renderBalance(res.data);
      });
    });
  }

  // Same MN2 string as every other widget (grouped, 4 decimals) via the shared MnWallet module.
  function wfmt(n) { return global.MnWallet ? global.MnWallet.fmt.mn2(n) : Number(n || 0).toFixed(4); }

  function renderBalance(balData) {
    var balanceEl = document.getElementById('profile-mn2-balance');
    var fiatEl = document.getElementById('profile-mn2-balance-fiat');
    if (!balData || !balData.success) {
      if (balanceEl) balanceEl.textContent = '—';
      var showcaseErr = document.getElementById('profile-mn2-showcase-balance');
      if (showcaseErr) showcaseErr.textContent = (balData && balData.error) ? balData.error : '—';
      return;
    }
    var balNum = Number(balData.mn2_balance) || 0;
    if (balanceEl) balanceEl.textContent = global.MnWallet ? global.MnWallet.fmt.mn2Full(balNum) : balNum.toFixed(8);
    if (global.Mn2Wallet) {
      global.Mn2Wallet.renderOnchain(document.getElementById('profile-mn2-onchain'), balData);
    }
    var showcase = document.getElementById('profile-mn2-showcase-balance');
    var chainBal = balData.onchain && balData.onchain.available ? Number(balData.onchain.confirmed_mn2) : NaN;
    if (showcase) {
      if (isFinite(chainBal) && chainBal > balNum + 0.00000001) {
        showcase.textContent = wfmt(balNum) + ' MN2 spendable · ' + wfmt(chainBal) + ' on-chain';
      } else {
        showcase.textContent = wfmt(balNum) + ' MN2';
      }
    }
    if (fiatEl && localStorage.getItem('mn2_fiat_display') === '1') {
      var usd = balData.mn2_usd_price;
      if (usd != null) {
        fiatEl.textContent = '(≈ $' + (balNum * Number(usd)).toFixed(4) + ')';
      } else {
        fetchJson(base() + '/api/mn2/price', { timeout: 8000 }).then(function (res) {
          var p = res.data || {};
          if (p.mn2_usd_price != null) {
            fiatEl.textContent = '(≈ $' + (balNum * Number(p.mn2_usd_price)).toFixed(4) + ')';
          }
        });
      }
    } else if (fiatEl) {
      fiatEl.textContent = '';
    }
    var revAddr = (balData.shop_revenue_address || '').trim();
    var revBlock = document.getElementById('profile-mn2-revenue-block');
    var revAddrEl = document.getElementById('profile-mn2-revenue-address');
    var revExplorer = document.getElementById('profile-mn2-revenue-explorer');
    if (revAddr && revBlock) {
      revBlock.style.display = 'block';
      if (revAddrEl) revAddrEl.textContent = revAddr;
      if (revExplorer && balData.shop_revenue_explorer_url) {
        revExplorer.href = balData.shop_revenue_explorer_url;
        revExplorer.style.display = '';
      }
    } else if (revBlock) revBlock.style.display = 'none';
    var verificationMsg = document.getElementById('profile-mn2-withdraw-verification-msg');
    var profileWithdrawBtn = document.getElementById('profile-mn2-withdraw-btn');
    if (balData.withdrawal_verified === false) {
      if (verificationMsg) verificationMsg.style.display = 'block';
      if (profileWithdrawBtn) {
        profileWithdrawBtn.disabled = true;
        profileWithdrawBtn.title = 'Verification required';
      }
    } else {
      if (verificationMsg) verificationMsg.style.display = 'none';
      if (profileWithdrawBtn) {
        profileWithdrawBtn.disabled = false;
        profileWithdrawBtn.title = '';
      }
    }
  }

  function renderDeposit(addrData) {
    var addrEl = document.getElementById('profile-mn2-deposit-address');
    var qrEl = document.getElementById('profile-mn2-qr');
    var explorerLink = document.getElementById('profile-mn2-explorer-link');
    var depositErrEl = document.getElementById('profile-mn2-deposit-error');
    var depositHintEl = document.getElementById('profile-mn2-deposit-hint');
    var depositRetryBtn = document.getElementById('profile-mn2-deposit-retry');
    var requestAddrBtn = document.getElementById('profile-mn2-request-addr');
    if (addrData && addrData.success && addrData.deposit_address) {
      if (addrEl) addrEl.textContent = addrData.deposit_address;
      if (depositErrEl) {
        depositErrEl.style.display = 'none';
        depositErrEl.textContent = '';
      }
      if (depositHintEl) {
        if (addrData.mn2_coins != null) {
          depositHintEl.style.display = '';
          depositHintEl.textContent = 'One wallet · ' + addrData.mn2_coins + ' MN2 coins';
        } else {
          depositHintEl.style.display = 'none';
        }
      }
      if (depositRetryBtn) depositRetryBtn.style.display = 'none';
      if (requestAddrBtn) requestAddrBtn.style.display = 'inline-block';
      if (explorerLink && addrData.explorer_address_url) {
        explorerLink.href = addrData.explorer_address_url;
        explorerLink.style.display = '';
      }
      if (qrEl && typeof QRCode !== 'undefined') {
        qrEl.innerHTML = '';
        try {
          new QRCode(qrEl, { text: addrData.deposit_address, width: 96, height: 96 });
        } catch (e) { if (window.ErrorManager && window.ErrorManager.logJSError) { window.ErrorManager.logJSError(e instanceof Error ? e : new Error(String(e)), { source: 'profile-mn2-wallet.js', context: 'catch' }); }
          qrEl.innerHTML = '';
        }
      }
    } else {
      if (addrEl) addrEl.textContent = '—';
      var errMsg =
        (addrData && addrData.error) ||
        'Deposit address unavailable. Wallet RPC may be offline — use Request address when ready.';
      if (depositErrEl) {
        depositErrEl.textContent = errMsg;
        depositErrEl.style.display = 'block';
      }
      if (depositHintEl) depositHintEl.style.display = 'block';
      if (depositRetryBtn) depositRetryBtn.style.display = 'inline-block';
      if (requestAddrBtn) requestAddrBtn.style.display = 'inline-block';
    }
  }

  function renderTransactions(txData) {
    var txList = document.getElementById('profile-mn2-transactions');
    if (!txList) return;
    var txs = txData && txData.success && txData.transactions ? txData.transactions : [];
    if (!txs.length) {
      txList.innerHTML = '<p style="margin:0;">No transactions yet.</p>';
      return;
    }
    txList.innerHTML =
      '<ul style="margin:0;padding-left:1.2rem;">' +
      txs
        .map(function (t) {
          var type = t.type || '—';
          var amt = t.amount != null ? Number(t.amount).toFixed(4) : '—';
          var txLink = t.explorer_tx_url
            ? '<a href="' + t.explorer_tx_url + '" target="_blank" rel="noopener" style="color:#00d4ff;">Explorer tx</a>'
            : '';
          var addrLink = t.explorer_address_url
            ? ' <a href="' + t.explorer_address_url + '" target="_blank" rel="noopener" style="color:#88ccff;">Explorer address</a>'
            : '';
          var date = t.created_at ? new Date(t.created_at).toLocaleString() : '';
          return '<li>' + type + ': ' + amt + ' MN2 ' + txLink + addrLink + (date ? ' (' + date + ')' : '') + '</li>';
        })
        .join('') +
      '</ul>';
  }

  function renderActivity(actData) {
    var chartEl = document.getElementById('profile-mn2-5d-chart');
    if (!chartEl) return;
    if (actData && actData.success && actData.buckets && actData.buckets.length) {
      var buckets = actData.buckets;
      var maxV = 1e-10;
      buckets.forEach(function (b) {
        maxV = Math.max(maxV, b.deposits_mn2 || 0, b.out_mn2 || 0);
      });
      chartEl.innerHTML = buckets
        .map(function (b) {
          var hIn = Math.max(2, Math.round(((b.deposits_mn2 || 0) / maxV) * 34));
          var hOut = Math.max(2, Math.round(((b.out_mn2 || 0) / maxV) * 34));
          var day = b.date && b.date.length >= 10 ? b.date.slice(5) : b.date || '';
          var netStr = ((b.net_mn2 || 0) >= 0 ? '+' : '') + (Number(b.net_mn2) || 0).toFixed(3);
          return (
            '<div class="mn2-5d-col"><div class="mn2-5d-barstack"><div class="mn2-5d-bar-in" style="height:' +
            hIn +
            'px"></div><div class="mn2-5d-bar-out" style="height:' +
            hOut +
            'px"></div></div><div class="mn2-5d-label">' +
            day +
            '</div><div class="mn2-5d-net">' +
            netStr +
            '</div></div>'
          );
        })
        .join('');
    } else {
      chartEl.innerHTML =
        '<span style="opacity:0.75;font-size:0.85rem;">No ledger activity in the last 5 UTC days.</span>';
    }
  }

  function requestDepositAddress(forceNew) {
    var user = uid();
    var addrEl = document.getElementById('profile-mn2-deposit-address');
    var requestBtn = document.getElementById('profile-mn2-request-addr');
    var depositErrEl = document.getElementById('profile-mn2-deposit-error');
    if (addrEl) addrEl.textContent = '…';
    if (requestBtn) {
      requestBtn.disabled = true;
      requestBtn.textContent = 'Requesting…';
    }
    if (depositErrEl) {
      depositErrEl.style.display = 'none';
      depositErrEl.textContent = '';
    }
    var hasAddr = forceNew || hasDepositAddress(addrEl);
    var promise;
    if (hasAddr && forceNew !== false) {
      promise = fetchJson(base() + '/api/mn2/wallet/refresh', {
        method: 'POST',
        body: { user_id: user },
        timeout: 20000,
      }).then(function (res) {
        if (res.data && res.data.success) return { data: res.data };
        return fetchJson(base() + '/api/mn2/wallet-frame?user_id=' + encodeURIComponent(user), { timeout: 20000 });
      });
    } else {
      promise = fetchJson(base() + '/api/mn2/wallet-frame?user_id=' + encodeURIComponent(user), { timeout: 20000 });
    }
    return promise
      .then(function (res) {
        renderDeposit(res.data || {});
        if (!(res.data && res.data.success) && depositErrEl) {
          depositErrEl.textContent = (res.data && res.data.error) || 'Could not get deposit address.';
          depositErrEl.style.display = 'block';
        }
      })
      .finally(function () {
        if (requestBtn) {
          requestBtn.disabled = false;
          requestBtn.innerHTML = '<i class="fas fa-plus-circle"></i> Request address';
        }
      });
  }

  function wireControls() {
    var copyBtn = document.getElementById('profile-mn2-copy');
    var addrEl = document.getElementById('profile-mn2-deposit-address');
    var depositRetryBtn = document.getElementById('profile-mn2-deposit-retry');
    var requestAddrBtn = document.getElementById('profile-mn2-request-addr');
    var withdrawBtn = document.getElementById('profile-mn2-withdraw-btn');

    if (depositRetryBtn && !depositRetryBtn._mn2Wired) {
      depositRetryBtn._mn2Wired = true;
      depositRetryBtn.addEventListener('click', function () {
        load();
      });
    }
    if (requestAddrBtn && !requestAddrBtn._mn2Wired) {
      requestAddrBtn._mn2Wired = true;
      requestAddrBtn.addEventListener('click', function () {
        var addrEl2 = document.getElementById('profile-mn2-deposit-address');
        requestDepositAddress(hasDepositAddress(addrEl2));
      });
    }
    if (copyBtn && !copyBtn._mn2Wired) {
      copyBtn._mn2Wired = true;
      copyBtn.addEventListener('click', function () {
        var addr = addrEl && addrEl.textContent ? addrEl.textContent.trim() : '';
        if (!addr || addr === '--' || addr === '—') return;
        navigator.clipboard.writeText(addr).then(function () {
          if (typeof toast !== 'undefined') toast.success('Address copied');
        });
      });
    }
    if (withdrawBtn && !withdrawBtn._mn2Wired) {
      withdrawBtn._mn2Wired = true;
      withdrawBtn.addEventListener('click', function () {
        var address = (document.getElementById('profile-mn2-withdraw-address') || {}).value.trim();
        var amount = parseFloat((document.getElementById('profile-mn2-withdraw-amount') || {}).value);
        if (!address) {
          if (typeof toast !== 'undefined') toast.error('Enter MN2 address');
          return;
        }
        if (!(amount > 0)) {
          if (typeof toast !== 'undefined') toast.error('Enter amount');
          return;
        }
        withdrawBtn.disabled = true;
        var origHtml = withdrawBtn.innerHTML;
        withdrawBtn.textContent = 'Sending…';
        fetchJson(base() + '/api/mn2/withdraw', {
          method: 'POST',
          body: { user_id: uid(), address: address, amount: amount },
          timeout: 20000,
        })
          .then(function (res) {
            var data = res.data || {};
            if (data.success) {
              if (typeof toast !== 'undefined') toast.success('Withdrawal sent');
              document.getElementById('profile-mn2-withdraw-address').value = '';
              document.getElementById('profile-mn2-withdraw-amount').value = '';
              load();
            } else if (typeof toast !== 'undefined') toast.error(data.error || 'Withdrawal failed');
          })
          .finally(function () {
            withdrawBtn.disabled = false;
            withdrawBtn.innerHTML = origHtml;
          });
      });
    }
  }

  var WALLET_TAB_ALLOW = {
    deposit: 1, withdraw: 1, trusted: 1, transactions: 1, security: 1, nft: 1, vault: 1, settings: 1
  };

  function selectWalletTab(tab) {
    var nav = document.getElementById('profile-wallet-subnav');
    if (!nav || !tab || !WALLET_TAB_ALLOW[tab]) return;
    var panels = document.querySelectorAll('[data-wallet-panel]');
    var btn = nav.querySelector('[data-wallet-tab="' + tab + '"]');
    nav.querySelectorAll('[data-wallet-tab]').forEach(function (b) {
      var on = b === btn || b.getAttribute('data-wallet-tab') === tab;
      b.classList.toggle('active', on);
      b.setAttribute('aria-selected', on ? 'true' : 'false');
    });
    panels.forEach(function (p) {
      p.style.display = p.getAttribute('data-wallet-panel') === tab ? 'block' : 'none';
    });
    if (tab === 'deposit') {
      requestDepositAddress();
    }
    if (tab === 'vault') {
      wireVault();
      loadVaultItems();
    }
  }

  function initWalletSubTabs() {
    var nav = document.getElementById('profile-wallet-subnav');
    if (!nav || nav._wired) return;
    nav._wired = true;
    var panels = document.querySelectorAll('[data-wallet-panel]');
    nav.addEventListener('click', function (e) {
      var btn = e.target.closest('[data-wallet-tab]');
      if (!btn) return;
      var tab = btn.getAttribute('data-wallet-tab');
      selectWalletTab(tab);
    });
    try {
      var q = new URLSearchParams(global.location.search).get('wallet');
      if (q && WALLET_TAB_ALLOW[q]) selectWalletTab(q);
    } catch (err) { /* ignore */ }
    var hash = String(global.location.hash || '').replace('#', '');
    if (hash === 'vault' || hash === 'mn2-vault') selectWalletTab('vault');
  }

  function renderNftWallet(data) {
    var root = document.getElementById('profile-mn2-nft-wallet');
    var emblemEl = document.getElementById('profile-mn2-nft-emblems');
    var strip = document.getElementById('profile-nft-emblems-strip');
    if (!data || !data.success) {
      if (root) root.textContent = 'NFT wallet unavailable.';
      return;
    }
    var editions = data.editions || [];
    if (root) {
      if (!editions.length) {
        root.innerHTML = 'No editions yet. <a href="/market" style="color:#c08cff;">Buy on market</a>.';
      } else {
        root.innerHTML = editions.map(function (e) {
          return '<div style="padding:6px 0;border-bottom:1px solid rgba(255,255,255,0.06);">' +
            '<strong>' + e.edition_id + '</strong> · ' + (e.emblem_icon || '💎') +
            ' <button type="button" class="btn-primary" style="padding:4px 8px;margin-left:8px;" data-equip-nft="' + e.edition_id + '">Use avatar</button></div>';
        }).join('');
        root.querySelectorAll('[data-equip-nft]').forEach(function (btn) {
          btn.addEventListener('click', function () {
            var eid = btn.getAttribute('data-equip-nft');
            fetchJson(base() + '/api/nft/equip-avatar', {
              method: 'POST',
              body: { user_id: uid(), edition_id: eid },
            }).then(function (res) {
              if (res.data && res.data.success) {
                if (typeof toast !== 'undefined') toast.success('Avatar updated from ' + eid);
                if (res.data.avatar_url && global.profileManager && global.backendConnector) {
                  var newPrefs = Object.assign({}, global.profileManager.currentPreferences || {}, {
                    avatar_url: res.data.avatar_url,
                  });
                  global.backendConnector.updateUserProfile({ preferences: newPrefs }).then(function () {
                    global.profileManager.loadProfile();
                  });
                } else if (global.profileManager) {
                  global.profileManager.initAvatarTab();
                }
              }
            });
          });
        });
      }
    }
    fetchJson(base() + '/api/nft/emblems?user_id=' + encodeURIComponent(uid())).then(function (res) {
      var emblems = (res.data && res.data.emblems) || [];
      var html = emblems.length
        ? 'Emblems: ' + emblems.map(function (e) { return (e.icon || '💎') + ' ' + e.name; }).join(' · ')
        : '';
      if (emblemEl) emblemEl.textContent = html;
      if (strip) strip.innerHTML = html ? ('💎 NFT emblems — ' + html) : '';
    });
  }

  function fmtCoin(n, d) {
    var x = Number(n || 0);
    if (!isFinite(x)) return '—';
    if (x === 0) return '0';
    if (x > 0 && x < 0.0001) return x.toExponential(3);
    return x.toLocaleString(undefined, { maximumFractionDigits: d == null ? 6 : d });
  }

  function renderCoinGrid(el, wallet, opts) {
    if (!el) return;
    opts = opts || {};
    if (!wallet || !wallet.success) {
      el.innerHTML = '<p style="opacity:0.75;margin:0;">Exchange wallets unavailable.</p>';
      return;
    }
    var rows = wallet.wallets || [];
    if (!rows.length) {
      var assets = wallet.assets || {};
      rows = Object.keys(assets).sort().map(function (sym) {
        return { symbol: sym, name: sym, balance: assets[sym], usd_value: 0 };
      });
      if (wallet.mn2_balance != null) {
        rows.unshift({ symbol: 'MN2', name: 'MasterNoder2', balance: wallet.mn2_balance, usd_value: 0 });
      }
    }
    if (opts.nonzeroOnly) {
      rows = rows.filter(function (r) { return Number(r.balance || 0) > 0; });
    }
    if (!rows.length) {
      el.innerHTML = '<p style="opacity:0.75;margin:0;">No coin balances yet.</p>';
      return;
    }
    var limit = opts.limit || rows.length;
    var shown = rows.slice(0, limit);
    el.innerHTML = shown.map(function (r) {
      var bal = Number(r.balance || 0);
      var usd = Number(r.usd_value || 0);
      var cls = bal > 0 ? 'profile-coin-chip is-funded' : 'profile-coin-chip';
      return '<div class="' + cls + '" title="' + (r.name || r.symbol) + '">' +
        '<span class="sym">' + (r.symbol || '?') + '</span>' +
        '<strong>' + fmtCoin(bal, bal < 1 ? 6 : 4) + '</strong>' +
        (usd > 0 ? '<span class="usd">$' + fmtCoin(usd, 2) + '</span>' : '<span class="usd">$0</span>') +
        '</div>';
    }).join('') +
      (rows.length > limit
        ? '<p style="grid-column:1/-1;margin:4px 0 0;font-size:0.78rem;opacity:0.75;">+' +
          (rows.length - limit) + ' more on All coins · total ~$' + fmtCoin(wallet.total_usd, 2) + '</p>'
        : '<p style="grid-column:1/-1;margin:4px 0 0;font-size:0.78rem;opacity:0.75;">' +
          (wallet.wallet_count || rows.length) + ' wallets · ~$' + fmtCoin(wallet.total_usd, 2) + '</p>');
  }

  function renderAgentWallets(el, data) {
    if (!el) return;
    if (!data || !data.success || !(data.agents || []).length) {
      el.innerHTML = '<p style="opacity:0.75;margin:0;">No exchange agents configured.</p>';
      return;
    }
    el.innerHTML = data.agents.map(function (a) {
      var w = a.wallet || {};
      var rows = w.wallets || [];
      var funded = rows.filter(function (r) { return Number(r.balance || 0) > 0; });
      var chips = (funded.length ? funded : rows.slice(0, 8)).map(function (r) {
        return '<span class="profile-agent-bal">' + r.symbol + ' ' + fmtCoin(r.balance, 4) + '</span>';
      }).join(' ');
      return '<div class="profile-agent-wallet-card">' +
        '<div class="profile-agent-wallet-head"><strong>' + (a.name || a.id) + '</strong>' +
        '<span>' + ((a.assets || []).join(', ') || 'all coins') + '</span></div>' +
        '<div class="profile-agent-wallet-bals">' + (chips || 'All coin slots ready (0)') + '</div>' +
        '<div class="profile-agent-wallet-meta">MN2 ' + fmtCoin(w.mn2_balance, 4) +
        ' · ~$' + fmtCoin(w.total_usd, 2) + ' · ' + (w.wallet_count || 0) + ' wallets</div></div>';
    }).join('');
  }

  function fillProfileMwAssets(wallet) {
    var sel = document.getElementById('profile-mw-asset');
    if (!sel) return;
    var rows = (wallet && wallet.wallets) || [];
    if (!rows.length) return;
    var cur = sel.value;
    sel.innerHTML = rows.map(function (r) {
      return '<option value="' + r.symbol + '">' + r.symbol + '</option>';
    }).join('');
    if (cur) sel.value = cur;
  }

  function loadExchangeWallets() {
    var user = encodeURIComponent(uid());
    fetchJson(base() + '/api/exchange/wallet?user_id=' + user).then(function (res) {
      var wallet = res.data || res;
      renderCoinGrid(document.getElementById('profile-exchange-wallet-preview'), wallet, { nonzeroOnly: false, limit: 8 });
      renderCoinGrid(document.getElementById('profile-exchange-wallet-all'), wallet, { nonzeroOnly: false });
      fillProfileMwAssets(wallet);
    });
    fetchJson(base() + '/api/exchange/agents').then(function (res) {
      renderAgentWallets(document.getElementById('profile-exchange-agent-wallets'), res.data || res);
    });
    fetchJson(base() + '/api/exchange/multi-wallet/daemon').then(function (res) {
      var el = document.getElementById('profile-mw-daemon-status');
      var d = res.data || res;
      if (!el) return;
      if (!d || !d.success) {
        el.textContent = 'Multi-daemon status unavailable.';
        return;
      }
      el.textContent = 'One multi-daemon for all coins · ticks=' + (d.tick_count || 0) +
        (d.last_tick_at ? ' · last ' + String(d.last_tick_at).slice(0, 19) : '') +
        ' · script ' + (d.daemon_script || 'exchange_multi_wallet_daemon.py');
    });
    var depBtn = document.getElementById('profile-mw-deposit-btn');
    if (depBtn && !depBtn._mwWired) {
      depBtn._mwWired = true;
      depBtn.addEventListener('click', function () {
        var asset = (document.getElementById('profile-mw-asset') || {}).value || 'USDT';
        var amount = (document.getElementById('profile-mw-amount') || {}).value;
        var info = document.getElementById('profile-mw-deposit-info');
        var path = base() + '/api/exchange/deposit?asset=' + encodeURIComponent(asset) +
          '&user_id=' + encodeURIComponent(uid()) +
          (amount ? '&amount=' + encodeURIComponent(amount) : '');
        fetchJson(path).then(function (res) {
          var d = res.data || res;
          if (!info) return;
          if (!d || !d.success) {
            info.textContent = (d && (d.message || d.error)) || 'Could not load deposit address.';
            return;
          }
          info.innerHTML = '<strong>' + d.asset + '</strong> (' + (d.network || '') + ')<br><code>' +
            (d.address || '—') + '</code>' +
            (d.tag ? '<br>Memo: <code>' + d.tag + '</code>' : '') +
            '<br><span style="opacity:0.8">' + (d.message || '') + '</span>';
        });
      });
    }
  }

  function selectedVaultProcess() {
    var sel = document.getElementById('mn2-vault-process');
    return sel && sel.value ? sel.value : 'wallet';
  }

  function vaultBytesFromForm(cb) {
    var fileEl = document.getElementById('mn2-vault-file');
    var textEl = document.getElementById('mn2-vault-plaintext');
    var file = fileEl && fileEl.files && fileEl.files[0];
    if (file) {
      cb(null, file.size, file.name, true);
      return;
    }
    var text = textEl ? String(textEl.value || '') : '';
    cb(null, new Blob([text]).size, 'note.txt', false);
  }

  function paintVaultDetails(details) {
    var el = document.getElementById('mn2-vault-details');
    if (!el) return;
    var d = details || {};
    var steps = Array.isArray(d.steps) ? d.steps.join(' → ') : '';
    el.innerHTML =
      '<div><strong>Encrypt details</strong></div>' +
      '<div>Cipher: ' + (d.algorithm || 'AES-256-GCM') +
      ' · key: ' + (d.kdf || 'PBKDF2-SHA256') +
      ' · iterations: ' + (d.kdf_iterations || 200000) +
      ' · seal: ' + (d.integrity || 'SHA-256') + '</div>' +
      '<div>Fee: ' + Number(d.fee_mn2_per_mb || 0.001).toFixed(3) +
      ' MN2 per started MB · open fee ' + Number(d.decrypt_fee_mn2 || 0).toFixed(0) +
      ' · passphrase stored: no · secrets redacted: yes</div>' +
      '<div>' + (d.pow_note || 'SHA256CSM is the MasterNoder2 chain hash. The vault uses AES-256-GCM and a SHA-256 seal.') + '</div>' +
      (steps ? '<div>Steps: ' + steps + '</div>' : '');
  }

  function paintVaultQuote(d) {
    var quoteEl = document.getElementById('mn2-vault-quote');
    var previewEl = document.getElementById('mn2-vault-preview');
    if (!d || !d.success) {
      if (quoteEl) quoteEl.textContent = (d && d.error) || 'Fee quote unavailable.';
      return;
    }
    if (d.details) paintVaultDetails(d.details);
    if (previewEl) {
      var keys = Array.isArray(d.keys) && d.keys.length ? ' · fields: ' + d.keys.join(', ') : '';
      var captured = d.captured_at ? ' · snapshot ' + String(d.captured_at).replace('T', ' ').slice(0, 19) : '';
      previewEl.textContent =
        (d.label || selectedVaultProcess()) +
        ' · ' +
        (d.summary || d.preview || 'The site snapshots this process and encrypts the raw data.') +
        keys +
        captured +
        (d.redaction ? ' · ' + d.redaction : '');
    }
    if (quoteEl) {
      quoteEl.textContent =
        (d.bytes || 0) +
        ' bytes · ' +
        (d.billed_mb || 0) +
        ' MB billed · fee ' +
        Number(d.fee_mn2 || 0).toFixed(8) +
        ' MN2 (' +
        Number(d.fee_mn2_per_mb || 0).toFixed(8) +
        ' / MB) · ' +
        (d.algorithm || 'AES-256-GCM') +
        ' · seal ' +
        (d.integrity || 'SHA-256') +
        '. Open is free.';
    }
  }

  function refreshVaultQuote() {
    var processId = selectedVaultProcess();
    var customBox = document.getElementById('mn2-vault-custom');
    if (customBox) customBox.style.display = processId === 'custom' ? 'block' : 'none';
    if (processId === 'local_process') {
      paintVaultQuote({
        success: true,
        label: 'Local computer process',
        summary: 'Analyze the process in the Qt wallet Process tab, then pay on this website to encrypt the snapshot.',
        bytes: 0,
        billed_mb: 0,
        fee_mn2: 0,
        fee_mn2_per_mb: 0.001,
        algorithm: 'AES-256-GCM',
        integrity: 'SHA-256',
      });
      var payCard = document.getElementById('local-pay');
      if (payCard && payCard.scrollIntoView) payCard.scrollIntoView();
      return;
    }
    if (processId !== 'custom') {
      var user = uid();
      if (!user) {
        paintVaultQuote({ success: false, error: 'Sign in to preview this process.' });
        return;
      }
      fetchJson(
        base() +
          '/api/mn2/vault/preview?process=' +
          encodeURIComponent(processId) +
          '&user_id=' +
          encodeURIComponent(user),
        { timeout: 60000 }
      ).then(function (res) {
        paintVaultQuote(res.data);
      });
      return;
    }
    vaultBytesFromForm(function (_err, size) {
      fetchJson(base() + '/api/mn2/vault/quote?bytes=' + encodeURIComponent(size), { timeout: 60000 }).then(function (res) {
        var d = res.data || {};
        d.label = 'Custom data';
        d.summary = 'A note or file you attach yourself.';
        paintVaultQuote(d);
      });
    });
  }

  function loadVaultProcesses() {
    var sel = document.getElementById('mn2-vault-process');
    if (!sel) return;
    fetchJson(base() + '/api/mn2/vault/processes', { timeout: 60000 }).then(function (res) {
      var rows = (res.data && res.data.processes) || [];
      paintVaultDetails((res.data && res.data.details) || {});
      if (!rows.length && !sel._vaultProcessRetry) {
        sel._vaultProcessRetry = true;
        loadVaultProcesses();
        return;
      }
      if (!rows.length) {
        sel.innerHTML = '<option value="wallet">MN2 wallet</option><option value="custom">Custom data</option>';
      } else {
        sel.innerHTML = rows
          .map(function (row) {
            return '<option value="' + row.id + '">' + row.label + '</option>';
          })
          .join('');
      }
      if (!sel._vaultProcessWired) {
        sel._vaultProcessWired = true;
        sel.addEventListener('change', refreshVaultQuote);
      }
      refreshVaultQuote();
    });
  }

  function renderVaultItems(data) {
    var host = document.getElementById('mn2-vault-items');
    if (!host) return;
    var items = data && data.success && data.items ? data.items : [];
    if (!items.length) {
      host.textContent = 'No seals yet.';
      return;
    }
    host.innerHTML = items
      .map(function (item) {
        return (
          '<div style="padding:6px 0;border-bottom:1px solid rgba(255,255,255,0.06);">' +
          '<strong>' +
          (item.process_id || item.filename || 'note.txt') +
          '</strong> · ' +
          (item.bytes || 0) +
          ' bytes · ' +
          Number(item.fee_mn2 || 0).toFixed(8) +
          ' MN2 · seal ' +
          String(item.sha256 || '').slice(0, 12) +
          ' · ' +
          String(item.created_at || '').replace('T', ' ').slice(0, 19) +
          ' <button type="button" data-vault-open="' +
          item.id +
          '" style="margin-left:8px;padding:3px 8px;border-radius:6px;border:1px solid #00ff88;background:rgba(0,255,136,0.12);color:#00ff88;cursor:pointer;">Open</button></div>'
        );
      })
      .join('');
    host.querySelectorAll('[data-vault-open]').forEach(function (btn) {
      btn.addEventListener('click', function () {
        openVaultItem(btn.getAttribute('data-vault-open'));
      });
    });
  }

  function loadVaultItems() {
    var user = uid();
    if (!user || !document.getElementById('mn2-vault-items')) return;
    fetchJson(base() + '/api/mn2/vault/items?user_id=' + encodeURIComponent(user), { timeout: 60000 }).then(function (res) {
      renderVaultItems(res.data);
    });
  }

  function setVaultMsg(text, ok) {
    var el = document.getElementById('mn2-vault-msg');
    if (!el) return;
    el.style.color = ok ? '#00ff88' : '#ffaa44';
    el.textContent = text || '';
  }

  function readVaultFile(file) {
    return new Promise(function (resolve, reject) {
      var reader = new FileReader();
      reader.onload = function () {
        var buf = reader.result;
        var bytes = new Uint8Array(buf);
        var bin = '';
        for (var i = 0; i < bytes.length; i += 1) bin += String.fromCharCode(bytes[i]);
        resolve(btoa(bin));
      };
      reader.onerror = function () {
        reject(new Error('Could not read file'));
      };
      reader.readAsArrayBuffer(file);
    });
  }

  function openVaultItem(itemId) {
    var passEl = document.getElementById('mn2-vault-passphrase');
    var opened = document.getElementById('mn2-vault-opened');
    fetchJson(base() + '/api/mn2/vault/decrypt', {
      method: 'POST',
      timeout: 60000,
      body: { user_id: uid(), passphrase: passEl ? passEl.value : '', item_id: itemId },
    }).then(function (res) {
      var d = res.data || {};
      if (!d.success) {
        setVaultMsg(d.error || 'Could not open seal', false);
        return;
      }
      setVaultMsg('Opened ' + (d.filename || 'package') + ' · ' + (d.bytes || 0) + ' bytes', true);
      if (opened) opened.textContent = d.plaintext != null ? d.plaintext : '(binary file, ' + (d.bytes || 0) + ' bytes)';
    });
  }

  var lastVaultFileB64 = '';
  var lastLocalFileB64 = '';

  function bytesToB64(bytes) {
    var bin = '';
    for (var i = 0; i < bytes.length; i += 1) bin += String.fromCharCode(bytes[i]);
    return btoa(bin);
  }

  function downloadBytes(b64, filename) {
    var bin = atob(b64);
    var bytes = new Uint8Array(bin.length);
    for (var i = 0; i < bin.length; i += 1) bytes[i] = bin.charCodeAt(i);
    var blob = new Blob([bytes], { type: 'application/octet-stream' });
    var link = document.createElement('a');
    link.href = URL.createObjectURL(blob);
    link.download = filename || 'mn2-vault-package.mn2vault';
    link.click();
    URL.revokeObjectURL(link.href);
  }

  function readFileBytes(file) {
    return new Promise(function (resolve, reject) {
      var reader = new FileReader();
      reader.onload = function () {
        resolve(new Uint8Array(reader.result));
      };
      reader.onerror = function () {
        reject(new Error('Could not read file'));
      };
      reader.readAsArrayBuffer(file);
    });
  }

  function wireVault() {
    var textEl = document.getElementById('mn2-vault-plaintext');
    var fileEl = document.getElementById('mn2-vault-file');
    var encBtn = document.getElementById('mn2-vault-encrypt');
    var decBtn = document.getElementById('mn2-vault-decrypt');
    var copyBtn = document.getElementById('mn2-vault-copy');
    var downloadBtn = document.getElementById('mn2-vault-download');
    if (textEl && !textEl._vaultWired) {
      textEl._vaultWired = true;
      textEl.addEventListener('input', refreshVaultQuote);
    }
    if (fileEl && !fileEl._vaultWired) {
      fileEl._vaultWired = true;
      fileEl.addEventListener('change', refreshVaultQuote);
    }
    if (copyBtn && !copyBtn._vaultWired) {
      copyBtn._vaultWired = true;
      copyBtn.addEventListener('click', function () {
        var pkg = document.getElementById('mn2-vault-package');
        if (!pkg || !pkg.value) return;
        navigator.clipboard.writeText(pkg.value).then(function () {
          if (typeof toast !== 'undefined') toast.success('Package copied');
        });
      });
    }
    if (downloadBtn && !downloadBtn._vaultWired) {
      downloadBtn._vaultWired = true;
      downloadBtn.addEventListener('click', function () {
        var pkg = document.getElementById('mn2-vault-package');
        if (lastVaultFileB64) {
          downloadBytes(lastVaultFileB64, 'mn2-vault-package.mn2vault');
          setVaultMsg('Downloaded mn2-vault-package.mn2vault', true);
          return;
        }
        if (!pkg || !pkg.value) {
          setVaultMsg('Encrypt or open a sealed package first', false);
          return;
        }
        var blob = new Blob([pkg.value], { type: 'application/json' });
        var link = document.createElement('a');
        link.href = URL.createObjectURL(blob);
        link.download = 'mn2-vault-package.json';
        link.click();
        URL.revokeObjectURL(link.href);
        setVaultMsg('JSON package downloaded', true);
      });
    }
    if (encBtn && !encBtn._vaultWired) {
      encBtn._vaultWired = true;
      encBtn.addEventListener('click', function () {
        var user = uid();
        var passEl = document.getElementById('mn2-vault-passphrase');
        var pkgEl = document.getElementById('mn2-vault-package');
        if (!user) {
          setVaultMsg('Sign in to use the wallet vault', false);
          return;
        }
        var passphrase = passEl ? passEl.value : '';
        var confirmEl = document.getElementById('mn2-vault-passphrase-confirm');
        if (confirmEl && confirmEl.value !== passphrase) {
          setVaultMsg('Passphrase confirmation does not match', false);
          return;
        }
        var processId = selectedVaultProcess();
        var file = fileEl && fileEl.files && fileEl.files[0];
        encBtn.disabled = true;
        var payloadPromise;
        if (processId === 'local_process') {
          setVaultMsg('Analyze the process in the Qt wallet, then pay on the website vault.', false);
          encBtn.disabled = false;
          return;
        }
        if (processId !== 'custom') {
          payloadPromise = Promise.resolve({ process_id: processId });
        } else if (file) {
          payloadPromise = readVaultFile(file).then(function (b64) {
            return { process_id: 'custom', payload_b64: b64, filename: file.name };
          });
        } else {
          payloadPromise = Promise.resolve({
            process_id: 'custom',
            plaintext: textEl ? textEl.value : '',
            filename: 'note.txt',
          });
        }
        payloadPromise
          .then(function (payload) {
            payload.user_id = user;
            payload.passphrase = passphrase;
            return fetchJson(base() + '/api/mn2/vault/encrypt', {
              method: 'POST',
              timeout: 60000,
              body: payload,
            });
          })
          .then(function (res) {
            var d = (res && res.data) || {};
            if (!d.success) {
              setVaultMsg(d.error || 'Encrypt failed', false);
              return;
            }
            if (pkgEl) pkgEl.value = JSON.stringify(d.package || {}, null, 2);
            lastVaultFileB64 = d.package_file_b64 || '';
            setVaultMsg(
              'Sealed ' +
                (d.process_id || selectedVaultProcess()) +
                ' · ' +
                (d.bytes || 0) +
                ' bytes · billed ' +
                (d.billed_mb || 0) +
                ' MB · fee ' +
                Number(d.fee_mn2 || 0).toFixed(8) +
                ' MN2. Download the .mn2vault file.',
              true
            );
            load();
            loadVaultItems();
          })
          .catch(function () {
            setVaultMsg('Could not read file', false);
          })
          .finally(function () {
            encBtn.disabled = false;
          });
      });
    }
    if (decBtn && !decBtn._vaultWired) {
      decBtn._vaultWired = true;
      decBtn.addEventListener('click', function () {
        var passEl = document.getElementById('mn2-vault-passphrase');
        var pkgEl = document.getElementById('mn2-vault-package');
        var openFileEl = document.getElementById('mn2-vault-open-file');
        var opened = document.getElementById('mn2-vault-opened');
        var openFile = openFileEl && openFileEl.files && openFileEl.files[0];
        var sendOpen = function (body) {
          fetchJson(base() + '/api/mn2/vault/decrypt', {
            method: 'POST',
            timeout: 60000,
            body: body,
          }).then(function (res) {
            var d = res.data || {};
            if (!d.success) {
              setVaultMsg(d.error || 'Could not open package', false);
              return;
            }
            setVaultMsg('Opened package · ' + (d.bytes || 0) + ' bytes · fee 0 MN2', true);
            if (opened) opened.textContent = d.plaintext != null ? d.plaintext : '(binary file, ' + (d.bytes || 0) + ' bytes)';
          });
        };
        if (openFile) {
          readFileBytes(openFile).then(function (bytes) {
            var body = { user_id: uid(), passphrase: passEl ? passEl.value : '' };
            if (bytes.length >= 4 && bytes[0] === 77 && bytes[1] === 78 && bytes[2] === 50 && bytes[3] === 86) {
              body.package_file_b64 = bytesToB64(bytes);
              lastVaultFileB64 = body.package_file_b64;
            } else {
              var text = '';
              for (var i = 0; i < bytes.length; i += 1) text += String.fromCharCode(bytes[i]);
              try {
                body.package = JSON.parse(text);
              } catch (e) {
                setVaultMsg('Choose a .mn2vault file or a JSON package', false);
                return;
              }
            }
            sendOpen(body);
          }).catch(function () {
            setVaultMsg('Could not read vault file', false);
          });
          return;
        }
        var parsed;
        try {
          parsed = JSON.parse((pkgEl && pkgEl.value) || '');
        } catch (e) {
          setVaultMsg('Choose a .mn2vault file or paste a sealed JSON package', false);
          return;
        }
        sendOpen({ user_id: uid(), passphrase: passEl ? passEl.value : '', package: parsed });
      });
    }
    loadVaultProcesses();
  }

  function load() {
    var user = uid();
    var chartEl = document.getElementById('profile-mn2-5d-chart');
    var balanceEl = document.getElementById('profile-mn2-balance');
    var txList = document.getElementById('profile-mn2-transactions');
    var showcase = document.getElementById('profile-mn2-showcase-balance');
    if (!user) {
      if (balanceEl) balanceEl.textContent = '—';
      if (showcase) showcase.textContent = 'Sign in to load wallet';
      if (txList) txList.innerHTML = '<p style="margin:0;opacity:0.7;">Sign in to see transactions.</p>';
      return;
    }
    var q = encodeURIComponent(user);
    if (balanceEl && (balanceEl.textContent === '--' || balanceEl.textContent === '—')) balanceEl.textContent = '…';
    if (showcase && (showcase.textContent === '—' || !showcase.textContent)) showcase.textContent = 'Loading…';
    if (chartEl && chartEl.textContent.indexOf('Loading') >= 0) {
      chartEl.innerHTML = '<span style="opacity:0.6;font-size:0.85rem;">Loading activity…</span>';
    }
    if (txList && txList.textContent.indexOf('Loading') >= 0) {
      txList.innerHTML = '<p style="margin:0;opacity:0.7;">Loading…</p>';
    }

    wireControls();
    wireFiatToggle();
    initWalletSubTabs();
    wireVault();
    loadVaultItems();

    var fastPromise = (global.Mn2SiteBridge && global.Mn2SiteBridge.loadFastBalance)
      ? global.Mn2SiteBridge.loadFastBalance().then(function (d) { return { data: d }; })
      : fetchJson(base() + '/api/mn2/balance/fast?user_id=' + q, { timeout: 6000 });
    fastPromise.then(function (res) {
      renderBalance(res.data);
    });
    fetchJson(base() + '/api/mn2/balance?enrich=1&user_id=' + q, { timeout: 10000 }).then(function (res) {
      if (res && res.data && res.data.success) renderBalance(res.data);
    });
    if (!global.__profileWalletSub) {
      global.__profileWalletSub = true;
      var seenVersion = null;
      var subscribeWallet = function (n) {
        if (!global.MnWallet) { if ((n || 0) < 10) setTimeout(function () { subscribeWallet((n || 0) + 1); }, 500); return; }
        global.MnWallet.subscribe(function (s) {
          if (!s || !s.success) return;
          if (seenVersion === null) { seenVersion = s.version; return; }
          if (s.version === seenVersion) return;
          seenVersion = s.version;
          fetchJson(base() + '/api/mn2/balance?enrich=1&user_id=' + encodeURIComponent(uid()), { timeout: 10000 }).then(function (res) {
            if (res && res.data && res.data.success) renderBalance(res.data);
          });
        });
      };
      subscribeWallet(0);
    }
  var startDetail = function () {
      fetchJson(base() + '/api/mn2/wallet-frame?user_id=' + q, { timeout: 12000 }).then(function (res) {
        renderDeposit(res.data);
      });
      fetchJson(base() + '/api/mn2/transactions?user_id=' + q + '&limit=20', { timeout: 8000 }).then(function (res) {
        renderTransactions(res.data);
      });
      fetchJson(base() + '/api/mn2/wallet-activity?user_id=' + q + '&days=5', { timeout: 8000 }).then(function (res) {
        renderActivity(res.data);
      });
      fetchJson(base() + '/api/nft/wallet?user_id=' + q, { timeout: 8000 }).then(function (res) {
        renderNftWallet(res.data);
      });
      requestDepositAddress();
      setTimeout(function () { loadExchangeWallets(); }, 250);
    };
    if (typeof global.requestAnimationFrame === 'function') {
      global.requestAnimationFrame(function () { setTimeout(startDetail, 0); });
    } else {
      setTimeout(startDetail, 0);
    }
  }

  function setLocalMsg(text, ok) {
    var el = document.getElementById('mn2-local-msg');
    if (!el) return;
    el.style.color = ok ? '#00ff88' : '#ffaa44';
    el.textContent = text || '';
  }

  function localSnapshotText(cb) {
    var fileEl = document.getElementById('mn2-local-file');
    var textEl = document.getElementById('mn2-local-snapshot');
    var file = fileEl && fileEl.files && fileEl.files[0];
    if (file) {
      var reader = new FileReader();
      reader.onload = function () {
        cb(null, String(reader.result || ''));
      };
      reader.onerror = function () {
        cb(new Error('Could not read snapshot file'));
      };
      reader.readAsText(file);
      return;
    }
    cb(null, textEl ? String(textEl.value || '') : '');
  }

  function pendingSnapshotId() {
    try {
      var params = new URLSearchParams(global.location.search || '');
      return String(params.get('pending') || '').trim();
    } catch (e) {
      return '';
    }
  }

  function renderLocalPreview(preview) {
    var el = document.getElementById('mn2-local-preview');
    if (!el) return;
    if (!preview) {
      el.textContent = 'Paste a snapshot to preview PID, name, and path before paying.';
      return;
    }
    var bits = [
      'PID ' + (preview.pid || '—'),
      preview.name || 'unnamed process',
    ];
    if (preview.path) bits.push(preview.path);
    if (preview.owner) bits.push('owner ' + preview.owner);
    if (preview.started_at) bits.push('started ' + preview.started_at);
    if (preview.exe_sha256) bits.push('exe ' + String(preview.exe_sha256).slice(0, 12));
    el.textContent = bits.join(' · ');
  }

  function loadIsoReport() {
    var el = document.getElementById('mn2-vault-iso');
    if (!el) return;
    fetchJson(base() + '/api/mn2/vault/iso-report', { timeout: 60000 }).then(function (res) {
      var d = (res && res.data) || {};
      if (!d.success && !d.iso) {
        el.textContent = d.error || 'ISO report unavailable.';
        return;
      }
      var quote = d.quote_4096 || {};
      var seal = d.seal_open || d.seal_open_4k || {};
      el.textContent =
        ((d.iso && d.iso.quality_model) || 'ISO/IEC 25010') +
        ' time behaviour · quote p95 ' +
        Number(quote.p95_s || 0).toFixed(4) +
        ' s · seal/open p95 ' +
        Number(seal.p95_s || 0).toFixed(4) +
        ' s · KDF ' +
        (d.kdf_iterations || '—') +
        ' · recorded ' +
        (d.recorded_at || 'now');
    });
  }

  function loadPendingSnapshot() {
    var pending = pendingSnapshotId();
    var textEl = document.getElementById('mn2-local-snapshot');
    if (!pending || !textEl) return;
    fetchJson(base() + '/api/mn2/vault/pending?id=' + encodeURIComponent(pending), { timeout: 60000 }).then(function (res) {
      var d = (res && res.data) || {};
      if (!d.success) {
        setLocalMsg(d.error || 'Pending snapshot not found', false);
        return;
      }
      textEl.value = d.snapshot || '';
      setLocalMsg('Loaded Qt snapshot ' + pending + ' · pay after you review the preview', true);
      refreshLocalQuote();
    });
  }

  function refreshLocalQuote() {
    var quoteEl = document.getElementById('mn2-local-quote');
    var payBtn = document.getElementById('mn2-local-pay');
    localSnapshotText(function (err, text) {
      if (err) {
        if (quoteEl) quoteEl.textContent = err.message;
        renderLocalPreview(null);
        if (payBtn) payBtn.disabled = true;
        return;
      }
      var raw = String(text || '').trim();
      if (!raw) {
        renderLocalPreview(null);
        if (quoteEl) quoteEl.textContent = 'Fee: 0.001 MN2 per started MB';
        if (payBtn) payBtn.disabled = false;
        return;
      }
      fetchJson(base() + '/api/mn2/vault/preview-snapshot', {
        method: 'POST',
        timeout: 60000,
        body: { plaintext: raw },
      }).then(function (res) {
        var d = (res && res.data) || {};
        if (!d.success) {
          renderLocalPreview(null);
          if (quoteEl) quoteEl.textContent = d.error || 'Snapshot rejected before pay.';
          setLocalMsg(d.error || 'Snapshot rejected before pay.', false);
          if (payBtn) payBtn.disabled = true;
          return;
        }
        renderLocalPreview(d.preview || {});
        setLocalMsg('', true);
        if (quoteEl) {
          quoteEl.textContent =
            (d.bytes || 0) +
            ' bytes · ' +
            (d.billed_mb || 0) +
            ' MB billed · fee ' +
            Number(d.fee_mn2 || 0).toFixed(8) +
            ' MN2 · hash ' +
            String(d.snapshot_sha256 || '').slice(0, 12) +
            (d.signature_status && d.signature_status !== 'unsigned' ? ' · signature ' + d.signature_status : '') +
            '. Pay from the site MN2 balance.';
        }
        if (payBtn) payBtn.disabled = false;
      });
    });
  }

  function wireLocalPay() {
    var textEl = document.getElementById('mn2-local-snapshot');
    var fileEl = document.getElementById('mn2-local-file');
    var payBtn = document.getElementById('mn2-local-pay');
    var downloadBtn = document.getElementById('mn2-local-download');
    if (!payBtn) return;
    if (downloadBtn && !downloadBtn._localWired) {
      downloadBtn._localWired = true;
      downloadBtn.addEventListener('click', function () {
        if (!lastLocalFileB64) {
          setLocalMsg('Pay and encrypt the snapshot first', false);
          return;
        }
        downloadBytes(lastLocalFileB64, 'mn2-vault-package.mn2vault');
        setLocalMsg('Downloaded mn2-vault-package.mn2vault', true);
      });
    }
    if (textEl && !textEl._localWired) {
      textEl._localWired = true;
      textEl.addEventListener('input', refreshLocalQuote);
    }
    if (fileEl && !fileEl._localWired) {
      fileEl._localWired = true;
      fileEl.addEventListener('change', refreshLocalQuote);
    }
    if (!payBtn._localWired) {
      payBtn._localWired = true;
      payBtn.addEventListener('click', function () {
        var user = uid();
        var passEl = document.getElementById('mn2-local-passphrase');
        var confirmEl = document.getElementById('mn2-local-passphrase-confirm');
        var pkgEl = document.getElementById('mn2-local-package');
        if (!user) {
          setLocalMsg('Sign in to pay the vault fee', false);
          return;
        }
        var passphrase = passEl ? passEl.value : '';
        if (confirmEl && confirmEl.value !== passphrase) {
          setLocalMsg('Passphrase confirmation does not match', false);
          return;
        }
        payBtn.disabled = true;
        localSnapshotText(function (err, text) {
          if (err || !String(text || '').trim()) {
            setLocalMsg((err && err.message) || 'Paste or upload the Qt process snapshot', false);
            payBtn.disabled = false;
            return;
          }
          fetchJson(base() + '/api/mn2/vault/preview-snapshot', {
            method: 'POST',
            timeout: 60000,
            body: { plaintext: text },
          }).then(function (previewRes) {
            var preview = (previewRes && previewRes.data) || {};
            if (!preview.success) {
              setLocalMsg(preview.error || 'Snapshot rejected before pay', false);
              payBtn.disabled = false;
              return;
            }
            var pending = pendingSnapshotId();
            return fetchJson(base() + '/api/mn2/vault/encrypt', {
              method: 'POST',
              timeout: 60000,
              body: {
                user_id: user,
                passphrase: passphrase,
                process_id: 'local_process',
                plaintext: text,
                pending_id: pending || undefined,
                filename: 'local-process.json',
              },
            });
          }).then(function (res) {
            if (!res) return;
            var d = (res && res.data) || {};
            if (!d.success) {
              setLocalMsg(d.error || 'Payment or encrypt failed', false);
              return;
            }
            if (pkgEl) pkgEl.value = JSON.stringify(d.package || {}, null, 2);
            lastLocalFileB64 = d.package_file_b64 || '';
            setLocalMsg(
              'Paid ' +
                Number(d.fee_mn2 || 0).toFixed(8) +
                ' MN2 · sealed local process · download the .mn2vault file',
              true
            );
            loadVaultItems();
          }).finally(function () {
            payBtn.disabled = false;
          });
        });
      });
    }
    loadIsoReport();
    loadPendingSnapshot();
    refreshLocalQuote();
    if (String(global.location.hash || '') === '#local-pay' || pendingSnapshotId()) {
      var card = document.getElementById('local-pay');
      if (card && card.scrollIntoView) card.scrollIntoView();
    }
  }

  function wireVaultOnly() {
    wireVault();
    loadVaultItems();
    wireLocalPay();
  }

  global.ProfileMn2Wallet = {
    load: load,
    requestDepositAddress: requestDepositAddress,
    selectWalletTab: selectWalletTab,
    wireVaultOnly: wireVaultOnly,
    wireLocalPay: wireLocalPay,
  };
})(window);
