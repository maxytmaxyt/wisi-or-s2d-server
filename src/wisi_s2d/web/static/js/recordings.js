/**
 * recordings.js – Gespeicherte Aufnahmen, Konvertierung, Entschlüsselung & Download
 */

async function loadRecordings() {
  const div = document.getElementById('recordingsList');
  if (!div) return;
  try {
    const res = await fetch('/api/recordings');
    const data = await res.json();
    if (!data.recordings || data.recordings.length === 0) {
      div.innerHTML = '<p class="empty-msg">Keine Aufnahmen vorhanden.</p>';
      return;
    }
    div.innerHTML = data.recordings.map(r => `
      <div class="item-row">
        <div class="rec-meta-wrap">
          <img class="rec-thumb" loading="lazy" alt="" src="/api/recordings/thumb/${encodeURIComponent(r.filename)}" onerror="this.style.display='none'">
          <div style="min-width:0;">
            <div class="item-row-title">
              <span class="tag ${r.is_mp4 ? 'fta' : 'neutral'}">${r.is_mp4 ? 'MP4' : 'TS'}</span>
              <span>${escapeHtml(r.filename)}</span>
            </div>
            <div class="item-row-sub">${escapeHtml(r.size_mb)} MB · ${escapeHtml(r.created)}${r.has_nfo ? ' · NFO' : ''}</div>
          </div>
        </div>
        <div class="item-row-actions">
          <button class="primary sm" data-rec-action="play" data-filename="${escapeHtml(r.filename)}">Abspielen</button>
          ${!r.is_mp4 && ffmpegAvailable ? `<button class="secondary sm" data-rec-action="convert" data-filename="${escapeHtml(r.filename)}">MP4</button>` : ''}
          ${ffmpegAvailable ? `<button class="secondary sm" data-rec-action="trim" data-filename="${escapeHtml(r.filename)}">Schnitt</button>` : ''}
          ${!r.is_mp4 ? `<button class="secondary sm" data-rec-action="decrypt" data-filename="${escapeHtml(r.filename)}">Entschl.</button>` : ''}
          <button class="secondary sm" data-rec-action="export" data-filename="${escapeHtml(r.filename)}">NAS</button>
          <a href="/api/recordings/${encodeURIComponent(r.filename)}" download style="text-decoration:none;"><button type="button" class="secondary sm">Download</button></a>
          <button class="danger sm" data-rec-action="delete" data-filename="${escapeHtml(r.filename)}">Löschen</button>
        </div>
      </div>`).join('');
  } catch (err) {
    div.innerHTML = `<p class="empty-msg">Fehler beim Laden: ${escapeHtml(err)}</p>`;
  }
}

async function convertRecordingToMp4(filename, btnEl) {
  if (btnEl) { btnEl.disabled = true; btnEl.textContent = 'Konvertiere…'; }
  showToast('Konvertiere ' + filename + ' nach MP4…');
  try {
    const res = await fetch('/api/recordings/convert', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ filename }),
    });
    const data = await res.json();
    showToast(data.message, data.success ? 'success' : 'error');
    loadRecordings();
  } catch (e) {
    showToast('Fehler bei Konvertierung: ' + e, 'error');
    if (btnEl) { btnEl.disabled = false; btnEl.textContent = 'In MP4 wandeln'; }
  }
}

async function decryptRecording(filename, btnEl) {
  if (btnEl) { btnEl.disabled = true; btnEl.textContent = 'Entschlüssele…'; }
  showToast('Entschlüssele ' + filename + '…');
  try {
    const res = await fetch('/api/recordings/decrypt', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ filename }),
    });
    const data = await res.json();
    showToast(data.message, data.success ? 'success' : 'error');
    loadRecordings();
  } catch (e) {
    showToast('Fehler bei Entschlüsselung: ' + e, 'error');
    if (btnEl) { btnEl.disabled = false; btnEl.textContent = 'Entschlüsseln'; }
  }
}

async function deleteRecording(filename) {
  if (!confirm('Aufnahme wirklich löschen: ' + filename + '?')) return;
  try {
    const res = await fetch('/api/recordings/' + encodeURIComponent(filename), { method: 'DELETE' });
    const data = await res.json();
    showToast(data.message, data.success ? 'success' : 'error');
    loadRecordings();
  } catch (err) {
    showToast('Fehler beim Löschen: ' + err, 'error');
  }
}

async function stopActiveRecordingFromBanner() {
  const r = await fetch('/api/record/stop', { method: 'POST' });
  const d = await r.json();
  showToast(d.message, d.success ? 'success' : 'error');
  loadRecordings();
  pollStatus();
}

window.addEventListener('DOMContentLoaded', () => {
  const recList = document.getElementById('recordingsList');
  if (recList) {
    recList.addEventListener('click', (e) => {
      const btn = e.target.closest('button[data-rec-action]');
      if (!btn) return;
      const action = btn.getAttribute('data-rec-action');
      const filename = btn.getAttribute('data-filename');
      if (!filename) return;
      if (action === 'play') window.location.href = '/?play_rec=' + encodeURIComponent(filename);
      else if (action === 'convert') convertRecordingToMp4(filename, btn);
      else if (action === 'trim' && typeof trimRecordingPrompt === 'function') trimRecordingPrompt(filename);
      else if (action === 'decrypt') decryptRecording(filename, btn);
      else if (action === 'export' && typeof exportRecordingToNas === 'function') exportRecordingToNas(filename, btn);
      else if (action === 'delete') deleteRecording(filename);
    });
  }
  loadRecordings();
});
