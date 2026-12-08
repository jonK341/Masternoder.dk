/* Connect the documentary generator UI to the live /api/generator/create pipeline. */
(function () {
    'use strict';

    function fieldValue(id) {
        var el = document.getElementById(id);
        return el ? String(el.value || '').trim() : '';
    }

    function showProgress(text, pct) {
        var box = document.getElementById('progress-container');
        if (box) box.style.display = 'block';
        var fill = document.getElementById('progress-fill');
        var pctEl = document.getElementById('progress-percentage');
        var textEl = document.getElementById('progress-text');
        if (fill && pct != null) fill.style.width = pct + '%';
        if (pctEl && pct != null) pctEl.textContent = Math.round(pct) + '%';
        if (textEl) textEl.textContent = text;
    }

    function durationSeconds() {
        var minutes = parseInt(fieldValue('duration-setting') || '5', 10);
        if (!minutes || minutes < 1) minutes = 5;
        return Math.max(30, Math.min(300, minutes * 60));
    }

    async function startGeneration(event) {
        var trigger = event.target && event.target.closest
            ? event.target.closest('#generate-btn, #quick-generate')
            : null;
        if (!trigger) return;
        event.preventDefault();
        event.stopPropagation();
        event.stopImmediatePropagation();

        var prompt = fieldValue('prompt-input');
        var title = fieldValue('title-input') || prompt.slice(0, 100);
        if (!prompt && !title) {
            showProgress('Add a documentary prompt first.', 0);
            return;
        }

        var btn = document.getElementById('generate-btn');
        if (btn) btn.disabled = true;
        showProgress('Starting generation...', 2);
        try {
            var duration = durationSeconds();
            var res = await fetch('/api/generator/create', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    title: title || prompt.slice(0, 100),
                    description: prompt || title,
                    prompt: prompt || title,
                    duration: duration,
                    short_clip: duration <= 90,
                    theme: 'documentary',
                    ai_content: true,
                    quality_mode: 'auto'
                })
            });
            var data = await res.json().catch(function () { return {}; });
            if (!res.ok || data.success === false) {
                throw new Error(data.error || data.message || ('HTTP ' + res.status));
            }
            var docId = data.documentary_id || data.video_id || data.id;
            if (!docId) {
                showProgress(data.message || 'Started.', 100);
                return;
            }
            var last = 2;
            var i;
            for (i = 0; i < 120; i += 1) {
                await new Promise(function (resolve) { setTimeout(resolve, 2000); });
                var progressRes = await fetch('/api/documentary/progress/' + encodeURIComponent(docId));
                var progress = await progressRes.json().catch(function () { return {}; });
                var pct = progress.progress != null ? parseInt(progress.progress, 10) : Math.min(95, last + 2);
                if (isNaN(pct) || pct < last) pct = last;
                last = pct;
                showProgress(progress.message || progress.stage || progress.status || 'Working', pct);
                if (progress.status === 'completed' || progress.status === 'done' || pct >= 100) {
                    var videoUrl = progress.video_url || ('/api/documentary/video/' + docId);
                    var textEl = document.getElementById('progress-text');
                    if (textEl) {
                        textEl.innerHTML = 'Ready. <a href="' + videoUrl + '" target="_blank" rel="noopener">Play video</a>'
                            + ' · <a href="/gallery">Gallery</a>';
                    }
                    return;
                }
                if (progress.status === 'error' || progress.status === 'failed') {
                    throw new Error(progress.error || progress.message || 'Generation failed');
                }
            }
            showProgress('Still encoding. Job ' + docId, last);
        } catch (err) {
            showProgress((err && err.message) || 'Generation failed', 0);
        } finally {
            if (btn) btn.disabled = false;
        }
    }

    function fullscreenTarget() {
        return document.querySelector('.video-wrapper') || document.getElementById('video-player');
    }

    function requestFs(el) {
        if (!el) return Promise.reject(new Error('No video stage'));
        if (el.requestFullscreen) return el.requestFullscreen();
        if (el.webkitRequestFullscreen) return el.webkitRequestFullscreen();
        if (el.mozRequestFullScreen) return el.mozRequestFullScreen();
        if (el.msRequestFullscreen) return el.msRequestFullscreen();
        return Promise.reject(new Error('Fullscreen unsupported'));
    }

    function exitFs() {
        if (document.exitFullscreen) return document.exitFullscreen();
        if (document.webkitExitFullscreen) return document.webkitExitFullscreen();
        if (document.mozCancelFullScreen) return document.mozCancelFullScreen();
        if (document.msExitFullscreen) return document.msExitFullscreen();
        return Promise.resolve();
    }

    function isFs() {
        return !!(document.fullscreenElement || document.webkitFullscreenElement || document.mozFullScreenElement);
    }

    async function toggleFullscreen(event) {
        var btn = event.target && event.target.closest
            ? event.target.closest('#fullscreen-btn')
            : null;
        if (!btn) return;
        event.preventDefault();
        event.stopPropagation();
        event.stopImmediatePropagation();
        try {
            if (isFs()) {
                await exitFs();
            } else {
                await requestFs(fullscreenTarget());
            }
        } catch (err) {
            console.warn('[generator] fullscreen failed', err);
        }
    }

    function syncFullscreenClass() {
        document.body.classList.toggle('is-video-fullscreen', isFs());
    }

    document.addEventListener('click', startGeneration, true);
    document.addEventListener('click', toggleFullscreen, true);
    document.addEventListener('fullscreenchange', syncFullscreenClass);
    document.addEventListener('webkitfullscreenchange', syncFullscreenClass);

    var header = document.querySelector('.generator-frame-header');
    if (header && !document.getElementById('gen-switch-link')) {
        var link = document.createElement('a');
        link.id = 'gen-switch-link';
        link.href = '/generator/hub';
        link.textContent = 'Previous generator';
        link.style.cssText = 'margin-left:12px;font-size:0.85rem;color:#00d4ff;text-decoration:none;';
        header.appendChild(link);
    }
}());
