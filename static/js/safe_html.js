/* Shared helpers: every piece of model output or user text goes through these before it touches the DOM. */
(function () {
    'use strict';

    function escapeHtml(value) {
        return String(value == null ? '' : value)
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#39;');
    }

    function sanitize(html) {
        return window.DOMPurify ? window.DOMPurify.sanitize(html, { USE_PROFILES: { html: true } }) : escapeHtml(html);
    }

    /* Markdown -> sanitized HTML. Falls back to escaped text if marked is unavailable. */
    function renderMarkdown(markdown) {
        if (window.marked && typeof window.marked.parse === 'function') {
            return sanitize(window.marked.parse(markdown || ''));
        }
        return escapeHtml(markdown).replace(/\n/g, '<br>');
    }

    window.SafeHtml = { escapeHtml, sanitize, renderMarkdown };
})();
