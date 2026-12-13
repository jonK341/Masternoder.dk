/* Generator v2 - estimate, create, live progress, my jobs, diagnose. Uses /api/generator/v2/*. */
(function () {
  'use strict';
  var root = document.getElementById('genV2');
  if (!root) return;
  var $ = function (id) { return document.getElementById(id); };
  var API = '/api/generator/v2';
  var pollTimer = null, pollDelay = 2500, activeJob = null, busy = false;

  function esc(s) { return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) { return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]; }); }
  function api(path, opts) {
    opts = opts || {};
    opts.credentials = 'same-origin';
    if (opts.body && typeof opts.body !== 'string') { opts.body = JSON.stringify(opts.body); opts.headers = {'Content-Type': 'application/json'}; }
    return fetch(API + path, opts).then(function (r) { return r.json().catch(function () { return {success: false, error: 'Bad response'}; }).then(function (j) { j._status = r.status; return j; }); });
  }
  function banner(msg, kind) { var b = $('gv2Banner'); b.className = 'gv2-banner ' + (kind || 'info'); b.textContent = msg || ''; b.hidden = !msg; }
  function params() {
    return {
      mode: $('gv2Mode').value, title: $('gv2Title').value, prompt: $('gv2Prompt').value,
      duration: parseInt($('gv2Duration').value, 10) || 60, quality: $('gv2Quality').value,
      style_preset: $('gv2Style').value, theme_tone: $('gv2Tone').value, creative_twist: $('gv2Twist').value,
      pay_with_mn2: $('gv2Mn2').checked
    };
  }
  function fillSelect(id, list) { var s = $(id); (list || []).forEach(function (v) { var o = document.createElement('option'); o.value = v; o.textContent = v; s.appendChild(o); }); }

  function loadConfig() {
    return api('/config').then(function (c) {
      if (!c.success) { banner('Could not load generator settings.', 'error'); return; }
      fillSelect('gv2Style', c.style_presets); fillSelect('gv2Tone', c.theme_tones);
      var r = c.readiness || {};
      if (!r.can_generate) banner('Generator unavailable: ' + (r.problems || []).join('; '), 'error');
      else if (r.degraded) banner('AI planning is not configured - videos use built-in template scenes.', 'warn');
      $('gv2Signin').hidden = !!c.signed_in;
      if (c.signed_in) loadJobs();
    });
  }
  function doEstimate() {
    return api('/estimate', {method: 'POST', body: params()}).then(function (e) {
      var box = $('gv2Estimate');
      if (!e.success) { box.textContent = e.error || 'Check your input'; return; }
      box.innerHTML = 'Credits: <b>' + esc(e.credits_required) + '</b>' + (e.credits_available != null ? ' (you have ' + esc(e.credits_available) + ')' : '') +
        ' &middot; MN2: <b>' + esc(e.mn2_price) + '</b> &middot; ETA ~' + esc(Math.round(e.eta_seconds / 60 * 10) / 10) + ' min';
    });
  }
  function create() {
    if (busy) return; busy = true; $('gv2Create').disabled = true;
    api('/jobs', {method: 'POST', body: params()}).then(function (j) {
      busy = false; $('gv2Create').disabled = false;
      if (j._status === 401) { banner('Sign in to generate.', 'warn'); $('gv2Signin').hidden = false; return; }
      if (!j.success) { banner(j.error || 'Could not start', 'error'); return; }
      banner(j.degraded ? 'Started with template scenes (AI planning unavailable).' : 'Started.', 'info');
      track(j.job_id);
    }).catch(function () { busy = false; $('gv2Create').disabled = false; banner('Network error - try again.', 'error'); });
  }
  function track(id) { activeJob = id; pollDelay = 2500; clearTimeout(pollTimer); $('gv2Progress').hidden = false; poll(); }
  function poll() {
    if (!activeJob) return;
    if (document.hidden) { pollTimer = setTimeout(poll, 5000); return; }
    api('/jobs/' + encodeURIComponent(activeJob)).then(function (v) {
      if (!v.success) { pollDelay = Math.min(15000, pollDelay * 2); pollTimer = setTimeout(poll, pollDelay); return; }
      $('gv2Bar').style.width = (v.progress || 0) + '%';
      $('gv2Stage').textContent = (v.stage || v.status) + ' - ' + (v.message || '') + ' (' + (v.progress || 0) + '%)';
      if (v.status === 'completed') {
        $('gv2Result').innerHTML = v.video_url ? '<a class="gv2-btn" href="' + esc(v.video_url) + '" target="_blank" rel="noopener">Open video</a>' : 'Clips ready (' + (v.clips || []).length + ')';
        activeJob = null; loadJobs(); return;
      }
      if (v.status === 'failed') { banner('Failed: ' + (v.error || 'unknown error'), 'error'); activeJob = null; loadJobs(); return; }
      pollTimer = setTimeout(poll, pollDelay);
    }).catch(function () { pollDelay = Math.min(15000, pollDelay * 2); pollTimer = setTimeout(poll, pollDelay); });
  }
  function loadJobs() {
    api('/jobs').then(function (r) {
      var el = $('gv2Jobs');
      if (!r.success) { el.textContent = r._status === 401 ? 'Sign in to see your jobs.' : 'Could not load jobs.'; return; }
      if (!r.jobs.length) { el.textContent = 'No jobs yet.'; return; }
      el.innerHTML = r.jobs.map(function (j) {
        return '<div class="gv2-job"><span>' + esc(j.title || j.job_id) + ' <small>(' + esc(j.mode) + ', ' + esc(j.status) + ')</small></span>' +
          (j.video_url ? '<a href="' + esc(j.video_url) + '" target="_blank" rel="noopener">open</a>' : '<button type="button" data-diag="' + esc(j.job_id) + '">diagnose</button>') + '</div>';
      }).join('');
    });
  }
  function diagnose(id) {
    api('/jobs/' + encodeURIComponent(id) + '/diagnose', {method: 'POST', body: {}}).then(function (d) {
      $('gv2Diag').textContent = d.success ? d.findings.map(function (f) { return '[' + f.severity + '] ' + f.issue + ': ' + f.fix; }).join('\n') : (d.error || 'Failed');
    });
  }
  $('gv2Estimate_btn').addEventListener('click', doEstimate);
  $('gv2Create').addEventListener('click', create);
  $('gv2Jobs').addEventListener('click', function (e) { var id = e.target && e.target.getAttribute && e.target.getAttribute('data-diag'); if (id) diagnose(id); });
  $('gv2Refresh').addEventListener('click', loadJobs);
  loadConfig();
})();
