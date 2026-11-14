/*
 * Q&A Studio: streams answers from /api/stream_query (Server-Sent Events over fetch),
 * renders sanitized markdown, shows source files, then hands the answer to the trust layer.
 * Page settings come from the JSON block #page-config rendered by the template.
 */
(function () {
    'use strict';

    const CONFIG = (() => {
        try { return JSON.parse(document.getElementById('page-config').textContent); } catch (e) { return {}; }
    })();
    const $ = (id) => document.getElementById(id);
    const esc = (v) => window.SafeHtml.escapeHtml(v);
    const md = (text) => window.SafeHtml.renderMarkdown(text);

    if (window.marked && window.marked.setOptions) window.marked.setOptions({ gfm: true, breaks: true });

    // "Student_1,Student_2" -> "Student_1, Student_2"
    const tidy = (text) => (text || '').replace(/,([^\s\d])/g, ', $1');

    function storage(key, fallback) {
        try { const v = localStorage.getItem(key); return v === null ? fallback : v; } catch (e) { return fallback; }
    }

    /* ---------------- Layout ---------------- */
    function toggleParametersPanel() {
        const container = $('qa-container');
        if (!container) return;
        container.classList.toggle('panel-collapsed');
        try { localStorage.setItem('qa_panel_collapsed', container.classList.contains('panel-collapsed') ? '1' : '0'); } catch (e) { /* ignore */ }
    }

    const MODE_TITLES = {
        rag: 'Answer from your documents',
        direct: 'Direct model answer (no documents)',
        search_only: 'Matching document passages',
        fact_check: 'Fact-check against your documents',
    };

    function setMode(mode, evt) {
        const input = $('selected-mode');
        if (input) input.value = mode;
        document.querySelectorAll('.mode-btn').forEach((btn) => btn.classList.remove('active'));
        if (evt && evt.currentTarget) evt.currentTarget.classList.add('active');
        const title = $('card-mode-title');
        if (title) title.textContent = MODE_TITLES[mode] || '';
        const box = $('query-input');
        if (box) box.placeholder = mode === 'fact_check'
            ? 'Paste a statement to check, e.g. "Students with 3 backlogs can sit for the Apex drive"'
            : 'Ask any question about your local database documents, circulars, or placement criteria...';
    }

    /* ---------------- Document scope ----------------
     * The same file can appear twice (scope chips + side panel). Both copies are kept in sync. */
    function selectedSources() {
        const set = new Set();
        document.querySelectorAll('.doc-source-checkbox:checked').forEach((cb) => set.add(cb.value));
        return Array.from(set);
    }

    function syncScopeUI() {
        const chosen = new Set(selectedSources());
        document.querySelectorAll('.doc-source-checkbox').forEach((cb) => {
            cb.checked = chosen.has(cb.value);
            const chip = cb.closest('.scope-doc-chip');
            if (chip) chip.classList.toggle('selected', cb.checked);
        });
        const allBtn = $('btn-select-all-docs');
        if (allBtn) allBtn.classList.toggle('active', chosen.size === 0);
        const label = $('scope-status-label');
        if (label) {
            const list = Array.from(chosen);
            label.textContent = list.length === 0 ? 'All files' : list.length === 1 ? '1 file: ' + list[0] : list.length + ' files selected';
            label.dataset.state = list.length === 0 ? 'all' : list.length === 1 ? 'one' : 'many';
        }
    }

    function onScopeDocChange(evt) {
        const changed = evt && evt.target;
        if (changed && changed.classList.contains('doc-source-checkbox')) {
            document.querySelectorAll('.doc-source-checkbox').forEach((cb) => {
                if (cb.value === changed.value) cb.checked = changed.checked;
            });
        }
        syncScopeUI();
    }

    function clearAllScopeDocs() {
        document.querySelectorAll('.doc-source-checkbox').forEach((cb) => { cb.checked = false; });
        syncScopeUI();
    }

    /* ---------------- Rendering ---------------- */
    function fileIcon(name) {
        const ext = String(name).split('.').pop().toLowerCase();
        if (ext === 'pdf') return 'fa-file-pdf';
        if (['csv', 'xlsx', 'xls'].includes(ext)) return 'fa-file-excel';
        if (['doc', 'docx'].includes(ext)) return 'fa-file-word';
        if (ext === 'json') return 'fa-file-code';
        return 'fa-file-lines';
    }

    function renderCitations(citations) {
        const container = $('citations-container');
        const list = $('citation-list');
        if (!container || !list || CONFIG.isStudent) return;
        const pagesBySource = new Map();
        (citations || []).forEach((c) => {
            if (!c || !c.source) return;
            // SQL citations name several files at once ("a.xlsx, b.csv")
            String(c.source).split(',').map((s) => s.trim()).filter(Boolean).forEach((src) => {
                if (!pagesBySource.has(src)) pagesBySource.set(src, new Set());
                if (c.kind !== 'sql' && c.page !== undefined && c.page !== null && c.page !== '') pagesBySource.get(src).add(c.page);
            });
        });
        if (!pagesBySource.size) { container.hidden = true; return; }
        const count = $('citation-count');
        if (count) count.textContent = pagesBySource.size;
        list.innerHTML = Array.from(pagesBySource.entries()).map(([src, pageSet]) => {
            const pages = Array.from(pageSet).sort((a, b) => a - b);
            const pageText = pages.length ? (pages.length === 1 ? 'Page ' + pages[0] : 'Pages ' + pages.join(', ')) : '';
            return '<a href="/documents/view/' + encodeURIComponent(src) + '" target="_blank" rel="noopener" class="citation-file-badge" title="Open ' + esc(src) + '">' +
                '<i class="fa-solid ' + fileIcon(src) + '"></i><strong>' + esc(src) + '</strong>' +
                (pageText ? '<span class="file-pages">' + esc(pageText) + '</span>' : '') +
                '<i class="fa-solid fa-arrow-up-right-from-square citation-open"></i></a>';
        }).join('');
        const sql = (citations || []).find((c) => c.kind === 'sql' && c.sql);
        const sqlBox = $('citation-sql');
        if (sqlBox) {
            sqlBox.hidden = !sql;
            const code = sqlBox.querySelector('code');
            if (sql && code) code.textContent = sql.sql;
        }
        container.hidden = false;
    }

    function setBusy(busy) {
        const btn = $('submit-btn');
        const icon = $('btn-icon');
        const text = $('btn-text');
        if (btn) btn.disabled = busy;
        if (icon) icon.className = busy ? 'fa-solid fa-spinner fa-spin' : 'fa-solid fa-paper-plane';
        if (text) text.textContent = busy ? 'Answering...' : 'Ask';
    }

    function showError(target, message) {
        if (target) target.innerHTML = '<div class="answer-error"><i class="fa-solid fa-circle-exclamation"></i> ' + esc(message) + '</div>';
    }

    /* Coalesce token updates into one markdown render per animation frame. */
    function makeRenderer(target) {
        let pendingText = null;
        let scheduled = false;
        const flush = () => {
            scheduled = false;
            if (pendingText !== null && target) target.innerHTML = md(tidy(pendingText)) + '<span class="cursor-blink"></span>';
            pendingText = null;
        };
        return {
            update(text) { pendingText = text; if (!scheduled) { scheduled = true; requestAnimationFrame(flush); } },
            finish(text) { pendingText = null; if (target) target.innerHTML = md(tidy(text)); },
        };
    }

    /* Parse "data: {...}" events from a fetch body stream. */
    async function readEvents(response, onEvent) {
        const reader = response.body.getReader();
        const decoder = new TextDecoder('utf-8');
        let buffer = '';
        for (;;) {
            const { done, value } = await reader.read();
            buffer += done ? decoder.decode() + '\n\n' : decoder.decode(value, { stream: true });
            buffer = buffer.replace(/\r\n?/g, '\n');
            const parts = buffer.split('\n\n');
            buffer = done ? '' : parts.pop();
            for (const part of parts) {
                for (const raw of part.split('\n')) {
                    const line = raw.trim();
                    if (!line.startsWith('data:')) continue;
                    try { onEvent(JSON.parse(line.slice(5).trim())); } catch (e) { console.error('Bad stream event', e); }
                }
            }
            if (done) return;
        }
    }

    /* ---------------- Ask ---------------- */
    let inFlight = false;

    async function handleQuerySubmit(evt) {
        if (evt) evt.preventDefault();
        if (inFlight) return;
        if ('speechSynthesis' in window) window.speechSynthesis.cancel();

        const queryInput = $('query-input');
        const query = queryInput ? queryInput.value.trim() : '';
        if (!query) return;

        const modeInput = $('selected-mode');
        const mode = modeInput ? modeInput.value : 'rag';
        const modelEl = $('model-select');
        const model = modelEl ? modelEl.value : CONFIG.defaultModel;
        const topKEl = $('top-k-select');
        const topK = topKEl ? (parseInt(topKEl.value, 10) || 6) : 6;

        const answerCard = $('answer-card');
        const answerText = $('answer-text');
        const answerMeta = $('answer-meta');
        const citations = $('citations-container');
        const question = $('answer-question');

        inFlight = true;
        setBusy(true);
        window.TrustUI.reset();
        if (question) question.textContent = query;
        if ($('active-model-name')) $('active-model-name').textContent = model;
        if (answerCard) {
            answerCard.hidden = false;
            if (storage('pref_auto_scroll', '1') !== '0') answerCard.scrollIntoView({ behavior: 'smooth', block: 'start' });
        }
        if (answerText) answerText.innerHTML = '<span class="answer-loading"><i class="fa-solid fa-magnifying-glass"></i> Searching your records and documents...</span>';
        if (answerMeta) answerMeta.innerHTML = '';
        if (citations) citations.hidden = true;

        const started = performance.now();
        const renderer = makeRenderer(answerText);
        let answer = '';
        let contextTexts = [];
        let citationData = [];
        let serverVerified = false;
        let failed = false;

        try {
            const response = await fetch('/api/stream_query', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ query, mode, model, top_k: topK, sources: selectedSources() }),
            });
            if (!response.ok) {
                failed = true;
                showError(answerText, response.status === 401 ? 'Your session expired. Please sign in again.' : 'The server could not answer (status ' + response.status + ').');
                return;
            }
            await readEvents(response, (data) => {
                if (data.type === 'context') {
                    contextTexts = data.context_texts || [];
                    citationData = data.citations || [];
                    renderCitations(citationData);
                }
                if (data.token) {
                    answer += data.token;
                    renderer.update(answer);
                }
                if (data.type === 'verification') {
                    serverVerified = true;
                    window.TrustUI.render(data.result, contextTexts, citationData);
                }
                if (data.error) {
                    failed = true;
                    showError(answerText, data.error);
                }
            });

            if (failed) return;
            if (!answer) {
                showError(answerText, 'No answer was produced. Check that the local model (Ollama) is running.');
                return;
            }
            renderer.finish(answer);
            const seconds = ((performance.now() - started) / 1000).toFixed(1);
            if (answerMeta) answerMeta.innerHTML = '<span><i class="fa-solid fa-bolt"></i> Answered in <strong>' + esc(seconds) + 's</strong> on this computer</span>';
            if (queryInput) queryInput.value = '';
            speakAnswerText(answer);

            const trustBox = $('trust-checkbox');
            const trustEnabled = trustBox ? trustBox.checked : true;
            if ((mode === 'rag' || mode === 'fact_check') && !serverVerified && contextTexts.length && (trustEnabled || mode === 'fact_check')) {
                window.TrustUI.verify(answer, contextTexts, citationData);
            }
        } catch (err) {
            console.error('Stream error:', err);
            showError(answerText, 'Connection to the server was lost: ' + err.message);
        } finally {
            inFlight = false;
            setBusy(false);
        }
    }

    function applySuggestion(text) {
        const input = $('query-input');
        if (!input) return;
        input.value = text;
        input.focus();
        handleQuerySubmit();
    }

    /* ---------------- Student readiness checklist ---------------- */
    const CHECKLIST_ITEMS = ['resume', 'portfolio', 'aptitude', 'core_tech', 'mock_hr'];
    const CHECKLIST_KEY = 'student_readiness_' + (CONFIG.username || 'guest');

    function paintChecklist() {
        let done = 0;
        CHECKLIST_ITEMS.forEach((id) => {
            const cb = $('check-' + id);
            if (!cb) return;
            if (cb.checked) done++;
            const row = cb.closest('.checklist-item');
            if (row) row.classList.toggle('completed', cb.checked);
        });
        const pct = Math.round((done / CHECKLIST_ITEMS.length) * 100);
        if ($('readiness-bar')) $('readiness-bar').style.width = pct + '%';
        if ($('readiness-percent')) $('readiness-percent').textContent = pct + '%';
    }

    function initChecklist() {
        let saved = {};
        try { saved = JSON.parse(storage(CHECKLIST_KEY, '{}')); } catch (e) { saved = {}; }
        CHECKLIST_ITEMS.forEach((id) => { const cb = $('check-' + id); if (cb) cb.checked = !!saved[id]; });
        paintChecklist();
    }

    function updateChecklist() {
        const saved = {};
        CHECKLIST_ITEMS.forEach((id) => { const cb = $('check-' + id); if (cb) saved[id] = cb.checked; });
        try { localStorage.setItem(CHECKLIST_KEY, JSON.stringify(saved)); } catch (e) { /* ignore */ }
        paintChecklist();
    }

    /* ---------------- Read answers aloud (browser speech synthesis, offline voices) ---------------- */
    function speakAnswerText(markdownText) {
        if (!('speechSynthesis' in window)) return;
        const box = $('tts-checkbox');
        if (!box || !box.checked) return;
        window.speechSynthesis.cancel();
        const clean = markdownText.replace(/[*_`#[\]()>|]/g, '').replace(/<[^>]*>/g, '');
        const utterance = new SpeechSynthesisUtterance(clean);
        utterance.rate = parseFloat(storage('app_tts_rate', '1')) || 1;
        utterance.pitch = parseFloat(storage('app_tts_pitch', '1')) || 1;
        const voiceName = storage('app_tts_voice', '');
        if (voiceName) {
            const match = window.speechSynthesis.getVoices().find((v) => v.name === voiceName);
            if (match) utterance.voice = match;
        }
        window.speechSynthesis.speak(utterance);
    }

    /* ---------------- Boot ---------------- */
    document.addEventListener('DOMContentLoaded', () => {
        const container = $('qa-container');
        if (container && storage('qa_panel_collapsed', '0') === '1') container.classList.add('panel-collapsed');

        const tts = $('tts-checkbox');
        if (tts) {
            tts.checked = storage('app_tts_enabled', 'false') === 'true';
            tts.addEventListener('change', () => { try { localStorage.setItem('app_tts_enabled', tts.checked ? 'true' : 'false'); } catch (e) { /* ignore */ } });
        }

        initChecklist();
        syncScopeUI();
        document.querySelectorAll('.doc-source-checkbox').forEach((cb) => cb.addEventListener('change', onScopeDocChange));

        const form = $('qa-form');
        if (form) form.addEventListener('submit', handleQuerySubmit);
        const input = $('query-input');
        if (input) {
            input.addEventListener('keydown', (e) => {
                if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
                    e.preventDefault();
                    handleQuerySubmit();
                }
            });
        }

        // Links like /?q=... open the studio and ask straight away.
        if (CONFIG.autoQuery && input && input.value.trim()) handleQuerySubmit();
    });

    // Inline onclick handlers in the template call these.
    Object.assign(window, {
        toggleParametersPanel, setMode, handleQuerySubmit, applySuggestion,
        selectAllScopeDocs: clearAllScopeDocs, clearAllScopeDocs, onScopeDocChange, updateChecklist,
    });
})();
