/**
 * MnWallet - the one shared wallet module. Every balance widget reads /api/wallet/balance through here, so the
 * same user sees the same numbers, in the same format, on every page, and a spend or credit refreshes them all.
 *
 *   MnWallet.get({force})            -> Promise<snapshot>   (deduped, 4 s cache, shared across tabs)
 *   MnWallet.refresh()               -> force a new read and notify subscribers
 *   MnWallet.subscribe(fn)           -> fn(snapshot) on every change; returns unsubscribe
 *   MnWallet.fmt.mn2(n) / .mn2Full(n) / .coins(n)   same strings the server puts in snapshot.display
 *   Elements with data-mn2-wallet="mn2|mn2_full|coins|staked|held|withdrawable" are filled automatically.
 * Any successful non-GET fetch to a spend/credit endpoint triggers a refresh.
 */
(function (global) {
  'use strict';
  if (global.MnWallet) return;
  var TTL_MS = 4000, POLL_MS = 30000, KEY = 'mnwallet:snapshot';
  var last = null, lastAt = 0, inflight = null, subs = [], timer = null;

  function uid() {
    if (global.MnUserId && typeof global.MnUserId.read === 'function') return global.MnUserId.read() || '';
    var raw = '';
    try { raw = global.localStorage.getItem('game_user_id') || global.localStorage.getItem('user_id') || ''; } catch (e) {}
    var l = String(raw).toLowerCase();
    return (!raw || l === 'default_user' || l === 'undefined' || l === 'null' || raw === '[object Promise]') ? '' : String(raw).trim();
  }
  function group(s) { return s.replace(/\B(?=(\d{3})+(?!\d))/g, ','); }
  function fixed(n, d) {
    var v = Number(n); if (!isFinite(v)) v = 0;
    var parts = v.toFixed(d).split('.');
    return group(parts[0]) + (parts[1] ? '.' + parts[1] : '');
  }
  var fmt = {
    mn2: function (n) { return fixed(n, 4); },
    mn2Full: function (n) { return fixed(n, 8); },
    coins: function (n) { return fixed(Math.round(Number(n) || 0), 0); }
  };

  function paint(s) {
    if (!s || !global.document) return;
    var map = { mn2: fmt.mn2(s.mn2_balance), mn2_full: fmt.mn2Full(s.mn2_balance), coins: fmt.coins(s.coins),
      staked: fmt.mn2(s.staked_mn2), held: fmt.mn2(s.held_mn2), withdrawable: fmt.mn2(s.withdrawable_mn2) };
    var els = global.document.querySelectorAll('[data-mn2-wallet]');
    for (var i = 0; i < els.length; i++) {
      var k = els[i].getAttribute('data-mn2-wallet');
      if (map[k] !== undefined) els[i].textContent = map[k];
    }
  }
  function publish(s, fromOtherTab) {
    last = s; lastAt = Date.now(); paint(s);
    subs.slice().forEach(function (fn) { try { fn(s); } catch (e) {} });
    if (!fromOtherTab) { try { global.localStorage.setItem(KEY, JSON.stringify({ t: Date.now(), s: s })); } catch (e) {} }
  }
  function load(enrich) {
    var u = uid();
    var url = '/api/wallet/balance?' + (enrich ? 'enrich=1' : 'lite=1') + (u ? '&user_id=' + encodeURIComponent(u) : '');
    return global.fetch(url, { credentials: 'same-origin', cache: 'no-store' }).then(function (r) { return r.json(); })
      .then(function (s) { if (s && s.success) publish(s); return s; })
      .catch(function () { return { success: false, unavailable: true }; });
  }
  function get(opts) {
    opts = opts || {};
    if (!opts.force && last && Date.now() - lastAt < TTL_MS && (!opts.enrich || !last.lite)) return Promise.resolve(last);
    if (inflight && !opts.force) return inflight;
    inflight = load(!!opts.enrich).then(function (s) { inflight = null; return s; }, function (e) { inflight = null; throw e; });
    return inflight;
  }
  function refresh() { return get({ force: true }); }

  var MUTATING = /\/api\/(shop|casino|exchange|mn2|economy|points|nft|stats|wallet|gift|p2p|market|hosting|staking)\b/;
  if (global.fetch && !global.fetch.__mnWalletHooked) {
    var orig = global.fetch;
    var hooked = function (input, init) {
      var method = String((init && init.method) || (input && input.method) || 'GET').toUpperCase();
      var url = typeof input === 'string' ? input : (input && input.url) || '';
      var p = orig.apply(this, arguments);
      if (method !== 'GET' && method !== 'HEAD' && MUTATING.test(url) && url.indexOf('/api/wallet/balance') < 0) {
        p.then(function (r) { if (r && r.ok) setTimeout(refresh, 400); }, function () {});
      }
      return p;
    };
    hooked.__mnWalletHooked = true;
    global.fetch = hooked;
  }
  if (global.addEventListener) {
    global.addEventListener('storage', function (e) {
      if (e.key !== KEY || !e.newValue) return;
      try { var o = JSON.parse(e.newValue); if (o && o.s) publish(o.s, true); } catch (x) {}
    });
    global.addEventListener('mn2:balance-changed', function () { refresh(); });
  }
  if (global.document) {
    global.document.addEventListener('visibilitychange', function () { if (!global.document.hidden) refresh(); });
  }
  function start() {
    get();
    if (!timer) timer = setInterval(function () { if (last === null && !uid()) return; if (!global.document || !global.document.hidden) refresh(); }, POLL_MS);
  }
  global.MnWallet = { get: get, refresh: refresh, uid: uid, fmt: fmt, paint: paint, start: start,
    last: function () { return last; }, subscribe: function (fn) { subs.push(fn); if (last) fn(last); return function () { subs = subs.filter(function (f) { return f !== fn; }); }; } };
  if (global.document && global.document.readyState !== 'loading') start(); else if (global.document) global.document.addEventListener('DOMContentLoaded', start);
})(window);
