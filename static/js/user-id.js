/**
 * Shared user id lookup. Never invents default_user.
 * Legacy ids such as "jon" and "Sander Sahk" are kept.
 * Placeholders (empty, default_user, undefined, null, [object Promise]) are not.
 */
(function (global) {
  'use strict';

  function isUsable(id) {
    if (typeof id !== 'string') return false;
    var value = id.trim();
    if (!value || value === '[object Promise]') return false;
    var lowered = value.toLowerCase();
    return lowered !== 'default_user' && lowered !== 'undefined' && lowered !== 'null';
  }

  var KEYS = ['game_user_id', 'user_id', 'mn_user_id'];
  var LOGOUT_FLAG = 'mn_signed_out_at';
  var _clearingForSync = false;

  // Write the id under every key the site reads, so the keys can never disagree.
  function set(id) {
    if (!isUsable(id)) return false;
    var value = String(id).trim();
    try {
      var previous = '';
      try {
        var rawPrev = global.localStorage.getItem(KEYS[0]);
        if (isUsable(rawPrev)) previous = rawPrev.trim();
      } catch (ePrev) { /* ignore */ }
      for (var i = 0; i < KEYS.length; i++) {
        if (global.localStorage.getItem(KEYS[i]) !== value) global.localStorage.setItem(KEYS[i], value);
      }
      try { global.localStorage.removeItem(LOGOUT_FLAG); } catch (e0) { /* ignore */ }
      // Same-tab listeners (e.g. casino.js) need a signal; storage events only fire cross-tab.
      if (previous !== value && global.dispatchEvent) {
        try {
          global.dispatchEvent(new CustomEvent('mn:login', { detail: { userId: value } }));
        } catch (eLogin) { /* ignore */ }
      }
      return true;
    } catch (e) { return false; }
  }

  function clear(opts) {
    opts = opts || {};
    try {
      for (var i = 0; i < KEYS.length; i++) global.localStorage.removeItem(KEYS[i]);
      try { global.localStorage.removeItem('user_token'); } catch (e2) { /* ignore */ }
      try { global.sessionStorage.removeItem('game_user_id'); } catch (e3) { /* ignore */ }
      if (!opts.fromSync) {
        try { global.localStorage.setItem(LOGOUT_FLAG, String(Date.now())); } catch (e4) { /* ignore */ }
      }
    } catch (e) { /* storage unavailable */ }
    try {
      if (global.dispatchEvent) {
        global.dispatchEvent(new CustomEvent('mn:logout', { detail: { guest: true, fromSync: !!opts.fromSync } }));
      }
    } catch (e5) { /* ignore */ }
  }

  function read() {
    try {
      var found = '';
      var mismatch = false;
      for (var i = 0; i < KEYS.length; i++) {
        var raw = global.localStorage.getItem(KEYS[i]);
        if (isUsable(raw)) {
          if (!found) found = raw.trim();
          else if (raw.trim() !== found) mismatch = true;
        } else if (raw !== null && raw !== undefined) {
          mismatch = true; // placeholder such as "default_user" stored under one key
        }
      }
      if (found) {
        // game_user_id wins, then user_id, then mn_user_id: copy it over the others.
        if (mismatch || KEYS.some(function (k) { return global.localStorage.getItem(k) !== found; })) set(found);
        return found;
      }
    } catch (e) { if (window.ErrorManager && window.ErrorManager.logJSError) { window.ErrorManager.logJSError(e instanceof Error ? e : new Error(String(e)), { source: 'user-id.js', context: 'catch' }); }}
    return '';
  }

  function encode(id) {
    return encodeURIComponent(id == null ? '' : String(id));
  }

  async function resolve() {
    try {
      if (global.backendConnector && typeof global.backendConnector.getUserId === 'function') {
        var fromConnector = await global.backendConnector.getUserId();
        if (isUsable(fromConnector)) return String(fromConnector).trim();
      }
      if (global.userIdentification && typeof global.userIdentification.getUserId === 'function') {
        var fromIdentify = await global.userIdentification.getUserId();
        if (isUsable(fromIdentify)) return String(fromIdentify).trim();
      }
    } catch (e) { if (window.ErrorManager && window.ErrorManager.logJSError) { window.ErrorManager.logJSError(e instanceof Error ? e : new Error(String(e)), { source: 'user-id.js', context: 'catch' }); }}
    return read() || null;
  }

  // Cross-tab: another tab logged out — drop local identity without re-broadcast loop.
  try {
    if (global.addEventListener) {
      global.addEventListener('storage', function (ev) {
        if (!ev || ev.key !== LOGOUT_FLAG || !ev.newValue || _clearingForSync) return;
        _clearingForSync = true;
        try {
          clear({ fromSync: true });
        } finally {
          _clearingForSync = false;
        }
      });
    }
  } catch (e6) { /* ignore */ }

  global.MnUserId = { isUsable: isUsable, read: read, set: set, clear: clear, encode: encode, resolve: resolve };
})(typeof window !== 'undefined' ? window : globalThis);
