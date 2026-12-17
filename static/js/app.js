/* Campus Answers — Shell & Shared UI Interactions */
(function () {
  'use strict';

  // Reload if restored from bfcache (e.g., Back after logout)
  window.addEventListener('pageshow', function (event) {
    if (event.persisted) window.location.reload();
  });

  // Popover toggles (user menu, notifications, developer view-as menu)
  function closeAllPopovers(except) {
    document.querySelectorAll('[data-popover][data-open="true"]').forEach(function (el) {
      if (el !== except) {
        el.setAttribute('data-open', 'false');
        var btn = document.querySelector('[aria-controls="' + el.id + '"]');
        if (btn) btn.setAttribute('aria-expanded', 'false');
      }
    });
  }

  document.addEventListener('click', function (e) {
    var toggle = e.target.closest('[data-popover-target]');
    if (toggle) {
      e.stopPropagation();
      var targetId = toggle.getAttribute('data-popover-target');
      var pop = document.getElementById(targetId);
      if (!pop) return;
      var isOpen = pop.getAttribute('data-open') === 'true';
      closeAllPopovers(isOpen ? null : pop);
      pop.setAttribute('data-open', isOpen ? 'false' : 'true');
      toggle.setAttribute('aria-expanded', isOpen ? 'false' : 'true');
      return;
    }
    if (!e.target.closest('[data-popover]')) {
      closeAllPopovers(null);
    }
  });

  // Phone "More" sheet
  var moreBtn = document.getElementById('more-nav-btn');
  var moreSheet = document.getElementById('more-sheet');
  var moreBackdrop = document.getElementById('more-sheet-backdrop');

  function openMoreSheet() {
    if (!moreSheet || !moreBackdrop) return;
    moreBackdrop.setAttribute('data-open', 'true');
    moreSheet.setAttribute('data-open', 'true');
    if (moreBtn) moreBtn.setAttribute('aria-expanded', 'true');
    var first = moreSheet.querySelector('a, button');
    if (first) first.focus();
  }

  function closeMoreSheet() {
    if (!moreSheet || !moreBackdrop) return;
    if (moreSheet.getAttribute('data-open') !== 'true') return;
    moreBackdrop.setAttribute('data-open', 'false');
    moreSheet.setAttribute('data-open', 'false');
    if (moreBtn) {
      moreBtn.setAttribute('aria-expanded', 'false');
      moreBtn.focus();
    }
  }

  if (moreBtn) {
    moreBtn.addEventListener('click', function () {
      if (moreSheet && moreSheet.getAttribute('data-open') === 'true') {
        closeMoreSheet();
      } else {
        openMoreSheet();
      }
    });
  }

  if (moreBackdrop) {
    moreBackdrop.addEventListener('click', closeMoreSheet);
  }

  if (moreSheet) {
    moreSheet.querySelectorAll('a').forEach(function (link) {
      link.addEventListener('click', closeMoreSheet);
    });
  }

  document.addEventListener('keydown', function (e) {
    if (e.key === 'Escape') {
      closeAllPopovers(null);
      closeMoreSheet();
    }
  });

  // Hide bottom nav when virtual keyboard is open on phone
  document.addEventListener('focusin', function (e) {
    if (e.target && e.target.matches('input, textarea, select')) {
      var type = (e.target.getAttribute('type') || '').toLowerCase();
      if (type !== 'checkbox' && type !== 'radio' && type !== 'file' && type !== 'hidden') {
        document.body.classList.add('keyboard-open');
      }
    }
  });

  document.addEventListener('focusout', function () {
    setTimeout(function () {
      var active = document.activeElement;
      if (!active || !active.matches('input, textarea, select')) {
        document.body.classList.remove('keyboard-open');
      }
    }, 80);
  });

  // Password show/hide toggles
  document.addEventListener('click', function (e) {
    var btn = e.target.closest('[data-toggle-password]');
    if (!btn) return;
    var input = document.getElementById(btn.getAttribute('data-toggle-password'));
    if (!input) return;
    var isHidden = input.type === 'password';
    input.type = isHidden ? 'text' : 'password';
    btn.setAttribute('aria-label', isHidden ? 'Hide password' : 'Show password');
    btn.setAttribute('aria-pressed', isHidden ? 'true' : 'false');
    var useEl = btn.querySelector('use');
    if (useEl) {
      useEl.setAttribute('href', isHidden ? '#icon-eye-off' : '#icon-eye');
    }
  });

  // Auto-hide success flash banners after 6 seconds
  document.querySelectorAll('[data-flash="success"]').forEach(function (el) {
    setTimeout(function () {
      if (el.parentNode) el.remove();
    }, 6000);
  });

  // Dialog open/close helpers
  document.addEventListener('click', function (e) {
    var openBtn = e.target.closest('[data-dialog-open]');
    if (openBtn) {
      var dlg = document.getElementById(openBtn.getAttribute('data-dialog-open'));
      if (dlg && typeof dlg.showModal === 'function') dlg.showModal();
      return;
    }
    var closeBtn = e.target.closest('[data-dialog-close]');
    if (closeBtn) {
      var dlgClose = closeBtn.closest('dialog');
      if (dlgClose) dlgClose.close();
    }
  });

  // Clickable table rows (5.7)
  document.addEventListener('click', function (e) {
    var row = e.target.closest('tr.table__row-link');
    if (!row) return;
    if (e.target.closest('a, button, input, select, form')) return;
    var link = row.querySelector('a');
    if (link) link.click();
  });
})();
