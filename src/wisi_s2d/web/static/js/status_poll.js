/**
 * status_poll.js – Adaptives Status-Polling für Header, Signal & Badges
 */
let pollTimerId = null;

function _nextPollDelay(data) {
  if (!data) return 5000;
  const activeWork = Boolean(
    (data.streaming && data.streaming.is_streaming) ||
    (data.recording && data.recording.active) ||
    (data.scan && data.scan.in_progress) ||
    (data.virtual_dongle && data.virtual_dongle.streaming)
  );
  if (activeWork) return 2500;
  return data.connected ? 5000 : 10000;
}

function _scheduleNextPoll(delayMs) {
  if (pollTimerId) {
    clearTimeout(pollTimerId);
    pollTimerId = null;
  }
  if (!document.hidden) pollTimerId = setTimeout(pollStatus, delayMs);
}

async function pollStatus() {
  let nextDelay = 5000;
  try {
    const res = await fetch('/api/status');
    if (!res.ok) { _scheduleNextPoll(nextDelay); return; }
    const data = await res.json();
    if (window.swrCacheSet) window.swrCacheSet('status', data);
    nextDelay = _nextPollDelay(data);
    if (typeof data.ffmpeg_available === 'boolean') ffmpegAvailable = data.ffmpeg_available;

    wasConnected = Boolean(data.connected);
    const connKey = `${wasConnected}:${data.ip || ''}`;
    if (_uiCache._connKey !== connKey) {
      _uiCache._connKey = connKey;
      const btnConn = document.getElementById('btnConnect');
      [document.getElementById('connBadge'), document.getElementById('sysDongleConnBadge')].forEach(el => {
        if (!el) return;
        el.className = wasConnected ? 'badge connected' : 'badge disconnected';
        el.textContent = wasConnected ? `Verbunden (${data.ip})` : 'Getrennt';
      });
      const ipInput = document.getElementById('dongleIpInput');
      if (wasConnected && ipInput && data.ip && document.activeElement !== ipInput) ipInput.value = data.ip;
      if (btnConn) {
        btnConn.textContent = wasConnected ? 'Trennen' : 'Verbinden';
        btnConn.className = wasConnected ? 'secondary sm' : 'primary sm';
      }
    }

    const rawStr = data.signal?.strength || 0;
    const rawQual = data.signal?.quality || 0;
    const agc = Math.min(100, Math.max(0, Math.round(rawStr <= 100 ? rawStr : (rawStr * 100 / 255))));
    const snr = Math.min(100, Math.max(0, Math.round(rawQual <= 100 ? rawQual : (rawQual * 100 / 255))));
    if (_uiCache._agc !== agc) {
      _uiCache._agc = agc;
      const g = document.getElementById('gaugeAgc');
      if (g) g.style.width = `${agc}%`;
      _setTextCached('valAgc', `${agc}%`);
    }
    if (_uiCache._snr !== snr) {
      _uiCache._snr = snr;
      const g = document.getElementById('gaugeSnr');
      if (g) g.style.width = `${snr}%`;
      _setTextCached('valSnr', `${snr}%`);
    }

    const locked = Boolean(data.signal?.locked);
    if (_uiCache._locked !== locked) {
      _uiCache._locked = locked;
      const lockBadge = document.getElementById('gaugeLock');
      if (lockBadge) {
        lockBadge.className = locked ? 'badge connected' : 'badge';
        lockBadge.textContent = locked ? 'Lock' : 'Kein Lock';
      }
    }

    if (typeof data.channels_count === 'number') _setTextCached('tabCountChannels', String(data.channels_count));
    const liveShow = data.streaming?.epg_now?.current_show || '';
    const dueChRefresh = (Date.now() - (_uiCache._lastChannelsAt || 0)) >= 60000;
    const epgChanged = (_uiCache._epgCount !== undefined && data.epg_count > _uiCache._epgCount)
      || (liveShow && _uiCache._activeShow && _uiCache._activeShow !== liveShow)
      || dueChRefresh;
    if (epgChanged && typeof loadChannels === 'function') { _uiCache._lastChannelsAt = Date.now(); loadChannels(); }
    if (liveShow) _uiCache._activeShow = liveShow;
    if (typeof data.epg_count === 'number') {
      _uiCache._epgCount = data.epg_count;
      _setTextCached('tabCountEpg', String(data.epg_count));
    }

    if (data.system && typeof data.system.disk_free_mb === 'number') {
      const freeMb = data.system.disk_free_mb;
      const freeLabel = freeMb >= 1024 ? `Speicher: ${(freeMb / 1024).toFixed(1)} GB frei` : `Speicher: ${Math.round(freeMb)} MB frei`;
      const diskBadge = document.getElementById('diskFreeBadge');
      if (diskBadge && _uiCache._diskFreeLabel !== freeLabel) {
        _uiCache._diskFreeLabel = freeLabel;
        diskBadge.textContent = freeLabel;
        diskBadge.className = freeMb < 500 ? 'tag enc' : 'tag neutral';
      }
    }

    _updateProxyBadge(data.virtual_dongle);
    _updateStreamingMetrics(data.streaming);
    _updateRecordingAndScan(data);
  } catch (err) {
    // Transient reconnect/restart errors ignored
  } finally {
    _scheduleNextPoll(nextDelay);
  }
}

function startPolling() { if (!pollTimerId) pollStatus(); }
function stopPolling() { if (pollTimerId) { clearTimeout(pollTimerId); pollTimerId = null; } }

document.addEventListener('visibilitychange', () => (document.hidden ? stopPolling() : startPolling()));
window.addEventListener('DOMContentLoaded', () => startPolling());
