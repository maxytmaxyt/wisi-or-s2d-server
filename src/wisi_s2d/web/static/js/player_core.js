/**
 * player_core.js – Stream-Wiedergabe, Moduswechsel & Zapping
 */

let _cachedStreamToken = '';

async function ensureStreamToken() {
  if (_cachedStreamToken) return _cachedStreamToken;
  try {
    const res = await fetch('/api/auth/stream-token');
    if (res.ok) _cachedStreamToken = (await res.json()).token || '';
  } catch (e) {}
  return _cachedStreamToken;
}

function buildStreamUrl(progIdx) {
  const mode = document.getElementById('streamModeSelect')?.value || 'auto';
  const audio = document.getElementById('audioTrackSelect')?.value || '0';
  const tokQ = _cachedStreamToken ? `&st=${encodeURIComponent(_cachedStreamToken)}` : '';
  if (mode === 'hls' || mode === 'hls_fmp4' || (mode === 'auto' && isAppleSafariBrowser())) {
    const fmt = mode === 'hls_fmp4' ? 'fmp4' : 'ts';
    return `${window.location.origin}/api/hls/${progIdx}/index.m3u8?fmt=${fmt}&audio=${audio}${tokQ}`;
  }
  const base = `${window.location.origin}/api/stream/${progIdx}`;
  const audioQ = audio !== '0' ? `audio=${encodeURIComponent(audio)}` : '';
  if (mode === 'raw') return `${base}?raw=1`;
  if (mode === '1') return audioQ ? `${base}?transcode=1&${audioQ}` : `${base}?transcode=1`;
  return audioQ ? `${base}?${audioQ}` : base;
}

async function playChannel(progIdx, name, fta) {
  const prevIdx = activeProgIdx;
  activeProgIdx = progIdx;
  activeChannelName = name;
  activeChannelFta = Boolean(fta);
  if (prevIdx !== progIdx && typeof _resetAudioTracksUI === 'function') _resetAudioTracksUI();

  _setTextCached('playerChannelName', name);
  const ftaBadge = document.getElementById('playerFtaBadge');
  if (ftaBadge) { ftaBadge.className = 'tag ' + (fta ? 'fta' : 'enc'); ftaBadge.textContent = fta ? 'FTA' : 'Pay-TV'; }
  _syncPlayerNowPlaying(currentChannels.find(c => c.prog_idx === progIdx));
  try { localStorage.setItem('wisi_last_prog_idx', String(progIdx)); localStorage.setItem('wisi_web_playing', '1'); } catch (e) {}

  const videoEl = document.getElementById('videoElement');
  const mode = document.getElementById('streamModeSelect')?.value || 'auto';
  const useHls = mode === 'hls' || mode === 'hls_fmp4' || (mode === 'auto' && isAppleSafariBrowser(videoEl));
  if (useHls) await ensureStreamToken();
  const streamUrl = buildStreamUrl(progIdx);
  destroyMpegtsPlayer();
  if (videoEl) { videoEl.removeAttribute('src'); videoEl.load(); }
  setStandbyVisible(false);
  setTimeshiftEnabled(true);
  if (typeof updateActiveChannelRow === 'function') updateActiveChannelRow(prevIdx, activeProgIdx);

  if (useHls && videoEl) {
    _playerRetryCount = 0;
    const pipeBadge = document.getElementById('playerPipelineBadge');
    if (pipeBadge) { pipeBadge.style.display = 'inline-block'; pipeBadge.textContent = mode === 'hls_fmp4' ? 'Safari fMP4' : 'Safari HLS'; }
    try { videoEl.muted = localStorage.getItem('wisi_player_muted') === '1'; } catch (e) { videoEl.muted = false; }
    videoEl.src = streamUrl;
    playVideoWithAudioFallback(videoEl, videoEl.play());
    if (typeof pollStatus === 'function') setTimeout(() => pollStatus(), 900);
    showToast((mode === 'hls_fmp4' ? 'Safari fMP4' : 'Safari HLS') + ' gestartet: ' + name);
    return;
  }

  try { await ensureMpegtsLoaded(); } catch (err) { console.warn('[Player]', err); }
  if (activeProgIdx !== progIdx || !videoEl) return;
  _playerRetryCount = 0;

  if (typeof mpegts !== 'undefined' && mpegts.getFeatureList().mseLivePlayback) {
    player = mpegts.createPlayer(
      { type: 'mse', isLive: true, url: streamUrl },
      { enableWorker: true, lazyLoad: false, enableStashBuffer: true, stashInitialSize: 64 * 1024, liveBufferLatencyChasing: false, autoCleanupSourceBuffer: false, autoCleanupMaxBackwardDuration: 7200, autoCleanupMinBackwardDuration: 3600 }
    );
    player.on(mpegts.Events.ERROR, (type, detail, info) => {
      if (info && info.code === 409) { showToast('Geplante Timer-Aufnahme läuft auf einem anderen Kanal.', 'error'); return; }
      if (type === mpegts.ErrorTypes.NETWORK_ERROR && activeProgIdx === progIdx && _playerRetryCount < 3) {
        _playerRetryCount += 1;
        showToast(`Stream unterbrochen – Neuverbindung (${_playerRetryCount}/3)…`);
        _playerRetryTimer = setTimeout(() => { if (activeProgIdx === progIdx) playChannel(progIdx, name, fta); }, 1200 * _playerRetryCount);
      } else if (type === mpegts.ErrorTypes.MEDIA_ERROR || (detail && String(detail).includes('codec'))) {
        showToast('Codec-Hinweis: Teste "Safari / iOS (HLS)", "Transcode (H.264)" oder "VLC".', 'error');
      }
    });
    try { videoEl.muted = localStorage.getItem('wisi_player_muted') === '1'; } catch (e) { videoEl.muted = false; }
    player.attachMediaElement(videoEl);
    player.load();
    playVideoWithAudioFallback(videoEl, player.play());
  } else {
    try { videoEl.muted = localStorage.getItem('wisi_player_muted') === '1'; } catch (e) { videoEl.muted = false; }
    videoEl.src = `${window.location.origin}/api/hls/${progIdx}/index.m3u8`;
    playVideoWithAudioFallback(videoEl, videoEl.play());
  }
  if (typeof pollStatus === 'function') setTimeout(() => pollStatus(), 900);
  showToast('Kanal gewählt: ' + name);
}

function onStreamModeChange() {
  try { const sel = document.getElementById('streamModeSelect'); if (sel) localStorage.setItem('wisi_stream_mode', sel.value); } catch (e) {}
  if (activeProgIdx && activeProgIdx > 0) playChannel(activeProgIdx, activeChannelName, activeChannelFta);
}

function zapChannel(delta) {
  const list = filteredChannels.length > 0 ? filteredChannels : currentChannels;
  if (!list || list.length === 0) return;
  const idx = list.findIndex(c => c.prog_idx === activeProgIdx);
  const ch = list[idx < 0 ? 0 : (idx + delta + list.length) % list.length];
  if (ch) playChannel(ch.prog_idx, ch.name, ch.fta);
}
