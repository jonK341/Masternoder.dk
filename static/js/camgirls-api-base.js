/**
 * Camgirls API/static/page base — masternoder.dk/camgirls vs camgirls.masternoder.dk/app/
 */
(function (global) {
  'use strict';

  function hostname() {
    return global.location && global.location.hostname ? global.location.hostname : '';
  }

  function isAppMount() {
    var p = global.location && global.location.pathname ? global.location.pathname : '';
    if (p === '/app' || p.indexOf('/app/') === 0) {
      return true;
    }
    return hostname() === 'camgirls.masternoder.dk';
  }

  function cgApi(path) {
    var suffix = path.charAt(0) === '/' ? path : '/' + path;
    if (suffix.indexOf('/api/camgirls') === 0) {
      suffix = suffix.slice('/api/camgirls'.length) || '/';
    }
    if (isAppMount()) {
      return '/app/api' + suffix;
    }
    return '/api/camgirls' + suffix;
  }

  function cgStatic(path) {
    var rel = path.charAt(0) === '/' ? path.slice(1) : path;
    if (rel.indexOf('static/') === 0) {
      rel = rel.slice(7);
    }
    if (isAppMount()) {
      return '/app/static/' + rel;
    }
    return '/static/' + rel;
  }

  function cgPageBase() {
    return isAppMount() ? '/app/' : '/camgirls/';
  }

  function cgPerformerPath(performerId) {
    var id = (performerId || '').replace(/^\//, '');
    return cgPageBase() + 'p/' + encodeURIComponent(id) + '/';
  }

  function cgShopUrl(query) {
    var q = query || '';
    if (q.charAt(0) !== '?' && q) {
      q = '?' + q;
    }
    return isAppMount() ? '/app/shop/' + q : '/shop/' + q;
  }

  /**
   * JSON request that never rejects: resolves {ok, status, data}. Same-origin cookies are sent
   * (the signed-in session decides who is charged) and a stuck request is aborted after
   * timeoutMs instead of hanging the page.
   */
  function cgFetchJson(path, opts) {
    opts = opts || {};
    var ctl = typeof AbortController !== 'undefined' ? new AbortController() : null;
    var timer = setTimeout(function () {
      if (ctl) ctl.abort();
    }, opts.timeoutMs || 30000);
    var init = { method: opts.method || 'GET', credentials: 'same-origin', headers: {} };
    if (ctl) init.signal = ctl.signal;
    if (opts.body !== undefined) {
      init.headers['Content-Type'] = 'application/json';
      init.body = JSON.stringify(opts.body);
    }
    return fetch(cgApi(path), init)
      .then(function (r) {
        clearTimeout(timer);
        return r
          .json()
          .catch(function () {
            return {};
          })
          .then(function (d) {
            return { ok: r.ok, status: r.status, data: d || {} };
          });
      })
      .catch(function () {
        clearTimeout(timer);
        return { ok: false, status: 0, data: { success: false, error: 'network_error', code: 'network_error' } };
      });
  }

  /** Plain-language text for an API answer (instead of raw codes like insufficient_mn2). */
  function cgExplain(res, fallback) {
    var d = (res && res.data) || {};
    var code = String(d.code || d.error || '');
    var map = {
      SESSION_REQUIRED: 'Sign in first to unlock, tip or chat.',
      USER_MISMATCH: 'This browser is signed in as a different account. Reload the page.',
      age_verification_required: '18+ verification required.',
      unlock_required: 'Unlock this room first.',
      insufficient_mn2: 'Not enough MN2 in your wallet.',
      under_18: 'You must be 18 or older.',
      invalid_birth_year: 'Enter a valid birth year.',
      invalid_amount: 'Enter a valid amount.',
      below_minimum: 'That is below the minimum tip.',
      message_required: 'Type a message first.',
      network_error: 'Network problem — please try again.',
      confirm_required: 'Please confirm you are 18 or older.',
      login_required: 'Sign in first.',
      performer_not_found: 'That performer is no longer available.',
    };
    if (res && res.status === 429) return 'Too many requests — wait a moment.';
    if (res && res.status >= 500) return 'The studio is busy — please try again.';
    return map[code] || (typeof d.error === 'string' && d.error.indexOf(' ') > 0 ? d.error : '') || fallback || 'Something went wrong.';
  }

  global.cgApi = cgApi;
  global.cgFetchJson = cgFetchJson;
  global.cgExplain = cgExplain;
  global.cgStatic = cgStatic;
  global.cgIsAppMount = isAppMount;
  global.cgPageBase = cgPageBase;
  global.cgPerformerPath = cgPerformerPath;
  global.cgShopUrl = cgShopUrl;
})(typeof window !== 'undefined' ? window : this);

;(function () {
  if (typeof window === 'undefined' || !window.ErrorManager || typeof window.ErrorManager.logJSError !== 'function') return;
  var source = 'camgirls-api-base.js';
  window.addEventListener('error', function (event) {
    var file = (event && event.filename) || '';
    if (file.indexOf(source) === -1) return;
    window.ErrorManager.logJSError(event.error || new Error(event.message || 'script error'), { source: source, context: 'window_error' });
  });
})();
