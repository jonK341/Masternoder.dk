/**
 * Hypnotic Point Counters — retired.
 *
 * Floating Progress Points panel / launcher removed site-wide.
 * API surface kept so older page scripts do not throw.
 */
(function () {
    'use strict';

    function removeHypnoticWidget() {
        [
            'hypnotic-points-widget',
            'hypnotic-particle-canvas',
            'accuracy-grade-badge',
            'hypnotic-styles',
        ].forEach(function (id) {
            var el = document.getElementById(id);
            if (el && el.parentNode) el.parentNode.removeChild(el);
        });
        document.querySelectorAll('.hypnotic-points-widget').forEach(function (el) {
            if (el.parentNode) el.parentNode.removeChild(el);
        });
    }

    class HypnoticPointCounters {
        constructor() {
            this.cache = {};
            this.updateInterval = null;
            this.animationFrame = null;
            this.particles = [];
        }

        createHypnoticWidget() {
            removeHypnoticWidget();
            return null;
        }

        removeHypnoticWidget() {
            removeHypnoticWidget();
        }

        async loadAllPoints() {
            return {
                xp_total: 0,
                level: 1,
                stats_points_total: 0,
                achievements_earned: 0,
                coins: 0,
                credits: 0,
                accuracy_grade: 'A+',
            };
        }

        getDefaultPoints() {
            return this.loadAllPoints();
        }

        async updateAllCounters() {
            removeHypnoticWidget();
            return this.loadAllPoints();
        }

        startAutoUpdate() {
            /* no-op: launcher disabled */
        }

        stopAutoUpdate() {
            if (this.updateInterval) {
                clearInterval(this.updateInterval);
                this.updateInterval = null;
            }
            if (this.animationFrame) {
                cancelAnimationFrame(this.animationFrame);
                this.animationFrame = null;
            }
        }

        formatNumber(num) {
            return Number(num || 0).toLocaleString();
        }
    }

    const hypnoticPointCounters = new HypnoticPointCounters();

    removeHypnoticWidget();
    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', removeHypnoticWidget);
    }

    window.HypnoticPointCounters = HypnoticPointCounters;
    window.hypnoticPointCounters = hypnoticPointCounters;
    window.MN_DISABLE_HYPNOTIC_PROGRESS = true;
})();
