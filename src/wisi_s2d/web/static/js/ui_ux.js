/**
 * ui_ux.js – Globale Tastenkürzel (/ Suche, Esc Schließen) & sanfte Panel-Übergänge
 */
(function initUiUx() {
  window.retriggerPanelAnim = function retriggerPanelAnim(elements) {
    if (!elements) return;
    elements.forEach(el => {
      if (el.classList.contains('is-hidden')) return;
      el.classList.remove('panel-anim');
      void el.offsetWidth;
      el.classList.add('panel-anim');
    });
  };

  window.copyText = function copyText(text, label = 'Kopiert') {
    const value = String(text ?? '');
    if (!value) return Promise.resolve(false);
    const done = () => {
      if (typeof showToast === 'function') showToast(label, 'success');
      return true;
    };
    if (navigator.clipboard && typeof navigator.clipboard.writeText === 'function' && window.isSecureContext) {
      return navigator.clipboard.writeText(value).then(done).catch(() => fallbackCopy(value, done));
    }
    return Promise.resolve(fallbackCopy(value, done));
  };

  function fallbackCopy(value, onOk) {
    try {
      const ta = document.createElement('textarea');
      ta.value = value;
      ta.setAttribute('readonly', '');
      ta.style.position = 'fixed';
      ta.style.opacity = '0';
      document.body.appendChild(ta);
      ta.select();
      const ok = document.execCommand('copy');
      ta.remove();
      if (ok) return onOk();
    } catch (_) { /* ignore */ }
    if (typeof showToast === 'function') showToast('Kopieren fehlgeschlagen', 'error');
    return false;
  }

  window.copyIptvUrl = function copyIptvUrl(relPath, label = 'IPTV-URL kopiert') {
    const full = /^https?:\/\//i.test(relPath) ? relPath : (location.origin + relPath);
    return window.copyText(full, label);
  };

  document.addEventListener('keydown', (e) => {
    const activeEl = document.activeElement;
    const tag = (activeEl?.tagName || '').toUpperCase();
    const isInput = tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || activeEl?.isContentEditable;

    if (e.key === '/' && !isInput && !e.ctrlKey && !e.metaKey && !e.altKey) {
      const searchEl = document.getElementById('channelSearch')
        || document.getElementById('epgSearch')
        || document.getElementById('recSearchInput');
      if (searchEl) {
        e.preventDefault();
        searchEl.focus();
        if (typeof searchEl.select === 'function') searchEl.select();
      }
      return;
    }

    if (e.key === 'Escape') {
      document.querySelectorAll('details.tv-more-menu[open]').forEach(d => d.removeAttribute('open'));
      const moveModal = document.getElementById('recMoveModal');
      if (moveModal && !moveModal.classList.contains('is-hidden')) {
        moveModal.classList.add('is-hidden');
        return;
      }
      const trimModal = document.getElementById('recTrimModal');
      if (trimModal && !trimModal.classList.contains('is-hidden')) {
        trimModal.classList.add('is-hidden');
        return;
      }
      const qrBox = document.getElementById('qrHandoverBox');
      if (qrBox && qrBox.style.display === 'block') {
        qrBox.style.display = 'none';
        return;
      }
      if (isInput && activeEl) activeEl.blur();
    }
  });
})();
