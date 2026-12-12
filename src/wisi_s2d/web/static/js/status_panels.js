/**
 * status_panels.js – Status-Hilfsfunktionen für App-Proxy, Stream, Aufnahme & Scan
 */

function _updateProxyBadge(vd) {
  const proxyBadge = document.getElementById('proxyBadge');
  if (!proxyBadge) return;
  let vdText = '';
  let vdClass = 'badge';
  if (vd && vd.running) {
    if (vd.streaming && vd.client_ip) {
      const chLbl = vd.active_channel ? `${vd.active_channel} · ` : '';
      vdText = `App-Stream: ${chLbl}${vd.client_ip} (${Math.round(vd.kbps || 0)} KB/s)`;
      vdClass = 'badge connected';
    } else if (vd.client_connected && vd.client_ip) {
      vdText = `App verbunden (${vd.client_ip})`;
      vdClass = 'badge connected';
    } else {
      vdText = `App-Proxy :${vd.tcp_port || 8802}`;
    }
  }
  const vdKey = `${vdClass}:${vdText}`;
  if (_uiCache._vdKey === vdKey) return;
  _uiCache._vdKey = vdKey;
  if (vdText) {
    proxyBadge.style.display = 'inline-flex';
    proxyBadge.className = vdClass;
    proxyBadge.textContent = vdText;
  } else {
    proxyBadge.style.display = 'none';
  }
}

function _updateStreamingMetrics(streaming) {
  if (!document.getElementById('metricBitrate')) return;
  const curIdx = typeof activeProgIdx !== 'undefined' ? activeProgIdx : null;
  const mBox = document.getElementById('playerMetricsBox');
  if (streaming && streaming.is_streaming) {
    if (mBox) mBox.classList.remove('is-idle');
    const kb = Math.round(streaming.kbps || 0);
    _setTextCached('metricBitrate', `${kb} KB/s (${(kb * 8 / 1024).toFixed(1)} Mbit/s)`);
    _setTextCached('metricBytes', `${(streaming.bytes / 1048576).toFixed(1)} MB`);
    const dur = Math.round(streaming.elapsed || streaming.elapsed_seconds || 0);
    _setTextCached('metricDuration', `${String(Math.floor(dur / 60)).padStart(2, '0')}:${String(dur % 60).padStart(2, '0')}`);
    const pipe = streaming.pipeline || '';
    if (_uiCache._pipeline !== pipe) {
      _uiCache._pipeline = pipe;
      const pipeBadge = document.getElementById('playerPipelineBadge');
      if (pipeBadge) {
        pipeBadge.style.display = pipe ? 'inline-flex' : 'none';
        pipeBadge.textContent = pipe;
        pipeBadge.className = (pipe.includes('VA-API') || pipe.includes('Direct') || pipe.includes('Copy')) ? 'tag fta' : 'tag neutral';
      }
    }
    if (streaming.epg_now && curIdx === streaming.epg_now.prog_idx && typeof _syncPlayerNowPlaying === 'function') {
      _syncPlayerNowPlaying(streaming.epg_now);
    }
    if (streaming.audio_tracks && typeof _syncAudioTracksUI === 'function') {
      _syncAudioTracksUI(streaming.audio_tracks);
    }
    if (curIdx === null && typeof _onServerStreamingSync === 'function') _onServerStreamingSync(streaming);
  } else if (curIdx === null) {
    if (mBox) mBox.classList.add('is-idle');
    _setTextCached('metricBitrate', '0 KB/s');
    _setTextCached('metricBytes', '0.0 MB');
    _setTextCached('metricDuration', '00:00');
    if (_uiCache._pipeline) {
      _uiCache._pipeline = '';
      const pipeBadge = document.getElementById('playerPipelineBadge');
      if (pipeBadge) pipeBadge.style.display = 'none';
    }
  }
}

function _updateRecordingAndScan(data) {
  const isRec = Boolean(data.recording && data.recording.active);
  const recSec = isRec ? Math.round(data.recording.seconds || 0) : 0;
  const recMb = isRec ? ((data.recording.bytes || 0) / 1048576).toFixed(1) : '0.0';
  const recKey = isRec ? `1:${recSec}:${recMb}:${data.recording.path || ''}` : '0';
  if (_uiCache._recKey !== recKey) {
    _uiCache._recKey = recKey;
    const recBtn = document.getElementById('btnRecPlayer');
    const tabRecBadge = document.getElementById('tabRecBadge');
    const recBanner = document.getElementById('activeRecBanner');
    if (recBtn) { recBtn.className = isRec ? 'danger sm' : 'secondary sm'; recBtn.textContent = isRec ? `Stopp (${recSec}s)` : 'Aufnahme'; }
    if (tabRecBadge) {
      tabRecBadge.style.display = isRec ? 'inline-flex' : 'none';
      if (isRec) { tabRecBadge.className = 'tab-count rec-dot'; tabRecBadge.textContent = `${recSec}s`; }
    }
    if (recBanner) {
      recBanner.classList.toggle('visible', isRec);
      if (isRec) {
        _setTextCached('activeRecTitle', `Aufnahme läuft: ${data.recording.path || ''}`);
        _setTextCached('activeRecMeta', `${recMb} MB • ${recSec} s`);
      }
    }
  }

  const scanBox = document.getElementById('scanBox');
  if (data.scan && data.scan.in_progress) {
    wasScanning = true;
    if (scanBox) scanBox.style.display = 'block';
    const pct = data.scan.progress || 0;
    _setTextCached('scanStatusLabel', 'Suchlauf läuft…');
    const bar = document.getElementById('scanProgressBar');
    if (bar) bar.style.width = `${pct}%`;
    _setTextCached('scanProgressText', `${pct}%`);
    _setTextCached('scanTvCount', String(data.scan.tv_count || 0));
    _setTextCached('scanRadioCount', String(data.scan.radio_count || 0));
    if (data.scan.freq) _setTextCached('scanFreqText', `${data.scan.freq} kHz (${data.scan.symbol_rate || 0} kS/s)`);
  } else if (wasScanning) {
    wasScanning = false;
    _setTextCached('scanStatusLabel', 'Suchlauf abgeschlossen');
    const bar = document.getElementById('scanProgressBar');
    if (bar) bar.style.width = '100%';
    _setTextCached('scanProgressText', '100%');
    showToast('Sendersuchlauf abgeschlossen – Senderliste aktualisiert.', 'success');
    if (typeof loadChannels === 'function') loadChannels();
  }
}
