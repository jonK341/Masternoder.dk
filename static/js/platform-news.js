/* Platform news page — loads items from GET /api/news/platform?channel=* */
(function () {
  'use strict';

  var activeChannel = '';
  var channels = [];

  function q(id) { return document.getElementById(id); }

  function esc(s) {
    return String(s || '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  }

  function renderItem(item) {
    var href = item.href || '/';
    var ch = item.channel || item.category || '';
    return '<div class="news-card">' +
      '<h3><a href="' + esc(href) + '">' + esc(item.title || 'Update') + '</a>' +
      (ch ? '<span class="channel">' + esc(ch) + '</span>' : '') +
      '</h3>' +
      '<div class="date">' + esc(item.date || '') + '</div>' +
      '<p>' + esc(item.summary || '') + '</p>' +
      '</div>';
  }

  function renderFeed(items) {
    var feed = q('news-feed');
    var status = q('news-status');
    if (!feed) return;
    if (!items || !items.length) {
      feed.innerHTML = '<div class="news-card"><p>No news items for this channel yet.</p></div>';
      if (status) status.textContent = '0 items';
      return;
    }
    feed.innerHTML = items.map(renderItem).join('');
    if (status) status.textContent = items.length + ' item(s)' + (activeChannel ? (' · channel: ' + activeChannel) : '');
  }

  function renderFilters() {
    var el = q('news-filters');
    if (!el) return;
    var html = '<button type="button" class="' + (activeChannel === '' ? 'active' : '') + '" data-channel="">All</button>';
    channels.forEach(function (ch) {
      html += '<button type="button" class="' + (activeChannel === ch.id ? 'active' : '') + '" data-channel="' + esc(ch.id) + '">' +
        esc(ch.id) + ' (' + ch.count + ')</button>';
    });
    el.innerHTML = html;
    el.querySelectorAll('button').forEach(function (btn) {
      btn.addEventListener('click', function () {
        activeChannel = btn.getAttribute('data-channel') || '';
        renderFilters();
        loadNews();
      });
    });
  }

  function loadChannels() {
    return fetch('/api/news/channels', { credentials: 'same-origin' })
      .then(function (r) { return r.json(); })
      .then(function (d) {
        channels = (d && d.success && d.channels) ? d.channels : [];
        renderFilters();
      })
      .catch(function () { if (window.ErrorManager && window.ErrorManager.logJSError) { window.ErrorManager.logJSError(new Error('caught'), { source: 'platform-news.js', context: 'catch' }); } renderFilters(); });
  }

  function loadNews() {
    var url = '/api/news/platform?limit=30';
    if (activeChannel) url += '&channel=' + encodeURIComponent(activeChannel);
    if (q('news-status')) q('news-status').textContent = 'Loading…';
    return fetch(url, { credentials: 'same-origin' })
      .then(function (r) { return r.json(); })
      .then(function (d) { renderFeed((d && d.success && d.news) ? d.news : []); })
      .catch(function () { if (window.ErrorManager && window.ErrorManager.logJSError) { window.ErrorManager.logJSError(new Error('caught'), { source: 'platform-news.js', context: 'catch' }); }
        if (q('news-feed')) q('news-feed').innerHTML = '<div class="news-card"><p>Could not load news feed.</p></div>';
        if (q('news-status')) q('news-status').textContent = 'Error loading feed';
      });
  }

  function renderReport(a) {
    var secs = (a.sections || []).map(function (sec) {
      return '<h4>' + esc(sec.heading) + '</h4><p>' + esc(sec.text) + '</p>';
    }).join('');
    var audio = a.episode_id
      ? '<p><a href="/podcast/episode/' + encodeURIComponent(a.episode_id) + '">🎧 Listen or read the transcript</a></p>' : '';
    return '<div class="news-card news-report" id="' + esc(a.id) + '">' +
      '<h3>' + esc(a.title) + '<span class="channel">daily report</span></h3>' +
      '<div class="date">' + esc(a.date || '') + '</div>' +
      '<p><em>' + esc(a.summary) + '</em></p>' + secs + audio +
      '<p class="date">Numbers are read from the live site when the report is written. Not financial advice.</p>' +
      '</div>';
  }

  // Daily reports written by the podcast/news pipeline (GET /api/podcast/news-articles).
  function loadReports() {
    var box = q('news-reports');
    if (!box) return Promise.resolve();
    return fetch('/api/podcast/news-articles?limit=3', { credentials: 'same-origin' })
      .then(function (r) { return r.json(); })
      .then(function (d) {
        var arts = (d && d.success && d.articles) ? d.articles : [];
        box.innerHTML = arts.map(renderReport).join('');
        if (location.hash) {
          var el = document.getElementById(location.hash.slice(1));
          if (el && el.scrollIntoView) el.scrollIntoView();
        }
      })
      .catch(function () { box.innerHTML = ''; });
  }

  loadChannels().then(loadNews).then(loadReports);
})();

;(function () {
  if (typeof window === 'undefined' || !window.ErrorManager || typeof window.ErrorManager.logJSError !== 'function') return;
  var source = 'platform-news.js';
  window.addEventListener('error', function (event) {
    var file = (event && event.filename) || '';
    if (file.indexOf(source) === -1) return;
    window.ErrorManager.logJSError(event.error || new Error(event.message || 'script error'), { source: source, context: 'window_error' });
  });
})();
