(function () {
  "use strict";

  var VIEWER_KEY = "mn2_economy_viewer_id";
  var HEARTBEAT_EVERY = 5;
  var msgEl = document.getElementById("econ-msg");
  var boardEl = document.getElementById("econ-board");
  var feedEl = document.getElementById("econ-feed");
  var meterFill = document.getElementById("econ-meter-fill");
  var meterText = document.getElementById("econ-meter-text");
  var tickCount = 0;
  var inviteCode = "";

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

  function userId() {
    if (window.MnUserId && typeof window.MnUserId.get === "function") {
      try {
        var id = String(window.MnUserId.get() || "").trim();
        if (id) return id;
      } catch (_) {}
    }
    if (typeof window.getUserId === "function") {
      try {
        return String(window.getUserId() || "").trim() || "";
      } catch (_) {
        return "";
      }
    }
    return "";
  }

  /** Signed-in id only: the server credits and debits the session user. */
  function playId() {
    return userId();
  }

  /** Password-verification token from the shared security flow, if still valid. */
  function securityToken() {
    try {
      // Same storage as casino.js / crypto-exchange.js (ISO expiry string).
      var tok = localStorage.getItem("casino_security_token") || "";
      var exp = localStorage.getItem("casino_security_expires") || "";
      if (tok && exp && new Date(exp).getTime() > Date.now() + 5000) return tok;
    } catch (_) {}
    return "";
  }

  function needSignIn() {
    setMsg("Sign in to earn, spend or get a wallet", true);
  }

  function setMsg(text, isErr) {
    if (!msgEl) return;
    msgEl.textContent = text || "";
    msgEl.classList.toggle("err", !!isErr);
  }

  function esc(s) {
    return String(s == null ? "" : s).replace(/</g, "&lt;");
  }

  async function api(path, opts) {
    var res = await fetch(path, Object.assign({
      headers: { "Content-Type": "application/json", Accept: "application/json" },
    }, opts || {}));
    var data = await res.json().catch(function () { return {}; });
    if (!res.ok) {
      var err = (data && (data.error || data.detail)) || ("http_" + res.status);
      var e = new Error(String(err));
      e.payload = data;
      e.status = res.status;
      throw e;
    }
    return data;
  }

  var depositAddress = "";

  function renderWallet(info) {
    if (!info) return;
    if (info.deposit_address) depositAddress = String(info.deposit_address);
    var wBal = document.getElementById("econ-wallet-bal");
    var wAddr = document.getElementById("econ-wallet-addr");
    if (wBal && info.mn2_balance != null) {
      wBal.textContent = "Balance " + Number(info.mn2_balance || 0).toFixed(4) + " MN2";
    }
    if (wAddr) {
      wAddr.textContent = depositAddress
        ? ("Addr " + depositAddress.slice(0, 10) + "…" + depositAddress.slice(-6))
        : "Address —";
      wAddr.title = depositAddress || "";
    }
  }

  function renderMe(me) {
    if (!me) return;
    var bal = document.getElementById("econ-balance");
    var earned = document.getElementById("econ-earned");
    var streak = document.getElementById("econ-streak");
    if (bal) bal.textContent = "Balance " + Number(me.mn2_balance || 0).toFixed(4);
    if (earned) earned.textContent = "Earned " + Number(me.earned_mn2 || 0).toFixed(4);
    if (streak) streak.textContent = "Streak " + (me.streak_days || 0);
    renderWallet(me);
    if (me.invite_code) {
      inviteCode = me.invite_code;
      var codeEl = document.getElementById("econ-invite-code");
      if (codeEl) codeEl.textContent = inviteCode;
    }
    var hb = Number(me.heartbeats || 0);
    tickCount = hb % HEARTBEAT_EVERY;
    updateMeter(tickCount, Number((me.earn_rules && me.earn_rules.heartbeat_reward_mn2) || 0.002));
  }

  function updateMeter(ticks, reward) {
    var t = Math.max(0, Math.min(HEARTBEAT_EVERY, ticks | 0));
    if (meterFill) meterFill.style.width = ((t / HEARTBEAT_EVERY) * 100) + "%";
    if (meterText) meterText.textContent = "Presence tick " + t + "/" + HEARTBEAT_EVERY;
    var tickEarn = document.getElementById("econ-tick-earn");
    if (tickEarn) tickEarn.textContent = "+" + Number(reward || 0.002).toFixed(3) + " MN2 / tick";
  }

  function renderBoard(rows) {
    if (!boardEl) return;
    if (!rows || !rows.length) {
      boardEl.innerHTML = "<li>Be first — keep watching.</li>";
      return;
    }
    boardEl.innerHTML = rows.slice(0, 8).map(function (r) {
      return "<li><strong>#" + (r.rank || "?") + " " + esc(r.display_name || r.user_id) +
        "</strong> — " + Number(r.weekly_earned_mn2 != null ? r.weekly_earned_mn2 : r.earned_mn2 || 0).toFixed(4) +
        " MN2 · streak " + (r.streak_days || 0) + "</li>";
    }).join("");
  }

  function renderFeed(events) {
    if (!feedEl) return;
    if (!events || !events.length) {
      feedEl.innerHTML = "<li>Waiting for the next earn…</li>";
      return;
    }
    feedEl.innerHTML = events.slice(0, 10).map(function (ev) {
      var who = esc(ev.display_name || ev.user_id || "player");
      var amt = ev.amount_mn2 != null ? (" " + Number(ev.amount_mn2).toFixed(4) + " MN2") : "";
      return "<li>" + esc(ev.kind || "event") + " · " + who + amt + "</li>";
    }).join("");
  }

  async function heartbeat() {
    var uid = playId();
    if (!uid) return {};
    try {
      var r = await api("/api/economy/heartbeat", {
        method: "POST",
        body: JSON.stringify({
          viewer_id: viewerId(),
          page: "/economy/",
          referrer: document.referrer || "",
          user_id: uid,
        }),
      });
      return r;
    } catch (err) {
      // Soft path: local earn may still be on the error payload
      if (err.payload && (err.payload.earn || err.payload.me)) return err.payload;
      throw err;
    }
  }

  async function refresh() {
    var watch = document.getElementById("econ-watch");
    if (watch) watch.textContent = "Live";
    try {
      var hb = await heartbeat();
      if (hb.me) renderMe(hb.me);
      if (hb.earn && hb.earn.earned_mn2) {
        setMsg("Presence +" + Number(hb.earn.earned_mn2).toFixed(4) + " MN2");
        tickCount = 0;
        updateMeter(0, 0.002);
      } else {
        tickCount = (tickCount + 1) % HEARTBEAT_EVERY;
        updateMeter(tickCount, 0.002);
      }
    } catch (_) {
      if (watch) watch.textContent = "Reconnecting";
    }

    try {
      var mon = await api("/api/economy/monitor");
      if (mon.me) renderMe(mon.me);
      if (mon.earn_rules && mon.earn_rules.heartbeat_every) {
        HEARTBEAT_EVERY = Number(mon.earn_rules.heartbeat_every) || 5;
      }
      var views = document.getElementById("econ-views");
      if (views) views.textContent = "Views " + (mon.views_total || 0);
      var rows = mon.weekly_highscore && mon.weekly_highscore.length
        ? mon.weekly_highscore
        : (mon.highscore || []);
      renderBoard(rows);
      renderFeed(mon.activity || []);
    } catch (_) {
      setMsg("Monitor offline — keep the tab open", true);
    }
  }

  async function ensureWallet() {
    var uid = playId();
    if (!uid) {
      needSignIn();
      return null;
    }
    try {
      var r = await api("/api/economy/wallet", {
        method: "POST",
        body: JSON.stringify({ user_id: uid }),
      });
      renderWallet(r);
      if (r.ok) setMsg("Wallet ready");
      else setMsg(String(r.wallet_error || "wallet_failed"), true);
      return r;
    } catch (err) {
      setMsg(String(err.message || err), true);
      return null;
    }
  }

  async function copyWallet() {
    if (!depositAddress) await ensureWallet();
    if (!depositAddress) return;
    try {
      await navigator.clipboard.writeText(depositAddress);
      setMsg("Deposit address copied");
    } catch (_) {
      setMsg(depositAddress);
    }
  }

  async function claimDaily() {
    var uid = playId();
    if (!uid) return needSignIn();
    setMsg("Claiming…");
    try {
      await ensureWallet();
      var r = await api("/api/economy/claim-daily", {
        method: "POST",
        body: JSON.stringify({ user_id: uid }),
      });
      var chainBits = "";
      if (r.chain_txid) chainBits = " · tx " + String(r.chain_txid).slice(0, 12) + "…";
      else if (r.credit && r.credit.chain_txid) chainBits = " · tx " + String(r.credit.chain_txid).slice(0, 12) + "…";
      setMsg("Daily +" + Number(r.earned_mn2 || 0).toFixed(4) + " · streak " + (r.streak_days || 1) + chainBits);
      if (r.me) renderMe(r.me);
      await refresh();
    } catch (err) {
      var p = err.payload || {};
      if (p.error === "already_claimed_today") {
        setMsg("Already claimed today · streak " + (p.streak_days || "?"));
      } else {
        setMsg(String(err.message || err), true);
      }
    }
  }

  async function tip(amount) {
    var uid = playId();
    if (!uid) return needSignIn();
    setMsg("Tipping " + amount + "…");
    try {
      var r = await api("/api/economy/tip", {
        method: "POST",
        body: JSON.stringify({
          amount_mn2: amount,
          user_id: uid,
          from_user: uid,
          verification_token: securityToken(),
          note: "economy quick tip",
        }),
      });
      setMsg("Tipped " + Number(r.debited_mn2 || amount).toFixed(4) +
        " · bonus +" + Number(r.commit_bonus_mn2 || 0).toFixed(4));
      if (r.me) renderMe(r.me);
      await refresh();
    } catch (err) {
      var p = err.payload || {};
      if (p.error === "insufficient_mn2") {
        setMsg("Need " + (p.need_mn2 || amount) + " MN2 — top up wallet", true);
      } else {
        setMsg(String(err.message || err), true);
      }
    }
  }

  async function makeInvite() {
    var uid = playId();
    if (!uid) return needSignIn();
    try {
      var r = await api("/api/economy/invite?user_id=" + encodeURIComponent(uid));
      inviteCode = r.invite_code || "";
      var codeEl = document.getElementById("econ-invite-code");
      if (codeEl) codeEl.textContent = inviteCode || "—";
      setMsg(inviteCode ? ("Code ready: " + inviteCode) : "No code");
    } catch (err) {
      setMsg(String(err.message || err), true);
    }
  }

  async function copyInvite() {
    if (!inviteCode) await makeInvite();
    if (!inviteCode) return;
    var link = window.location.origin + "/economy/?ref=" + encodeURIComponent(inviteCode);
    try {
      await navigator.clipboard.writeText(link);
      setMsg("Invite link copied");
    } catch (_) {
      setMsg(link);
    }
  }

  async function redeemInvite() {
    var uid = playId();
    if (!uid) return needSignIn();
    var code = ((document.getElementById("econ-invite-in") || {}).value || "").trim();
    if (!code) {
      setMsg("Enter a friend code", true);
      return;
    }
    try {
      var r = await api("/api/economy/invite", {
        method: "POST",
        body: JSON.stringify({ user_id: uid, code: code }),
      });
      setMsg("Welcome +" + Number(r.join_bonus_mn2 || 0).toFixed(4) + " MN2");
      if (r.me) renderMe(r.me);
      await refresh();
    } catch (err) {
      setMsg(String(err.message || err), true);
    }
  }

  var playOut = document.getElementById("econ-play-out");

  async function runPlay(action) {
    var uid = playId();
    if (!uid) return needSignIn();
    setMsg("Running " + action + "…");
    if (playOut) playOut.textContent = "Running " + action + "…";
    try {
      var wallet = await ensureWallet();
      var r = await api("/api/economy/play/run", {
        method: "POST",
        body: JSON.stringify({
          action: action,
          player_id: uid,
          user_id: uid,
          verification_token: securityToken(),
        }),
      });
      setMsg("Play " + action + " · ok");
      if (r.me) renderMe(r.me);
      if (playOut) playOut.textContent = JSON.stringify(r, null, 2).slice(0, 1800);
      await refresh();
    } catch (err) {
      setMsg(String(err.message || err), true);
      if (playOut) playOut.textContent = String(err.message || err);
    }
  }

  var claimBtn = document.getElementById("econ-claim-daily");
  if (claimBtn) claimBtn.addEventListener("click", claimDaily);
  var walletBtn = document.getElementById("econ-wallet-ensure");
  if (walletBtn) walletBtn.addEventListener("click", ensureWallet);
  var walletCopy = document.getElementById("econ-wallet-copy");
  if (walletCopy) walletCopy.addEventListener("click", copyWallet);
  document.querySelectorAll("[data-tip]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      tip(parseFloat(btn.getAttribute("data-tip") || "0.05"));
    });
  });
  document.querySelectorAll("[data-play]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      runPlay(btn.getAttribute("data-play") || "list");
    });
  });
  var invMake = document.getElementById("econ-invite-make");
  if (invMake) invMake.addEventListener("click", makeInvite);
  var invCopy = document.getElementById("econ-invite-copy");
  if (invCopy) invCopy.addEventListener("click", copyInvite);
  var invRedeem = document.getElementById("econ-invite-redeem");
  if (invRedeem) invRedeem.addEventListener("click", redeemInvite);

  try {
    var ref = new URLSearchParams(window.location.search).get("ref");
    if (ref && playId()) {
      api("/api/economy/invite", {
        method: "POST",
        body: JSON.stringify({ user_id: playId(), code: ref }),
      }).then(function (r) {
        if (r && r.ok) setMsg("Welcome bonus +" + Number(r.join_bonus_mn2 || 0).toFixed(4) + " MN2");
      }).catch(function () {});
    }
  } catch (_) {}

  ensureWallet().finally(function () {
    refresh();
    setInterval(refresh, 8000);
  });
})();
