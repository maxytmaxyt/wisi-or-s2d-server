/**
 * player_actions.js – Stopp, PiP, Vollbild, URL kopieren & VLC öffnen
 */

async function togglePip() {
  const vid = document.getElementById('videoElement');
  if (!vid) return;
  try {
    if (document.pictureInPictureElement) await document.exitPictureInPicture();
    else if (document.pictureInPictureEnabled && vid.requestPictureInPicture) await vid.requestPictureInPicture();
    else if (vid.webkitSupportsPresentationMode && vid.webkitSupportsPresentationMode('picture-in-picture')) {
      const nextMode = vid.webkitPresentationMode === 'picture-in-picture' ? 'inline' : 'picture-in-picture';
      vid.webkitSetPresentationMode(nextMode);
    } else showToast('Bild-in-Bild wird nicht unterstützt.', 'error');
  } catch (err) {
    showToast('Bild-in-Bild fehlgeschlagen: ' + err.message, 'error');
  }
}

function toggleFullscreen() {
  const vid = document.getElementById('videoElement');
  if (!vid) return;
  if (document.fullscreenElement || document.webkitFullscreenElement) {
    (document.exitFullscreen || document.webkitExitFullscreen || (() => {})).call(document);
  } else if (vid.requestFullscreen) {
    vid.requestFullscreen().catch(() => {});
  } else if (vid.webkitRequestFullscreen) {
    vid.webkitRequestFullscreen();
  } else if (vid.webkitEnterFullscreen) {
    vid.webkitEnterFullscreen();
  }
}

function showAirplayPicker() {
  const vid = document.getElementById('videoElement');
  if (vid && typeof vid.webkitShowPlaybackTargetPicker === 'function') {
    vid.webkitShowPlaybackTargetPicker();
  } else {
    showToast('AirPlay wird von diesem Browser nicht unterstützt.', 'info');
  }
}

async function stopStream() {
  const prevIdx = activeProgIdx;
  destroyMpegtsPlayer();
  const vid = document.getElementById('videoElement');
  if (vid) { vid.pause(); vid.removeAttribute('src'); vid.load(); }
  activeProgIdx = null;
  activeChannelName = '';
  try { localStorage.setItem('wisi_web_playing', '0'); } catch (e) {}

  try {
    const res = await fetch('/api/stream/stop', { method: 'POST' });
    if (res.status === 409) {
      const errData = await res.json();
      if (confirm((errData.message || 'Timer-Aufnahme läuft.') + '\n\nTrotzdem stoppen?')) {
        await fetch('/api/stream/stop?force=1', { method: 'POST' });
      }
    }
  } catch (e) {}

  _setTextCached('playerChannelName', 'Kein Kanal aktiv');
  const ftaBadge = document.getElementById('playerFtaBadge');
  if (ftaBadge) { ftaBadge.className = 'tag neutral'; ftaBadge.textContent = 'Bereit'; }
  const pipeBadge = document.getElementById('playerPipelineBadge');
  if (pipeBadge) { pipeBadge.style.display = 'none'; pipeBadge.textContent = ''; }
  const nowEl = document.getElementById('playerNowPlaying');
  if (nowEl) nowEl.textContent = 'Kein aktiver Stream';
  const progWrap = document.getElementById('playerEpgProgressWrap');
  if (progWrap) progWrap.style.display = 'none';
  _setTextCached('metricBitrate', '0 KB/s');
  _setTextCached('metricBytes', '0.0 MB');
  _setTextCached('metricDuration', '00:00');

  setStandbyVisible(true);
  setTimeshiftEnabled(false);
  if (typeof updateTimeshiftUI === 'function') updateTimeshiftUI();
  if (typeof updateActiveChannelRow === 'function') updateActiveChannelRow(prevIdx, null);
  showToast('Stream gestoppt.');
}

async function copyStreamUrl() {
  if (!activeProgIdx || activeProgIdx <= 0) { showToast('Erst Live-Kanal auswählen.', 'error'); return; }
  const url = buildStreamUrl(activeProgIdx);
  try {
    if (navigator.clipboard && window.isSecureContext) await navigator.clipboard.writeText(url);
    else {
      const ta = Object.assign(document.createElement('textarea'), { value: url });
      ta.style.cssText = 'position:fixed;left:-9999px';
      document.body.appendChild(ta); ta.select(); document.execCommand('copy'); document.body.removeChild(ta);
    }
    showToast('Stream-URL kopiert: ' + url, 'success');
  } catch (err) { showToast('Stream-URL: ' + url); }
}

function openInVlc() {
  if (!activeProgIdx || activeProgIdx <= 0) { showToast('Erst Live-Kanal auswählen.', 'error'); return; }
  const url = `${window.location.origin}/api/stream/${activeProgIdx}?raw=1`;
  window.location.href = 'vlc://' + url;
  showToast('Öffne VLC mit: ' + url);
}
