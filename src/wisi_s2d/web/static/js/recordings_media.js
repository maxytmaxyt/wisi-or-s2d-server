/**
 * recordings_media.js – Galerie-Ansicht, verlustfreier Schnitt & NAS-Export
 */
function setRecView(mode) {
  const list = document.getElementById('recordingsList');
  const bList = document.getElementById('btnRecListView');
  const bGal = document.getElementById('btnRecGalleryView');
  const isGal = mode === 'gallery';
  if (list) list.classList.toggle('rec-gallery', isGal);
  if (bList) bList.className = isGal ? 'secondary sm' : 'primary sm';
  if (bGal) bGal.className = isGal ? 'primary sm' : 'secondary sm';
  try { localStorage.setItem('wisi_rec_view', isGal ? 'gallery' : 'list'); } catch (e) {}
}

async function trimRecordingPrompt(filename) {
  const startRaw = prompt(`Verlustfrei schneiden (${filename})\nStartzeit in Sekunden (z. B. 120):`, '0');
  if (startRaw === null) return;
  const endRaw = prompt('Endzeit in Sekunden (leer = bis Schluss):', '');
  if (endRaw === null) return;
  const startSec = parseFloat(startRaw) || 0;
  const endSec = endRaw.trim() ? parseFloat(endRaw) : null;
  const replace = confirm('Originaldatei überschreiben? (Abbrechen = neue Datei *_cut anlegen)');
  showToast('Schneide Aufnahme verlustfrei…');
  try {
    const res = await fetch('/api/recordings/trim', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ filename, start_sec: startSec, end_sec: endSec, replace }),
    });
    const d = await res.json();
    showToast(d.message, d.success ? 'success' : 'error');
    if (d.success && typeof loadRecordings === 'function') loadRecordings();
  } catch (err) {
    showToast('Schnitt-Fehler: ' + err, 'error');
  }
}

async function exportRecordingToNas(filename, btnEl) {
  if (btnEl) { btnEl.disabled = true; btnEl.textContent = 'Export…'; }
  try {
    const res = await fetch('/api/recordings/export', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ filename }),
    });
    const d = await res.json();
    showToast(d.message, d.success ? 'success' : 'error');
  } catch (err) {
    showToast('NAS-Export Fehler: ' + err, 'error');
  } finally {
    if (btnEl) { btnEl.disabled = false; btnEl.textContent = 'NAS'; }
  }
}

window.addEventListener('DOMContentLoaded', () => {
  try {
    const saved = localStorage.getItem('wisi_rec_view');
    if (saved === 'gallery') setRecView('gallery');
  } catch (e) {}
});
