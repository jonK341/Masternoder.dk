(function () {
  "use strict";

  var VIEWER_KEY = "mn2_economy_viewer_id";
  var POLL_MS = 8000;
  var POLL_MAX_MS = 60000;
  var REVENUE_EVERY_MS = 30000;
  var GET_TIMEOUT_MS = 12000;
  var POST_TIMEOUT_MS = 30000;
  var HEARTBEAT_EVERY = 5;

  function $(id) { return document.getElementById(id); }
  var msgEl = $("econ-msg");
  var boardEl = $("econ-board");
  var feedEl = $("econ-feed");
  var mineEl = $("econ-mine");
  var meterFill = $("econ-meter-fill");
  var meterText = $("econ-meter-text");
  var statusEl = $("econ-status");
  var updatedEl = $("econ-updated");
  var refreshBtn = $("econ-refresh");
  var claimBtn = $("econ-claim-daily");
  var claimCountEl = $("econ-claim-count");

  var tickCount = 0;
  var inviteCode = "";
  var depositAddress = "";

  // null = unknown yet, true/false once the server has answered (session based).
  var signedIn = null;
  var daemonStarting = false;
  var headState = "online";
  var failures = 0;
  var inflight = false;
  var lastRevenueAt = 0;
  var pollTimer = null;
  var claimDeadline = 0;      // Date.now() ms when the daily claim unlocks
  var capDeadline = 0;        // Date.now() ms when the daily earn cap resets
  var capReached = false;
  var claimLocked = false;
  var deadlineResyncArmed = !1;

  function viewerId() {
    try {
      var id = localStorage.getItem(VIEWER_KEY);
      if (!id) {
        id = "v_" + Math.random().toString(16).slice(2, 10);
        localStorage.setItem(VIEWER_KEY, id);
      }
      return id;
    } catch (_) {
      return "v_anon";
    }
  }

  /** Securely stored password-verification token from the shared security flow, if still valid. */
  function securityToken() {
    try {
      var tok = localStorage.getItem("casino_security_token") || "";
      var exp = localStorage.getItem("casino_security_expires") || "";
      if (tok && exp && new Date(exp).getTime() > Date.now() + 5000) return tok;
    } catch (_) {}
    return "";
  }

  function esc(s) {
    return String(s == null ? "" : s)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
  }

  function setMsg(text, isErr) {
    if (!msgEl) return;
    msgEl.textContent = text || "";
    msgEl.classList.toggle("err", !!isErr);
  }

  function needSignIn() {
    setMsg("Sign in to earn, spend or get a wallet", true);
  }

  function fmt(n, d) { if (d == null && window.MnWallet) return window.MnWallet.fmt.mn2(n); return Number(n || 0).toFixed(d == null ? 4 : d); }

  function hms(totalSec) {
    var s = Math.max(0, Math.floor(totalSec));
    var h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), x = s % 60;
    function p(v) { return v < 10 ? "0" + v : String(v); }
    return p(h) + ":" + p(m) + ":" + p(x);
  }

  function friendlyError(err) {
    var p = (err && err.payload) || {};
    var code = String(p.error || (err && err.message) || "");
    if (err && err.network) return "Can't reach the server - check your connection";
    if (code === "daily_cap_reached") {
      var left = p.seconds_until_reset;
      return "Daily earn cap reached" + (left != null ? " - resets in " + hms(left) : " - resets at 00:00 UTC");
    }
    if (code === "already_claimed_today") return "Already claimed today";
    if (p.code === "SESSION_REQUIRED" || (err && err.status === 401)) return "Sign in to earn, spend or get a wallet";
    if (p.code === "USER_MISMATCH") return "Signed in as a different account - reload the page";
    if (p.code === "PASSWORD_VERIFICATION_REQUIRED") return "Password verification required for spends";
    if (code === "insufficient_mn2") return "Not enough MN2 - top up your wallet";
    if (code.indexOf("daemon_starting") === 0) return "MN2 daemon is starting - try again in a minute";
    if (code === "head_unreachable") return "Money machine is offline right now";
    return code || "Something went wrong";
  }

  async function api(path, opts) {
    opts = opts || {};
    var method = (opts.method || "GET").toUpperCase();
    var ctrl = typeof AbortController === "function" ? new AbortController() : null;
    var timer = null;
    if (ctrl) timer = setTimeout(function () { ctrl.abort(); }, method === "GET" ? GET_TIMEOUT_MS : POST_TIMEOUT_MS);
    var res;
    try {
      res = await fetch(path, Object.assign({
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        credentials: "same-origin",
        signal: ctrl ? ctrl.signal : undefined,
      }, opts));
    } catch (e) {
      var ne = new Error(e && e.name === "AbortError" ? "timeout" : "network_error");
      ne.network = true;
      throw ne;
    } finally {
      if (timer) clearTimeout(timer);
    }
    var data = await res.json().catch(function () { return {}; });
    if (!res.ok) {
      var msg = (data && (data.error || data.detail)) || ("http_" + res.status);
      var e2 = new Error(String(msg));
      e2.payload = data;
      e2.status = res.status;
      throw e2;
    }
    return data;
  }

  /* ---------- status banner ---------- */

  function showStatus(kind, text) {
    if (!statusEl) return;
    statusEl.className = "econ-status" + (kind ? " " + kind : "");
    statusEl.textContent = text || "";
    statusEl.hidden = !text;
  }

  function refreshBanner(extra) {
    if (failures > 0) {
      showStatus("err", "Can't reach the server - retrying" + (extra || "") + ". Your earnings are safe.");
    } else if (signedIn === null) {
      showStatus("info", "Loading your economy...");
    } else if (signedIn === false) {
      showStatus("warn", "Sign in to earn, spend or get a wallet. You can still watch the live numbers below.");
    } else if (daemonStarting || headState === "starting") {
      showStatus("warn", "MN2 daemon is starting - earnings are recorded in-app and on-chain payouts resume when it is ready.");
    } else if (headState === "offline") {
      showStatus("warn", "Money machine head is offline - presence earning still counts; tips and plays are paused.");
    } else if (capReached) {
      showStatus("info", "Daily earn cap reached - resets in " + hms((capDeadline - Date.now()) / 1000) + " (00:00 UTC).");
    } else {
      showStatus("", "");
    }
  }

  function setText(el, value) {
    if (!el) return;
    var next = value == null ? "" : String(value);
    if (el.textContent !== next) el.textContent = next;
  }

  function setHtml(el, html) {
    if (!el) return;
    var next = html == null ? "" : String(html);
    if (el.innerHTML !== next) el.innerHTML = next;
  }

  function setLoading(on) {
    document.body.classList.toggle("econ-loading", !!on);
    if (refreshBtn) {
      refreshBtn.disabled = !!on;
      setText(refreshBtn, on ? "Refreshing..." : "Refresh");
    }
  }

  /* ---------- renderers ---------- */

  function renderWallet(info) {
    if (!info) return;
    if (info.deposit_address) depositAddress = String(info.deposit_address);
    var wBal = $("econ-wallet-bal");
    var wAddr = $("econ-wallet-addr");
    if (wBal && info.mn2_balance != null) setText(wBal, "Balance " + fmt(info.mn2_balance) + " MN2");
    if (wAddr) {
      setText(wAddr, depositAddress
        ? ("Addr " + depositAddress.slice(0, 10) + "..." + depositAddress.slice(-6))
        : "Address -");
      wAddr.title = depositAddress || "";
    }
  }

  function updateMeter(ticks, reward) {
    var t = Math.max(0, Math.min(HEARTBEAT_EVERY, ticks | 0));
    if (meterFill) {
      var width = ((t / HEARTBEAT_EVERY) * 100) + "%";
      if (meterFill.style.width !== width) meterFill.style.width = width;
    }
    setText(meterText, "Presence tick " + t + "/" + HEARTBEAT_EVERY);
    setText($("econ-tick-earn"), "+" + Number(reward || 0.002).toFixed(3) + " MN2 / tick");
  }

  function kindLabel(ev) {
    var k = String(ev.kind || "event");
    var src = ev.source ? String(ev.source).replace(/_/g, " ") : "";
    return src && src !== k ? (k + " - " + src) : k;
  }

  function renderMine(events) {
    if (!mineEl) return;
    if (signedIn === false) {
      setHtml(mineEl, "<li>Sign in to see your own activity.</li>");
      return;
    }
    if (!events || !events.length) {
      setHtml(mineEl, "<li>Nothing yet - claim daily or stay on the page.</li>");
      return;
    }
    setHtml(mineEl, events.slice(0, 10).map(function (ev) {
      var when = ev.ts ? new Date(ev.ts * 1000).toLocaleTimeString() : "";
      var amt = ev.amount_mn2 != null ? (" " + fmt(ev.amount_mn2) + " MN2") : "";
      return "<li>" + esc(kindLabel(ev)) + amt + (when ? " <span class=\"econ-when\">" + esc(when) + "</span>" : "") + "</li>";
    }).join(""));
  }

  function renderMe(me) {
    if (!me) return;
    setText($("econ-balance"), "Balance " + fmt(me.mn2_balance));
    setText($("econ-earned"), "Earned " + fmt(me.earned_mn2));
    setText($("econ-streak"), "Streak " + (me.streak_days || 0));
    renderWallet(me);
    if (me.invite_code) {
      inviteCode = me.invite_code;
      setText($("econ-invite-code"), inviteCode);
    }
    tickCount = Number(me.heartbeats || 0) % HEARTBEAT_EVERY;
    updateMeter(tickCount, 0.002);
    // claim cooldown + cap, anchored to the local clock from server-relative seconds
    // Keep a 1s floor while claimed/capped so a 0-second leftover cannot immediately re-arm schedulePoll(0).
    claimDeadline = me.daily_visit_claimed
      ? Date.now() + Math.max(1, Number(me.daily_claim_seconds_left || 0)) * 1000
      : 0;
    capReached = !!me.daily_cap_reached;
    capDeadline = Date.now() + Math.max(1, Number(me.daily_reset_seconds_left || 0)) * 1000;
    deadlineResyncArmed = !1;
    renderMine(me.recent_activity || []);
    updateClaimUi();
  }

  function renderBoard(rows) {
    if (!boardEl) return;
    if (!rows || !rows.length) {
      setHtml(boardEl, "<li>Be first - keep watching.</li>");
      return;
    }
    setHtml(boardEl, rows.slice(0, 8).map(function (r) {
      return "<li><strong>#" + esc(r.rank || "?") + " " + esc(r.display_name || r.user_id) +
        "</strong> - " + fmt(r.weekly_earned_mn2 != null ? r.weekly_earned_mn2 : r.earned_mn2) +
        " MN2 &middot; streak " + esc(r.streak_days || 0) + "</li>";
    }).join(""));
  }

  function renderFeed(events) {
    if (!feedEl) return;
    if (!events || !events.length) {
      setHtml(feedEl, "<li>Waiting for the next earn...</li>");
      return;
    }
    setHtml(feedEl, events.slice(0, 10).map(function (ev) {
      var who = esc(ev.display_name || ev.user_id || "player");
      var amt = ev.amount_mn2 != null ? (" " + fmt(ev.amount_mn2) + " MN2") : "";
      return "<li>" + esc(ev.kind || "event") + " &middot; " + who + amt + "</li>";
    }).join(""));
  }

  function renderRevenue(rev) {
    var bars = $("econ-rev-bars"), total = $("econ-rev-total"), note = $("econ-rev-note");
    if (!bars) return;
    if (!rev || !rev.head_online) {
      setHtml(bars, "<p class=\"econ-muted\">Revenue breakdown unavailable while the money machine is " +
        (rev && rev.head_state === "starting" ? "starting" : "offline") + ".</p>");
      setText(total, "-");
      return;
    }
    var slices = rev.slices || [];
    var max = 0;
    slices.forEach(function (s) { max = Math.max(max, Number(s.mn2 || 0)); });
    setText(total, fmt(rev.revenue_mn2, 3) + " MN2");
    setHtml(bars, slices.map(function (s) {
      var pct = max > 0 ? Math.round((Number(s.mn2 || 0) / max) * 100) : 0;
      return "<div class=\"econ-bar-row\"><span class=\"econ-bar-label\">" + esc(s.label) + "</span>" +
        "<span class=\"econ-bar\"><span class=\"econ-bar-fill " + esc(s.id) + "\" style=\"width:" + pct + "%\"></span></span>" +
        "<span class=\"econ-bar-val\">" + fmt(s.mn2, 3) + "</span></div>";
    }).join(""));
    setText(note, "Fee " + (rev.fee_bps / 100).toFixed(2) + "% - " + rev.pack_sales + " pack sales - " + rev.heartbeats + " heartbeats");
  }

  /* ---------- claim cooldown ---------- */

  function updateClaimUi() {
    if (!claimBtn) return;
    var now = Date.now();
    var leftMs = claimDeadline - now;
    var cooling = claimDeadline > 0 && leftMs > 0;
    var busy = claimBtn.getAttribute("data-busy") === "1";
    var blocked = cooling || (capReached && signedIn);
    claimLocked = blocked;
    var disable = busy || cooling;
    if (claimBtn.disabled !== disable) claimBtn.disabled = disable;
    if (cooling) setText(claimBtn, "Claimed - next in " + hms(leftMs / 1000));
    else setText(claimBtn, "Claim daily MN2");
    if (claimCountEl) {
      if (cooling) setText(claimCountEl, "Next daily claim in " + hms(leftMs / 1000) + " (00:00 UTC)");
      else if (capReached && signedIn) setText(claimCountEl, "Daily earn cap reached - resets in " + hms((capDeadline - now) / 1000));
      else if (signedIn) setText(claimCountEl, "Daily claim ready");
      else setText(claimCountEl, "");
    }
    // One-shot resync when a countdown elapses — do not re-arm on every 1s tick.
    if (claimDeadline > 0 && leftMs <= 0) {
      claimDeadline = 0;
      if (!deadlineResyncArmed) {
        deadlineResyncArmed = !0;
        schedulePoll(0);
      }
    }
    if (capReached && capDeadline - now <= 0) {
      capReached = false;
      if (!deadlineResyncArmed) {
        deadlineResyncArmed = !0;
        schedulePoll(0);
      }
    }
  }

  /* ---------- polling ---------- */

  async function beat() {
    try {
      var r = await api("/api/economy/heartbeat", {
        method: "POST",
        body: JSON.stringify({ viewer_id: viewerId(), page: "/economy/", referrer: document.referrer || "" }),
      });
      if (r.me) renderMe(r.me);
      if (r.earn && r.earn.earned_mn2) setMsg("Presence +" + fmt(r.earn.earned_mn2) + " MN2");
      headState = r.head_online === false ? (headState === "online" ? "offline" : headState) : "online";
      return r;
    } catch (err) {
      if (err.status === 401) { signedIn = false; return null; }
      if (err.payload && (err.payload.earn || err.payload.me)) return err.payload;
      throw err;
    }
  }

  async function loadState() {
    var mon = await api("/api/economy/monitor");
    signedIn = !!mon.me;
    headState = mon.head_state || (mon.head_online ? "online" : "offline");
    if (mon.earn_rules && mon.earn_rules.heartbeat_every) {
      HEARTBEAT_EVERY = Number(mon.earn_rules.heartbeat_every) || 5;
    }
    if (mon.me) renderMe(mon.me); else { claimDeadline = 0; capReached = false; renderMine([]); updateClaimUi(); }
    setText($("econ-views"), "Views " + (mon.views_total || 0));
    renderBoard(mon.weekly_highscore && mon.weekly_highscore.length ? mon.weekly_highscore : (mon.highscore || []));
    renderFeed(mon.activity || []);
    return mon;
  }

  async function loadRevenue(force) {
    if (!force && Date.now() - lastRevenueAt < REVENUE_EVERY_MS) return;
    lastRevenueAt = Date.now();
    try { renderRevenue(await api("/api/economy/revenue")); } catch (_) { /* keep the last bars */ }
  }

  /** One refresh pass.
   *  withBeat on background polls (presence tick when signed in).
   *  opts.showLoading only for the first boot / manual Refresh — background
   *  polls must not flash "Refreshing..." or remount chrome every few seconds.
   */
  async function pass(withBeat, opts) {
    if (inflight) return;
    opts = opts || {};
    var showLoading = !!(opts && opts.showLoading);
    inflight = !0;
    if (showLoading) setLoading(!0);
    var watch = $("econ-watch");
    try {
      if (withBeat && signedIn !== !1 && !document.hidden) await beat();
      await loadState();
      await loadRevenue(!1);
      failures = 0;
      setText(watch, "L" + "ive");  // pragma: allowlist secret
      setText(updatedEl, "Updated " + new Date().toLocaleTimeString());  // pragma: allowlist secret
    } catch (err) {
      failures += 1;
      setText(watch, "Reconnecting");
    } finally {
      inflight = !1;
      if (showLoading) setLoading(!1);
      refreshBanner(failures ? " in " + Math.round(nextDelay() / 1000) + "s" : "");
      schedulePoll();
    }
  }

  function nextDelay() {
    return Math.min(POLL_MAX_MS, POLL_MS * Math.pow(2, Math.max(0, failures - 1)));
  }

  function schedulePoll(delay) {
    if (pollTimer) clearTimeout(pollTimer);
    pollTimer = setTimeout(function () {
      if (document.hidden) { schedulePoll(); return; }  // paused while the tab is hidden
      pass(true);
    }, delay != null ? delay : nextDelay());
  }

  /* ---------- actions (one at a time per button) ---------- */

  async function guarded(btn, fn) {
    if (btn && btn.getAttribute("data-busy") === "1") return;
    if (btn) { btn.setAttribute("data-busy", "1"); btn.disabled = true; }
    try { return await fn(); }
    finally {
      if (btn) { btn.removeAttribute("data-busy"); btn.disabled = false; }
      updateClaimUi();
    }
  }

  async function ensureWallet() {
    if (signedIn === false) { needSignIn(); return null; }
    try {
      var r = await api("/api/economy/wallet", { method: "POST", body: JSON.stringify({}) });
      renderWallet(r);
      daemonStarting = !!r.daemon_starting;
      if (r.ok) setMsg("Wallet ready");
      else if (daemonStarting) setMsg("MN2 daemon is starting - wallet address will appear shortly", true);
      else setMsg(friendlyError({ message: String(r.wallet_error || "wallet_failed") }), true);
      refreshBanner();
      return r;
    } catch (err) {
      if (err.status === 401) { signedIn = false; refreshBanner(); }
      setMsg(friendlyError(err), true);
      return null;
    }
  }

  async function copyWallet() {
    if (!depositAddress) await ensureWallet();
    if (!depositAddress) return;
    try { await navigator.clipboard.writeText(depositAddress); setMsg("Deposit address copied"); }
    catch (_) { setMsg(depositAddress); }
  }

  async function claimDaily() {
    if (signedIn === false) return needSignIn();
    if (claimLocked && claimDeadline > Date.now()) return;
    setMsg("Claiming...");
    try {
      await ensureWallet();
      var r = await api("/api/economy/claim-daily", { method: "POST", body: JSON.stringify({}) });
      var tx = r.chain_txid || (r.credit && r.credit.chain_txid) || "";
      setMsg("Daily +" + fmt(r.earned_mn2) + " - streak " + (r.streak_days || 1) + (tx ? " - tx " + String(tx).slice(0, 12) + "..." : ""));
      if (r.me) renderMe(r.me);
    } catch (err) {
      var p = err.payload || {};
      if (p.me) renderMe(p.me);
      if (p.error === "already_claimed_today") setMsg("Already claimed today - streak " + (p.streak_days || "?"));
      else setMsg(friendlyError(err), true);
    }
    await pass(false);
  }

  async function tip(amount) {
    if (signedIn === false) return needSignIn();
    setMsg("Tipping " + amount + "...");
    try {
      var r = await api("/api/economy/tip", {
        method: "POST",
        body: JSON.stringify({ amount_mn2: amount, verification_token: securityToken(), note: "economy quick tip" }),
      });
      setMsg("Tipped " + fmt(r.debited_mn2 || amount) + " - bonus +" + fmt(r.commit_bonus_mn2));
      if (r.me) renderMe(r.me);
    } catch (err) {
      var p = err.payload || {};
      if (p.error === "insufficient_mn2") setMsg("Need " + (p.need_mn2 || amount) + " MN2 - top up wallet", true);
      else setMsg(friendlyError(err), true);
    }
    await pass(false);
  }

  async function makeInvite() {
    if (signedIn === false) return needSignIn();
    try {
      var r = await api("/api/economy/invite");
      inviteCode = r.invite_code || "";
      var codeEl = $("econ-invite-code");
      if (codeEl) codeEl.textContent = inviteCode || "-";
      setMsg(inviteCode ? ("Code ready: " + inviteCode) : "No code");
    } catch (err) { setMsg(friendlyError(err), true); }
  }

  async function copyInvite() {
    if (!inviteCode) await makeInvite();
    if (!inviteCode) return;
    var link = window.location.origin + "/economy/?ref=" + encodeURIComponent(inviteCode);
    try { await navigator.clipboard.writeText(link); setMsg("Invite link copied"); }
    catch (_) { setMsg(link); }
  }

  async function redeemInvite() {
    if (signedIn === false) return needSignIn();
    var code = (($("econ-invite-in") || {}).value || "").trim();
    if (!code) { setMsg("Enter a friend code", true); return; }
    try {
      var r = await api("/api/economy/invite", { method: "POST", body: JSON.stringify({ code: code }) });
      setMsg("Welcome +" + fmt(r.join_bonus_mn2) + " MN2");
      if (r.me) renderMe(r.me);
    } catch (err) { setMsg(friendlyError(err), true); }
    await pass(false);
  }

  var playOut = $("econ-play-out");

  async function runPlay(action) {
    if (signedIn === false) return needSignIn();
    setMsg("Running " + action + "...");
    if (playOut) playOut.textContent = "Running " + action + "...";
    try {
      await ensureWallet();
      var r = await api("/api/economy/play/run", {
        method: "POST",
        body: JSON.stringify({ action: action, verification_token: securityToken() }),
      });
      setMsg("Play " + action + " - ok");
      if (r.me) renderMe(r.me);
      if (playOut) playOut.textContent = JSON.stringify(r, null, 2).slice(0, 1800);
    } catch (err) {
      setMsg(friendlyError(err), true);
      if (playOut) playOut.textContent = friendlyError(err);
    }
    await pass(false);
  }

  /* ---------- wiring ---------- */

  function on(id, fn) { var el = $(id); if (el) el.addEventListener("click", function () { guarded(el, fn); }); }
  on("econ-claim-daily", claimDaily);
  on("econ-wallet-ensure", ensureWallet);
  on("econ-wallet-copy", copyWallet);
  on("econ-invite-make", makeInvite);
  on("econ-invite-copy", copyInvite);
  on("econ-invite-redeem", redeemInvite);
  if (refreshBtn) refreshBtn.addEventListener("click", function () { loadRevenue(!0); pass(!1, { showLoading: !0 }); });
  document.querySelectorAll("[data-tip]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      guarded(btn, function () { return tip(parseFloat(btn.getAttribute("data-tip") || "0.05")); });
    });
  });
  document.querySelectorAll("[data-play]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      guarded(btn, function () { return runPlay(btn.getAttribute("data-play") || "list"); });
    });
  });
  document.addEventListener("visibilitychange", function () {
    if (!document.hidden) schedulePoll(0);
  });

  try {
    var ref = new URLSearchParams(window.location.search).get("ref");
    if (ref) {
      api("/api/economy/invite", { method: "POST", body: JSON.stringify({ code: ref }) }).then(function (r) {
        if (r && r.ok) setMsg("Welcome bonus +" + fmt(r.join_bonus_mn2) + " MN2");
      }).catch(function () {});
    }
  } catch (_) {}

  setInterval(updateClaimUi, 1000);
  refreshBanner();
  // First pass: learn the session state, then (if signed in) make sure a wallet exists.
  // pass() already schedules the next poll in finally — do not schedule again here.
  pass(!1, { showLoading: !0 }).then(function () {
    if (signedIn) return ensureWallet();
  });
})();
