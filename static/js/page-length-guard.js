/**
 * Page length guard — caps tall content to ~3 viewport heights (per region).
 * Loaded from navigation-toolbar.js on all toolbar pages.
 */
(function () {
    'use strict';

    var MAX_VIEWPORTS = 3;
    var NAV_OFFSET = 72;
    var TOLERANCE_PX = 32;

    var CAP_SELECTORS = [
        // Cap inner tab/hub panels only. Whole-page shells (main, body, .page-main)
        // must keep native document scroll; locking html/body hid the page scrollbar
        // and left mid-page panels unreachable.
        '.game-tab-content.active',
        '.casino-v10-panel:not(.hidden)',
        '.casino-v12-panel:not(.hidden)',
        '.casino-v13-panel:not(.hidden)',
        '.casino-v14-multiplay:not(.hidden)',
        '.tab-panel.active',
        '.tab-content.active',
        '.page-panel.active',
        '[role="tabpanel"]:not([hidden])',
        '.profile-tab-panel.active',
        '.shop-tab-panel.active',
        '.nft-hub-panel.active',
        '.market-hub-panel.active',
        '.gen-hub-panel.active',
        '.lab-hub-panel:not(.hidden)',
    ];

    function hasTabbedChild(el) {
        if (!el || !el.querySelector) return false;
        return !!el.querySelector(
            '.casino-v10-panel, .game-tab-content, .tab-panel, .tab-content, .page-panel, [role="tabpanel"]'
        );
    }

    function debounce(fn, ms) {
        var t;
        return function () {
            clearTimeout(t);
            var args = arguments;
            var ctx = this;
            t = setTimeout(function () { fn.apply(ctx, args); }, ms);
        };
    }

    function loadCapCss() {
        if (document.querySelector('link[href*="page-length-cap"]')) return;
        var link = document.createElement('link');
        link.rel = 'stylesheet';
        link.href = '/static/css/page-length-cap.css?v=20261220scroll';
        document.head.appendChild(link);
    }

    function ensureLayoutStandard() {
        if (!document.querySelector('link[href*="page-layout-metrics"]')) return;
        if (!document.body.classList.contains('layout-standard')) {
            document.body.classList.add('layout-standard');
        }
    }

    function maxScrollPx() {
        var vh = window.innerHeight || document.documentElement.clientHeight || 800;
        return Math.max(280, Math.floor(vh * MAX_VIEWPORTS - NAV_OFFSET));
    }

    function isExempt() {
        if (document.body && document.body.getAttribute('data-page-length') === 'unlimited') {
            return true;
        }
        return false;
    }

    function addHint(el) {
        if (!el || el.querySelector(':scope > .page-length-hint')) return;
        var hint = document.createElement('div');
        hint.className = 'page-length-hint';
        hint.setAttribute('role', 'status');
        hint.textContent = 'Scroll this section (max 3 screens) — use tabs above for more content';
        el.insertAdjacentElement('afterbegin', hint);
    }

    function capElement(el) {
        if (!el || el.getAttribute('data-page-length') === 'unlimited') return false;
        if (el.classList.contains('page-length-capped')) {
            el.style.setProperty('--page-scroll-max-height', maxScrollPx() + 'px');
            return true;
        }
        if (hasTabbedChild(el)) return false;
        var maxH = maxScrollPx();
        if (el.scrollHeight <= maxH + TOLERANCE_PX) return false;
        el.classList.add('page-length-capped');
        el.style.setProperty('--page-scroll-max-height', maxH + 'px');
        addHint(el);
        return true;
    }

    function unlockDocument() {
        // Keep document scrolling enabled. A 3-viewport inner cap plus html/body
        // overflow:hidden clips the page and parks panel bars off-screen.
        document.documentElement.classList.remove('page-length-root-locked');  // pragma: allowlist secret
    }

    function scan() {
        unlockDocument();
        if (isExempt()) {
            return;
        }
        var seen = new Set();
        CAP_SELECTORS.forEach(function (sel) {
            try {
                document.querySelectorAll(sel).forEach(function (el) {
                    if (seen.has(el)) return;
                    seen.add(el);
                    capElement(el);
                });
            } catch (e) { if (window.ErrorManager && window.ErrorManager.logJSError) { window.ErrorManager.logJSError(e instanceof Error ? e : new Error(String(e)), { source: 'page-length-guard.js', context: 'catch' }); } /* invalid selector in old browsers */ }
        });

        // Do not cap main/body as a fallback and do not lock the document.
        unlockDocument();
    }


    function bindTabRescan() {
        document.addEventListener('click', function (ev) {
            var t = ev.target;
            if (!t || !t.closest) return;
            if (t.closest(
                '[role="tab"], .tab-btn, .tab-button, .page-tab, .game-tab, '
                + '.casino-v10-main-tab, .profile-tab, .shop-tab, .lab-hub-tab, '
                + '.nft-hub-tab, .gen-hub-tab, .market-hub-tabs .gh-tab'
            )) {
                setTimeout(scan, 60);
                setTimeout(scan, 400);
            }
        });
    }

    function init() {
        loadCapCss();
        ensureLayoutStandard();
        scan();
        bindTabRescan();
        window.addEventListener('resize', debounce(scan, 180));
        window.addEventListener('load', function () { setTimeout(scan, 200); });
        if (typeof MutationObserver !== 'undefined' && document.body) {
            var mo = new MutationObserver(debounce(scan, 120));
            mo.observe(document.body, {
                childList: true,
                subtree: true,
                attributes: true,
                attributeFilter: ['class', 'hidden', 'style'],
            });
        }
    }

    window.PageLengthGuard = {
        rescan: scan,
        cap: capElement,
    };

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', function () { setTimeout(init, 50); });
    } else {
        setTimeout(init, 50);
    }
})();
