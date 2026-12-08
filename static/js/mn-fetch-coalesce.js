/**
 * Shared GET coalescing + short TTL cache + concurrency limiter.
 * Dedupes identical in-flight requests and soft-caches recent JSON GETs
 * so parallel pollers (nav, stats tracker, hub UX, point counters) do not
 * stampede the Flask workers.
 */
(function (global) {
    'use strict';

    var inflight = new Map();
    var cache = new Map();
    var DEFAULT_TTL_MS = 15000;
    var MAX_CACHE_ENTRIES = 64;

    function normalizeUrl(url) {
        try {
            var abs = new URL(String(url), global.location.origin);
            return abs.pathname + abs.search;
        } catch (_) {
            return String(url || '');
        }
    }

    function cacheKey(url, options) {
        var opts = options || {};
        var method = String(opts.method || 'GET').toUpperCase();
        if (method !== 'GET') return null;
        if (opts.body != null) return null;
        return method + ' ' + normalizeUrl(url);
    }

    function pruneCache() {
        if (cache.size <= MAX_CACHE_ENTRIES) return;
        var now = Date.now();
        cache.forEach(function (entry, key) {
            if (!entry || entry.expires <= now) cache.delete(key);
        });
        while (cache.size > MAX_CACHE_ENTRIES) {
            var first = cache.keys().next().value;
            if (first == null) break;
            cache.delete(first);
        }
    }

    /**
     * Coalesce identical GETs. Returns a Response (cloned from cache/inflight).
     * @param {string} url
     * @param {RequestInit} [options]
     * @param {{ttlMs?: number}} [coalesceOpts]
     */
    function coalesce(url, options, coalesceOpts) {
        var opts = options || {};
        var key = cacheKey(url, opts);
        var ttlMs = (coalesceOpts && coalesceOpts.ttlMs != null)
            ? Number(coalesceOpts.ttlMs)
            : DEFAULT_TTL_MS;

        if (!key) {
            return global.fetch(url, opts);
        }

        var now = Date.now();
        var hit = cache.get(key);
        if (hit && hit.expires > now && hit.bodyText != null) {
            return Promise.resolve(new Response(hit.bodyText, {
                status: hit.status,
                statusText: hit.statusText,
                headers: hit.headers
            }));
        }

        var pending = inflight.get(key);
        if (pending) {
            return pending.then(function (stored) {
                return new Response(stored.bodyText, {
                    status: stored.status,
                    statusText: stored.statusText,
                    headers: stored.headers
                });
            });
        }

        var request = global.fetch(url, opts).then(function (res) {
            return res.text().then(function (bodyText) {
                var headers = {};
                try {
                    res.headers.forEach(function (v, k) { headers[k] = v; });
                } catch (_) { /* ignore */ }
                var stored = {
                    bodyText: bodyText,
                    status: res.status,
                    statusText: res.statusText,
                    headers: headers,
                    expires: Date.now() + Math.max(0, ttlMs)
                };
                if (res.ok && ttlMs > 0) {
                    cache.set(key, stored);
                    pruneCache();
                }
                return stored;
            });
        }).finally(function () {
            inflight.delete(key);
        });

        inflight.set(key, request);
        return request.then(function (stored) {
            return new Response(stored.bodyText, {
                status: stored.status,
                statusText: stored.statusText,
                headers: stored.headers
            });
        });
    }

    /**
     * JSON helper on top of coalesce.
     */
    function coalesceJson(url, options, coalesceOpts) {
        return coalesce(url, options, coalesceOpts).then(function (res) {
            return res.json().then(function (data) {
                return { ok: res.ok, status: res.status, data: data, response: res };
            });
        });
    }

    /**
     * Run async tasks with a max concurrency.
     * @template T, R
     * @param {T[]} items
     * @param {number} limit
     * @param {(item: T, index: number) => Promise<R>} worker
     * @returns {Promise<PromiseSettledResult<R>[]>}
     */
    function mapLimit(items, limit, worker) {
        var list = Array.isArray(items) ? items : [];
        var conc = Math.max(1, Number(limit) || 1);
        var results = new Array(list.length);
        var nextIndex = 0;

        function runOne() {
            if (nextIndex >= list.length) return Promise.resolve();
            var i = nextIndex++;
            return Promise.resolve()
                .then(function () { return worker(list[i], i); })
                .then(
                    function (value) { results[i] = { status: 'fulfilled', value: value }; },
                    function (reason) { results[i] = { status: 'rejected', reason: reason }; }
                )
                .then(runOne);
        }

        var starters = [];
        for (var s = 0; s < Math.min(conc, list.length); s++) {
            starters.push(runOne());
        }
        return Promise.all(starters).then(function () { return results; });
    }

    function clear() {
        inflight.clear();
        cache.clear();
    }

    global.MnFetch = {
        coalesce: coalesce,
        coalesceJson: coalesceJson,
        mapLimit: mapLimit,
        clear: clear,
        DEFAULT_TTL_MS: DEFAULT_TTL_MS
    };
})(typeof window !== 'undefined' ? window : globalThis);
