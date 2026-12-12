function updateDiskStatusUi() {
  const s = window.REC_STATE.storage;
  const badge = document.getElementById('diskFreeBadge');
  const chip = document.getElementById('recTargetChip');
  if (!s) return;
  const activeInfo = s.active_target === 'usb' && s.usb ? s.usb : s.internal;
  const freeMb = Number(activeInfo?.free_mb || 0);
  const freeTxt = freeMb >= 2048 ? `${(freeMb / 1024).toFixed(1)} GB` : `${Math.round(freeMb)} MB`;
  if (chip) chip.textContent = s.active_target === 'usb' ? 'Ziel: USB-Stick' : 'Ziel: Intern';
  if (badge) {
    badge.textContent = `Speicher (${s.active_target === 'usb' ? 'USB' : 'Intern'}): ${freeTxt} frei`;
    badge.className = 'tag mono ' + (freeMb < 500 ? 'enc' : (freeMb < 1500 ? 'radio' : 'fta'));
  }
  const cards = document.getElementById('recStorageCards');
  if (cards) cards.innerHTML = _renderStorageCard('internal', 'Interner Speicher (eMMC)', s.internal, s.active_target === 'internal') + _renderStorageCard('usb', 'USB-Aufnahme-Stick', s.usb, s.active_target === 'usb');
}

function _renderStorageCard(key, title, info, isActive) {
  if (!info) return `<div class="storage-card"><div class="storage-card-head"><strong>${escapeHtml(title)}</strong><span class="tag neutral">Nicht verbunden</span></div><div class="card-subtitle">Kein USB-Stick eingehängt (/mnt/wisi-usb). Unten suchen &amp; einrichten.</div></div>`;
  const total = Math.max(1, Number(info.total_mb || 1));
  const usedPct = Math.min(100, Math.max(0, Math.round(((total - Number(info.free_mb || 0)) / total) * 100)));
  const freeLabel = info.free_mb >= 2048 ? `${(info.free_mb / 1024).toFixed(1)} GB frei` : `${Math.round(info.free_mb)} MB frei`;
  const totLabel = info.total_mb >= 2048 ? `${(info.total_mb / 1024).toFixed(1)} GB` : `${Math.round(info.total_mb)} MB`;
  return `<div class="storage-card ${isActive ? 'active' : ''}">
    <div class="storage-card-head"><strong>${escapeHtml(title)}</strong>${isActive ? '<span class="tag fta">Aktiv</span>' : `<button type="button" class="primary sm" onclick="setStorageTarget('${key}')">Als Ziel nutzen</button>`}</div>
    <div class="mono card-subtitle">${escapeHtml(info.dir)}</div>
    <div class="storage-bar"><span style="width:${usedPct}%"></span></div>
    <div class="card-header-row" style="font-size:0.77rem;"><span>${freeLabel}</span><span class="card-subtitle">Gesamt: ${totLabel}</span></div>
  </div>`;
}

function _collectDropTargets() {
  const s = window.REC_STATE.storage;
  const activeLoc = s && s.active_target === 'usb' && s.usb ? 'usb' : 'internal';
  const targets = [{ loc: 'internal', folder: '', title: 'Intern · Hauptordner', sub: s?.internal ? `${Math.round(s.internal.free_mb)} MB frei` : 'Standard' }];
  if (s && s.usb) targets.push({ loc: 'usb', folder: '', title: 'USB-Stick · Hauptordner', sub: `${(s.usb.free_mb / 1024).toFixed(1)} GB frei` });
  const folders = new Set([...(s?.preset_folders || ['Filme', 'Serien', 'Dokus']), ...(s?.folders || [])]);
  folders.forEach(f => targets.push({ loc: activeLoc, folder: f, title: f, sub: `Ordner auf ${activeLoc === 'usb' ? 'USB-Stick' : 'Intern'}` }));
  if (s && s.nas_dir) targets.push({ loc: 'nas', folder: '', title: 'NAS-Export', sub: s.nas_dir });
  return targets;
}

function renderStorageDropzones() {
  const strip = document.getElementById('recDropzones');
  if (!strip) return;
  strip.innerHTML = _collectDropTargets().map(t => `<button type="button" class="dropzone-tile" data-dest-loc="${escapeHtml(t.loc)}" data-dest-folder="${escapeHtml(t.folder)}"><span class="dropzone-tile-title">${escapeHtml(t.title)}</span><span class="dropzone-tile-sub">${escapeHtml(t.sub)}</span></button>`).join('');
  strip.querySelectorAll('.dropzone-tile').forEach(tile => {
    tile.addEventListener('dragover', e => { e.preventDefault(); tile.classList.add('drag-over'); });
    tile.addEventListener('dragleave', () => tile.classList.remove('drag-over'));
    tile.addEventListener('drop', e => {
      e.preventDefault();
      tile.classList.remove('drag-over');
      const idx = e.dataTransfer?.getData('text/plain');
      if (idx !== '') executeMoveRecording(idx, tile.dataset.destLoc, tile.dataset.destFolder);
    });
    tile.addEventListener('click', () => {
      if (tile.dataset.destFolder) setRecFilter('folder', tile.dataset.destFolder);
      else if (tile.dataset.destLoc === 'internal' || tile.dataset.destLoc === 'usb') setRecFilter('loc', tile.dataset.destLoc);
    });
  });
}

function openMoveModal(idx) {
  const r = getRecItem(idx);
  const modal = document.getElementById('recMoveModal');
  const box = document.getElementById('recMoveTargets');
  if (!r || !modal || !box) return;
  window.REC_STATE.moveIdx = Number(idx);
  document.getElementById('recMoveTitle').textContent = r.filename;
  box.innerHTML = _collectDropTargets().map(t => `<button type="button" class="dropzone-tile" data-move-loc="${escapeHtml(t.loc)}" data-move-folder="${escapeHtml(t.folder)}"><span class="dropzone-tile-title">${escapeHtml(t.title)}</span><span class="dropzone-tile-sub">${escapeHtml(t.sub)}</span></button>`).join('');
  modal.classList.remove('is-hidden');
}

document.addEventListener('click', ev => {
  const btn = ev.target.closest('#recMoveTargets button[data-move-loc]');
  if (!btn) return;
  executeMoveRecording(window.REC_STATE.moveIdx, btn.dataset.moveLoc, btn.dataset.moveFolder);
  closeMoveModal();
});

function closeMoveModal() { document.getElementById('recMoveModal')?.classList.add('is-hidden'); }

async function executeMoveRecording(idx, destLoc, destFolder) {
  const r = getRecItem(idx);
  if (!r) return;
  showToast(`Verschiebe ${r.filename}…`);
  const res = await fetch('/api/recordings/move', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ filename: r.filename, rel_path: r.rel_path, src_location: r.location, src_folder: r.folder, dest_location: destLoc, dest_folder: destFolder || '' }),
  });
  const data = await res.json();
  showToast(data.message || (data.success ? 'Verschoben' : 'Fehler'), data.success ? 'success' : 'error');
  if (data.success) loadRecordings(false);
}

async function createRecFolder() {
  const inp = document.getElementById('newFolderNameInput');
  const name = inp?.value.trim() || '';
  if (!name) return showToast('Bitte Ordnernamen eingeben', 'error');
  const res = await fetch('/api/recordings/folder', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ folder: name }) });
  const data = await res.json();
  showToast(data.message || 'Ordner erstellt', data.success ? 'success' : 'error');
  if (data.success && inp) { inp.value = ''; window.REC_STATE.storage = data.storage; renderStorageDropzones(); renderFolderFilters(); }
}
