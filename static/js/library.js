/* Library index: live search as you type, using the read-only /api/library/articles endpoint.
   Without JavaScript the search form still works (server-side filtering). */
(function () {
    'use strict';
    var input = document.getElementById('lib-q');
    if (!input || !window.fetch) return;
    var main = document.querySelector('main.lib-wrap');
    var original = null;
    var timer = null;
    var seq = 0;

    function esc(s) {
        return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
            return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
        });
    }

    function card(a) {
        return '<article class="lib-card"><p class="lib-card-meta"><span class="lib-cat-label">' + esc(a.category_icon) + ' ' + esc(a.category_name) + '</span>' +
            (a.new ? ' <span class="lib-badge lib-badge--new">New</span>' : '') +
            (a.featured ? ' <span class="lib-badge lib-badge--featured">Featured</span>' : '') +
            '</p><h3><a href="' + esc(a.url) + '">' + esc(a.title) + '</a></h3>' +
            '<p class="lib-card-summary">' + esc(a.summary) + '</p>' +
            '<p class="lib-card-foot"><span>' + esc(a.reading_minutes) + ' min read</span><span>' + esc(a.date) + '</span></p></article>';
    }

    function category() {
        var hidden = document.querySelector('.lib-search input[name="category"]');
        return hidden ? hidden.value : '';
    }

    function run() {
        var q = input.value.trim();
        if (!original) original = main.innerHTML;
        if (!q) {
            if (original && !location.search) main.innerHTML = original;
            return;
        }
        var my = ++seq;
        var url = '/api/library/articles?q=' + encodeURIComponent(q) + (category() ? '&category=' + encodeURIComponent(category()) : '');
        fetch(url).then(function (r) { return r.json(); }).then(function (d) {
            if (my !== seq) return;
            var items = (d && d.articles) || [];
            var html = '<section class="lib-section" aria-live="polite"><div class="lib-section-head"><h2>Results for “' + esc(q) + '” <small>' +
                items.length + ' article' + (items.length === 1 ? '' : 's') + '</small></h2><a class="lib-clear" href="/library/">Clear filters</a></div>';
            html += items.length ? '<div class="lib-grid">' + items.map(card).join('') + '</div>'
                : '<p class="lib-empty">No articles match. Try a shorter word, or <a href="/library/">browse all articles</a>.</p>';
            html += '</section>';
            main.innerHTML = html;
        }).catch(function () { /* leave server-rendered content */ });
    }

    input.addEventListener('input', function () {
        clearTimeout(timer);
        timer = setTimeout(run, 200);
    });
})();
