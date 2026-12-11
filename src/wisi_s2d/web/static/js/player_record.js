/**
 * player_record.js – Sofortaufnahme aus dem Player & Wiedergabe von Aufnahmen
 */

async function stopActiveRecordingFromBanner() {
  const r = await fetch('/api/record/stop', { method: 'POST' });
  const d = await r.json();
  showToast(d.message, d.success ? 'success' : 'error');
  if (typeof loadRecordings === 'function') loadRecordings();
  pollStatus();
}

async function toggleRecording() {
  try {
    const st = await (await fetch('/api/status')).json();
    if (st.recording && st.recording.active) {
      await stopActiveRecordingFromBanner();
    } else if (!activeProgIdx || activeProgIdx <= 0) {
      showToast('Bitte erst einen Live-Kanal auswählen.', 'error');
    } else {
      const r = await fetch('/api/record/start', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ prog_idx: activeProgIdx }),
      });
      const d = await r.json();
      showToast(d.message, d.success ? 'success' : 'error');
      pollStatus();
    }
  } catch (err) {
    showToast('Aufnahme-Fehler: ' + err, 'error');
  }
}

async function playRecordedFile(filename) {
  const vid = document.getElementById('videoElement');
  if (!vid) {
    window.location.href = '/?play_rec=' + encodeURIComponent(filename);
    return;
  }
  const prevIdx = activeProgIdx;
  destroyMpegtsPlayer();
  if (prevIdx && prevIdx > 0) fetch('/api/stream/stop', { method: 'POST' }).catch(() => {});
  if (typeof ensureStreamToken === 'function') await ensureStreamToken();
  activeProgIdx = 0;
  activeChannelName = filename;
  try { localStorage.setItem('wisi_web_playing', '0'); } catch (e) {}
  _setTextCached('playerChannelName', 'Aufnahme: ' + filename);
  const ftaBadge = document.getElementById('playerFtaBadge');
  if (ftaBadge) { ftaBadge.className = 'tag fta'; ftaBadge.textContent = 'Aufnahme'; }
  const nowEl = document.getElementById('playerNowPlaying');
  if (nowEl) nowEl.textContent = 'Wiedergabe einer gespeicherten Aufnahme';
  const isMp4 = filename.toLowerCase().endsWith('.mp4');
  const tokQ = typeof _cachedStreamToken === 'string' && _cachedStreamToken ? `?st=${encodeURIComponent(_cachedStreamToken)}` : '';
  const playUrl = isMp4
    ? `${window.location.origin}/api/recordings/${encodeURIComponent(filename)}${tokQ}`
    : (isAppleSafariBrowser(vid)
      ? `${window.location.origin}/api/recordings/hls/${encodeURIComponent(filename)}/index.m3u8${tokQ}`
      : `${window.location.origin}/api/recordings/stream/${encodeURIComponent(filename)}${tokQ}`);
  setStandbyVisible(false);
  setTimeshiftEnabled(false);
  try { vid.muted = localStorage.getItem('wisi_player_muted') === '1'; } catch (e) { vid.muted = false; }
  vid.src = playUrl;
  vid.controls = true;
  if (typeof playVideoWithAudioFallback === 'function') playVideoWithAudioFallback(vid, vid.play());
  else vid.play().catch(() => {});
  if (typeof updateActiveChannelRow === 'function') updateActiveChannelRow(prevIdx, null);
  showToast('Spiele Aufnahme: ' + filename);
}
