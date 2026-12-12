(function initFastNav() {
  const prefetched = new Set();

  window.swrCacheGet = function (key) {
    try {
      const raw = sessionStorage.getItem('wisi_swr_' + key);
      return raw ? JSON.parse(raw) : null;
    } catch (e) { return null; }
  };

  window.swrCacheSet = function (key, data) {
    try { sessionStorage.setItem('wisi_swr_' + key, JSON.stringify(data)); } catch (e) {}
  };

  window.swrFetchJson = async function (key, url, onData) {
    const cached = window.swrCacheGet(key);
    if (cached) {
      try { onData(cached, true); } catch (e) {}
    }
    const res = await fetch(url);
    if (!res.ok) return null;
    const fresh = await res.json();
    window.swrCacheSet(key, fresh);
    onData(fresh, false);
    return fresh;
  };

  function prefetchDoc(href) {
    if (!href || prefetched.has(href)) return;
    prefetched.add(href);
    const link = document.createElement('link');
    link.rel = 'prefetch';
    link.as = 'document';
    link.href = href;
    document.head.appendChild(link);
  }

  function installSpeculationRules() {
    if (!HTMLScriptElement.supports || !HTMLScriptElement.supports('speculationrules')) return;
    const s = document.createElement('script');
    s.type = 'speculationrules';
    s.textContent = JSON.stringify({
      prefetch: [{
        where: { href_matches: ['/', '/epg', '/tuner', '/recordings', '/system'] },
        eagerness: 'moderate',
      }],
    });
    document.head.appendChild(s);
  }

  document.addEventListener('click', ev => {
    document.querySelectorAll('details.tv-more-menu[open]').forEach(d => {
      if (!d.contains(ev.target)) d.removeAttribute('open');
    });
  });

  window.addEventListener('DOMContentLoaded', () => {
    const st = window.swrCacheGet('status');
    if (st) {
      if (typeof window.applyStatusSnapshot === 'function') window.applyStatusSnapshot(st);
      if (Array.isArray(st.channels)) _setTextCached('tabCountChannels', String(st.channels.length));
      if (typeof st.channel_count === 'number') _setTextCached('tabCountChannels', String(st.channel_count));
      if (typeof st.epg_count === 'number') _setTextCached('tabCountEpg', String(st.epg_count));
    }
    const ch = window.swrCacheGet('channels');
    if (ch && Array.isArray(ch.channels)) _setTextCached('tabCountChannels', String(ch.channels.length));
    installSpeculationRules();
    document.querySelectorAll('nav.tabs a.tab-btn').forEach(a => {
      const href = a.getAttribute('href');
      a.addEventListener('pointerenter', () => prefetchDoc(href), { passive: true });
      a.addEventListener('touchstart', () => prefetchDoc(href), { passive: true });
    });
    const cur = window.location.pathname;
    const idleFn = window.requestIdleCallback || (fn => setTimeout(fn, 350));
    idleFn(() => {
      ['/epg', '/tuner', '/recordings', '/system'].forEach(p => { if (p !== cur) prefetchDoc(p); });
    });
  });
})();
