function setRecView(mode) {
  const list = document.getElementById('recordingsList');
  if (!list) return;
  const isGallery = mode === 'gallery';
  list.classList.toggle('rec-gallery', isGallery);
  document.getElementById('btnRecListView')?.classList.toggle('active', !isGallery);
  document.getElementById('btnRecGalleryView')?.classList.toggle('active', isGallery);
  try { localStorage.setItem('wisi_rec_view', mode); } catch (e) {}
}

function setRecFilter(kind, value) {
  if (kind === 'loc') {
    window.REC_STATE.filterLoc = value;
    document.querySelectorAll('#recLocFilters .filter-pill').forEach(b => b.classList.toggle('active', b.dataset.recLoc === value));
  } else if (kind === 'folder') { window.REC_STATE.filterFolder = value; renderFolderFilters(); }
  else if (kind === 'search') window.REC_STATE.search = String(value || '').trim().toLowerCase();
  renderRecordingsList();
}

function renderFolderFilters() {
  const box = document.getElementById('recFolderFilter');
  if (!box) return;
  const cur = window.REC_STATE.filterFolder || 'all';
  const folders = new Set();
  (window.REC_STATE.list || []).forEach(r => { if (r.folder) folders.add(r.folder); });
  ((window.REC_STATE.storage && window.REC_STATE.storage.folders) || []).forEach(f => folders.add(f));
  const items = [['all', 'Alle Ordner'], ['__root__', 'Hauptordner'], ...Array.from(folders).sort().map(f => [f, f])];
  box.innerHTML = items.map(([val, label]) => `<button type="button" class="filter-pill ${cur === val ? 'active' : ''}" data-folder-val="${escapeHtml(val)}">${escapeHtml(label)}</button>`).join('');
}

document.addEventListener('click', ev => {
  const fbtn = ev.target.closest('#recFolderFilter button[data-folder-val]');
  if (fbtn) setRecFilter('folder', fbtn.dataset.folderVal);
});

function _completenessPill(r) {
  const cls = r.completeness === 'complete' ? 'fta' : (r.completeness === 'incomplete' ? 'enc' : (r.completeness === 'partial' || r.completeness === 'warning' ? 'radio' : 'neutral'));
  return `<span class="tag mono ${cls}">${escapeHtml(r.completeness_label || r.duration_str || 'Bereit')}</span>`;
}

function _buildRecRowHtml(r, idx) {
  const qs = getRecQuery(r), enc = encodeURIComponent(r.filename);
  const badge = r.is_mp4 ? '<span class="tag fta">MP4</span>' : '<span class="tag neutral">TS</span>';
  const locTag = r.location === 'usb' ? '<span class="tag tv">USB-Stick</span>' : '<span class="tag neutral">Intern</span>';
  const folderTag = r.folder ? `<span class="tag radio">${escapeHtml(r.folder)}</span>` : '';
  const codecTxt = r.video_codec ? `<span class="tag neutral mono">${escapeHtml(r.video_codec)}${r.resolution ? ' ' + escapeHtml(r.resolution) : ''}</span>` : '';
  const playUrl = `/?play_rec=${enc}${r.location ? '&loc=' + encodeURIComponent(r.location) : ''}${r.folder ? '&folder=' + encodeURIComponent(r.folder) : ''}`;
  const thumb = `<div class="rec-thumb-wrap"><span style="position:absolute;">${r.is_mp4 ? 'MP4' : 'MPEG-TS'}</span><img class="rec-thumb" loading="lazy" src="/api/recordings/thumb/${enc}${qs}" alt="" onerror="this.style.display='none'"></div>`;
  const moreItems = `${r.is_mp4 ? '' : `<button type="button" class="secondary sm" data-act="mp4" data-rec-idx="${idx}">Als MP4 speichern</button>`}
    <button type="button" class="secondary sm" data-act="trim" data-rec-idx="${idx}">Schneiden…</button>
    ${r.is_mp4 ? '' : `<button type="button" class="secondary sm" data-act="decrypt" data-rec-idx="${idx}">Entschlüsseln</button>`}
    <button type="button" class="secondary sm" data-act="nas" data-rec-idx="${idx}">Ins NAS exportieren</button>
    <a class="btn-link" href="/api/recordings/${enc}${qs}" download><span class="btn-like secondary sm">Download</span></a>`;
  const actions = `<a class="btn-link" href="${playUrl}"><span class="btn-like primary sm">▶ Abspielen</span></a>
    <button type="button" class="secondary sm" data-act="move" data-rec-idx="${idx}">Verschieben</button>
    <details class="tv-more-menu"><summary class="btn-like secondary sm">Aktionen &#9662;</summary><div class="tv-more-pop">${moreItems}</div></details>
    <button type="button" class="danger sm" data-act="del" data-rec-idx="${idx}">Löschen</button>`;
  return `<div class="item-row" draggable="true" data-rec-idx="${idx}">${thumb}<div class="item-info">
    <div class="rec-card-head"><span class="rec-drag-handle" title="Ziehen zum Verschieben">&#8942;&#8942;</span>${badge}${locTag}${folderTag}<span class="item-title">${escapeHtml(r.filename)}</span></div>
    <div class="item-sub"><span class="mono">${r.size_mb} MB</span><span>${escapeHtml(r.created)}</span>${_completenessPill(r)}${codecTxt}${r.has_nfo ? '<span class="tag neutral">NFO</span>' : ''}</div>
  </div><div class="rec-actions">${actions}</div></div>`;
}

function renderRecordingsList() {
  const listEl = document.getElementById('recordingsList');
  if (!listEl) return;
  const st = window.REC_STATE, rows = [];
  (st.list || []).forEach((r, idx) => {
    if (st.filterLoc !== 'all' && (r.location || 'internal') !== st.filterLoc) return;
    if (st.filterFolder === '__root__' && r.folder) return;
    if (st.filterFolder !== 'all' && st.filterFolder !== '__root__' && r.folder !== st.filterFolder) return;
    if (st.search && !`${r.filename} ${r.folder || ''} ${r.location_label || ''}`.toLowerCase().includes(st.search)) return;
    rows.push({ r, idx });
  });
  if (!rows.length) { listEl.innerHTML = '<div class="empty-msg">Keine passenden Aufnahmen gefunden.</div>'; return; }
  listEl.innerHTML = rows.map(({ r, idx }) => _buildRecRowHtml(r, idx)).join('');
  listEl.querySelectorAll('.item-row[draggable]').forEach(el => {
    el.addEventListener('dragstart', e => { el.classList.add('dragging'); e.dataTransfer?.setData('text/plain', el.dataset.recIdx || ''); });
    el.addEventListener('dragend', () => el.classList.remove('dragging'));
  });
  let savedView = 'list';
  try { savedView = localStorage.getItem('wisi_rec_view') || 'list'; } catch (e) {}
  setRecView(savedView);
}

function trimRecordingPrompt(idx) {
  const r = getRecItem(idx), modal = document.getElementById('recTrimModal');
  if (!r || !modal) return;
  window.REC_STATE.trimIdx = Number(idx);
  document.getElementById('recTrimTitle').textContent = r.filename;
  document.getElementById('trimStartSec').value = '0';
  document.getElementById('trimEndSec').value = '';
  document.getElementById('trimReplaceOrig').checked = false;
  modal.classList.remove('is-hidden');
}

function closeTrimModal() { document.getElementById('recTrimModal')?.classList.add('is-hidden'); }

async function submitTrimModal() {
  const r = getRecItem(window.REC_STATE.trimIdx);
  if (!r) return;
  const start = parseFloat(document.getElementById('trimStartSec')?.value || '0') || 0;
  const endRaw = document.getElementById('trimEndSec')?.value.trim() || '';
  const replace = !!document.getElementById('trimReplaceOrig')?.checked;
  closeTrimModal();
  showToast(`Schneide ${r.filename}…`);
  const res = await fetch('/api/recordings/trim', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ filename: r.filename, rel_path: r.rel_path, location: r.location, folder: r.folder, start_sec: start, end_sec: endRaw ? parseFloat(endRaw) : 0, replace }),
  });
  const data = await res.json();
  showToast(data.message || 'Fertig', data.success ? 'success' : 'error');
  loadRecordings(false);
}

async function exportRecordingToNas(idx) { return _postRecAction('/api/recordings/export', idx, '', 'Exportiert'); }
