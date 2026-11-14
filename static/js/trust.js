/*
 * Trust layer UI: score badge in the answer header + an "Evidence check" panel under the answer.
 * The rendered markdown answer is never replaced; each checked sentence is listed with the
 * evidence that supports or contradicts it.
 */
(function () {
    'use strict';

    const esc = (v) => window.SafeHtml.escapeHtml(v);
    const STATUS = {
        entailment: { icon: 'fa-circle-check', label: 'Verified', cls: 'ok' },
        contradiction: { icon: 'fa-circle-xmark', label: 'Contradicts source', cls: 'bad' },
        neutral: { icon: 'fa-circle-question', label: 'Not found in sources', cls: 'warn' },
        abstain: { icon: 'fa-circle-minus', label: 'Assistant says not stated', cls: 'info' },
        conclusion: { icon: 'fa-arrow-right', label: 'Conclusion from facts above', cls: 'info' },
    };

    function badgeEl() { return document.getElementById('trust-badge-container'); }
    function panelEl() { return document.getElementById('trust-panel'); }

    function reset() {
        const badge = badgeEl();
        const panel = panelEl();
        if (badge) badge.innerHTML = '';
        if (panel) { panel.innerHTML = ''; panel.hidden = true; }
    }

    function pending() {
        const badge = badgeEl();
        if (badge) {
            badge.innerHTML = '<span class="status-badge warning" id="trust-badge"><i class="fa-solid fa-spinner fa-spin"></i> Fact-checking answer...</span>';
        }
    }

    function unavailable() {
        const badge = badgeEl();
        if (badge) {
            badge.innerHTML = '<span class="status-badge" id="trust-badge" title="The fact-checker could not run for this answer"><i class="fa-solid fa-circle-info"></i> Not fact-checked</span>';
        }
    }

    function snippet(text, max) {
        const t = String(text || '').replace(/\s+/g, ' ').trim();
        return t.length > max ? t.slice(0, max - 1) + '…' : t;
    }

    function render(res, contextTexts, citations) {
        const badge = badgeEl();
        if (!badge) return;

        if (res.mode === 'registry') {
            badge.innerHTML = '<span class="status-badge online" id="trust-badge" title="Filled directly from your official record. No AI-written text to check.">' +
                '<i class="fa-solid fa-database"></i> Official record</span>';
            return;
        }
        if (res.reason === 'abstain') {
            badge.innerHTML = '<span class="status-badge online" id="trust-badge" title="The assistant said the documents do not cover this instead of guessing">' +
                '<i class="fa-solid fa-hand"></i> Not in documents · no guess</span>';
            return;
        }
        if (res.score === null || res.score === undefined) {
            unavailable();
            return;
        }

        const counts = res.counts || {};
        const contradicted = counts.contradiction || 0;
        let cls = 'offline', icon = 'fa-triangle-exclamation', label = 'Low evidence';
        if (contradicted > 0) { label = 'Contradiction found'; }
        else if (res.score >= 85) { cls = 'online'; icon = 'fa-shield-halved'; label = 'High trust'; }
        else if (res.score >= 60) { cls = 'warning'; icon = 'fa-shield-halved'; label = 'Review advised'; }

        badge.innerHTML = '<span class="status-badge ' + cls + '" id="trust-badge" title="Every sentence was checked against the retrieved sources by a local NLI model">' +
            '<i class="fa-solid ' + icon + '"></i> Trust ' + esc(res.score) + '% · ' + esc(label) + '</span>';

        const panel = panelEl();
        const claims = (res.claims || []).filter((c) => c.status !== 'skipped');
        if (!panel || !claims.length) return;

        const sources = citations || [];
        const items = claims.map((c) => {
            const meta = STATUS[c.status] || STATUS.neutral;
            let evidence = '';
            if (c.evidence_index !== null && c.evidence_index !== undefined && contextTexts[c.evidence_index]) {
                const src = sources[c.evidence_index] && sources[c.evidence_index].source;
                const quote = c.evidence_text || contextTexts[c.evidence_index];
                evidence = '<div class="trust-evidence"><i class="fa-solid fa-quote-left"></i> ' +
                    esc(snippet(quote, 260)) +
                    (src ? ' <span class="trust-source">— ' + esc(src) + '</span>' : '') + '</div>';
            }
            return '<li class="trust-claim ' + meta.cls + '">' +
                '<div class="trust-claim-head"><i class="fa-solid ' + meta.icon + '"></i>' +
                '<span class="trust-claim-text">' + esc(snippet(c.text.replace(/[*_`#>|]/g, '').replace(/^\s*[-+]\s+/, ''), 400)) + '</span>' +
                '<span class="trust-claim-label">' + meta.label + '</span></div>' + evidence + '</li>';
        }).join('');

        const summary = (counts.entailment || 0) + ' verified · ' + (counts.neutral || 0) + ' not found · ' + contradicted + ' contradicted' +
            (counts.conclusion ? ' · ' + counts.conclusion + ' conclusion' : '');
        panel.innerHTML =
            (contradicted ? '<div class="trust-alert"><i class="fa-solid fa-triangle-exclamation"></i> ' +
                '<span><strong>Contradiction found:</strong> part of this text disagrees with your documents. See the red items and the source text below them.</span></div>' : '') +
            '<details class="trust-details"' + (contradicted ? ' open' : '') + '>' +
            '<summary><i class="fa-solid fa-list-check"></i> Evidence check <span class="trust-summary">' + summary + '</span></summary>' +
            '<ul class="trust-claims">' + items + '</ul></details>';
        panel.hidden = false;
    }

    async function verify(answer, contextTexts, citations) {
        pending();
        try {
            const response = await fetch('/api/verify_trust', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ answer: answer, context_texts: contextTexts }),
            });
            if (!response.ok) { unavailable(); return; }
            render(await response.json(), contextTexts, citations);
        } catch (err) {
            console.error('Trust verification failed:', err);
            unavailable();
        }
    }

    window.TrustUI = { reset, pending, render, verify };
})();
