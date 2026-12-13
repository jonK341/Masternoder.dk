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

  // Write the id under every key the site reads, so the keys can never disagree.
  function set(id) {
    if (!isUsable(id)) return false;
    var value = String(id).trim();
    try {
      for (var i = 0; i < KEYS.length; i++) {
        if (global.localStorage.getItem(KEYS[i]) !== value) global.localStorage.setItem(KEYS[i], value);
      }
      return true;
    } catch (e) { return false; }
  }

  function clear() {
    try {
      for (var i = 0; i < KEYS.length; i++) global.localStorage.removeItem(KEYS[i]);
    } catch (e) { /* storage unavailable */ }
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

  global.MnUserId = { isUsable: isUsable, read: read, set: set, clear: clear, encode: encode, resolve: resolve };
})(typeof window !== 'undefined' ? window : globalThis);
