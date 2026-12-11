/**
 * sys_zip_upload.js – Offline-ZIP-Upload mit Fortschrittsanzeige & Reconnect nach Neustart
 */
function _waitServerBackAfterZipUpdate(statusEl, btn) {
  let tries = 0;
  const poll = setInterval(async () => {
    tries += 1;
    try {
      const res = await fetch('/api/status', { cache: 'no-store' });
      if (res.ok) {
        clearInterval(poll);
        if (statusEl) statusEl.textContent = 'Server nach Update wieder online – lade Seite neu…';
        showToast('Offline-Update abgeschlossen – Server neugestartet.', 'success');
        setTimeout(() => window.location.reload(), 600);
        return;
      }
    } catch (e) {}
    if (tries > 40) {
      clearInterval(poll);
      if (btn) btn.disabled = false;
      if (statusEl) statusEl.textContent = 'Neustart dauert länger – bitte Seite manuell neu laden.';
    }
  }, 1500);
}

function uploadOfflineZip(forceOverride) {
  const input = document.getElementById('offlineZipInput');
  const statusEl = document.getElementById('zipUploadStatus');
  const btn = document.getElementById('btnUploadOfflineZip');
  const file = input && input.files && input.files[0];
  if (!file) { showToast('Bitte zuerst eine .zip-Datei auswählen.', 'error'); return; }
  if (!forceOverride && !confirm(`„${file.name}“ hochladen, Code-Dateien überschreiben und wisi-server neu starten?`)) return;

  if (btn) btn.disabled = true;
  const xhr = new XMLHttpRequest();
  xhr.open('POST', '/api/update/upload-zip' + (forceOverride ? '?force=1' : ''), true);
  xhr.setRequestHeader('Content-Type', 'application/zip');
  xhr.setRequestHeader('X-Upload-Filename', encodeURIComponent(file.name));

  xhr.upload.onprogress = (ev) => {
    if (!ev.lengthComputable || !statusEl) return;
    const pct = Math.min(100, Math.round((ev.loaded / ev.total) * 100));
    const loadedMb = (ev.loaded / 1048576).toFixed(1);
    const totalMb = (ev.total / 1048576).toFixed(1);
    statusEl.textContent = pct < 100
      ? `Lade hoch: ${pct}% (${loadedMb} / ${totalMb} MB)…`
      : 'Entpacke ZIP & überschreibe Server-Dateien…';
  };

  xhr.onload = () => {
    let data = {};
    try { data = JSON.parse(xhr.responseText || '{}'); } catch (e) {}
    if (xhr.status === 409 && !forceOverride) {
      if (btn) btn.disabled = false;
      if (confirm((data.message || 'Aktive Aufnahme läuft.') + '\n\nTrotzdem installieren?')) uploadOfflineZip(true);
      return;
    }
    if (xhr.status >= 200 && xhr.status < 300 && data.success) {
      if (statusEl) statusEl.textContent = data.message || 'Installiert – warte auf Neustart…';
      showToast(data.message || 'ZIP installiert – Neustart läuft…', 'success');
      setTimeout(() => _waitServerBackAfterZipUpdate(statusEl, btn), 1800);
    } else {
      if (btn) btn.disabled = false;
      const msg = data.message || `Upload fehlgeschlagen (HTTP ${xhr.status})`;
      if (statusEl) statusEl.textContent = msg;
      showToast(msg, 'error');
    }
  };

  xhr.onerror = () => {
    if (btn) btn.disabled = false;
    if (statusEl) statusEl.textContent = 'Netzwerkfehler beim Hochladen.';
    showToast('Netzwerkfehler beim ZIP-Upload.', 'error');
  };

  if (statusEl) statusEl.textContent = 'Starte Upload…';
  xhr.send(file);
}
