/**
 * player.js – Video Player & Streaming-Steuerung (Lazy mpegts.js + Timeshift)
 */
let activeProgIdx = null;
let activeChannelName = '';
let activeChannelFta = true;
let player = null;
let _mpegtsLoadPromise = null;
let _lastTimeUpdateMs = 0;
let _lastTimeText = '';
let _playerRetryCount = 0;
let _playerRetryTimer = null;
let _stallTimer = null;

function _syncPlayerNowPlaying(ch) {
  const nowEl = document.getElementById('playerNowPlaying');
  const progWrap = document.getElementById('playerEpgProgressWrap');
  const progBar = document.getElementById('playerEpgProgressBar');
  if (!nowEl) return;
  if (ch && ch.current_show) {
    const rem = ch.show_remaining_min ? ` · noch ${ch.show_remaining_min} Min` : '';
    const nextTxt = ch.next_show ? ` | Danach: ${ch.next_show}` : '';
    nowEl.textContent = `Aktuell: ${ch.current_show}${ch.current_time ? ' · ' + ch.current_time : ''}${rem}${nextTxt}`;
    if (progWrap && progBar && typeof ch.show_progress === 'number' && ch.show_progress > 0) {
      progWrap.style.display = 'block';
      progBar.style.width = `${Math.min(100, Math.max(0, ch.show_progress))}%`;
    } else if (progWrap) {
      progWrap.style.display = 'none';
    }
  } else {
    nowEl.textContent = 'Live-Signal wird geladen…';
    if (progWrap) progWrap.style.display = 'none';
  }
}

function ensureMpegtsLoaded() {
  if (typeof window.mpegts !== 'undefined') {
    return Promise.resolve(window.mpegts);
  }
  if (_mpegtsLoadPromise) {
    return _mpegtsLoadPromise;
  }
  const videoElement = document.getElementById('videoElement');
  const src = videoElement?.getAttribute('data-mpegts-src') || '/static/mpegts.min.js';
  _mpegtsLoadPromise = new Promise((resolve, reject) => {
    const script = document.createElement('script');
    script.src = src;
    script.async = true;
    script.onload = () => resolve(window.mpegts);
    script.onerror = () => {
      _mpegtsLoadPromise = null;
      reject(new Error('mpegts.min.js konnte nicht geladen werden'));
    };
    document.head.appendChild(script);
  });
  return _mpegtsLoadPromise;
}

function setStandbyVisible(visible) {
  const standby = document.getElementById('videoStandby');
  if (standby) {
    standby.classList.toggle('hidden', !visible);
  }
}

function setTimeshiftEnabled(enabled) {
  const bar = document.getElementById('timeshiftBar');
  if (bar) {
    bar.classList.toggle('disabled-bar', !enabled);
    bar.classList.toggle('is-idle', !enabled);
  }
}

function destroyMpegtsPlayer() {
  if (_playerRetryTimer) {
    clearTimeout(_playerRetryTimer);
    _playerRetryTimer = null;
  }
  if (_stallTimer) {
    clearTimeout(_stallTimer);
    _stallTimer = null;
  }
  if (player) {
    try {
      player.pause();
      player.unload();
      player.detachMediaElement();
      player.destroy();
    } catch (e) {
      console.debug('[Player] cleanup:', e);
    }
    player = null;
  }
}

function buildStreamUrl(progIdx) {
  const mode = document.getElementById('streamModeSelect')?.value || 'auto';
  const base = `${window.location.origin}/api/stream/${progIdx}`;
  if (mode === 'raw') return `${base}?raw=1`;
  if (mode === '1') return `${base}?transcode=1`;
  return base;
}

async function playChannel(progIdx, name, fta) {
  const prevIdx = activeProgIdx;
  activeProgIdx = progIdx;
  activeChannelName = name;
  activeChannelFta = Boolean(fta);

  document.getElementById('playerChannelName').textContent = name;
  const ftaBadge = document.getElementById('playerFtaBadge');
  ftaBadge.className = 'tag ' + (fta ? 'fta' : 'enc');
  ftaBadge.textContent = fta ? 'FTA' : 'Pay-TV';

  const ch = currentChannels.find(c => c.prog_idx === progIdx);
  _syncPlayerNowPlaying(ch);
  try {
    localStorage.setItem('wisi_last_prog_idx', String(progIdx));
  } catch (e) {}

  const videoElement = document.getElementById('videoElement');
  const streamUrl = buildStreamUrl(progIdx);

  destroyMpegtsPlayer();
  if (videoElement) {
    videoElement.removeAttribute('src');
    videoElement.load();
  }

  setStandbyVisible(false);
  setTimeshiftEnabled(true);
  if (typeof updateActiveChannelRow === 'function') {
    updateActiveChannelRow(prevIdx, activeProgIdx);
  }

  try {
    await ensureMpegtsLoaded();
  } catch (err) {
    console.warn('[Player] mpegts load fallback:', err);
  }

  if (activeProgIdx !== progIdx) return;
  _playerRetryCount = 0;

  if (typeof mpegts !== 'undefined' && mpegts.getFeatureList().mseLivePlayback) {
    player = mpegts.createPlayer({
      type: 'mse',
      isLive: true,
      url: streamUrl
    }, {
      enableWorker: true,
      lazyLoad: false,
      enableStashBuffer: true,
      stashInitialSize: 256 * 1024,
      liveBufferLatencyChasing: false,
      autoCleanupSourceBuffer: false,
      autoCleanupMaxBackwardDuration: 7200,
      autoCleanupMinBackwardDuration: 3600,
    });

    player.on(mpegts.Events.ERROR, (type, detail, info) => {
      console.warn('[Player] mpegts error:', type, detail, info);
      if (info && info.code === 409) {
        showToast('Geplante Timer-Aufnahme läuft auf einem anderen Kanal.', 'error');
        return;
      }
      if (type === mpegts.ErrorTypes.NETWORK_ERROR && activeProgIdx === progIdx && _playerRetryCount < 3) {
        _playerRetryCount += 1;
        showToast(`Stream-Verbindung unterbrochen – Wiederverbindung (${_playerRetryCount}/3)…`);
        _playerRetryTimer = setTimeout(() => {
          if (activeProgIdx === progIdx) {
            playChannel(progIdx, name, fta);
          }
        }, 1200 * _playerRetryCount);
        return;
      }
      if (type === mpegts.ErrorTypes.MEDIA_ERROR || (detail && String(detail).includes('codec'))) {
        showToast('Codec-Hinweis: Teste "Transcode (H.264)" im Modus-Menü oder "In VLC öffnen".', 'error');
      }
    });

    player.attachMediaElement(videoElement);
    player.load();
    player.play().catch(e => console.log('Autoplay:', e));
  } else {
    videoElement.src = streamUrl;
    videoElement.play().catch(e => console.log('Autoplay:', e));
  }
  showToast('Kanal gewählt: ' + name);
}

function onStreamModeChange() {
  try {
    const sel = document.getElementById('streamModeSelect');
    if (sel) localStorage.setItem('wisi_stream_mode', sel.value);
  } catch (e) {}
  if (activeProgIdx && activeProgIdx > 0) {
    playChannel(activeProgIdx, activeChannelName, activeChannelFta);
  }
}

function zapChannel(delta) {
  const list = (typeof filteredChannels !== 'undefined' && filteredChannels.length > 0)
    ? filteredChannels
    : (typeof currentChannels !== 'undefined' ? currentChannels : []);
  if (!list || list.length === 0) return;
  const idx = list.findIndex(c => c.prog_idx === activeProgIdx);
  const nextIdx = idx < 0 ? 0 : (idx + delta + list.length) % list.length;
  const ch = list[nextIdx];
  if (ch) playChannel(ch.prog_idx, ch.name, ch.fta);
}

async function togglePip() {
  const vid = document.getElementById('videoElement');
  if (!vid) return;
  try {
    if (document.pictureInPictureElement) {
      await document.exitPictureInPicture();
    } else if (document.pictureInPictureEnabled && vid.requestPictureInPicture) {
      await vid.requestPictureInPicture();
    } else {
      showToast('Bild-in-Bild wird von diesem Browser nicht unterstützt.', 'error');
    }
  } catch (err) {
    showToast('Bild-in-Bild nicht möglich: ' + err.message, 'error');
  }
}

function toggleFullscreen() {
  const vid = document.getElementById('videoElement');
  if (!vid) return;
  if (document.fullscreenElement) {
    document.exitFullscreen().catch(() => {});
  } else if (vid.requestFullscreen) {
    vid.requestFullscreen().catch(() => {});
  }
}

async function stopStream() {
  const prevIdx = activeProgIdx;
  destroyMpegtsPlayer();
  const videoElement = document.getElementById('videoElement');
  if (videoElement) {
    videoElement.pause();
    videoElement.removeAttribute('src');
    videoElement.load();
  }
  activeProgIdx = null;
  activeChannelName = '';

  try {
    const res = await fetch('/api/stream/stop', { method: 'POST' });
    if (res.status === 409) {
      const errData = await res.json();
      if (confirm((errData.message || 'Timer-Aufnahme läuft.') + '\n\nTrotzdem stoppen?')) {
        await fetch('/api/stream/stop?force=1', { method: 'POST' });
      }
    }
  } catch (e) {}

  document.getElementById('playerChannelName').textContent = 'Kein Kanal aktiv';
  const ftaBadge = document.getElementById('playerFtaBadge');
  ftaBadge.className = 'tag neutral';
  ftaBadge.textContent = 'Bereit';
  const pipeBadge = document.getElementById('playerPipelineBadge');
  if (pipeBadge) {
    pipeBadge.style.display = 'none';
    pipeBadge.textContent = '';
  }
  const nowEl = document.getElementById('playerNowPlaying');
  if (nowEl) nowEl.textContent = 'Kein aktiver Stream';
  const progWrap = document.getElementById('playerEpgProgressWrap');
  if (progWrap) progWrap.style.display = 'none';

  document.getElementById('metricBitrate').textContent = '0 KB/s';
  document.getElementById('metricBytes').textContent = '0.0 MB';
  document.getElementById('metricDuration').textContent = '00:00';

  setStandbyVisible(true);
  setTimeshiftEnabled(false);
  updateTimeshiftUI();
  if (typeof updateActiveChannelRow === 'function') {
    updateActiveChannelRow(prevIdx, null);
  }
  showToast('Stream gestoppt.');
}

async function copyStreamUrl() {
  if (!activeProgIdx || activeProgIdx <= 0) {
    showToast('Erst Live-Kanal auswählen.', 'error');
    return;
  }
  const url = buildStreamUrl(activeProgIdx);
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(url);
    } else {
      const ta = document.createElement('textarea');
      ta.value = url;
      ta.style.position = 'fixed';
      ta.style.left = '-9999px';
      document.body.appendChild(ta);
      ta.select();
      document.execCommand('copy');
      document.body.removeChild(ta);
    }
    showToast('Stream-URL kopiert: ' + url, 'success');
  } catch (err) {
    showToast('Stream-URL: ' + url);
  }
}

function openInVlc() {
  if (!activeProgIdx || activeProgIdx <= 0) {
    showToast('Erst Live-Kanal auswählen.', 'error');
    return;
  }
  const url = `${window.location.origin}/api/stream/${activeProgIdx}?raw=1`;
  window.location.href = 'vlc://' + url;
  showToast('Öffne VLC mit: ' + url);
}

async function toggleRecording() {
  try {
    const res = await fetch('/api/status');
    const st = await res.json();
    if (st.recording && st.recording.active) {
      const r = await fetch('/api/record/stop', { method: 'POST' });
      const d = await r.json();
      showToast(d.message, d.success ? 'success' : 'error');
      if (typeof loadRecordings === 'function') loadRecordings();
    } else {
      if (!activeProgIdx || activeProgIdx <= 0) {
        showToast('Bitte erst einen Live-Kanal auswählen.', 'error');
        return;
      }
      const r = await fetch('/api/record/start', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({ prog_idx: activeProgIdx })
      });
      const d = await r.json();
      showToast(d.message, d.success ? 'success' : 'error');
    }
    if (typeof pollStatus === 'function') pollStatus();
  } catch (err) {
    showToast('Aufnahme-Fehler: ' + err, 'error');
  }
}

function playRecordedFile(filename) {
  const prevIdx = activeProgIdx;
  destroyMpegtsPlayer();
  if (prevIdx && prevIdx > 0) {
    fetch('/api/stream/stop', { method: 'POST' }).catch(() => {});
  }
  activeProgIdx = 0;
  activeChannelName = filename;
  document.getElementById('playerChannelName').textContent = 'Aufnahme: ' + filename;
  const ftaBadge = document.getElementById('playerFtaBadge');
  ftaBadge.className = 'tag fta';
  ftaBadge.textContent = 'Aufnahme';
  const pipeBadge = document.getElementById('playerPipelineBadge');
  if (pipeBadge) {
    pipeBadge.style.display = 'none';
    pipeBadge.textContent = '';
  }
  const nowEl = document.getElementById('playerNowPlaying');
  if (nowEl) nowEl.textContent = 'Wiedergabe einer gespeicherten Aufnahme';
  const progWrap = document.getElementById('playerEpgProgressWrap');
  if (progWrap) progWrap.style.display = 'none';

  const videoElement = document.getElementById('videoElement');
  const isMp4 = filename.toLowerCase().endsWith('.mp4');
  const playUrl = isMp4
    ? `${window.location.origin}/api/recordings/${encodeURIComponent(filename)}`
    : `${window.location.origin}/api/recordings/stream/${encodeURIComponent(filename)}`;

  setStandbyVisible(false);
  setTimeshiftEnabled(false);
  videoElement.src = playUrl;
  videoElement.controls = true;
  videoElement.play().catch(e => console.log('Wiedergabe:', e));

  if (typeof updateActiveChannelRow === 'function') {
    updateActiveChannelRow(prevIdx, null);
  }
  switchTab('tv');
  showToast('Spiele Aufnahme: ' + filename);
}

function timeshiftSeek(secondsDelta) {
  const videoElement = document.getElementById('videoElement');
  if (!videoElement || videoElement.buffered.length === 0) return;
  const bufStart = videoElement.buffered.start(0);
  const bufEnd = videoElement.buffered.end(videoElement.buffered.length - 1);
  let target = videoElement.currentTime + secondsDelta;
  if (target < bufStart) target = bufStart;
  if (target > bufEnd) target = bufEnd;
  videoElement.currentTime = target;
  updateTimeshiftUI();
}

function timeshiftTogglePause() {
  const videoElement = document.getElementById('videoElement');
  if (!videoElement || !activeProgIdx) return;
  if (videoElement.paused) {
    videoElement.play().catch(() => {});
  } else {
    videoElement.pause();
  }
  updateTimeshiftUI();
}

function timeshiftJumpToLive() {
  const videoElement = document.getElementById('videoElement');
  if (!videoElement || videoElement.buffered.length === 0) return;
  const bufStart = videoElement.buffered.start(0);
  const liveEdge = videoElement.buffered.end(videoElement.buffered.length - 1);
  videoElement.currentTime = Math.max(bufStart, liveEdge - 0.5);
  if (videoElement.paused) {
    videoElement.play().catch(() => {});
  }
  updateTimeshiftUI();
  showToast('Zurück auf Live-Signal');
}

function onTimeshiftSliderChange(val) {
  const videoElement = document.getElementById('videoElement');
  if (!videoElement || videoElement.buffered.length === 0) return;
  const bufStart = videoElement.buffered.start(0);
  const bufEnd = videoElement.buffered.end(videoElement.buffered.length - 1);
  const duration = bufEnd - bufStart;
  if (duration <= 0) return;
  videoElement.currentTime = bufStart + (duration * (val / 100));
  updateTimeshiftUI();
}

function updateTimeshiftUI() {
  const videoElement = document.getElementById('videoElement');
  const badge = document.getElementById('timeshiftBadge');
  const slider = document.getElementById('timeshiftSlider');
  const delayText = document.getElementById('timeshiftDelayText');
  const btnPause = document.getElementById('btnTimeshiftPause');

  if (!videoElement || !badge) return;

  if (btnPause) {
    btnPause.textContent = videoElement.paused ? 'Weiter' : 'Pause';
  }

  if (activeProgIdx === 0) {
    badge.textContent = 'WIEDERGABE';
    badge.className = 'tag tv';
    if (delayText) delayText.textContent = 'Aufnahme';
    return;
  }

  if (!activeProgIdx || videoElement.buffered.length === 0) {
    badge.textContent = 'LIVE';
    badge.className = 'tag fta';
    if (delayText) delayText.textContent = activeProgIdx ? 'Live' : 'Bereit';
    if (slider) slider.value = 100;
    return;
  }

  const bufStart = videoElement.buffered.start(0);
  const bufEnd = videoElement.buffered.end(videoElement.buffered.length - 1);
  const cur = videoElement.currentTime;
  const delay = Math.max(0, bufEnd - cur);

  if (slider && !slider.matches(':active')) {
    const total = bufEnd - bufStart;
    if (total > 0) {
      slider.value = Math.min(100, Math.max(0, Math.round(((cur - bufStart) / total) * 100)));
    }
  }

  if (delay <= 3.0) {
    badge.textContent = 'LIVE';
    badge.className = 'tag fta';
    if (delayText) delayText.textContent = 'Live';
  } else {
    const m = String(Math.floor(delay / 60)).padStart(2, '0');
    const s = String(Math.floor(delay % 60)).padStart(2, '0');
    badge.textContent = `TIMESHIFT (-${m}:${s})`;
    badge.className = 'tag enc';
    if (delayText) delayText.textContent = `-${m}:${s} Min`;
  }
}

async function saveTimeshiftRecording() {
  showToast('Speichere Timeshift als Aufnahme…');
  try {
    const res = await fetch('/api/timeshift/save', { method: 'POST' });
    const data = await res.json();
    showToast(data.message, data.success ? 'success' : 'error');
    if (typeof loadRecordings === 'function') loadRecordings();
  } catch (e) {
    showToast('Fehler beim Speichern: ' + e, 'error');
  }
}

document.addEventListener('DOMContentLoaded', () => {
  try {
    const savedMode = localStorage.getItem('wisi_stream_mode');
    const modeSel = document.getElementById('streamModeSelect');
    if (savedMode && modeSel) modeSel.value = savedMode;
  } catch (e) {}

  const videoElement = document.getElementById('videoElement');
  if (videoElement) {
    try {
      const savedVol = parseFloat(localStorage.getItem('wisi_volume') || '');
      if (!isNaN(savedVol) && savedVol >= 0 && savedVol <= 1) videoElement.volume = savedVol;
      if (localStorage.getItem('wisi_muted') === '1') videoElement.muted = true;
    } catch (e) {}

    videoElement.addEventListener('volumechange', () => {
      try {
        localStorage.setItem('wisi_volume', String(videoElement.volume));
        localStorage.setItem('wisi_muted', videoElement.muted ? '1' : '0');
      } catch (e) {}
    });

    videoElement.addEventListener('waiting', () => {
      if (!activeProgIdx || activeProgIdx <= 0 || _stallTimer) return;
      _stallTimer = setTimeout(() => {
        _stallTimer = null;
        if (activeProgIdx && activeProgIdx > 0 && videoElement.paused === false && videoElement.readyState < 3) {
          if (videoElement.buffered.length > 0) {
            const end = videoElement.buffered.end(videoElement.buffered.length - 1);
            if (end - videoElement.currentTime > 1.5) {
              videoElement.currentTime = Math.max(videoElement.buffered.start(0), end - 0.5);
              return;
            }
          }
          playChannel(activeProgIdx, activeChannelName, activeChannelFta);
        }
      }, 9000);
    });

    videoElement.addEventListener('playing', () => {
      if (_stallTimer) {
        clearTimeout(_stallTimer);
        _stallTimer = null;
      }
      const nowEl = document.getElementById('playerNowPlaying');
      if (nowEl && nowEl.textContent === 'Live-Signal wird geladen…') {
        nowEl.textContent = 'Live-Wiedergabe aktiv';
      }
    });
    // Throttle timeupdate auf ca. 1 Hz zur Entlastung von CPU/DOM auf Mini-PCs
    videoElement.addEventListener('timeupdate', () => {
      const now = performance.now();
      if (now - _lastTimeUpdateMs < 900) return;
      _lastTimeUpdateMs = now;

      if (activeProgIdx === 0 && !isNaN(videoElement.currentTime)) {
        const cur = Math.round(videoElement.currentTime);
        const m = String(Math.floor(cur / 60)).padStart(2, '0');
        const s = String(cur % 60).padStart(2, '0');
        let nextText = `${m}:${s}`;
        if (!isNaN(videoElement.duration) && isFinite(videoElement.duration) && videoElement.duration > 0) {
          const tot = Math.round(videoElement.duration);
          const tm = String(Math.floor(tot / 60)).padStart(2, '0');
          const ts = String(tot % 60).padStart(2, '0');
          nextText = `${m}:${s} / ${tm}:${ts}`;
        }
        if (nextText !== _lastTimeText) {
          _lastTimeText = nextText;
          document.getElementById('metricDuration').textContent = nextText;
        }
      } else if (activeProgIdx && activeProgIdx > 0) {
        updateTimeshiftUI();
      }
    });
  }

  document.addEventListener('keydown', (e) => {
    const tag = (document.activeElement?.tagName || '').toUpperCase();
    if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return;
    const tvPane = document.getElementById('tab-tv');
    if (!tvPane || tvPane.hidden) return;
    const vid = document.getElementById('videoElement');
    if ((e.key === ' ' || e.key.toLowerCase() === 'k') && activeProgIdx !== null && vid) {
      e.preventDefault();
      if (vid.paused) vid.play().catch(() => {});
      else vid.pause();
    } else if (e.key.toLowerCase() === 'm' && vid) {
      vid.muted = !vid.muted;
      showToast(vid.muted ? 'Ton aus' : 'Ton an');
    } else if (e.key.toLowerCase() === 'f' && vid) {
      if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
      else if (vid.requestFullscreen) vid.requestFullscreen().catch(() => {});
    } else if ((e.key === 'ArrowDown' || e.key === 'ArrowUp') && typeof filteredChannels !== 'undefined' && filteredChannels.length > 0) {
      e.preventDefault();
      const idx = filteredChannels.findIndex(c => c.prog_idx === activeProgIdx);
      const step = e.key === 'ArrowDown' ? 1 : -1;
      const nextIdx = idx < 0 ? 0 : (idx + step + filteredChannels.length) % filteredChannels.length;
      const ch = filteredChannels[nextIdx];
      if (ch) playChannel(ch.prog_idx, ch.name, ch.fta);
    }
  });
});
