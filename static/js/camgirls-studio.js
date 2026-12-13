/**
 * Camgirls studio — chat, gifts, dances, voice stub.
 *
 * Rewritten: the previous file did not parse (every fetch call was missing its closing
 * parenthesis), so window.CamgirlsStudio never existed and Chat, gifts, dances, voice and goal
 * bars were all dead.
 */
(function (global) {
  'use strict';

  var catalog = null;
  var catalogPromise = null;

  function api(path, opts) {
    return global.cgFetchJson(path, opts);
  }

  function explain(res, fallback) {
    return typeof global.cgExplain === 'function' ? global.cgExplain(res, fallback) : fallback || 'Failed';
  }

  function esc(s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  function needAge() {
    if (global.CamgirlsApp && typeof global.CamgirlsApp.needAge === 'function') global.CamgirlsApp.needAge();
  }

  function loadCatalog() {
    if (catalog) return Promise.resolve(catalog);
    if (catalogPromise) return catalogPromise;
    catalogPromise = api('/api/camgirls/studio/catalog').then(function (res) {
      catalogPromise = null;
      if (res.ok && res.data && res.data.success) catalog = res.data;
      return catalog;
    });
    return catalogPromise;
  }

  /** Run fn once at a time per button; re-enable when it settles. */
  function guarded(btn, fn) {
    if (btn.getAttribute('data-busy') === '1') return;
    btn.setAttribute('data-busy', '1');
    btn.disabled = true;
    var done = function () {
      btn.removeAttribute('data-busy');
      btn.disabled = false;
    };
    var out;
    try {
      out = fn();
    } catch (e) {
      done();
      return;
    }
    Promise.resolve(out).then(done, done);
  }

  function lineEl(text, cls) {
    var div = document.createElement('div');
    div.className = 'cg-chat-line ' + (cls || 'cg-chat-bot');
    div.textContent = text;
    return div;
  }

  function loadChatHistory(performerId, log) {
    var uid = global.CamgirlsApp && global.CamgirlsApp.userId ? global.CamgirlsApp.userId() : '';
    var qs = uid ? '?user_id=' + encodeURIComponent(uid) : '';
    return api('/api/camgirls/performers/' + encodeURIComponent(performerId) + '/chat/history' + qs).then(function (res) {
      var d = res.data || {};
      if (!res.ok || !d.success || !d.messages || !log) return;
      d.messages.forEach(function (m) {
        if (m.message) log.appendChild(lineEl(m.message, 'cg-chat-user'));
        if (m.reply) log.appendChild(lineEl(m.reply, 'cg-chat-bot'));
      });
      log.scrollTop = log.scrollHeight;
    });
  }

  function triggerDance(performerId, danceKey, label) {
    var card = document.querySelector('[data-id="' + performerId + '"]');
    var avatar = card && card.querySelector('.cg-card-thumb, .cg-stage-avatar');
    if (!avatar) return;
    var all = ['cg-dance-shimmy', 'cg-dance-spin', 'cg-dance-bounce', 'cg-dance-wave', 'cg-dance-vip'];
    all.forEach(function (c) {
      avatar.classList.remove(c);
    });
    void avatar.offsetWidth;
    var cls = danceKey === 'vip' ? 'cg-dance-vip' : 'cg-dance-' + danceKey;
    avatar.classList.add(cls);
    setTimeout(function () {
      avatar.classList.remove(cls);
    }, 4000);
    if (label && card) {
      var note = card.querySelector('.cg-wheel-result');
      if (note) note.textContent = 'Dance: ' + label;
    }
  }

  /** Reads an SSE body; resolves true when at least one token/done arrived. */
  function readStream(r, botLine) {
    var reader = r.body.getReader();
    var decoder = new TextDecoder();
    var buf = '';
    var got = false;
    function handle(block) {
      var line = block.split('\n').find(function (l) {
        return l.indexOf('data:') === 0;
      });
      if (!line) return;
      var evt;
      try {
        evt = JSON.parse(line.slice(5).trim());
      } catch (e) {
        return;
      }
      if (evt.type === 'token') {
        botLine.textContent += evt.text || '';
        got = true;
      } else if (evt.type === 'error') {
        botLine.textContent = explain({ status: 400, data: { code: evt.code, error: evt.error } }, 'Chat failed');
        if (evt.code === 'age_verification_required') needAge();
        got = true;
      } else if (evt.type === 'done') {
        if (!botLine.textContent) botLine.textContent = evt.reply || '';
        got = true;
      }
    }
    function pump() {
      return reader.read().then(function (chunk) {
        if (chunk.done) {
          if (buf.trim()) handle(buf);
          return got;
        }
        buf += decoder.decode(chunk.value, { stream: true });
        var parts = buf.split('\n\n');
        buf = parts.pop() || '';
        parts.forEach(handle);
        return pump();
      });
    }
    return pump();
  }

  function openChat(panel, performerId) {
    if (!panel || panel._wired) return;
    panel._wired = true;
    var pid = esc(performerId);
    panel.innerHTML =
      '<div class="cg-chat-log" id="cg-log-' + pid + '" aria-live="polite"></div>' +
      '<div class="cg-chat-compose">' +
      '<input class="cg-chat-input" id="cg-input-' + pid + '" placeholder="Say something…" maxlength="500" aria-label="Chat message">' +
      '<button type="button" class="cg-unlock cg-send-btn">Send</button></div>' +
      '<div class="cg-wheel-result"></div>' +
      '<div class="cg-studio-actions" id="cg-studio-' + pid + '"></div>';
    var sendBtn = panel.querySelector('.cg-send-btn');
    var input = panel.querySelector('.cg-chat-input');
    var log = panel.querySelector('.cg-chat-log');
    var host = panel.querySelector('.cg-studio-actions');
    loadChatHistory(performerId, log);

    function append(line, cls) {
      log.appendChild(lineEl(line, cls));
      log.scrollTop = log.scrollHeight;
    }

    function sendChatMessage(text) {
      append(text, 'cg-chat-user');
      input.value = '';
      var botLine = lineEl('…', 'cg-chat-bot');
      botLine.textContent = '';
      log.appendChild(botLine);
      var url = global.cgApi('/api/camgirls/performers/' + encodeURIComponent(performerId) + '/chat/stream');
      return fetch(url, {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ message: text }),
      })
        .then(function (r) {
          var ct = r.headers.get('content-type') || '';
          if (r.ok && r.body && ct.indexOf('event-stream') >= 0) {
            return readStream(r, botLine).then(function (got) {
              if (!got && !botLine.textContent) botLine.textContent = 'No reply — try again.';
            });
          }
          // Errors (401/403/402) and browsers without streaming: one JSON answer, never a second charge.
          if (r.ok && !(r.body && ct.indexOf('event-stream') >= 0)) {
            return api('/api/camgirls/performers/' + encodeURIComponent(performerId) + '/chat', {
              method: 'POST',
              body: { message: text },
            }).then(function (res) {
              botLine.textContent = res.ok ? res.data.reply || '…' : explain(res, 'Chat failed');
            });
          }
          return r
            .json()
            .catch(function () {
              return {};
            })
            .then(function (d) {
              var res = { ok: false, status: r.status, data: d };
              if ((d && d.code) === 'age_verification_required') needAge();
              botLine.textContent = explain(res, 'Chat failed');
            });
        })
        .catch(function () {
          botLine.textContent = 'Chat unavailable — please try again.';
        })
        .then(function () {
          log.scrollTop = log.scrollHeight;
        });
    }

    function submit() {
      var text = (input.value || '').trim();
      if (!text) return;
      guarded(sendBtn, function () {
        return sendChatMessage(text);
      });
    }
    sendBtn.addEventListener('click', submit);
    input.addEventListener('keydown', function (ev) {
      if (ev.key === 'Enter') {
        ev.preventDefault();
        submit();
      }
    });

    loadCatalog().then(function (cat) {
      if (!host || !cat) return;
      Object.keys(cat.gifts || {}).forEach(function (key) {
        var g = cat.gifts[key];
        var btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'cg-studio-btn';
        btn.textContent = (g.label || key) + ' ' + (g.price_mn2 || 0) + ' MN2';
        btn.addEventListener('click', function () {
          guarded(btn, function () {
            return api('/api/camgirls/performers/' + encodeURIComponent(performerId) + '/gift', {
              method: 'POST',
              body: { gift_id: key },
            }).then(function (res) {
              if (res.ok && res.data.success) append('Gift sent: ' + (g.label || key), 'cg-chat-bot');
              else {
                if (res.data && res.data.code === 'age_verification_required') needAge();
                append(explain(res, 'Gift failed'), 'cg-chat-bot');
              }
            });
          });
        });
        host.appendChild(btn);
        var pp = document.createElement('button');
        pp.type = 'button';
        pp.className = 'cg-studio-btn';
        pp.title = 'Pay with PayPal';
        pp.textContent = 'PP ' + (g.label || key);
        pp.addEventListener('click', function () {
          if (global.CamgirlsPaypal && global.CamgirlsPaypal.checkout) {
            global.CamgirlsPaypal.checkout('gift', performerId, { gift_id: key });
          }
        });
        host.appendChild(pp);
      });
      Object.keys(cat.dances || {}).forEach(function (key) {
        var d = cat.dances[key];
        var btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'cg-studio-btn';
        btn.textContent = '💃 ' + (d.label || key) + ' ' + (d.price_mn2 || 0) + ' MN2';
        btn.addEventListener('click', function () {
          guarded(btn, function () {
            return api('/api/camgirls/performers/' + encodeURIComponent(performerId) + '/dance', {
              method: 'POST',
              body: { dance_id: key },
            }).then(function (res) {
              if (res.ok && res.data.success) {
                triggerDance(performerId, key, d.label || key);
                append('Dance unlocked: ' + (d.label || key), 'cg-chat-bot');
              } else {
                if (res.data && res.data.code === 'age_verification_required') needAge();
                append(explain(res, 'Dance failed'), 'cg-chat-bot');
              }
            });
          });
        });
        host.appendChild(btn);
      });

      var voiceBtn = document.createElement('button');
      voiceBtn.type = 'button';
      voiceBtn.className = 'cg-studio-btn';
      voiceBtn.textContent = '🎙 Voice';
      voiceBtn.addEventListener('click', function () {
        var lk = global.CgLiveKitVoice;
        if (!lk || typeof lk.toggleVoice !== 'function') {
          append('Voice module not available — refresh and try again.', 'cg-chat-bot');
          return;
        }
        var uid = global.CamgirlsApp && global.CamgirlsApp.userId ? global.CamgirlsApp.userId() : '';
        guarded(voiceBtn, function () {
          return lk
            .toggleVoice(global.cgApi, uid, performerId)
            .then(function (d) {
              if (!d.success) {
                if (d.error === 'unlock_required' || d._httpStatus === 403) append('Unlock this room before live voice.', 'cg-chat-bot');
                else if (d._httpStatus === 401) append('Sign in first to use voice.', 'cg-chat-bot');
                else append(d.error || 'Voice unavailable', 'cg-chat-bot');
                return;
              }
              if (d.action === 'connected') {
                voiceBtn.textContent = '🔇 Leave voice';
                append('LiveKit connected — microphone on.', 'cg-chat-bot');
              } else if (d.action === 'disconnected') {
                voiceBtn.textContent = '🎙 Voice';
                append('Left voice room.', 'cg-chat-bot');
              } else {
                append(d.note || 'Voice preview (LiveKit not configured on server).', 'cg-chat-bot');
              }
            })
            .catch(function (err) {
              append((err && err.message) || 'Voice connect failed', 'cg-chat-bot');
            });
        });
      });
      host.appendChild(voiceBtn);
    });
  }

  /**
   * Goal bars come with the performer rows (goal_raised_mn2 / goal_percent), so no per-card
   * request is needed. The old code fired one /goal request per performer (250 per render).
   */
  function goalHtml(p) {
    var goal = Number(p.goal_mn2 || 0);
    if (!goal) return '';
    var raised = Number(p.goal_raised_mn2 || 0);
    var pct = Math.max(0, Math.min(100, Number(p.goal_percent || 0)));
    return (
      '<div class="cg-goal-wrap">Goal: ' + raised.toFixed(1) + ' / ' + goal + ' MN2' +
      '<div class="cg-goal-bar"><div class="cg-goal-fill" style="width:' + pct + '%"></div></div></div>'
    );
  }

  function enhanceCards(grid, performers) {
    if (!grid || !performers) return;
    performers.forEach(function (p) {
      var card = grid.querySelector('[data-id="' + p.id + '"]');
      if (card && !card.querySelector('.cg-goal-wrap')) card.insertAdjacentHTML('beforeend', goalHtml(p));
    });
  }

  global.CamgirlsStudio = {
    loadCatalog: loadCatalog,
    openChat: openChat,
    enhanceCards: enhanceCards,
    goalHtml: goalHtml,
    triggerDance: triggerDance,
  };
})(window);
