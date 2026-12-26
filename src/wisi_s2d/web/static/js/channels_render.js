/**
 * channels_render.js – Progressives Chunk-Rendering der Sendertabelle
 */
const CHANNEL_PAGE_SIZE = 80;
let renderedChannelCount = 0;
let channelObserver = null;

function _activeBtnHtml(isPlaying) {
  return isPlaying ? '<span class="live-eq" aria-hidden="true"><i></i><i></i><i></i></span>Aktiv' : 'Play';
}

function _buildChannelRowHtml(c) {
  const isPlaying = activeProgIdx === c.prog_idx;
  const rem = c.show_remaining_min ? ` (noch ${c.show_remaining_min}m)` : '';
  const epgText = c.current_show ? `▶ ${c.current_show}${c.current_time ? ' · ' + c.current_time : ''}${rem}` : `SID ${c.service_id}`;
  const badges = [];
  if (c.is_radio) badges.push('<span class="tag radio">Radio</span>');
  if (!c.fta) badges.push('<span class="tag enc">Pay-TV</span>');
  const progPct = typeof c.show_progress === 'number' && c.show_progress > 0 ? Math.min(100, c.show_progress) : 0;
  const miniBar = progPct > 0 ? `<div class="ch-epg-mini"><i style="width:${progPct}%"></i></div>` : '';

  return `<tr class="${isPlaying ? 'channel-active' : ''}" data-prog-idx="${c.prog_idx}">
      <td class="ch-lcn">${escapeHtml(c.lcn || '-')}</td>
      <td>
        <div class="ch-title-line">
          <button type="button" class="fav-btn ${c.is_favorite ? 'is-fav' : ''}" data-action="fav" data-prog-idx="${c.prog_idx}" title="Als Favorit markieren">${c.is_favorite ? '★' : '☆'}</button>
          <span class="ch-name">${escapeHtml(c.name)}</span>${badges.join('')}
        </div>
        <div class="ch-epg" title="${escapeHtml(epgText)}">${escapeHtml(epgText)}</div>${miniBar}
      </td>
      <td class="ch-freq">${escapeHtml(c.freq)} ${escapeHtml(c.pol)}</td>
      <td class="col-act"><button type="button" class="sm ${isPlaying ? 'success' : 'primary'}" data-action="play" data-prog-idx="${c.prog_idx}">${_activeBtnHtml(isPlaying)}</button></td>
    </tr>`;
}

function _disconnectChannelObserver() {
  if (channelObserver) { channelObserver.disconnect(); channelObserver = null; }
}

function _appendChannelChunk() {
  const tbody = document.getElementById('channelsTableBody');
  if (!tbody) return;
  document.getElementById('channelLoadSentinel')?.remove();
  const nextEnd = Math.min(filteredChannels.length, renderedChannelCount + CHANNEL_PAGE_SIZE);
  if (nextEnd <= renderedChannelCount) return;

  tbody.insertAdjacentHTML('beforeend', filteredChannels.slice(renderedChannelCount, nextEnd).map(_buildChannelRowHtml).join(''));
  renderedChannelCount = nextEnd;

  if (renderedChannelCount < filteredChannels.length) {
    tbody.insertAdjacentHTML('beforeend', `<tr id="channelLoadSentinel"><td colspan="4" class="table-empty-cell">Lade weitere Sender (${renderedChannelCount} / ${filteredChannels.length})…</td></tr>`);
    const nextSentinel = document.getElementById('channelLoadSentinel');
    const wrapper = document.getElementById('channelsTableWrapper');
    if (nextSentinel && wrapper && 'IntersectionObserver' in window) {
      _disconnectChannelObserver();
      channelObserver = new IntersectionObserver((entries) => {
        if (entries.some(e => e.isIntersecting)) _appendChannelChunk();
      }, { root: wrapper, rootMargin: '120px' });
      channelObserver.observe(nextSentinel);
    }
  } else _disconnectChannelObserver();
}

function updateActiveChannelRow(prevIdx, nextIdx) {
  const tbody = document.getElementById('channelsTableBody');
  if (!tbody) return;
  if (prevIdx && prevIdx > 0) {
    const oldRow = tbody.querySelector(`tr[data-prog-idx="${prevIdx}"]`);
    if (oldRow) {
      oldRow.classList.remove('channel-active');
      const btn = oldRow.querySelector('button[data-action="play"]');
      if (btn) { btn.className = 'sm primary'; btn.textContent = 'Play'; }
    }
  }
  if (nextIdx && nextIdx > 0) {
    const newRow = tbody.querySelector(`tr[data-prog-idx="${nextIdx}"]`);
    if (newRow) {
      newRow.classList.add('channel-active');
      const btn = newRow.querySelector('button[data-action="play"]');
      if (btn) { btn.className = 'sm success'; btn.innerHTML = _activeBtnHtml(true); }
    }
  }
}

function renderChannels() {
  const inp = document.getElementById('channelSearch');
  const clearBtn = document.getElementById('channelSearchClear');
  const q = inp ? inp.value.toLowerCase().trim() : '';
  if (clearBtn) clearBtn.style.display = q ? 'block' : 'none';

  _disconnectChannelObserver();
  const tbody = document.getElementById('channelsTableBody');
  if (!tbody) return;
  filteredChannels = currentChannels.filter(c => {
    if (currentFilter === 'fav' && !c.is_favorite) return false;
    if (currentFilter === 'tv' && c.is_radio) return false;
    if (currentFilter === 'radio' && !c.is_radio) return false;
    if (currentFilter === 'fta' && !c.fta) return false;
    if (currentFilter === 'enc' && c.fta) return false;
    if (q) return (c.name || '').toLowerCase().includes(q) || String(c.lcn).includes(q) || String(c.service_id).includes(q) || (c.current_show || '').toLowerCase().includes(q);
    return true;
  });

  const countMeta = document.getElementById('channelVisibleCount');
  if (countMeta) countMeta.textContent = currentChannels.length > 0 ? `${filteredChannels.length}/${currentChannels.length}` : '';

  tbody.innerHTML = '';
  renderedChannelCount = 0;
  if (filteredChannels.length === 0) {
    tbody.innerHTML = '<tr><td colspan="4" class="table-empty-cell">Keine passenden Sender gefunden.</td></tr>';
    return;
  }
  _appendChannelChunk();
}
