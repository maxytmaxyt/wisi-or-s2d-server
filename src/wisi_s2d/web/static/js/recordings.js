window.REC_STATE = {
  list: [], storage: null, filterLoc: 'all', filterFolder: 'all', search: '', moveIdx: -1, trimIdx: -1,
};
let _recProbeTimer = null;

function setRecTab(tab) {
  const valid = ['media', 'timers', 'storage', 'all'];
  const active = valid.includes(tab) ? tab : 'media';
  try { localStorage.setItem('wisi_rec_tab', active); } catch (e) {}
  document.querySelectorAll('.sys-subtab[data-rec-nav]').forEach(b => b.classList.toggle('active', b.dataset.recNav === active));
  const panels = document.querySelectorAll('.rec-panel[data-rec-tab]');
  panels.forEach(p => p.classList.toggle('is-hidden', active !== 'all' && p.dataset.recTab !== active));
  if (typeof window.retriggerPanelAnim === 'function') window.retriggerPanelAnim(panels);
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

function _applyRecordingsPayload(data) {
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
}

async function loadRecordings(fastMode = true) {
  const listEl = document.getElementById('recordingsList');
  if (fastMode && window.swrCacheGet) {
    const cached = window.swrCacheGet('recordings');
    if (cached && cached.recordings) _applyRecordingsPayload(cached);
  }
  try {
    const res = await fetch(fastMode ? '/api/recordings?fast=1' : '/api/recordings');
    const data = await res.json();
    if (window.swrCacheSet) window.swrCacheSet('recordings', data);
    _applyRecordingsPayload(data);
    if (data.probing && !_recProbeTimer) {
      _recProbeTimer = setTimeout(() => { _recProbeTimer = null; loadRecordings(false); }, 1400);
    }
  } catch (e) {
    if (listEl) listEl.innerHTML = `<div class="empty-msg">Fehler beim Laden: ${escapeHtml(e)}</div>`;
  }
}

async function stopActiveRecordingFromBanner() {
  await fetch('/api/record/stop', { method: 'POST' });
  showToast('Aufnahme beendet');
  setTimeout(() => loadRecordings(false), 450);
}

async function _postRecAction(url, idx, startMsg, fallbackMsg) {
  const r = getRecItem(idx);
  if (!r) return;
  if (startMsg) showToast(`${startMsg} ${r.filename}…`);
  const res = await fetch(url, {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ filename: r.filename, rel_path: r.rel_path, location: r.location, folder: r.folder }),
  });
  const data = await res.json();
  showToast(data.message || (data.success ? fallbackMsg : 'Fehler'), data.success ? 'success' : 'error');
  loadRecordings(false);
}

async function deleteRecording(idx) {
  const r = getRecItem(idx);
  if (!r || !confirm(`Aufnahme "${r.filename}" wirklich löschen?`)) return;
  const res = await fetch(`/api/recordings/${encodeURIComponent(r.filename)}${getRecQuery(r)}`, { method: 'DELETE' });
  const data = await res.json();
  showToast(data.message || 'Gelöscht', data.success ? 'success' : 'error');
  loadRecordings(false);
}

document.addEventListener('click', ev => {
  const btn = ev.target.closest('#recordingsList button[data-act]');
  if (!btn) return;
  btn.closest('details')?.removeAttribute('open');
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
  loadRecordings(true);
  loadTimers();
  if (typeof loadAutoTimers === 'function') loadAutoTimers();
  if (typeof loadServerSettings === 'function') loadServerSettings();
});
