/* Trust layer UI: friendly status badge and clear warning banners (Spec 5.12). */
(function () {
  'use strict';

  function badgeEl() { return document.getElementById('trust-badge-container'); }
  function panelEl() { return document.getElementById('trust-panel'); }
  function answerEl() { return document.getElementById('answer-text'); }

  function reset() {
    var badge = badgeEl();
    var panel = panelEl();
    var ans = answerEl();
    if (badge) badge.innerHTML = '';
    if (panel) { panel.innerHTML = ''; panel.hidden = true; }
    if (ans) ans.classList.remove('answer-body--muted');
  }

  function pending() {
    var badge = badgeEl();
    if (badge) {
      badge.innerHTML = '<span class="badge badge--neutral" id="trust-badge"><span class="badge__dot"></span>Checking facts</span>';
    }
  }

  function unavailable() {
    var badge = badgeEl();
    if (badge) badge.innerHTML = '';
  }

  function scrollToSources() {
    var el = document.getElementById('citations-container');
    if (el) {
      el.hidden = false;
      el.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
    }
  }

  function makeBanner(kindClass, title, line, actionHtml) {
    var role = kindClass ? 'alert' : 'status';
    return '<div class="banner ' + kindClass + '" role="' + role + '">' +
      '<div class="banner__body">' +
        '<div class="banner__title">' + window.SafeHtml.escapeHtml(title) + '</div>' +
        '<div class="banner__line">' + window.SafeHtml.escapeHtml(line) + '</div>' +
      '</div>' +
      (actionHtml || '') +
    '</div>';
  }

  function render(res) {
    var badge = badgeEl();
    var panel = panelEl();
    var ans = answerEl();
    if (!badge) return;

    if (res.mode === 'registry' || res.mode === 'sql') {
      badge.innerHTML = '<span class="badge badge--ok" id="trust-badge">From student records</span>';
      if (panel) { panel.innerHTML = ''; panel.hidden = true; }
      return;
    }

    if (res.reason === 'abstain') {
      badge.innerHTML = '<span class="badge badge--neutral" id="trust-badge">Not in files</span>';
      if (panel) {
        panel.innerHTML = makeBanner(
          '',
          "The files don't have this",
          'Ask the placement office or raise a ticket.',
          '<a href="/tickets" class="btn btn--secondary btn--small">Raise a ticket</a>'
        );
        panel.hidden = false;
      }
      return;
    }

    if (res.score === null || res.score === undefined) {
      unavailable();
      return;
    }

    var counts = res.counts || {};
    var contradicted = counts.contradiction || 0;
    var score = Number(res.score);

    if (contradicted > 0 || score < 50) {
      badge.innerHTML = '<span class="badge badge--warn" id="trust-badge">Not sure</span>';
      if (ans) ans.classList.add('answer-body--muted');
      if (panel) {
        panel.innerHTML = makeBanner(
          'banner--warn',
          'This answer may be wrong',
          'The files do not say this clearly. Check the source or ask the placement office.',
          '<button type="button" class="btn btn--secondary btn--small" data-see-sources>See sources</button>'
        );
        panel.hidden = false;
      }
      return;
    }

    if (score < 70) {
      badge.innerHTML = '<span class="badge badge--warn" id="trust-badge">Not sure</span>';
      if (panel) {
        panel.innerHTML = makeBanner(
          'banner--warn',
          'Check this answer',
          'Some parts are not in the files.',
          '<button type="button" class="btn btn--secondary btn--small" data-see-sources>See sources</button>'
        );
        panel.hidden = false;
      }
      return;
    }

    badge.innerHTML = '<span class="badge badge--ok" id="trust-badge">Checked</span>';
    if (panel) { panel.innerHTML = ''; panel.hidden = true; }
  }

  document.addEventListener('click', function (e) {
    if (e.target.closest('[data-see-sources]')) scrollToSources();
  });

  async function verify(answer, contextTexts, citations) {
    pending();
    try {
      var response = await fetch('/api/verify_trust', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ answer: answer, context_texts: contextTexts })
      });
      if (!response.ok) { unavailable(); return; }
      render(await response.json(), contextTexts, citations);
    } catch (err) {
      console.error('Trust verification failed:', err);
      unavailable();
    }
  }

  window.TrustUI = { reset: reset, pending: pending, render: render, verify: verify };
})();
