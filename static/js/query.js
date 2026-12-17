/* Streaming Q&A client: progress steps, friendly citations, SQL toggle, and live recents. */
(function () {
  'use strict';

  function readConfig() {
    var el = document.getElementById('page-config');
    if (!el) return {};
    try { return JSON.parse(el.textContent); } catch (e) { return {}; }
  }

  var CONFIG = readConfig();
  var $ = function (id) { return document.getElementById(id); };
  var esc = function (v) { return window.SafeHtml.escapeHtml(v); };
  var md = function (t) { return window.SafeHtml.renderMarkdown(t); };

  function cleanTitle(filename) {
    var s = String(filename || '');
    s = s.replace(/\.[^.]+$/, '');
    s = s.replace(/^sample_(public|internal)_/i, '').replace(/^sample_/i, '');
    s = s.replace(/_/g, ' ').trim();
    return s ? (s.charAt(0).toUpperCase() + s.slice(1)) : filename;
  }

  function tidy(raw) {
    return String(raw || '')
      .replace(/\[?(?:student|officer|doc|record)_[a-z0-9_]+[:#][^\]\s]*\]?/gi, '')
      .trim();
  }

  function setStep(activeStep) {
    var stepsBox = $('answer-steps');
    if (!stepsBox) return;
    if (activeStep === 0) {
      stepsBox.hidden = true;
      return;
    }
    stepsBox.hidden = false;
    stepsBox.querySelectorAll('.step').forEach(function (el) {
      var n = parseInt(el.getAttribute('data-step'), 10);
      el.classList.toggle('step--done', n < activeStep);
      el.classList.toggle('step--current', n === activeStep);
    });
  }

  function setMode(mode, evt) {
    var hidden = $('selected-mode');
    if (hidden) hidden.value = mode;
    document.querySelectorAll('.mode-btn').forEach(function (btn) {
      var isTarget = evt && evt.currentTarget === btn;
      btn.setAttribute('aria-selected', isTarget ? 'true' : 'false');
    });
  }

  function renderCitations(citations) {
    var container = $('citations-container');
    var list = $('citation-list');
    var moreBtn = $('show-all-sources-btn');
    var sqlToggle = $('toggle-sql-btn');
    var sqlBox = $('citation-sql');
    if (!container || !list) return;

    var pagesBySource = new Map();
    (citations || []).forEach(function (c) {
      if (!c || !c.source) return;
      String(c.source).split(',').map(function (s) { return s.trim(); }).filter(Boolean).forEach(function (src) {
        if (CONFIG.isStudent && /^sample_internal_/i.test(src)) return;
        if (!pagesBySource.has(src)) pagesBySource.set(src, new Set());
        if (c.kind !== 'sql' && c.page !== undefined && c.page !== null && c.page !== '') {
          pagesBySource.get(src).add(c.page);
        }
      });
    });

    var sql = !CONFIG.isStudent ? (citations || []).find(function (c) { return c.kind === 'sql' && c.sql; }) : null;
    if (sqlToggle && sqlBox) {
      if (sql) {
        sqlToggle.hidden = false;
        sqlBox.hidden = true;
        sqlToggle.textContent = 'Show the query';
        var code = sqlBox.querySelector('code');
        if (code) code.textContent = sql.sql;
      } else {
        sqlToggle.hidden = true;
        sqlBox.hidden = true;
      }
    }

    if (!pagesBySource.size && !sql) {
      container.hidden = true;
      return;
    }

    var entries = Array.from(pagesBySource.entries());
    var count = $('citation-count');
    if (count) count.textContent = entries.length;

    list.innerHTML = entries.map(function (pair, idx) {
      var src = pair[0];
      var pages = Array.from(pair[1]).sort(function (a, b) { return a - b; });
      var pageText = pages.length ? (', page ' + pages.join(', ')) : '';
      var label = CONFIG.isStudent ? cleanTitle(src) : src;
      var extraAttr = idx >= 3 ? ' data-extra-source="true" hidden' : '';
      return '<li' + extraAttr + '>' +
        '<a href="/documents/view/' + encodeURIComponent(src) + '" target="_blank" rel="noopener" class="source-pill" title="Open ' + esc(src) + '">' +
        esc(label + pageText) +
        '</a></li>';
    }).join('');

    if (moreBtn) {
      if (entries.length > 3) {
        moreBtn.hidden = false;
        moreBtn.textContent = 'Show all ' + entries.length;
      } else {
        moreBtn.hidden = true;
      }
    }
    container.hidden = false;
  }

  function appendRecentRow(queryText, ok) {
    var card = $('recent-questions-card');
    if (!card) return;
    card.hidden = false;
    var empty = card.querySelector('.empty-state');
    if (empty) empty.remove();

    var tbody = $('recent-questions-body');
    if (!tbody) {
      var wrap = document.createElement('div');
      wrap.className = 'table-wrap';
      wrap.innerHTML = '<table class="table table--stack"><thead><tr>' +
        '<th scope="col">Question</th><th scope="col">Answered by</th><th scope="col">Time</th><th scope="col">Status</th>' +
        '</tr></thead><tbody id="recent-questions-body"></tbody></table>';
      card.appendChild(wrap);
      tbody = $('recent-questions-body');
    }

    var tr = document.createElement('tr');
    tr.className = 'table__row-link';
    tr.setAttribute('data-q', queryText);
    tr.onclick = function () { applySuggestion(queryText); };
    var nowStr = new Date().toISOString().slice(0, 16).replace('T', ' ');
    tr.innerHTML =
      '<th scope="row"><a href="#query-input">' + esc(queryText) + '</a></th>' +
      '<td data-label="Answered by">Your files</td>' +
      '<td data-label="Time" class="tabular">' + esc(nowStr) + '</td>' +
      '<td data-label="Status"><span class="badge ' + (ok ? 'badge--ok' : 'badge--warn') + '">' + (ok ? 'Checked' : 'Check source') + '</span></td>';
    tr.querySelector('a').addEventListener('click', function (e) {
      e.preventDefault();
      applySuggestion(queryText);
    });
    tbody.insertBefore(tr, tbody.firstChild);
    while (tbody.rows.length > 5) tbody.deleteRow(tbody.rows.length - 1);
  }

  function setBusy(busy) {
    var btn = $('submit-btn');
    var text = $('btn-text');
    if (btn) btn.disabled = busy;
    if (text) text.textContent = busy ? 'Answering…' : 'Ask';
  }

  function showError(target, message) {
    if (target) {
      target.innerHTML = '<div class="banner banner--bad" role="alert"><div class="banner__body"><div class="banner__line">' + esc(message) + '</div></div></div>';
    }
  }

  function makeRenderer(target) {
    var pendingText = null;
    var scheduled = false;
    function flush() {
      scheduled = false;
      if (pendingText !== null && target) target.innerHTML = md(tidy(pendingText));
      pendingText = null;
    }
    return {
      update: function (text) { pendingText = text; if (!scheduled) { scheduled = true; requestAnimationFrame(flush); } },
      finish: function (text) { pendingText = null; if (target) target.innerHTML = md(tidy(text)); }
    };
  }

  async function readEvents(response, onEvent) {
    var reader = response.body.getReader();
    var decoder = new TextDecoder('utf-8');
    var buffer = '';
    for (;;) {
      var res = await reader.read();
      buffer += res.done ? decoder.decode() + '\n\n' : decoder.decode(res.value, { stream: true });
      buffer = buffer.replace(/\r\n?/g, '\n');
      var parts = buffer.split('\n\n');
      buffer = res.done ? '' : parts.pop();
      for (var i = 0; i < parts.length; i++) {
        var lines = parts[i].split('\n');
        for (var j = 0; j < lines.length; j++) {
          var line = lines[j].trim();
          if (!line.startsWith('data:')) continue;
          try { onEvent(JSON.parse(line.slice(5).trim())); } catch (e) {}
        }
      }
      if (res.done) return;
    }
  }

  var inFlight = false;

  async function handleQuerySubmit(evt) {
    if (evt) evt.preventDefault();
    if (inFlight) return;

    var queryInput = $('query-input');
    var query = queryInput ? queryInput.value.trim() : '';
    if (!query) return;

    var modeInput = $('selected-mode');
    var mode = modeInput ? modeInput.value : 'rag';
    var modelEl = $('model-select');
    var model = modelEl ? modelEl.value : CONFIG.defaultModel;
    var topKEl = $('top-k-select');
    var topK = topKEl ? (parseInt(topKEl.value, 10) || 5) : 5;

    var emptyCard = $('answer-empty-card');
    var answerCard = $('answer-card');
    var answerText = $('answer-text');
    var answerMeta = $('answer-meta');
    var citations = $('citations-container');
    var question = $('answer-question');

    inFlight = true;
    setBusy(true);
    window.TrustUI.reset();
    if (emptyCard) emptyCard.hidden = true;
    if (answerCard) answerCard.hidden = false;
    if (question) question.textContent = query;
    if (answerText) answerText.innerHTML = '';
    if (answerMeta) answerMeta.textContent = '';
    if (citations) citations.hidden = true;
    setStep(1);

    var started = performance.now();
    var renderer = makeRenderer(answerText);
    var answer = '';
    var contextTexts = [];
    var citationData = [];
    var serverVerified = false;
    var failed = false;

    try {
      var response = await fetch('/api/stream_query', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ query: query, mode: mode, model: model, top_k: topK, sources: [] })
      });
      if (!response.ok) {
        failed = true;
        setStep(0);
        showError(answerText, response.status === 401 ? 'Your session expired. Sign in again.' : 'Could not get an answer right now.');
        return;
      }

      await readEvents(response, function (data) {
        if (data.type === 'context') {
          contextTexts = data.context_texts || [];
          citationData = data.citations || [];
          setStep(2);
          renderCitations(citationData);
        }
        if (data.token) {
          setStep(3);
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

      if (failed) { setStep(0); return; }
      if (!answer) {
        setStep(0);
        showError(answerText, 'No answer was produced. Check that the local model is running.');
        return;
      }

      renderer.finish(answer);
      var seconds = ((performance.now() - started) / 1000).toFixed(1);
      if (answerMeta) answerMeta.textContent = 'Answered in ' + seconds + ' s';
      if (queryInput) queryInput.value = '';
      appendRecentRow(query, true);

      var trustBox = $('trust-checkbox');
      var trustEnabled = trustBox ? trustBox.checked : true;
      if ((mode === 'rag' || mode === 'fact_check') && !serverVerified && contextTexts.length && (trustEnabled || mode === 'fact_check')) {
        setStep(4);
        await window.TrustUI.verify(answer, contextTexts, citationData);
      }
      setStep(0);
    } catch (err) {
      setStep(0);
      showError(answerText, 'Connection lost: ' + err.message);
    } finally {
      inFlight = false;
      setBusy(false);
    }
  }

  function applySuggestion(text) {
    var input = $('query-input');
    if (!input) return;
    input.value = text;
    handleQuerySubmit();
  }

  document.addEventListener('DOMContentLoaded', function () {
    var form = $('qa-form');
    if (form) form.addEventListener('submit', handleQuerySubmit);

    var showAllBtn = $('show-all-sources-btn');
    if (showAllBtn) {
      showAllBtn.addEventListener('click', function () {
        document.querySelectorAll('[data-extra-source="true"]').forEach(function (li) { li.hidden = false; });
        showAllBtn.hidden = true;
      });
    }

    var sqlBtn = $('toggle-sql-btn');
    var sqlBox = $('citation-sql');
    if (sqlBtn && sqlBox) {
      sqlBtn.addEventListener('click', function () {
        var nowHidden = !sqlBox.hidden;
        sqlBox.hidden = nowHidden;
        sqlBtn.textContent = nowHidden ? 'Show the query' : 'Hide the query';
      });
    }

    var input = $('query-input');
    if (CONFIG.autoQuery && input && input.value.trim()) handleQuerySubmit();
  });

  window.setMode = setMode;
  window.applySuggestion = applySuggestion;
  window.handleQuerySubmit = handleQuerySubmit;
})();
