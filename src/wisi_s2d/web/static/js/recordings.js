window.REC_STATE = {
  list: [], storage: null, filterLoc: 'all', filterFolder: 'all', search: '', moveIdx: -1,
};

function setRecTab(tab) {
  const valid = ['media', 'timers', 'storage', 'all'];
  const active = valid.includes(tab) ? tab : 'media';
  try { localStorage.setItem('wisi_rec_tab', active); } catch (e) {}
  document.querySelectorAll('.rec-subtab[data-rec-nav]').forEach(b => b.classList.toggle('active', b.dataset.recNav === active));
  document.querySelectorAll('.rec-panel[data-rec-tab]').forEach(p => p.classList.toggle('is-hidden', active !== 'all' && p.dataset.recTab !== active));
  if ((active === 'storage' || active === 'all') && typeof loadStoragePanel === 'function') loadStoragePanel();
}

function getRecItem(idx) {
  const i = Number(idx);
  return Number.isInteger(i) && i >= 0 ? (window.REC_STATE.list[i] || null) : null;
}

function getRecQuery(r) {
  if (!r) return '';
  const p = new URLSearchParams();
  if (r.location) p.set('loc', r.location);
  if (r.folder) p.set('folder', r.folder);
  const qs = p.toString();
  return qs ? `?${qs}` : '';
}

async function loadRecordings() {
  const listEl = document.getElementById('recordingsList');
  try {
    const res = await fetch('/api/recordings');
    const data = await res.json();
    window.REC_STATE.list = data.recordings || [];
    window.REC_STATE.storage = data.storage || null;
    const errBanner = document.getElementById('recErrorBanner');
    if (errBanner) {
      if (data.recording_error) {
        errBanner.textContent = 'Aufnahme-Warnung: ' + data.recording_error;
        errBanner.classList.remove('is-hidden');
      } else errBanner.classList.add('is-hidden');
    }
    if (typeof updateDiskStatusUi === 'function') updateDiskStatusUi();
    if (typeof renderStorageDropzones === 'function') renderStorageDropzones();
    if (typeof renderFolderFilters === 'function') renderFolderFilters();
    renderRecordingsList();
  } catch (e) {
    if (listEl) listEl.innerHTML = `<div class="empty-msg">Fehler beim Laden: ${escHtml(e)}</div>`;
  }
}

async function stopActiveRecordingFromBanner() {
  await fetch('/api/record/stop', { method: 'POST' });
  showToast('Aufnahme beendet');
  setTimeout(loadRecordings, 450);
}

async function _postRecAction(url, idx, startMsg, fallbackMsg) {
  const r = getRecItem(idx);
  if (!r) return;
  if (startMsg) showToast(`${startMsg} ${r.filename}...`);
  const res = await fetch(url, {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ filename: r.filename, rel_path: r.rel_path, location: r.location, folder: r.folder }),
  });
  const data = await res.json();
  showToast(data.message || (data.success ? fallbackMsg : 'Fehler'));
  loadRecordings();
}

async function deleteRecording(idx) {
  const r = getRecItem(idx);
  if (!r || !confirm(`Aufnahme "${r.filename}" wirklich löschen?`)) return;
  const res = await fetch(`/api/recordings/${encodeURIComponent(r.filename)}${getRecQuery(r)}`, { method: 'DELETE' });
  const data = await res.json();
  showToast(data.message || 'Gelöscht');
  loadRecordings();
}

document.addEventListener('click', ev => {
  const btn = ev.target.closest('#recordingsList button[data-act]');
  if (!btn) return;
  const { recIdx: idx, act } = btn.dataset;
  if (act === 'move' && typeof openMoveModal === 'function') openMoveModal(idx);
  else if (act === 'mp4') _postRecAction('/api/recordings/convert', idx, 'Wandle nach MP4 um:', 'Fertig');
  else if (act === 'decrypt') _postRecAction('/api/recordings/decrypt', idx, 'Entschlüssele:', 'Fertig');
  else if (act === 'trim') trimRecordingPrompt(idx);
  else if (act === 'nas') exportRecordingToNas(idx);
  else if (act === 'del') deleteRecording(idx);
});

window.addEventListener('DOMContentLoaded', () => {
  let savedTab = 'media';
  try { savedTab = localStorage.getItem('wisi_rec_tab') || 'media'; } catch (e) {}
  setRecTab(savedTab);
  loadRecordings();
  loadTimers();
  if (typeof loadAutoTimers === 'function') loadAutoTimers();
  if (typeof loadServerSettings === 'function') loadServerSettings();
});
