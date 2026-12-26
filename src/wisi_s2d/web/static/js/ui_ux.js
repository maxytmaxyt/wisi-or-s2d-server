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
