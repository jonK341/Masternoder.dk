/**
 * Home: smart links, intelligence news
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
            noise: 0.055, // pragma: allowlist secret
            beatMs: 2200,
            beatFreq: 740,
        },
        stars: {
            label: 'Star pulse',
            status: 'Star pulse online: lysere arpeggio til Star Map og navigation.',
            wave: 'triangle',
            tones: [136, 272, 408],
            filter: 1380,
            noise: 0.04, // pragma: allowlist secret
            beatMs: 980,
            beatFreq: 1080,
        },
        battle: {
            label: 'Battle drive',
            status: 'Battle drive online: dybere motor og hurtigere battle-puls.',
            wave: 'sawtooth',
            tones: [55, 110, 165],
            filter: 620,
            noise: 0.075, // pragma: allowlist secret
            beatMs: 560,
            beatFreq: 320,
        },
        harbour: {
            label: 'Harbour wash',
            status: 'Harbour wash: salt-spray drone and low dock pulse.',
            wave: 'sine',
            tones: [64, 128, 192, 256],
            filter: 540,
            noise: 0.09, // pragma: allowlist secret
            beatMs: 1700,
            beatFreq: 420,
        },
        storm: {
            label: 'Storm bed',
            status: 'Storm bed: darker roar with fast lightning ticks.',
            wave: 'sawtooth',
            tones: [48, 96, 144],
            filter: 480,
            noise: 0.12, // pragma: allowlist secret
            beatMs: 420,
            beatFreq: 280,
        },
        neon: {
            label: 'Neon grid',
            status: 'Neon grid: bright square-edge hum and city ticks.',
            wave: 'square',
            tones: [110, 220, 330],
            filter: 1600,
            noise: 0.05, // pragma: allowlist secret
            beatMs: 720,
            beatFreq: 1320,
        },
        drone: {
            label: 'Deep drone',
            status: 'Deep drone: slow sub-bed for long takes.',
            wave: 'sine',
            tones: [40, 80, 120],
            filter: 360,
            noise: 0.035, // pragma: allowlist secret
            beatMs: 2600,
            beatFreq: 180,
        },
        pulse: {
            label: 'Signal pulse',
            status: 'Signal pulse: mid-tempo radar pings.',
            wave: 'triangle',
            tones: [98, 196, 294],
            filter: 980,
            noise: 0.06, // pragma: allowlist secret
            beatMs: 640,
            beatFreq: 880,
        },
        market: {
            label: 'Market chatter',
            status: 'Market chatter: brighter noise bed and quick ticks.',
            wave: 'triangle',
            tones: [150, 225, 300],
            filter: 1700,
            noise: 0.08, // pragma: allowlist secret
            beatMs: 380,
            beatFreq: 1240,
        },
        fog: {
            label: 'Fog pad',
            status: 'Fog pad: soft filtered air and distant tone.',
            wave: 'sine',
            tones: [72, 108, 144],
            filter: 420,
            noise: 0.07, // pragma: allowlist secret
            beatMs: 2100,
            beatFreq: 360,
        },
        chrome: {
            label: 'Chrome ring',
            status: 'Chrome ring: metallic mid tones and tight beat.',
            wave: 'sawtooth',
            tones: [82, 164, 246],
            filter: 1100,
            noise: 0.045, // pragma: allowlist secret
            beatMs: 880,
            beatFreq: 990,
        },
        rain: {
            label: 'Rain sheet',
            status: 'Rain sheet: dense noise veil with soft drip tones.',
            wave: 'sine',
            tones: [58, 116, 174],
            filter: 700,
            noise: 0.14, // pragma: allowlist secret
            beatMs: 520,
            beatFreq: 510,
        },
        ember: {
            label: 'Ember glow',
            status: 'Ember glow: warm low crackle and slow pulse.',
            wave: 'sawtooth',
            tones: [52, 78, 104],
            filter: 500,
            noise: 0.085, // pragma: allowlist secret
            beatMs: 1400,
            beatFreq: 240,
        },
        signal: {
            label: 'Green signal',
            status: 'Green signal: control-room tones and system ticks.',
            wave: 'square',
            tones: [88, 176, 264],
            filter: 1250,
            noise: 0.05, // pragma: allowlist secret
            beatMs: 760,
            beatFreq: 760,
        },
        ocean: {
            label: 'Ocean swell',
            status: 'Ocean swell: wide pad and slow swell beats.',
            wave: 'sine',
            tones: [44, 66, 88, 132],
            filter: 390,
            noise: 0.1, // pragma: allowlist secret
            beatMs: 1900,
            beatFreq: 220,
        },
        voice_soft: {
            label: 'Soft voice bed',
            status: 'Soft voice bed: camgirl-soft pad under narration.',
            wave: 'sine',
            tones: [98, 147, 196],
            filter: 900,
            noise: 0.03, // pragma: allowlist secret
            beatMs: 1600,
            beatFreq: 520,
        },
        voice_bright: {
            label: 'Bright voice bed',
            status: 'Bright voice bed: lighter bed for bright narration.',
            wave: 'triangle',
            tones: [130, 196, 262],
            filter: 1500,
            noise: 0.035, // pragma: allowlist secret
            beatMs: 900,
            beatFreq: 980,
        },
        voice_deep: {
            label: 'Deep voice bed',
            status: 'Deep voice bed: darker pad under deep narration.',
            wave: 'sawtooth',
            tones: [55, 82, 110],
            filter: 480,
            noise: 0.05, // pragma: allowlist secret
            beatMs: 1400,
            beatFreq: 260,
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

        /** Apply a film-pipeline sound id; starts bed if already live or forceStart. */ // pragma: allowlist secret
        applyFilmSound(mode, forceStart) {
            if (!SOUND_MODES[mode]) return false; // pragma: allowlist secret
            this.mode = mode;
            if (this.isActive) {
                this.rebuild();
                this.playPing(SOUND_MODES[mode].beatFreq || 900, 0.03);
                return true; // pragma: allowlist secret
            }
            if (forceStart) {
                return this.start().then(() => {
                    this.rebuild();
                    this.playPing(SOUND_MODES[mode].beatFreq || 900, 0.03);
                    return true; // pragma: allowlist secret
                }).catch(() => false); // pragma: allowlist secret
            }
            return false; // pragma: allowlist secret
        }

        listModes() {
            return Object.keys(SOUND_MODES);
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
        window.MnFrontpageSound = sound;
        window.MnSoundModes = SOUND_MODES;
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
        document.querySelectorAll('.fp-smart-card, .fp-podcast-card, .fp-primary-action, .fp-secondary-action').forEach((el) => {
            el.addEventListener('mouseenter', () => sound.playPing(880, 0.012));
            el.addEventListener('focus', () => sound.playPing(880, 0.012));
        });
        window.addEventListener('mn-film-fx-sound', (ev) => {
            const detail = (ev && ev.detail) || {};
            const mode = detail.sound || detail.mode;
            if (!mode) return;
            sound.applyFilmSound(mode, !!detail.forceStart);
            render();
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

    function fetchJsonTimed(url, ms) {
        const ctrl = typeof AbortController !== 'undefined' ? new AbortController() : null;
        const timer = ctrl ? setTimeout(function () { try { ctrl.abort(); } catch (_) {} }, ms || 1200) : null;
        return fetch(url, ctrl ? { signal: ctrl.signal } : undefined)
            .then(function (r) { return r.json(); })
            .catch(function () {
                if (window.ErrorManager && window.ErrorManager.logJSError) {
                    window.ErrorManager.logJSError(new Error('caught'), { source: 'frontpage-home.js', context: 'fetchJsonTimed' });
                }
                return null;
            })
            .finally(function () { if (timer) clearTimeout(timer); });
    }

    function appendPlatformNewsItems(ul, items) {
        items.forEach(function (n) {
            const li = document.createElement('li');
            li.className = 'fp-news-platform';
            const a = document.createElement('a');
            a.href = n.href || '/news/';
            a.textContent = n.title || 'Platform update';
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
    }

    function appendExternalNewsItems(ul, items) {
        if (!items.length) return;
        if (ul.children.length) {
            const sep = document.createElement('li');
            sep.className = 'fp-news-divider';
            sep.textContent = 'Tech feed';
            ul.appendChild(sep);
        }
        items.forEach(function (n) {
            const li = document.createElement('li');
            const a = document.createElement('a');
            a.href = n.url || '#';
            a.target = '_blank';
            a.rel = 'noopener noreferrer';
            a.textContent = n.title || 'Uden titel';
            const meta = document.createElement('span');
            meta.className = 'fp-news-meta';
            meta.textContent = (n.source || 'feed') + ' · ' + (n.published || '').slice(0, 16);
            li.appendChild(a);
            li.appendChild(meta);
            ul.appendChild(li);
        });
    }

    async function loadNews() {
        const ul = document.getElementById('fp-news-list');
        if (!ul) return;
        ul.innerHTML = '<li class="fp-muted">Henter nyheder…</li>';
        try {
            const platformRes = await fetchJsonTimed(`${BASE}/api/news/platform?limit=8`, 2400);
            const platform = ((platformRes && platformRes.news) || []).filter(
                (n) => (n.channel || n.category) !== 'profit'
            ).slice(0, 8);

            ul.textContent = '';
            if (!platform.length) {
                ul.innerHTML = '<li class="fp-muted">Ingen platform-nyheder lige nu.</li>';
            } else {
                appendPlatformNewsItems(ul, platform);
            }

            fetchJsonTimed(`${BASE}/api/aggregators/intelligence/news?limit=4`, 900).then(function (feedRes) {
                const external = (feedRes && feedRes.news) || [];
                if (!external.length) return;
                if (!platform.length) ul.textContent = '';
                appendExternalNewsItems(ul, external.slice(0, 4));
            });
        } catch (_) {
            if (window.ErrorManager && window.ErrorManager.logJSError) {
                window.ErrorManager.logJSError(_ instanceof Error ? _ : new Error(String(_)), { source: 'frontpage-home.js', context: 'catch' });
            }
            ul.innerHTML = '<li class="fp-muted">Nyheder midlertidigt utilgængelige.</li>';
        }
    }

    async function loadPodcastPanel() {
        const host = document.getElementById('fp-podcast-latest');
        if (!host) return;
        host.innerHTML = '<p class="fp-muted">Henter podcast…</p>';
        const data = await fetchJsonTimed(`${BASE}/api/podcast/portal-lines?site=home&lite=1`, 2000);
        if (!data || !data.success) {
            host.innerHTML = '<p class="fp-muted">Podcast portal klar — åbn for episodes &amp; komment.</p>';
            return;
        }
        const bits = [];
        if (data.latest_episode && data.latest_episode.title) {
            bits.push(
                '<p class="fp-podcast-latest-line">🎙️ <a href="/podcast#episodes">' +
                String(data.latest_episode.title).replace(/</g, '&lt;') +
                '</a></p>'
            );
        }
        if (data.latest_news && data.latest_news.title) {
            bits.push(
                '<p class="fp-podcast-latest-line">📰 <a href="/podcast#news">' +
                String(data.latest_news.title).replace(/</g, '&lt;') +
                '</a> <span class="fp-muted">· komment + MN2</span></p>'
            );
        }
        if (data.line) {
            bits.push('<p class="fp-podcast-portal-line">' + String(data.line).replace(/</g, '&lt;') + '</p>');
        }
        host.innerHTML = bits.join('') || '<p class="fp-muted">Podcast portal klar.</p>';
    }

    const SEGMENTUM_INDEX = {
        Solar: 0,
        Obscurus: 1,
        Pacificus: 2,
        Tempestus: 3,
        Ultima: 4,
        Unknown: 5,
    };

    function segmentumPhase(seg) {
        const k = SEGMENTUM_INDEX[seg] != null ? SEGMENTUM_INDEX[seg] : 5;
        return (k / 6) * Math.PI * 2;
    }

    function rotate4D(x, y, z, w, a1, a2) {
        const c1 = Math.cos(a1);
        const s1 = Math.sin(a1);
        let x1 = x * c1 - z * s1;
        let y1 = y;
        let z1 = x * s1 + z * c1;
        let w1 = w;

        const c2 = Math.cos(a2);
        const s2 = Math.sin(a2);
        const y2 = y1 * c2 - w1 * s2;
        const w2 = y1 * s2 + w1 * c2;
        return { x: x1, y: y2, z: z1, w: w2 };
    }

    function stereographic3(x, y, z, w) {
        const denom = 1.0001 - w;
        return { x: x / denom, y: y / denom, z: z / denom };
    }

    function dprScale(W) {
        return Math.min(W / 400, 1.8);
    }

    class StarMap4D {
        constructor(canvasId) {
            this.canvas = document.getElementById(canvasId);
            this.points = [];
            this.slider = document.getElementById('fp-starmap-w');
            this.t0 = performance.now();
            this._raf = null;
            window.addEventListener('resize', () => this.resize());
        }

        resize() {
            if (!this.canvas) return;
            const rect = this.canvas.getBoundingClientRect();
            const dpr = Math.min(window.devicePixelRatio || 1, 2);
            const w = Math.max(320, Math.floor(rect.width * dpr));
            const h = Math.floor(Math.max(260, rect.width * 0.42) * dpr);
            this.canvas.width = w;
            this.canvas.height = h;
        }

        async load() {
            if (!this.canvas) return;
            try {
                const res = await fetch(`${BASE}/api/star-map/25`);
                const data = await res.json();
                const sm = data && data.star_map_25;
                this.points = (sm && sm.points) || [];
            } catch (_) { if (window.ErrorManager && window.ErrorManager.logJSError) { window.ErrorManager.logJSError(_ instanceof Error ? _ : new Error(String(_)), { source: 'frontpage-home.js', context: 'catch' }); }
                this.points = [];
            }
            this.resize();
            this.startLoop();
        }

        startLoop() {
            if (this._raf) cancelAnimationFrame(this._raf);
            const tick = () => {
                this.drawFrame();
                this._raf = requestAnimationFrame(tick);
            };
            this._raf = requestAnimationFrame(tick);
        }

        drawFrame() {
            if (!this.canvas) return;
            const ctx = this.canvas.getContext('2d');
            const W = this.canvas.width;
            const H = this.canvas.height;
            if (W < 8 || H < 8) return;

            ctx.fillStyle = '#06060c';
            ctx.fillRect(0, 0, W, H);

            const cx = W * 0.5;
            const cy = H * 0.52;
            const scale = Math.min(W, H) * 0.22;

            const wSlider = this.slider ? parseInt(this.slider.value, 10) / 100 : 0.5;
            const t = (performance.now() - this.t0) / 1000;
            const a1 = t * 0.35 + wSlider * Math.PI;
            const a2 = t * 0.22 + wSlider * Math.PI * 0.5;

            if (!this.points.length) {
                ctx.fillStyle = 'rgba(255,255,255,0.5)';
                ctx.font = '14px system-ui,sans-serif';
                ctx.textAlign = 'center';
                ctx.fillText('Ingen stjernedata — tjek /api/star-map/25', cx, cy);
                ctx.textAlign = 'start';
                return;
            }

            const n = this.points.length;
            const ds = dprScale(W);
            this.points.forEach((p, i) => {
                const base = segmentumPhase(p.segmentum || 'Unknown');
                const u = i / n;
                const theta = base + u * Math.PI * 2;
                const phi = Math.acos(2 * u - 1) * 0.92;
                const r = 0.55 + (p.point_value || 10) / 40 * 0.25;
                const x = r * Math.sin(phi) * Math.cos(theta);
                const y = r * Math.sin(phi) * Math.sin(theta);
                const z = r * Math.cos(phi);
                const w4 = (u * 2 - 1) * 0.65 + (wSlider - 0.5) * 0.4;

                const q = rotate4D(x, y, z, w4, a1, a2);
                const proj = stereographic3(q.x, q.y, q.z, q.w);

                const px = cx + proj.x * scale;
                const py = cy + proj.y * scale;
                const size = 3.2 + ((p.point_value || 10) / 18) * ds;
                const hue = 140 + wSlider * 80 + (p.index || i) * 3;

                ctx.beginPath();
                ctx.arc(px, py, size, 0, Math.PI * 2);
                ctx.fillStyle = `hsla(${hue % 360}, 75%, 58%, 0.92)`;
                ctx.fill();
                ctx.strokeStyle = 'rgba(255,255,255,0.25)';
                ctx.lineWidth = 1;
                ctx.stroke();

                if (W > 700 && i < 18) {
                    ctx.font = `${10 * (W / 900)}px system-ui, sans-serif`;
                    ctx.fillStyle = 'rgba(230,240,255,0.5)';
                    const name = (p.name || p.id || '').slice(0, 22);
                    ctx.fillText(name, px + size + 2, py + 3);
                }
            });

            ctx.fillStyle = 'rgba(200,200,255,0.45)';
            ctx.font = `${11 * (W / 900)}px system-ui`;
            ctx.fillText('4D → stereographic 3D · tid (w) roterer hyper-rummet', 12, H - 12);
        }
    }

    document.addEventListener('DOMContentLoaded', () => {
        buildSmartLinks();
        wireVisitTracking();
        wireSoundSystem();
        loadNews();
        loadPodcastPanel();
        const runWhenIdle = (fn) => {
            if (typeof requestIdleCallback !== 'undefined') {
                requestIdleCallback(fn, { timeout: 4000 });
            } else {
                setTimeout(fn, 300);
            }
        };
        runWhenIdle(() => {
            loadEconomyMonitor();
            const sm = new StarMap4D('fp-starmap4d');
            sm.load();
        });
        setInterval(loadEconomyMonitor, 30000);
    });
})();
