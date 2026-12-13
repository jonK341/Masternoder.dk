/**
 * Error-free account create / login / logout / display-name flow.
 *
 * Mirrors the unit-tested contract:
 * - create → wallet default username (or custom display_name)
 * - create existing (409) → seamless login/bind (not a hard error)
 * - logout → durable guest (signed_out); no fingerprint remint
 * - login → same profile; customized names survive
 */
(function (global) {
  'use strict';

  function usable(id) {
    if (global.MnUserId && typeof global.MnUserId.isUsable === 'function') {
      return global.MnUserId.isUsable(id);
    }
    if (typeof id !== 'string') return false;
    var v = id.trim();
    if (!v || v === '[object Promise]') return false;
    var low = v.toLowerCase();
    return low !== 'default_user' && low !== 'undefined' && low !== 'null';
  }

  function remember(uid) {
    if (!usable(uid)) return false;
    if (global.MnUserId && typeof global.MnUserId.set === 'function') {
      return global.MnUserId.set(uid);
    }
    try {
      localStorage.setItem('game_user_id', uid);
      localStorage.setItem('user_id', uid);
      localStorage.setItem('mn_user_id', uid);
      return true;
    } catch (e) {
      return false;
    }
  }

  function forget() {
    if (global.MnUserId && typeof global.MnUserId.clear === 'function') {
      global.MnUserId.clear();
      return;
    }
    try {
      localStorage.removeItem('game_user_id');
      localStorage.removeItem('user_id');
      localStorage.removeItem('mn_user_id');
      localStorage.removeItem('user_token');
    } catch (e) { /* ignore */ }
  }

  async function readJson(url, options) {
    var response = await fetch(url, options || { credentials: 'same-origin', cache: 'no-store' });
    var data = {};
    try {
      data = await response.json();
    } catch (e) {
      data = {};
    }
    return { ok: response.ok, status: response.status, data: data || {} };
  }

  async function bindSession(uid, password) {
    var body = { user_id: uid };
    if (password) body.password = password;
    var out = await readJson('/api/user/bind-session', {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body)
    });
    if (out.status === 401 && out.data && out.data.requires_password) {
      var pwd = global.prompt ? global.prompt('Password required to use this account:') : '';
      if (!pwd) {
        return { ok: false, status: 401, data: { error: 'Password required', requires_password: true } };
      }
      return bindSession(uid, pwd);
    }
    return {
      ok: !!(out.ok && out.data && out.data.success),
      status: out.status,
      data: out.data
    };
  }

  function displayFrom(payload, fallbackUid) {
    if (!payload || typeof payload !== 'object') return fallbackUid || '';
    var wallet = payload.wallet_display_name || {};
    return (
      payload.display_name ||
      wallet.display_name ||
      (payload.profile && (payload.profile.display_name || payload.profile.username)) ||
      payload.username ||
      fallbackUid ||
      ''
    );
  }

  /**
   * Create account. If the id already exists, seamlessly log in instead of failing.
   */
  async function create(uid, opts) {
    opts = opts || {};
    uid = (uid || '').trim();
    if (!usable(uid)) {
      return {
        ok: false,
        code: 'invalid_user_id',
        message: 'Choose an account id that is not default_user.',
        user_id: uid
      };
    }
    var displayName = (opts.displayName || opts.display_name || '').trim();
    var preferences = opts.preferences && typeof opts.preferences === 'object' ? Object.assign({}, opts.preferences) : {};
    if (displayName) {
      preferences.display_name = displayName;
      preferences.username = preferences.username || displayName;
    }
    var out = await readJson('/api/user/create', {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        user_id: uid,
        referral_source: opts.referralSource || opts.referral_source || 'web',
        landing_page: opts.landingPage || opts.landing_page || (global.location && global.location.pathname) || '',
        preferences: preferences,
        device_fingerprint: opts.deviceFingerprint || undefined
      })
    });
    var data = out.data || {};

    // Unit-tested: existing id after logout → 409 user_exists. Treat as soft success → login.
    if (!data.success && (out.status === 409 || data.existing || data.code === 'user_exists')) {
      var logged = await login(uid, { password: opts.password, quietExisting: true });
      if (logged.ok) {
        logged.existing = true;
        logged.via = 'create_existing_to_login';
        logged.message = logged.message || ('Welcome back — signed in as ' + (logged.display_name || uid) + '.');
        return logged;
      }
      return {
        ok: false,
        code: 'user_exists',
        existing: true,
        user_id: uid,
        message: 'That account already exists. Enter the password if prompted, or use Login.',
        data: data
      };
    }

    if (!data.success) {
      return {
        ok: false,
        code: data.code || 'create_failed',
        user_id: uid,
        message: data.error || 'Could not create the account.',
        data: data
      };
    }

    var finalUid = data.user_id || uid;
    remember(finalUid);
    var bound = await bindSession(finalUid, opts.password);
    var label = displayFrom(data, finalUid);
    return {
      ok: true,
      created: data.created !== false && !data.existing,
      existing: !!data.existing,
      user_id: finalUid,
      display_name: label,
      wallet_display_name: data.wallet_display_name,
      bound: bound.ok,
      message: data.existing
        ? ('Already yours — signed in as ' + label + '.')
        : ('Account ready — signed in as ' + label + '.'),
      data: data
    };
  }

  async function login(uid, opts) {
    opts = opts || {};
    uid = (uid || '').trim();
    if (!usable(uid)) {
      return {
        ok: false,
        code: 'invalid_user_id',
        message: 'Enter a valid account id first.',
        user_id: uid
      };
    }
    var body = {
      user_id: uid,
      auto_create: !!opts.autoCreate,
      preferences: opts.preferences || undefined
    };
    if (opts.password) body.password = opts.password;

    var out = await readJson('/api/user/login', {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body)
    });
    var data = out.data || {};

    if (!data.success && data.requires_password) {
      var pwd = opts.password || (global.prompt ? global.prompt('This account requires a password:') : '');
      if (!pwd) {
        return {
          ok: false,
          code: 'password_required',
          requires_password: true,
          user_id: uid,
          message: 'Password required to sign in.',
          data: data
        };
      }
      body.password = pwd;
      out = await readJson('/api/user/login', {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body)
      });
      data = out.data || {};
    }

    if (!data.success) {
      return {
        ok: false,
        code: data.code || 'login_failed',
        user_id: uid,
        message: data.error || 'Could not sign in with that account id.',
        data: data
      };
    }

    var finalUid = data.user_id || uid;
    remember(finalUid);
    var bound = await bindSession(finalUid, body.password);
    var label = displayFrom(data, finalUid);
    return {
      ok: true,
      created: !!data.created,
      user_id: finalUid,
      display_name: label,
      bound: bound.ok,
      message: opts.quietExisting
        ? ('Signed in as ' + label + '.')
        : ('Welcome back — signed in as ' + label + '.'),
      data: data
    };
  }

  async function logout() {
    try {
      await readJson('/api/user/logout', {
        method: 'POST',
        credentials: 'same-origin'
      });
    } catch (e) { /* ignore — local clear still makes guest UX work */ }
    forget();
    return {
      ok: true,
      signed_out: true,
      message: 'Signed out. Browsing as guest — Login or Create to continue.'
    };
  }

  async function setDisplayName(uid, name) {
    uid = (uid || '').trim();
    name = (name || '').trim();
    if (!usable(uid) || name.length < 2) {
      return { ok: false, message: 'Enter a display name (at least 2 characters).' };
    }
    var out = await readJson('/api/user/display-name', {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ user_id: uid, display_name: name })
    });
    if (out.data && out.data.success) {
      return {
        ok: true,
        user_id: uid,
        display_name: out.data.display_name || name,
        message: 'Display name updated to ' + (out.data.display_name || name) + '.',
        data: out.data
      };
    }
    // Fallback to profile/update (same customize path on the server).
    out = await readJson('/api/user/profile/update', {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        user_id: uid,
        update_data: { username: name, preferences: { display_name: name } }
      })
    });
    if (out.data && out.data.success) {
      return {
        ok: true,
        user_id: uid,
        display_name: out.data.display_name || name,
        message: 'Display name updated to ' + (out.data.display_name || name) + '.',
        data: out.data
      };
    }
    return {
      ok: false,
      message: (out.data && out.data.error) || 'Could not update display name.',
      data: out.data
    };
  }

  global.MnUserAuth = {
    usable: usable,
    remember: remember,
    forget: forget,
    bindSession: bindSession,
    create: create,
    login: login,
    logout: logout,
    setDisplayName: setDisplayName,
    displayFrom: displayFrom
  };
})(typeof window !== 'undefined' ? window : globalThis);
