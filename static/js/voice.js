/*
 * Offline voice query.
 * The browser records the mic (MediaRecorder) and posts the clip to /api/transcribe, where a
 * local Whisper model turns it into text. No audio is sent to any cloud service.
 *
 * States: idle -> starting -> recording -> transcribing -> idle.
 * The button is disabled while starting/transcribing, so a double click cannot open two mics.
 * One getUserMedia stream feeds both the recorder and the level meter (no device conflict).
 */
(function () {
    'use strict';

    const SILENCE_STOP_MS = 2000;     // stop after this much quiet once speech was heard
    const NO_SPEECH_STOP_MS = 7000;   // give up if nothing is said at all
    const MAX_RECORD_MS = 30000;      // hard cap per question
    const SPEECH_LEVEL = 0.04;        // RMS level counted as speech (0..1)

    const el = (id) => document.getElementById(id);
    let state = 'idle';
    let session = null;               // everything owned by the current recording

    function setState(next, message, tone) {
        state = next;
        const btn = el('mic-btn');
        const icon = el('mic-icon');
        const banner = el('voice-status-banner');
        const text = el('voice-status-text');
        if (btn) {
            btn.disabled = next === 'starting' || next === 'transcribing';
            btn.classList.toggle('recording', next === 'recording');
            btn.setAttribute('aria-pressed', next === 'recording' ? 'true' : 'false');
            btn.title = next === 'recording' ? 'Stop recording' : 'Ask by voice (offline)';
        }
        if (icon) {
            icon.className = {
                starting: 'fa-solid fa-spinner fa-spin',
                recording: 'fa-solid fa-stop',
                transcribing: 'fa-solid fa-spinner fa-spin',
            }[next] || 'fa-solid fa-microphone';
        }
        if (banner && text) {
            banner.hidden = !message;
            banner.dataset.tone = tone || 'info';
            text.textContent = message || '';
        }
        const meter = el('voice-meter');
        if (meter) meter.hidden = next !== 'recording';
    }

    function showError(message) {
        setState('idle', message, 'error');
        clearTimeout(showError.timer);
        showError.timer = setTimeout(() => { if (state === 'idle') setState('idle', ''); }, 7000);
    }

    function errorMessage(err) {
        const name = err && err.name;
        if (name === 'NotAllowedError' || name === 'SecurityError') {
            return 'Microphone blocked. Allow microphone access for this site in the browser address bar, then try again.';
        }
        if (name === 'NotFoundError' || name === 'OverconstrainedError') {
            return 'No microphone found. Plug one in or enable it in system sound settings.';
        }
        if (name === 'NotReadableError') {
            return 'The microphone is busy in another app. Close it there and try again.';
        }
        return 'Could not start the microphone: ' + ((err && err.message) || 'unknown error');
    }

    function pickMimeType() {
        const options = ['audio/webm;codecs=opus', 'audio/webm', 'audio/ogg;codecs=opus', 'audio/mp4'];
        return options.find((t) => window.MediaRecorder && MediaRecorder.isTypeSupported(t)) || '';
    }

    function updateMeter(level) {
        const pct = Math.min(100, Math.round(level * 400));
        const bar = el('mic-volume-bar');
        if (bar) bar.style.width = pct + '%';
    }

    function releaseSession(s) {
        if (!s) return;
        cancelAnimationFrame(s.raf);
        clearTimeout(s.maxTimer);
        if (s.stream) s.stream.getTracks().forEach((t) => t.stop());
        if (s.audioCtx && s.audioCtx.state !== 'closed') s.audioCtx.close().catch(() => {});
        updateMeter(0);
    }

    function watchLevels(s) {
        const data = new Float32Array(s.analyser.fftSize);
        const tick = () => {
            if (session !== s || s.stopping) return;
            s.analyser.getFloatTimeDomainData(data);
            let sum = 0;
            for (let i = 0; i < data.length; i++) sum += data[i] * data[i];
            const rms = Math.sqrt(sum / data.length);
            updateMeter(rms);
            const now = performance.now();
            if (rms > SPEECH_LEVEL) {
                s.heardSpeech = true;
                s.lastSpeechAt = now;
            }
            const quietFor = now - s.lastSpeechAt;
            if ((s.heardSpeech && quietFor > SILENCE_STOP_MS) || (!s.heardSpeech && quietFor > NO_SPEECH_STOP_MS)) {
                stop();
                return;
            }
            s.raf = requestAnimationFrame(tick);
        };
        s.raf = requestAnimationFrame(tick);
    }

    async function start() {
        if (state !== 'idle') return;
        if (!window.isSecureContext) {
            showError('Voice needs a secure page. Open the app at http://localhost or over HTTPS.');
            return;
        }
        setState('starting', 'Starting microphone...');
        const s = { chunks: [], heardSpeech: false, lastSpeechAt: performance.now(), stopping: false };
        session = s;
        try {
            s.stream = await navigator.mediaDevices.getUserMedia({
                audio: { echoCancellation: true, noiseSuppression: true, channelCount: 1 },
            });
        } catch (err) {
            session = null;
            showError(errorMessage(err));
            return;
        }
        if (session !== s) { releaseSession(s); return; }

        const mimeType = pickMimeType();
        s.recorder = new MediaRecorder(s.stream, mimeType ? { mimeType } : undefined);
        s.recorder.ondataavailable = (e) => { if (e.data && e.data.size) s.chunks.push(e.data); };
        s.recorder.onstop = () => finish(s);

        const Ctx = window.AudioContext || window.webkitAudioContext;
        if (Ctx) {
            s.audioCtx = new Ctx();
            s.analyser = s.audioCtx.createAnalyser();
            s.analyser.fftSize = 2048;
            s.audioCtx.createMediaStreamSource(s.stream).connect(s.analyser);
            watchLevels(s);
        } else {
            s.heardSpeech = true;  // no level meter available: let Whisper decide
        }
        s.recorder.start(250);
        s.maxTimer = setTimeout(stop, MAX_RECORD_MS);
        setState('recording', 'Listening... ask your question. Recording stops when you pause.');
    }

    function stop() {
        const s = session;
        if (!s || s.stopping || state !== 'recording') return;
        s.stopping = true;
        setState('transcribing', 'Transcribing on this computer...');
        try {
            s.recorder.stop();   // onstop -> finish(s)
        } catch (e) {
            finish(s);
        }
    }

    async function finish(s) {
        releaseSession(s);
        if (session !== s) return;
        session = null;

        if (!s.heardSpeech) {
            showError('No speech detected. Click the mic and speak a little louder.');
            return;
        }
        const blob = new Blob(s.chunks, { type: (s.recorder && s.recorder.mimeType) || 'audio/webm' });
        const form = new FormData();
        form.append('audio', blob, 'question.' + (blob.type.includes('ogg') ? 'ogg' : blob.type.includes('mp4') ? 'm4a' : 'webm'));

        let payload;
        try {
            const res = await fetch('/api/transcribe', { method: 'POST', body: form });
            payload = await res.json().catch(() => ({}));
            if (!res.ok) throw new Error(payload.message || ('Server returned ' + res.status));
        } catch (err) {
            showError('Transcription failed: ' + err.message);
            return;
        }

        const spoken = (payload.text || '').trim();
        if (!spoken) {
            showError('Could not make out any words. Please try again.');
            return;
        }
        const input = el('query-input');
        if (input) {
            const existing = input.value.trim();
            input.value = existing ? existing + ' ' + spoken : spoken;
            input.dispatchEvent(new Event('input', { bubbles: true }));
            input.focus();
        }
        setState('idle', 'Heard: "' + spoken + '"', 'success');
        setTimeout(() => { if (state === 'idle') setState('idle', ''); }, 4000);

        if (autoSubmitEnabled()) {
            const formEl = el('qa-form');
            if (formEl) formEl.requestSubmit ? formEl.requestSubmit() : formEl.dispatchEvent(new Event('submit', { cancelable: true }));
        }
    }

    function autoSubmitEnabled() {
        try { return localStorage.getItem('app_voice_autosubmit') !== 'false'; } catch (e) { return true; }
    }

    function toggle() {
        if (state === 'idle') start();
        else if (state === 'recording') stop();
    }

    document.addEventListener('DOMContentLoaded', () => {
        const btn = el('mic-btn');
        if (!btn) return;
        const supported = !!(navigator.mediaDevices && navigator.mediaDevices.getUserMedia && window.MediaRecorder);
        if (!supported) {
            btn.disabled = true;
            btn.title = 'Voice input is not supported in this browser';
            return;
        }
        btn.addEventListener('click', toggle);
        document.addEventListener('keydown', (e) => {
            if (e.key === 'Escape' && state === 'recording') stop();
        });
    });

    window.VoiceQuery = { start, stop, get state() { return state; } };
})();
