/**
 * player_events.js – Player-Persistenz, Stall-Watchdog, Tastenkürzel & Autostart
 */
let _lastTimeUpdateMs = 0;
let _lastTimeText = '';

function _onServerStreamingSync(streaming) {
  if (!streaming || !streaming.is_streaming || !streaming.prog_idx) return;
  if (activeProgIdx !== null || !document.getElementById('videoElement')) return;
  const playRec = new URLSearchParams(window.location.search).get('play_rec');
  if (playRec) return;
  let wantPlay = false;
  try { wantPlay = localStorage.getItem('wisi_web_playing') === '1'; } catch (e) {}
  const ch = (typeof currentChannels !== 'undefined') ? currentChannels.find(c => c.prog_idx === streaming.prog_idx) : null;
  const chName = (ch && ch.name) || streaming.channel_name || 'Live-TV';
  if (wantPlay && !window._wisiAutoResumed) {
    window._wisiAutoResumed = true;
    playChannel(streaming.prog_idx, chName, ch ? ch.fta : true);
    return;
  }
  _setTextCached('playerChannelName', chName);
  const fta = document.getElementById('playerFtaBadge');
  if (fta) { fta.className = 'tag fta'; fta.textContent = 'Server aktiv'; }
  const nowEl = document.getElementById('playerNowPlaying');
  if (nowEl) nowEl.textContent = 'Stream läuft auf Server – Play zum Ansehen oder Stopp klicken';
}

window.addEventListener('pagehide', () => {
  if (typeof destroyMpegtsPlayer === 'function') destroyMpegtsPlayer();
});

document.addEventListener('DOMContentLoaded', () => {
  try {
    const savedMode = localStorage.getItem('wisi_stream_mode');
    const modeSel = document.getElementById('streamModeSelect');
    if (savedMode && modeSel) modeSel.value = savedMode;
  } catch (e) {}

  const vid = document.getElementById('videoElement');
  if (vid) {
    try {
      const savedVol = parseFloat(localStorage.getItem('wisi_volume') || '');
      if (!isNaN(savedVol) && savedVol > 0 && savedVol <= 1) vid.volume = savedVol;
      vid.muted = localStorage.getItem('wisi_player_muted') === '1';
      localStorage.removeItem('wisi_muted');
    } catch (e) {}

    vid.addEventListener('volumechange', () => {
      try {
        localStorage.setItem('wisi_volume', String(vid.volume));
        localStorage.setItem('wisi_player_muted', vid.muted ? '1' : '0');
      } catch (e) {}
    });

    vid.addEventListener('webkitplaybacktargetavailabilitychanged', (e) => {
      const btn = document.getElementById('btnAirplay');
      if (btn) btn.style.display = e.availability === 'available' ? 'inline-flex' : 'none';
    });

    vid.addEventListener('waiting', () => {
      if (!activeProgIdx || activeProgIdx <= 0 || _stallTimer) return;
      _stallTimer = setTimeout(() => {
        _stallTimer = null;
        if (activeProgIdx && activeProgIdx > 0 && !vid.paused && vid.readyState < 3) {
          if (vid.buffered.length > 0) {
            const end = vid.buffered.end(vid.buffered.length - 1);
            if (end - vid.currentTime > 1.5) {
              vid.currentTime = Math.max(vid.buffered.start(0), end - 0.5);
              return;
            }
          }
          playChannel(activeProgIdx, activeChannelName, activeChannelFta);
        }
      }, 9000);
    });

    vid.addEventListener('playing', () => {
      if (_stallTimer) { clearTimeout(_stallTimer); _stallTimer = null; }
      const nowEl = document.getElementById('playerNowPlaying');
      if (nowEl && nowEl.textContent === 'Live-Signal wird geladen…') nowEl.textContent = 'Live-Wiedergabe aktiv';
    });

    vid.addEventListener('timeupdate', () => {
      const now = performance.now();
      if (now - _lastTimeUpdateMs < 900) return;
      _lastTimeUpdateMs = now;
      if (activeProgIdx === 0 && !isNaN(vid.currentTime)) {
        const cur = Math.round(vid.currentTime);
        let nextText = `${String(Math.floor(cur / 60)).padStart(2, '0')}:${String(cur % 60).padStart(2, '0')}`;
        if (!isNaN(vid.duration) && isFinite(vid.duration) && vid.duration > 0) {
          const tot = Math.round(vid.duration);
          nextText += ` / ${String(Math.floor(tot / 60)).padStart(2, '0')}:${String(tot % 60).padStart(2, '0')}`;
        }
        if (nextText !== _lastTimeText) { _lastTimeText = nextText; _setTextCached('metricDuration', nextText); }
      } else if (activeProgIdx && activeProgIdx > 0) updateTimeshiftUI();
    });
  }

  document.addEventListener('keydown', (e) => {
    const tag = (document.activeElement?.tagName || '').toUpperCase();
    if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || !vid) return;
    if ((e.key === ' ' || e.key.toLowerCase() === 'k') && activeProgIdx !== null) {
      e.preventDefault();
      if (vid.paused) vid.play().catch(() => {}); else vid.pause();
    } else if (e.key.toLowerCase() === 'm') {
      vid.muted = !vid.muted;
      showToast(vid.muted ? 'Ton aus' : 'Ton an');
    } else if (e.key.toLowerCase() === 'f') {
      toggleFullscreen();
    } else if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      zapChannel(e.key === 'ArrowDown' ? 1 : -1);
    }
  });

  const params = new URLSearchParams(window.location.search);
  const playRec = params.get('play_rec');
  if (playRec) playRecordedFile(playRec);
});
