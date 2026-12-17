/**
 * Home: smart links, Profit Daemon monitor, intelligence news
 */
(function () {
    'use strict';

    const BASE = typeof window !== 'undefined' && window.location.origin ? window.location.origin : '';

    const VISIT_KEY = 'mn_nav_visits_v1';
    const SOUND_MODES = {
        focus: {
            label: 'Focus hum',
            status: 'Focus hum online: lavt drone-lag med blød systempuls.',
            wave: 'sine',
            tones: [92, 184, 276],
            filter: 820,
            noise: 0.055,
            beatMs: 2200,
            beatFreq: 740,
        },
        stars: {
            label: 'Star pulse',
            status: 'Star pulse online: lysere arpeggio til Star Map og navigation.',
            wave: 'triangle',
            tones: [136, 272, 408],
            filter: 1380,
            noise: 0.04,
            beatMs: 980,
            beatFreq: 1080,
        },
        battle: {
            label: 'Battle drive',
            status: 'Battle drive online: dybere motor og hurtigere battle-puls.',
            wave: 'sawtooth',
            tones: [55, 110, 165],
            filter: 620,
            noise: 0.075,
            beatMs: 560,
            beatFreq: 320,
        },
    };

    const DOC_REELS = {
        doc30: {
            src: '/static/audio/neonparagraffen/music-biz-30m.mp4',
            label: 'Music Biz 30m',
        },
        '1a': { src: '/static/audio/neonparagraffen/styk-1a.mp4', label: 'Styk 1.A' },
        '1b': { src: '/static/audio/neonparagraffen/styk-1b.mp4', label: 'Styk 1.B' },
    };
    const DOC_LIKE_KEY = 'mn_sound_doc_paper_likes_v1';
    const SOUND_NEWS = [
        { title: 'MN2 Economy live', body: 'Spend MasterNoder2 on /economy/, earn through commitment, climb the earnings highscore.' },
        { title: 'Catalog capital', body: 'Masters and publishing remain the long game for music business.' },
        { title: 'Live still leads', body: 'Touring cashflow teaches artists how rooms and crews actually work.' },
        { title: 'Sync pays emotion', body: 'Film, games and brands buy feeling on cue — metadata decides who gets paid.' },
        { title: 'Podcast + news', body: 'Sound System now links podcast commentary and industry news next to the 128 screen.' },
    ];

    function formatClock(seconds) {
        if (!Number.isFinite(seconds) || seconds < 0) return '0:00';
        const whole = Math.floor(seconds);
        const m = Math.floor(whole / 60);
        const s = whole % 60;
        return m + ':' + String(s).padStart(2, '0');
    }

    function createNoiseBuffer(ctx) {
        const seconds = 2;
        const buffer = ctx.createBuffer(1, ctx.sampleRate * seconds, ctx.sampleRate);
        const data = buffer.getChannelData(0);
        for (let i = 0; i < data.length; i += 1) {
            data[i] = (Math.random() * 2 - 1) * 0.24;
        }
        return buffer;
    }

    class FrontpageSoundSystem {
        constructor() {
            this.ctx = null;
            this.masterGain = null;
            this.nodes = [];
            this.beatTimer = null;
            this.mode = 'focus';
            this.volume = 0.35;
            this.isActive = false;
            this.docVideo = null;
            this.docCanvas = null;
            this.docCtx2d = null;
            this.docGain = null;
            this.docSource = null;
            this.docPlaying = false;
            this.docReel = null;
            this.docQueue = false;
            this.docRaf = 0;
            this.docStatusText = 'Dokumentar standby.';
            this.onDocChange = null;
        }

        _syncDocScreen() {
            const screen = this.docCanvas && this.docCanvas.parentElement;
            if (screen) screen.classList.toggle('is-playing', !!this.docPlaying);
        }

        ensureContext() {
            const AudioContextCtor = window.AudioContext || window.webkitAudioContext;
            if (!AudioContextCtor) {
                throw new Error('Web Audio API is not available in this browser');
            }
            if (!this.ctx) {
                this.ctx = new AudioContextCtor();
            }
            if (this.ctx.state === 'suspended') {
                return this.ctx.resume();
            }
            return Promise.resolve();
        }

        async start() {
            if (this.isActive) return;
            await this.ensureContext();
            this.isActive = true;
            this.rebuild();
        }

        stop() {
            this.isActive = false;
            this.stopDocumentary();
            this.clearBeat();
            this.stopNodes();
            if (this.masterGain) {
                const gainToDisconnect = this.masterGain;
                try {
                    gainToDisconnect.gain.cancelScheduledValues(this.ctx.currentTime);
                    gainToDisconnect.gain.setTargetAtTime(0, this.ctx.currentTime, 0.08);
                    setTimeout(() => {
                        try { gainToDisconnect.disconnect(); } catch (_) { if (window.ErrorManager && window.ErrorManager.logJSError) { window.ErrorManager.logJSError(_ instanceof Error ? _ : new Error(String(_)), { source: 'frontpage-home.js', context: 'catch' }); }}
                        if (this.masterGain === gainToDisconnect) {
                            this.masterGain = null;
                        }
                    }, 180);
                } catch (_) { if (window.ErrorManager && window.ErrorManager.logJSError) { window.ErrorManager.logJSError(_ instanceof Error ? _ : new Error(String(_)), { source: 'frontpage-home.js', context: 'catch' }); }
                    try { gainToDisconnect.disconnect(); } catch (__) { if (window.ErrorManager && window.ErrorManager.logJSError) { window.ErrorManager.logJSError(__ instanceof Error ? __ : new Error(String(__)), { source: 'frontpage-home.js', context: 'catch' }); }}
                    if (this.masterGain === gainToDisconnect) {
                        this.masterGain = null;
                    }
                }
            }
        }

        setMode(mode) {
            if (!SOUND_MODES[mode]) return;
            this.mode = mode;
            if (this.isActive) {
                this.rebuild();
                this.playPing(900, 0.025);
            }
        }

        setVolume(value) {
            this.volume = Math.max(0, Math.min(1, value));
            this.applyVolume();
        }

        rebuild() {
            if (!this.ctx || !this.isActive) return;
            this.clearBeat();
            this.stopNodes();
            if (this.masterGain) {
                try { this.masterGain.disconnect(); } catch (_) { if (window.ErrorManager && window.ErrorManager.logJSError) { window.ErrorManager.logJSError(_ instanceof Error ? _ : new Error(String(_)), { source: 'frontpage-home.js', context: 'catch' }); }}
                this.masterGain = null;
            }

            const config = SOUND_MODES[this.mode] || SOUND_MODES.focus;
            this.masterGain = this.ctx.createGain();
            this.masterGain.gain.value = 0;
            this.masterGain.connect(this.ctx.destination);
            this.applyVolume();

            const droneFilter = this.ctx.createBiquadFilter();
            droneFilter.type = 'lowpass';
            droneFilter.frequency.value = config.filter;
            droneFilter.Q.value = 0.7;
            droneFilter.connect(this.masterGain);
            this.nodes.push(droneFilter);

            config.tones.forEach((freq, index) => {
                const osc = this.ctx.createOscillator();
                const gain = this.ctx.createGain();
                osc.type = config.wave;
                osc.frequency.value = freq;
                osc.detune.value = (index - 1) * 5;
                gain.gain.value = 0.035 / (index + 1);
                osc.connect(gain);
                gain.connect(droneFilter);
                osc.start();
                this.nodes.push(osc, gain);
            });

            const noise = this.ctx.createBufferSource();
            noise.buffer = createNoiseBuffer(this.ctx);
            noise.loop = true;
            const noiseFilter = this.ctx.createBiquadFilter();
            const noiseGain = this.ctx.createGain();
            noiseFilter.type = 'bandpass';
            noiseFilter.frequency.value = config.filter * 0.9;
            noiseFilter.Q.value = 0.5;
            noiseGain.gain.value = config.noise;
            noise.connect(noiseFilter);
            noiseFilter.connect(noiseGain);
            noiseGain.connect(this.masterGain);
            noise.start();
            this.nodes.push(noise, noiseFilter, noiseGain);

            this.playPing(config.beatFreq, 0.028);
            this.beatTimer = window.setInterval(() => this.playPing(config.beatFreq, 0.022), config.beatMs);
        }

        applyVolume() {
            if (this.masterGain && this.ctx) {
                const target = this.isActive && !this.docPlaying ? Math.pow(this.volume, 1.35) * 0.085 : 0;
                try {
                    this.masterGain.gain.cancelScheduledValues(this.ctx.currentTime);
                    this.masterGain.gain.setTargetAtTime(target, this.ctx.currentTime, 0.08);
                } catch (_) { if (window.ErrorManager && window.ErrorManager.logJSError) { window.ErrorManager.logJSError(_ instanceof Error ? _ : new Error(String(_)), { source: 'frontpage-home.js', context: 'catch' }); }
                    this.masterGain.gain.value = target;
                }
            }
            if (this.docGain && this.ctx) {
                const docTarget = this.docPlaying ? Math.pow(Math.max(this.volume, 0.0001), 0.55) : 0;
                try {
                    this.docGain.gain.cancelScheduledValues(this.ctx.currentTime);
                    this.docGain.gain.setTargetAtTime(docTarget, this.ctx.currentTime, 0.05);
                } catch (_) { if (window.ErrorManager && window.ErrorManager.logJSError) { window.ErrorManager.logJSError(_ instanceof Error ? _ : new Error(String(_)), { source: 'frontpage-home.js', context: 'catch' }); }
                    this.docGain.gain.value = docTarget;
                }
            }
        }

        bindDocumentary(video, canvas) {
            this.docVideo = video;
            this.docCanvas = canvas;
            this.docCtx2d = canvas.getContext('2d', { alpha: false });
            video.addEventListener('ended', () => this._docAdvance());
            video.addEventListener('timeupdate', () => this._docNotify('tick'));
            video.addEventListener('error', () => {
                this.docPlaying = false;
                this.docQueue = false;
                this.docStatusText = 'Kunne ikke hente dokumentaren.';
                this.applyVolume();
                this._syncDocScreen();
                this._docPaint();
                if (this.onDocChange) this.onDocChange('state');
            });
            this._docPaint();
        }

        ensureDocGraph() {
            if (!this.ctx || !this.docVideo || this.docSource) return;
            this.docGain = this.ctx.createGain();
            this.docGain.gain.value = 0;
            this.docGain.connect(this.ctx.destination);
            this.docSource = this.ctx.createMediaElementSource(this.docVideo);
            this.docSource.connect(this.docGain);
        }

        async playDocumentary(which) {
            if (!this.docVideo || (which !== 'all' && !DOC_REELS[which])) return;
            const sameSingle = which !== 'all' && this.docPlaying && !this.docQueue && this.docReel === which;
            const sameAll = which === 'all' && this.docPlaying && this.docQueue;
            if (sameSingle || sameAll) {
                this.stopDocumentary();
                return;
            }
            await this.ensureContext();
            this.ensureDocGraph();
            this.docQueue = which === 'all';
            await this._startReel(which === 'all' ? '1a' : which, true);
        }

        async _startReel(id, fromStart) {
            const reel = DOC_REELS[id];
            const video = this.docVideo;
            if (!reel || !video) return;
            this.docReel = id;
            if (video.getAttribute('data-reel') !== id) {
                video.src = reel.src;
                video.setAttribute('data-reel', id);
            }
            if (fromStart) {
                try { video.currentTime = 0; } catch (_) { if (window.ErrorManager && window.ErrorManager.logJSError) { window.ErrorManager.logJSError(_ instanceof Error ? _ : new Error(String(_)), { source: 'frontpage-home.js', context: 'catch' }); }}
            }
            this.docPlaying = true;
            this._syncDocScreen();
            this.applyVolume();
            await video.play();
            this._docLoop();
            this._docNotify('state');
        }

        _docAdvance() {
            if (this.docQueue && this.docReel === '1a') {
                this._startReel('1b', true).catch((err) => {
                    if (window.ErrorManager && window.ErrorManager.logJSError) { window.ErrorManager.logJSError(err instanceof Error ? err : new Error(String(err)), { source: 'frontpage-home.js', context: 'catch' }); }
                    this.docStatusText = 'Styk 1.B kunne ikke starte.';
                    this.docPlaying = false;
                    this._syncDocScreen();
                    this.applyVolume();
                    if (this.onDocChange) this.onDocChange('state');
                });
                return;
            }
            this.stopDocumentary();
        }

        stopDocumentary() {
            const wasPlaying = this.docPlaying || this.docReel;
            this.docPlaying = false;
            this.docQueue = false;
            this.docReel = null;
            if (this.docRaf) cancelAnimationFrame(this.docRaf);
            this.docRaf = 0;
            if (this.docVideo) {
                try { this.docVideo.pause(); } catch (_) { if (window.ErrorManager && window.ErrorManager.logJSError) { window.ErrorManager.logJSError(_ instanceof Error ? _ : new Error(String(_)), { source: 'frontpage-home.js', context: 'catch' }); }}
            }
            this.docStatusText = 'Dokumentar standby.';
            this._syncDocScreen();
            this.applyVolume();
            this._docPaint();
            if (wasPlaying && this.onDocChange) this.onDocChange('state');
        }

        _docLoop() {
            if (this.docRaf) cancelAnimationFrame(this.docRaf);
            const tick = () => {
                if (!this.docPlaying) return;
                this._docPaint();
                this.docRaf = window.requestAnimationFrame(tick);
            };
            this.docRaf = window.requestAnimationFrame(tick);
        }

        _docPaint() {
            const ctx = this.docCtx2d;
            const video = this.docVideo;
            if (!ctx) return;
            ctx.imageSmoothingEnabled = false;
            ctx.fillStyle = '#07060f';
            ctx.fillRect(0, 0, 128, 128);
            if (video && this.docPlaying && video.readyState >= 2 && video.videoWidth) {
                const scale = Math.min(128 / video.videoWidth, 128 / video.videoHeight);
                const dw = Math.max(1, Math.round(video.videoWidth * scale));
                const dh = Math.max(1, Math.round(video.videoHeight * scale));
                const dx = Math.floor((128 - dw) / 2);
                const dy = Math.floor((128 - dh) / 2);
                ctx.drawImage(video, dx, dy, dw, dh);
            } else {
                ctx.fillStyle = '#00ff88';
                ctx.font = 'bold 11px sans-serif';
                ctx.textAlign = 'center';
                ctx.fillText('NEON', 64, 54);
                ctx.fillStyle = '#7fdbff';
                ctx.font = '8px sans-serif';
                ctx.fillText('128x128', 64, 70);
                ctx.fillText('1.A  ·  1.B', 64, 84);
            }
            ctx.fillStyle = 'rgba(0, 0, 0, 0.28)';
            for (let y = 0; y < 128; y += 2) ctx.fillRect(0, y, 128, 1);
            if (this.docPlaying && video && video.duration) {
                const w = Math.round(128 * (video.currentTime / video.duration));
                ctx.fillStyle = '#00ff88';
                ctx.fillRect(0, 126, w, 2);
            }
            if (this.docPlaying && DOC_REELS[this.docReel]) {
                ctx.fillStyle = 'rgba(0, 0, 0, 0.55)';
                ctx.fillRect(0, 0, 128, 12);
                ctx.fillStyle = '#00ff88';
                ctx.font = '8px sans-serif';
                ctx.textAlign = 'left';
                ctx.fillText(DOC_REELS[this.docReel].label, 4, 9);
            }
        }

        _docNotify(kind) {
            const video = this.docVideo;
            const reel = DOC_REELS[this.docReel];
            if (this.docPlaying && reel && video) {
                const chain = this.docQueue ? ' · begge' : '';
                this.docStatusText = reel.label + chain + ' · ' + formatClock(video.currentTime) + ' / ' + formatClock(video.duration);
            }
            if (this.onDocChange) this.onDocChange(kind || 'tick');
        }

        playPing(freq, level) {
            if (!this.ctx || !this.masterGain || !this.isActive) return;
            const now = this.ctx.currentTime;
            const osc = this.ctx.createOscillator();
            const gain = this.ctx.createGain();
            osc.type = 'sine';
            osc.frequency.setValueAtTime(freq, now);
            gain.gain.setValueAtTime(0.0001, now);
            gain.gain.exponentialRampToValueAtTime(level, now + 0.015);
            gain.gain.exponentialRampToValueAtTime(0.0001, now + 0.18);
            osc.connect(gain);
            gain.connect(this.masterGain);
            osc.start(now);
            osc.stop(now + 0.2);
        }

        stopNodes() {
            this.nodes.forEach((node) => {
                try {
                    if (typeof node.stop === 'function') node.stop();
                } catch (_) { if (window.ErrorManager && window.ErrorManager.logJSError) { window.ErrorManager.logJSError(_ instanceof Error ? _ : new Error(String(_)), { source: 'frontpage-home.js', context: 'catch' }); }}
                try { node.disconnect(); } catch (_) { if (window.ErrorManager && window.ErrorManager.logJSError) { window.ErrorManager.logJSError(_ instanceof Error ? _ : new Error(String(_)), { source: 'frontpage-home.js', context: 'catch' }); }}
            });
            this.nodes = [];
        }

        clearBeat() {
            if (this.beatTimer) {
                window.clearInterval(this.beatTimer);
                this.beatTimer = null;
            }
        }
    }

    const SOUND_VOL_KEY = 'mn_sound_analog_volume_v1';

    function volumeToDb(linear) {
        const v = Math.max(0.0001, Math.min(1, linear));
        return 20 * Math.log10(v);
    }

    function analogGain(linear) {
        return Math.pow(Math.max(0, Math.min(1, linear)), 1.35);
    }

    function updateSoundbarUI(linear) {
        const dbEl = document.getElementById('themeSoundDb');
        const pctEl = document.getElementById('themeSoundPct');
        const pct = Math.round(linear * 100);
        const analog = analogGain(linear);
        if (dbEl) dbEl.textContent = volumeToDb(analog * 0.85).toFixed(1) + ' dB';
        if (pctEl) pctEl.textContent = pct + '%';
    }

    function wireSoundSystem() {
        const primaryToggle = document.getElementById('themeSoundToggle');
        const floatToggle = document.getElementById('themeSoundFloatToggle');
        const volume = document.getElementById('themeSoundVolume');
        const status = document.getElementById('themeSoundStatus');
        const modeButtons = Array.from(document.querySelectorAll('[data-sound-mode]'));
        if (!primaryToggle && !floatToggle) return;

        const sound = new FrontpageSoundSystem();
        const docVideo = document.getElementById('fpDocVideo');
        const docCanvas = document.getElementById('fpDocScreen');
        if (docVideo && docCanvas) sound.bindDocumentary(docVideo, docCanvas);
        try {
            const saved = parseInt(localStorage.getItem(SOUND_VOL_KEY), 10);
            if (!Number.isNaN(saved) && saved >= 0 && saved <= 100 && volume) {
                volume.value = String(saved);
                sound.setVolume(saved / 100);
            }
        } catch (_) { if (window.ErrorManager && window.ErrorManager.logJSError) { window.ErrorManager.logJSError(_ instanceof Error ? _ : new Error(String(_)), { source: 'frontpage-home.js', context: 'catch' }); }}

        const render = () => {
            const mode = SOUND_MODES[sound.mode] || SOUND_MODES.focus;
            document.body.classList.toggle('mn-sound-active', sound.isActive);
            if (primaryToggle) {
                primaryToggle.setAttribute('aria-pressed', String(sound.isActive));
                primaryToggle.innerHTML = `<span class="fp-sound-led" aria-hidden="true"></span>${sound.isActive ? 'Stop sound' : 'Start sound'}`;
            }
            if (floatToggle) {
                floatToggle.textContent = sound.isActive ? `${mode.label} on` : 'Sound offline';
            }
            if (status) {
                if (sound.isActive && sound.docPlaying) {
                    status.textContent = mode.status + ' · dæmpet mens dokumentaren spiller · ' + Math.round(sound.volume * 100) + '%';
                } else if (sound.isActive) {
                    status.textContent = mode.status + ' · Soundbar analog: ' + Math.round(sound.volume * 100) + '%';
                } else {
                    status.textContent = 'Sound offline. Klik start for at aktivere.';
                }
            }
            updateSoundbarUI(sound.volume);
            modeButtons.forEach((button) => {
                const active = button.dataset.soundMode === sound.mode;
                button.classList.toggle('is-active', active);
                button.setAttribute('aria-pressed', String(active));
            });
        };

        const toggle = async () => {
            if (sound.isActive) {
                sound.stop();
                render();
                return;
            }
            try {
                await sound.start();
            } catch (err) { if (window.ErrorManager && window.ErrorManager.logJSError) { window.ErrorManager.logJSError(err instanceof Error ? err : new Error(String(err)), { source: 'frontpage-home.js', context: 'catch' }); }
                if (status) status.textContent = 'Sound kunne ikke starte i denne browser.';
                console.warn('[Frontpage] sound', err);
            }
            render();
        };

        if (primaryToggle) primaryToggle.addEventListener('click', toggle);
        if (floatToggle) floatToggle.addEventListener('click', toggle);
        if (volume) {
            const applyVol = () => {
                const lin = parseInt(volume.value, 10) / 100;
                sound.setVolume(lin);
                try { localStorage.setItem(SOUND_VOL_KEY, String(volume.value)); } catch (_) { if (window.ErrorManager && window.ErrorManager.logJSError) { window.ErrorManager.logJSError(_ instanceof Error ? _ : new Error(String(_)), { source: 'frontpage-home.js', context: 'catch' }); }}
                volume.setAttribute('aria-valuetext', volume.value + ' procent');
                updateSoundbarUI(lin);
                if (sound.isActive) sound.playPing(620 + lin * 420, 0.015);
            };
            applyVol();
            volume.addEventListener('input', applyVol);
        }

        const pwaDl = document.getElementById('fp-download-pwa');
        if (pwaDl) {
            pwaDl.addEventListener('click', (ev) => {
                if (window.__mnInstallPwa) {
                    ev.preventDefault();
                    window.__mnInstallPwa();
                }
            });
        }
        modeButtons.forEach((button) => {
            button.addEventListener('click', () => {
                sound.setMode(button.dataset.soundMode);
                render();
            });
        });
        const syncDocChrome = (kind) => {
            const docStatus = document.getElementById('fpDocStatus');
            if (docStatus) docStatus.textContent = sound.docStatusText;
            if (kind === 'tick') return;
            document.querySelectorAll('[data-doc-reel]').forEach((button) => {
                const id = button.dataset.docReel;
                const active = sound.docPlaying && (sound.docQueue ? id === 'all' : id === sound.docReel);
                button.classList.toggle('is-active', active);
                button.setAttribute('aria-pressed', String(active));
            });
            render();
        };
        sound.onDocChange = syncDocChrome;

        const startDoc = async (reel) => {
            try {
                await sound.playDocumentary(reel);
            } catch (err) { if (window.ErrorManager && window.ErrorManager.logJSError) { window.ErrorManager.logJSError(err instanceof Error ? err : new Error(String(err)), { source: 'frontpage-home.js', context: 'catch' }); }
                sound.docStatusText = 'Dokumentaren kunne ikke starte i denne browser.';
                sound.docPlaying = false;
                sound._syncDocScreen();
                sound.applyVolume();
                syncDocChrome('state');
            }
        };

        document.querySelectorAll('[data-doc-reel]').forEach((button) => {
            button.addEventListener('click', () => startDoc(button.dataset.docReel));
        });

        const playBtn = document.getElementById('fpDocPlay');
        const stopBtn = document.getElementById('fpDocStop');
        if (playBtn) {
            playBtn.addEventListener('click', () => {
                const preferred = sound.docReel || 'doc30';
                startDoc(preferred);
            });
        }
        if (stopBtn) {
            stopBtn.addEventListener('click', () => {
                sound.stopDocumentary();
                syncDocChrome('state');
            });
        }

        const likeBtn = document.getElementById('fpDocLike');
        const likeCountEl = document.getElementById('fpDocLikeCount');
        let paperLikes = 0;
        try {
            paperLikes = parseInt(localStorage.getItem(DOC_LIKE_KEY) || '0', 10) || 0;
        } catch (_) { if (window.ErrorManager && window.ErrorManager.logJSError) { window.ErrorManager.logJSError(_ instanceof Error ? _ : new Error(String(_)), { source: 'frontpage-home.js', context: 'catch' }); }}
        if (likeCountEl) likeCountEl.textContent = String(paperLikes);
        if (likeBtn) {
            likeBtn.addEventListener('click', () => {
                paperLikes += 1;
                try { localStorage.setItem(DOC_LIKE_KEY, String(paperLikes)); } catch (_) { if (window.ErrorManager && window.ErrorManager.logJSError) { window.ErrorManager.logJSError(_ instanceof Error ? _ : new Error(String(_)), { source: 'frontpage-home.js', context: 'catch' }); }}
                if (likeCountEl) likeCountEl.textContent = String(paperLikes);
                likeBtn.setAttribute('aria-pressed', 'true');
                sound.playPing(990, 0.018);
            });
        }

        const newsEl = document.getElementById('fpSoundNews');
        if (newsEl) {
            newsEl.innerHTML = SOUND_NEWS.map((n) => `<li><strong>${n.title}</strong>${n.body}</li>`).join('');
        }
        document.querySelectorAll('.fp-smart-card, .fp-agent-card, .fp-primary-action, .fp-secondary-action').forEach((el) => {
            el.addEventListener('mouseenter', () => sound.playPing(880, 0.012));
            el.addEventListener('focus', () => sound.playPing(880, 0.012));
        });
        render();
    }

    function readVisits() {
        try {
            const raw = localStorage.getItem(VISIT_KEY);
            return raw ? JSON.parse(raw) : {};
        } catch (_) { if (window.ErrorManager && window.ErrorManager.logJSError) { window.ErrorManager.logJSError(_ instanceof Error ? _ : new Error(String(_)), { source: 'frontpage-home.js', context: 'catch' }); }
            return {};
        }
    }

    function bumpVisit(path) {
        try {
            const v = readVisits();
            v[path] = (v[path] || 0) + 1;
            localStorage.setItem(VISIT_KEY, JSON.stringify(v));
        } catch (_) { if (window.ErrorManager && window.ErrorManager.logJSError) { window.ErrorManager.logJSError(_ instanceof Error ? _ : new Error(String(_)), { source: 'frontpage-home.js', context: 'catch' }); }}
    }

    function wireVisitTracking() {
        document.querySelectorAll('a[href^="/"]').forEach((a) => {
            a.addEventListener('click', () => {
                try {
                    const u = new URL(a.getAttribute('href'), window.location.origin);
                    bumpVisit(u.pathname);
                } catch (_) { if (window.ErrorManager && window.ErrorManager.logJSError) { window.ErrorManager.logJSError(_ instanceof Error ? _ : new Error(String(_)), { source: 'frontpage-home.js', context: 'catch' }); }}
            });
        });
    }

    const POOL = [
        { href: '/generator', label: 'Generator', icon: '🎬', tags: ['create', 'morning'] },
        { href: '/game', label: 'Game', icon: '🎮', tags: ['play', 'evening'] },
        { href: '/battle', label: 'Battle', icon: '⚔️', tags: ['compete'] },
        { href: '/economy/', label: 'MN2 Economy', icon: '💹', tags: ['economy', 'evening', 'progress'] },
        { href: '/wallets', label: 'Wallets', icon: '💾', tags: ['economy', 'account'] },
        { href: '/shop', label: 'Shop', icon: '🛒', tags: ['economy'] },
        { href: '/nft', label: 'NFT Hub', icon: '💎', tags: ['economy', 'collect'] },
        { href: '/exchange', label: 'Exchange', icon: '💱', tags: ['economy'] },
        { href: '/explorer', label: 'Explorer', icon: '🔎', tags: ['economy', 'explore'] },
        { href: '/profile', label: 'Profile', icon: '👤', tags: ['account'] },
        { href: '/quests', label: 'Quests', icon: '📜', tags: ['progress'] },
        { href: '/trophies', label: 'Trophies', icon: '🏆', tags: ['collect'] },
        { href: '/agents', label: 'AI Agents', icon: '🤖', tags: ['agents'] },
        { href: '/podcast', label: 'Podcast', icon: '🎙️', tags: ['read'] },
        { href: '/news', label: 'News', icon: '📰', tags: ['read'] },
        { href: '/library/', label: 'Library', icon: '📖', tags: ['read'] },
        { href: '/ops', label: 'Ops / Lab', icon: '🎛️', tags: ['agents', 'dev'] },
        { href: '/gallery', label: 'Gallery', icon: '🖼️', tags: ['create'] },
        { href: '/starmap25/', label: 'Star Map 25', icon: '🗺️', tags: ['explore'] },
    ];

    function hourTag() {
        const h = new Date().getHours();
        if (h >= 5 && h < 12) return 'morning';
        if (h >= 12 && h < 17) return 'day';
        if (h >= 17 && h < 23) return 'evening';
        return 'night';
    }

    function buildSmartLinks() {
        const el = document.getElementById('fp-smart-links');
        if (!el) return;

        const visits = readVisits();
        const ht = hourTag();

        const scored = POOL.map((p) => {
            let score = 0;
            const u = new URL(p.href, window.location.origin);
            score += (visits[u.pathname] || 0) * 3;
            if (p.tags && p.tags.includes(ht)) score += 2;
            if (ht === 'morning' && p.tags && p.tags.includes('create')) score += 1;
            if (ht === 'evening' && p.tags && p.tags.includes('play')) score += 1;
            return { ...p, score };
        });

        scored.sort((a, b) => b.score - a.score);

        const pick = [];
        const seen = new Set();
        for (const p of scored) {
            if (pick.length >= 6) break;
            if (seen.has(p.href)) continue;
            seen.add(p.href);
            pick.push(p);
        }

        const whyFor = (p) => {
            const u = new URL(p.href, window.location.origin);
            const n = visits[u.pathname] || 0;
            if (n >= 3) return 'Ofte brugt — hurtig genvej';
            if (p.tags && p.tags.includes(ht)) return 'Valgt til dit tidspunkt på dagen';
            if (p.href.indexOf('starmap') !== -1) return 'Kort over systemer';
            return 'Anbefalet på tværs af platformen';
        };

        el.innerHTML = `<div class="fp-smart-grid">${pick
            .map(
                (p) => `<a class="fp-smart-card" href="${p.href}">
            <span class="icon">${p.icon}</span>
            <span class="label">${p.label}</span>
            <span class="why">${whyFor(p)}</span>
        </a>`
            )
            .join('')}</div>`;
    }

    async function loadEconomyMonitor() {
        const pills = document.getElementById('fp-econ-pills');
        const board = document.getElementById('fp-econ-board');
        const feed = document.getElementById('fp-econ-feed');
        if (!pills && !board && !feed) return;
        try {
            const res = await fetch(`${BASE}/api/economy/monitor`).then((r) => r.json());
            if (pills) {
                const live = res.viewers_live || 0;
                const views = res.views_total || 0;
                const users = res.users_tracked || 0;
                pills.innerHTML = [
                    `<span class="fp-econ-pill">Watching ${live}</span>`,
                    `<span class="fp-econ-pill">Views ${views}</span>`,
                    `<span class="fp-econ-pill">Players ${users}</span>`,
                    `<span class="fp-econ-pill">Next: claim · tip · invite</span>`,
                ].join('');
            }
            if (board) {
                const weekly = res.weekly_highscore || [];
                const rows = weekly.length ? weekly : (res.highscore || []);
                const label = weekly.length ? 'week' : 'all-time';
                if (!rows.length) {
                    board.innerHTML = '<li class="fp-muted">No earners yet — <a href="/economy/">be first</a>.</li>';
                } else {
                    board.innerHTML = `<li class="fp-muted">Top ${label}</li>` + rows.slice(0, 5).map((r) => (
                        `<li><strong>#${r.rank} ${String(r.display_name || r.user_id || '').replace(/</g, '&lt;')}</strong> — ${Number((weekly.length ? r.weekly_earned_mn2 : r.earned_mn2) || 0).toFixed(4)} MN2 · streak ${r.streak_days || 0}</li>`
                    )).join('');
                }
            }
            if (feed) {
                const events = res.activity || [];
                if (!events.length) {
                    feed.innerHTML = '<li class="fp-muted">Live feed warming up…</li>';
                } else {
                    feed.innerHTML = events.slice(0, 6).map((ev) => {
                        const who = String(ev.display_name || ev.user_id || 'player').replace(/</g, '&lt;');
                        const amt = ev.amount_mn2 != null ? ` ${Number(ev.amount_mn2).toFixed(4)} MN2` : '';
                        return `<li>${String(ev.kind || 'event').replace(/</g, '&lt;')} · ${who}${amt}</li>`;
                    }).join('');
                }
            }
        } catch (err) {
            if (window.ErrorManager && window.ErrorManager.logJSError) {
                window.ErrorManager.logJSError(err instanceof Error ? err : new Error(String(err)), { source: 'frontpage-home.js', context: 'economy-monitor' });
            }
            if (pills) pills.innerHTML = '<span class="fp-econ-pill off">Economy offline</span>';
        }
    }

    async function loadNews() {
        const ul = document.getElementById('fp-news-list');
        if (!ul) return;
        ul.innerHTML = '<li class="fp-muted">Henter nyheder…</li>';
        try {
            const [platformRes, feedRes] = await Promise.all([
                fetch(`${BASE}/api/news/platform?limit=5`).then((r) => r.json()).catch((err) => {
                    if (window.ErrorManager && window.ErrorManager.logJSError) { window.ErrorManager.logJSError(err instanceof Error ? err : new Error(String(err)), { source: 'frontpage-home.js', context: 'catch' }); }
                    return { news: [] };
                }),
                fetch(`${BASE}/api/aggregators/intelligence/news?limit=5`).then((r) => r.json()).catch((err) => {
                    if (window.ErrorManager && window.ErrorManager.logJSError) { window.ErrorManager.logJSError(err instanceof Error ? err : new Error(String(err)), { source: 'frontpage-home.js', context: 'catch' }); }
                    return { news: [] };
                }),
            ]);
            const platform = (platformRes && platformRes.news) || [];
            const mergedPlatform = platform.filter((n) => (n.channel || n.category) !== 'profit').slice(0, 6);
            const external = (feedRes && feedRes.news) || [];
            if (!mergedPlatform.length && !external.length) {
                ul.innerHTML = '<li class="fp-muted">Ingen nyheder lige nu.</li>';
                return;
            }
            ul.textContent = '';
            mergedPlatform.forEach((n) => {
                const li = document.createElement('li');
                li.className = 'fp-news-platform';
                const a = document.createElement('a');
                a.href = n.href || '/news/';
                a.textContent = (n.title || 'Platform update');
                const meta = document.createElement('span');
                meta.className = 'fp-news-meta';
                meta.textContent = 'MasterNoder · ' + (n.date || '').slice(0, 10);
                li.appendChild(a);
                li.appendChild(meta);
                if (n.summary) {
                    const sum = document.createElement('span');
                    sum.className = 'fp-news-summary';
                    sum.textContent = n.summary;
                    li.appendChild(sum);
                }
                ul.appendChild(li);
            });
            if (mergedPlatform.length && external.length) {
                const sep = document.createElement('li');
                sep.className = 'fp-news-divider';
                sep.textContent = 'Tech feed';
                ul.appendChild(sep);
            }
            external.forEach((n) => {
                const li = document.createElement('li');
                const a = document.createElement('a');
                a.href = n.url || '#';
                a.target = '_blank';
                a.rel = 'noopener noreferrer';
                a.textContent = n.title || 'Uden titel';
                const meta = document.createElement('span');
                meta.className = 'fp-news-meta';
                const src = n.source || 'feed';
                const pub = (n.published || '').slice(0, 16);
                meta.textContent = `${src} · ${pub}`;
                li.appendChild(a);
                li.appendChild(meta);
                ul.appendChild(li);
            });
        } catch (_) { if (window.ErrorManager && window.ErrorManager.logJSError) { window.ErrorManager.logJSError(_ instanceof Error ? _ : new Error(String(_)), { source: 'frontpage-home.js', context: 'catch' }); }
            ul.innerHTML = '<li class="fp-muted">Nyheder midlertidigt utilgængelige.</li>';
        }
    }

    function escHtml(s) {
        return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
            return ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c];
        });
    }

    function voterId(key) {
        try {
            var id = localStorage.getItem(key);
            if (!id) {
                id = 'v' + Math.random().toString(36).slice(2, 10);
                localStorage.setItem(key, id);
            }
            return id;
        } catch (_) {
            return 'anon';
        }
    }

    class ProfitDaemonMonitor {
        constructor() {
            this.root = document.querySelector('.fp-profit-monitor');
            this._timer = null;
        }

        start() {
            if (!this.root) return;
            this.bindVotes();
            this.refresh();
            this._timer = setInterval(() => this.refresh(), 8000);
        }

        bindVotes() {
            var self = this;
            var localBtn = document.getElementById('fp-profit-vote-local');
            var subBtn = document.getElementById('fp-profit-vote-sub');
            var dcBtn = document.getElementById('fp-profit-vote-dc');
            if (localBtn) localBtn.onclick = function () { self.vote('local'); };
            if (subBtn) subBtn.onclick = function () { self.vote('youtube_subscriber'); };
            if (dcBtn) dcBtn.onclick = function () { self.vote('discord'); };
        }

        vote(audience) {
            var body = { voter: voterId('fp_profit_vote_' + audience), audience: audience };
            if (audience === 'youtube_subscriber') {
                body.self_attest_subscriber = true;
            }
            if (audience === 'discord') {
                body.discord_id = voterId('fp_profit_discord_id');
            }
            fetch(BASE + '/api/youtube/trade-stream-interest', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(body),
            })
                .then(function (r) { return r.json(); })
                .then(() => this.refresh())
                .catch(function (_) { /* ignore */ });
        }

        async refresh() {
            var self = this;
            try {
                var streamRes = await fetch(BASE + '/api/youtube/trade-stream-interest?with_trades=1');
                var stream = await streamRes.json();
                self.paintInterest(stream.interest || stream);
                self.paintFeed(stream.trades || []);
            } catch (_) {
                if (window.ErrorManager && window.ErrorManager.logJSError) {
                    window.ErrorManager.logJSError(_ instanceof Error ? _ : new Error(String(_)), {
                        source: 'frontpage-home.js',
                        context: 'profit-stream',
                    });
                }
                var feed = document.getElementById('fp-profit-feed');
                if (feed) feed.innerHTML = '<div class="fp-profit-empty">Trade stream unavailable.</div>';
            }
            try {
                var stRes = await fetch(BASE + '/api/profit-daemon/status');
                var st = await stRes.json();
                self.paintDaemon(st);
            } catch (_) {
                var dEl = document.getElementById('fp-profit-daemon');
                if (dEl) dEl.textContent = 'daemon offline';
            }
        }

        paintInterest(interest) {
            interest = interest || {};
            var audiences = interest.audiences || {};
            var local = audiences.local || {};
            var sub = audiences.youtube_subscriber || {};
            var dc = audiences.discord || {};
            var modeEl = document.getElementById('fp-profit-mode');
            var localEl = document.getElementById('fp-profit-votes-local');
            var subEl = document.getElementById('fp-profit-votes-sub');
            var dcEl = document.getElementById('fp-profit-votes-dc');
            if (localEl) {
                localEl.textContent = 'local ' + (local.votes || interest.local_votes || 0) + '/' + (local.threshold || interest.local_threshold || 5);
                localEl.className = 'fp-profit-pill' + (local.interested_enough ? ' hot' : '');
            }
            if (subEl) {
                subEl.textContent = 'subscribers ' + (sub.votes || interest.subscriber_votes || 0) + '/' + (sub.threshold || interest.subscriber_threshold || 5);
                subEl.className = 'fp-profit-pill yt' + (sub.interested_enough ? ' hot' : '');
            }
            if (dcEl) {
                dcEl.textContent = 'discord ' + (dc.votes || interest.discord_votes || 0) + '/' + (dc.threshold || interest.discord_threshold || 5);
                dcEl.className = 'fp-profit-pill dc' + (dc.interested_enough ? ' hot' : '');
            }
            if (modeEl) {
                modeEl.textContent = interest.interested_enough ? 'ready for YouTube' : 'collecting interest';
                modeEl.className = 'fp-profit-pill' + (interest.interested_enough ? ' hot' : '');
            }
        }

        paintDaemon(st) {
            st = st || {};
            var dEl = document.getElementById('fp-profit-daemon');
            var mode = st.mode || st.daemon_mode || '—';
            var profile = st.profile || '';
            var running = !!st.running;
            if (dEl) {
                dEl.textContent = (running ? (st.health || 'live') : 'idle') + ' · ' + String(mode)
                    + (profile ? ' · ' + profile : '');
                dEl.className = 'fp-profit-pill' + (running ? ' hot' : '');
            }
            var byName = {};
            var loops = st.loops || [];
            if (Array.isArray(loops)) {
                loops.forEach(function (row) {
                    if (row && row.loop) byName[row.loop] = row;
                });
            } else if (loops && typeof loops === 'object') {
                byName = loops;
            }
            var hl = st.highlights || {};
            var exchange = byName.exchange || {};
            var fast = byName.fast || {};
            var kpis = document.getElementById('fp-profit-kpis');
            if (!kpis) return;
            var ready = st.profit_readiness_pct;
            var rows = [
                ['Health', st.health || (running ? 'online' : 'offline')],
                ['Arb', hl.arb_exec || '—'],
                ['Best', hl.best_bps != null ? (Number(hl.best_bps).toFixed(1) + ' bps') : '—'],
                ['Fast', (fast.summary || exchange.summary || '—').toString().slice(0, 48)],
                ['Readiness', ready != null && ready !== '' ? (Number(ready).toFixed(0) + '%') : '—'],
            ];
            kpis.innerHTML = rows.map(function (r) {
                return '<div class="fp-profit-kpi"><div class="l">' + escHtml(r[0]) + '</div><div class="v">' + escHtml(r[1]) + '</div></div>';
            }).join('');
        }

        paintFeed(trades) {
            var el = document.getElementById('fp-profit-feed');
            if (!el) return;
            var rows = (trades || []).slice().reverse().slice(0, 20);
            if (!rows.length) {
                el.innerHTML = '<div class="fp-profit-empty">Waiting for live fills…</div>';
                return;
            }
            el.innerHTML = rows.map(function (r) {
                var dlt = Number(r.delta_usd || 0);
                var cls = dlt > 0 ? 'pos' : (dlt < 0 ? 'neg' : '');
                var ts = String(r.ts || '').replace('T', ' ').slice(11, 19);
                return '<div class="fp-profit-row"><div class="t">' + escHtml(ts) + '</div><div class="m"><span class="tag">'
                    + escHtml(r.strategy || 'trade') + '</span>' + escHtml(r.message || '') + '</div><div class="d ' + cls + '">'
                    + (dlt ? ((dlt > 0 ? '+' : '') + dlt.toFixed(2)) : '—') + '</div></div>';
            }).join('');
        }
    }

    document.addEventListener('DOMContentLoaded', () => {
        buildSmartLinks();
        wireVisitTracking();
        wireSoundSystem();
        const runWhenIdle = (fn) => {
            if (typeof requestIdleCallback !== 'undefined') {
                requestIdleCallback(fn, { timeout: 4000 });
            } else {
                setTimeout(fn, 300);
            }
        };
        runWhenIdle(() => {
            loadNews();
            loadEconomyMonitor();
            const sm = new StarMap4D('fp-starmap4d');
            sm.load();
            const mon = new ProfitDaemonMonitor();
            mon.start();
        });
        setInterval(loadEconomyMonitor, 30000);
    });
})();
