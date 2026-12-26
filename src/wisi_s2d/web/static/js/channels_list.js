/**
 * channels_list.js – Laden, Filtern, Suche & Favoriten-Toggle der Senderliste
 */
let currentFilter = 'all';
let searchDebounceTimer = null;

async function loadChannels() {
  try {
    const _apply = data => {
      currentChannels = data.channels || [];
      _setTextCached('tabCountChannels', String(currentChannels.length));
      updateFilterCounts();
      renderChannels();
    };
    const cached = window.swrCacheGet?.('channels');
    if (cached?.channels) _apply(cached);
    const res = await fetch('/api/channels');
    if (!res.ok) return;
    const data = await res.json();
    window.swrCacheSet?.('channels', data);
    _apply(data);
    if (typeof activeProgIdx === 'number' && activeProgIdx > 0 && typeof _syncPlayerNowPlaying === 'function') {
      const activeCh = currentChannels.find(c => c.prog_idx === activeProgIdx);
      if (activeCh?.current_show) _syncPlayerNowPlaying(activeCh);
    }
    const playProg = parseInt(new URLSearchParams(window.location.search).get('play_prog') || '', 10);
    if (!isNaN(playProg) && playProg > 0 && typeof playChannel === 'function' && !window._wisiPlayProgHandled) {
      window._wisiPlayProgHandled = true;
      const target = currentChannels.find(c => c.prog_idx === playProg);
      if (target) playChannel(target.prog_idx, target.name, target.fta);
    }
  } catch (e) { console.error(e); }
}

function updateFilterCounts() {
  const counts = {
    all: currentChannels.length,
    fav: currentChannels.filter(c => c.is_favorite).length,
    tv: currentChannels.filter(c => !c.is_radio).length,
    radio: currentChannels.filter(c => c.is_radio).length,
    fta: currentChannels.filter(c => c.fta).length,
    enc: currentChannels.filter(c => !c.fta).length,
  };
  const labels = { all: 'Alle', fav: '★ Favoriten', tv: 'TV', radio: 'Radio', fta: 'Frei', enc: 'Pay-TV' };
  document.querySelectorAll('.filter-pill[data-filter]').forEach(p => {
    const key = p.getAttribute('data-filter');
    if (key && labels[key]) p.textContent = `${labels[key]} (${counts[key] ?? 0})`;
  });
}

async function refreshChannels() {
  showToast('Lade Kanalliste frisch vom Dongle…');
  try {
    const res = await fetch('/api/channels/refresh', { method: 'POST' });
    const data = await res.json();
    showToast(data.message, data.success ? 'success' : 'error');
    await loadChannels();
  } catch (err) {
    showToast('Fehler beim Laden der Senderliste: ' + err, 'error');
  }
}

function setFilter(filt, el) {
  currentFilter = filt;
  document.querySelectorAll('.filter-pill[data-filter]').forEach(p => p.classList.remove('active'));
  el.classList.add('active');
  renderChannels();
}

function clearChannelSearch() {
  const inp = document.getElementById('channelSearch');
  if (inp) { inp.value = ''; renderChannels(); inp.focus(); }
}

function debouncedRenderChannels() {
  if (searchDebounceTimer) clearTimeout(searchDebounceTimer);
  searchDebounceTimer = setTimeout(renderChannels, 120);
}

async function toggleFavorite(progIdx, btnEl) {
  try {
    const res = await fetch('/api/favorites/toggle', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ prog_idx: progIdx }),
    });
    const data = await res.json();
    if (!data.success) return;
    const ch = currentChannels.find(c => c.prog_idx === progIdx);
    if (ch) ch.is_favorite = Boolean(data.is_favorite);
    if (btnEl) {
      btnEl.classList.toggle('is-fav', Boolean(data.is_favorite));
      btnEl.textContent = data.is_favorite ? '★' : '☆';
    }
    updateFilterCounts();
    if (currentFilter === 'fav') renderChannels();
  } catch (err) {
    showToast('Favorit konnte nicht gespeichert werden: ' + err, 'error');
  }
}

window.addEventListener('DOMContentLoaded', () => {
  const tbody = document.getElementById('channelsTableBody');
  if (tbody) {
    tbody.addEventListener('click', (e) => {
      const favBtn = e.target.closest('button[data-action="fav"]');
      if (favBtn) {
        const progIdx = parseInt(favBtn.getAttribute('data-prog-idx'), 10);
        if (!isNaN(progIdx)) toggleFavorite(progIdx, favBtn);
        return;
      }
      const row = e.target.closest('tr[data-prog-idx]');
      if (!row) return;
      const progIdx = parseInt(row.getAttribute('data-prog-idx'), 10);
      const ch = currentChannels.find(c => c.prog_idx === progIdx);
      if (ch) playChannel(ch.prog_idx, ch.name, ch.fta);
    });
  }
  loadChannels();
});
