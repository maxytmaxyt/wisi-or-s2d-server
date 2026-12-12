function setRecView(mode) {
  const list = document.getElementById('recordingsList');
  if (!list) return;
  const isGallery = mode === 'gallery';
  list.classList.toggle('rec-gallery', isGallery);
  document.getElementById('btnRecListView')?.classList.toggle('btn-primary', !isGallery);
  document.getElementById('btnRecGalleryView')?.classList.toggle('btn-primary', isGallery);
  try { localStorage.setItem('wisi_rec_view', mode); } catch (e) {}
}

function setRecFilter(kind, value) {
  if (kind === 'loc') {
    window.REC_STATE.filterLoc = value;
    document.querySelectorAll('#recLocFilters .filter-chip').forEach(b => b.classList.toggle('active', b.dataset.recLoc === value));
  } else if (kind === 'folder') {
    window.REC_STATE.filterFolder = value;
    renderFolderFilters();
  } else if (kind === 'search') {
    window.REC_STATE.search = String(value || '').trim().toLowerCase();
  }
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
  box.innerHTML = items.map(([val, label]) =>
    `<button class="filter-chip ${cur === val ? 'active' : ''}" onclick="setRecFilter('folder', '${escHtml(val)}')">${escHtml(label)}</button>`
  ).join('');
}

function _completenessPill(r) {
  const cls = r.completeness === 'complete' ? 'pill-ok' : (r.completeness === 'incomplete' ? 'pill-err' : (r.completeness === 'partial' || r.completeness === 'warning' ? 'pill-warn' : ''));
  return `<span class="pill mono ${cls}">${escHtml(r.completeness_label || r.duration_str || 'Bereit')}</span>`;
}

function _buildRecRowHtml(r, idx) {
  const qs = getRecQuery(r);
  const enc = encodeURIComponent(r.filename);
  const badge = r.is_mp4 ? '<span class="pill pill-ok">MP4</span>' : '<span class="pill">TS</span>';
  const locPill = r.location === 'usb' ? '<span class="pill pill-usb">USB-Stick</span>' : '<span class="pill">Intern</span>';
  const folderPill = r.folder ? `<span class="pill">${escHtml(r.folder)}</span>` : '';
  const codecTxt = r.video_codec ? `<span class="pill mono">${escHtml(r.video_codec)}${r.resolution ? ' ' + escHtml(r.resolution) : ''}</span>` : '';
  const playUrl = `/?play_rec=${enc}${r.location ? '&loc=' + encodeURIComponent(r.location) : ''}${r.folder ? '&folder=' + encodeURIComponent(r.folder) : ''}`;
  const thumb = `<div class="rec-thumb-wrap"><img class="rec-thumb" loading="lazy" src="/api/recordings/thumb/${enc}${qs}" alt="" onerror="this.style.display='none'"></div>`;
  const actions = `<a class="btn btn-primary btn-xs" href="${playUrl}">Abspielen</a>
    <button class="btn btn-xs" data-act="move" data-rec-idx="${idx}">Verschieben</button>
    ${r.is_mp4 ? '' : `<button class="btn btn-xs" data-act="mp4" data-rec-idx="${idx}">MP4</button>`}
    <button class="btn btn-xs" data-act="trim" data-rec-idx="${idx}">Schnitt</button>
    ${r.is_mp4 ? '' : `<button class="btn btn-xs" data-act="decrypt" data-rec-idx="${idx}">Entschl.</button>`}
    <button class="btn btn-xs" data-act="nas" data-rec-idx="${idx}">NAS</button>
    <a class="btn btn-xs" href="/api/recordings/${enc}${qs}" download>Download</a>
    <button class="btn btn-danger btn-xs" data-act="del" data-rec-idx="${idx}">Löschen</button>`;
  return `<div class="item-row" draggable="true" data-rec-idx="${idx}">${thumb}<div class="item-info">
    <div class="rec-card-head"><span class="rec-drag-handle" title="Ziehen zum Verschieben">&#8942;&#8942;</span>${badge}${locPill}${folderPill}<span class="item-title">${escHtml(r.filename)}</span></div>
    <div class="item-sub"><span class="mono">${r.size_mb} MB</span><span>${escHtml(r.created)}</span>${_completenessPill(r)}${codecTxt}${r.has_nfo ? '<span class="pill">NFO</span>' : ''}</div>
  </div><div class="rec-actions">${actions}</div></div>`;
}

function renderRecordingsList() {
  const listEl = document.getElementById('recordingsList');
  if (!listEl) return;
  const st = window.REC_STATE;
  const rows = [];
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

async function trimRecordingPrompt(idx) {
  const r = getRecItem(idx);
  if (!r) return;
  const start = prompt(`Start-Versatz in Sekunden abschneiden (${r.filename}):`, '0');
  if (start === null) return;
  const end = prompt('Optionales Ende in Sekunden (leer = bis Ende behalten):', '');
  const replace = confirm('Originaldatei durch gekürzte Fassung ersetzen? (Abbrechen = Kopie _cut anlegen)');
  const res = await fetch('/api/recordings/trim', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ filename: r.filename, rel_path: r.rel_path, location: r.location, folder: r.folder, start_sec: parseFloat(start) || 0, end_sec: end ? parseFloat(end) : 0, replace }),
  });
  const data = await res.json();
  showToast(data.message || 'Fertig');
  loadRecordings();
}

async function exportRecordingToNas(idx) {
  return _postRecAction('/api/recordings/export', idx, '', 'Exportiert');
}
