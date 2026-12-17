/**
 * Compact MN2 bar for pages without a full mn2-page-strip.
 * Uses fast ledger read + separate price route; refreshes every 90s.
 */
(function (global) {
    'use strict';

    var REFRESH_MS = 90000;
    var _refreshTimer = null;

    function fmt(n) {
        return global.Mn2SiteBridge ? global.Mn2SiteBridge.fmtMn2(n) : String(n);
    }

    function paintBalance(d) {
        var el = global.document.getElementById('mn2-global-balance');
        if (!el) return;
        if (!d || d.unavailable) {
            el.textContent = '—';
            return;
        }
        if (d.mn2_balance == null && d.balance == null) {
            el.textContent = '—';
            return;
        }
        var bal = global.Mn2SiteBridge && global.Mn2SiteBridge.pickLedgerBalance
            ? global.Mn2SiteBridge.pickLedgerBalance(d)
            : (d.mn2_balance != null ? d.mn2_balance : d.balance);
        el.textContent = fmt(bal);
    }

    function paintPrice(d) {
        var el = global.document.getElementById('mn2-global-rate');
        if (!el) return;
        var p = d && (d.mn2_usd_price != null ? d.mn2_usd_price : (d.price_usd != null ? d.price_usd : d.usd));
        if (p != null) el.textContent = '$' + Number(p).toFixed(4);
        else el.textContent = '';
    }

    function scheduleRefresh(hasBalance) {
        if (_refreshTimer) {
            clearInterval(_refreshTimer);
            _refreshTimer = null;
        }
        if (!hasBalance || !global.Mn2SiteBridge) return;
        _refreshTimer = setInterval(function () {
            global.Mn2SiteBridge.loadFastBalance().then(paintBalance).catch(function () {
                if (window.ErrorManager && window.ErrorManager.logJSError) {
                    window.ErrorManager.logJSError(new Error('caught'), { source: 'mn2-global-bar.js', context: 'refresh' });
                }
            });
        }, REFRESH_MS);
    }

    function inject() {
        if (global.document.querySelector('.mn2-page-strip')) return;
        if (global.document.querySelector('.mn2-hub-wrap')) return;
        if (global.document.getElementById('mn2-global-bar')) return;

        var bar = global.document.createElement('div');
        bar.id = 'mn2-global-bar';
        bar.className = 'mn2-global-bar';
        bar.innerHTML =
            '<span class="mn2-global-label">MN2</span>' +
            '<strong id="mn2-global-balance">—</strong>' +
            '<span id="mn2-global-rate" class="mn2-global-rate"></span>' +
            '<a href="/market">Market</a>' +
            '<a href="/profile?tab=wallet">Wallet</a>';
        bar.style.cssText = 'display:flex;flex-wrap:wrap;align-items:center;gap:10px;margin:8px 16px 0;padding:8px 14px;border-radius:999px;border:1px solid rgba(0,212,255,0.25);background:rgba(0,20,30,0.55);font-size:0.82rem;position:relative;z-index:50;';
        bar.querySelectorAll('a').forEach(function (a) {
            a.style.cssText = 'color:#00d4ff;text-decoration:none;font-weight:700;';
        });
        var nav = global.document.querySelector('.nav-toolbar, .page-nav, nav.page-nav, header');
        if (nav && nav.parentNode) {
            nav.parentNode.insertBefore(bar, nav.nextSibling);
        } else {
            global.document.body.insertBefore(bar, global.document.body.firstChild);
        }

        if (!global.Mn2SiteBridge) return;
        global.Mn2SiteBridge.loadFastBalance().then(function (d) {
            paintBalance(d);
            scheduleRefresh(!!(d && d.mn2_balance != null));
        }).catch(function () {
            if (window.ErrorManager && window.ErrorManager.logJSError) {
                window.ErrorManager.logJSError(new Error('caught'), { source: 'mn2-global-bar.js', context: 'catch' });
            }
        });
        global.document.addEventListener('mn2-balance-updated', function (ev) {
            if (ev && ev.detail) paintBalance(ev.detail);
            else global.Mn2SiteBridge.loadFastBalance().then(paintBalance).catch(function () {});
        });
        global.Mn2SiteBridge.loadPrice().then(paintPrice).catch(function () {
            if (window.ErrorManager && window.ErrorManager.logJSError) {
                window.ErrorManager.logJSError(new Error('caught'), { source: 'mn2-global-bar.js', context: 'catch' });
            }
        });
    }

    function loadScripts(cb) {
        if (global.Mn2SiteBridge) { cb(); return; }
        var s = global.document.createElement('script');
        s.src = '/static/js/mn2-site-bridge.js?v=20261218a';
        s.onload = cb;
        global.document.head.appendChild(s);
    }

    global.document.addEventListener('DOMContentLoaded', function () {
        loadScripts(inject);
    });
})(window);

;(function () {
  if (typeof window === 'undefined' || !window.ErrorManager || typeof window.ErrorManager.logJSError !== 'function') return;
  var source = 'mn2-global-bar.js';
  window.addEventListener('error', function (event) {
    var file = (event && event.filename) || '';
    if (file.indexOf(source) === -1) return;
    window.ErrorManager.logJSError(event.error || new Error(event.message || 'script error'), { source: source, context: 'window_error' });
  });
})();
