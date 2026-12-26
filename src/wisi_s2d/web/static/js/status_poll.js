/**
 * status_poll.js – Adaptives Status-Polling für Header, Signal & Badges
 */
let pollTimerId = null;

function _nextPollDelay(data) {
  if (!data) return 5000;
  const activeWork = Boolean(data.streaming?.is_streaming || data.recording?.active || data.scan?.in_progress || data.virtual_dongle?.streaming);
  return activeWork ? 2500 : (data.connected ? 5000 : 10000);
}

function _scheduleNextPoll(delayMs) {
  if (pollTimerId) { clearTimeout(pollTimerId); pollTimerId = null; }
  if (!document.hidden) pollTimerId = setTimeout(pollStatus, delayMs);
}

window.applyStatusSnapshot = function applyStatusSnapshot(data) {
  if (!data) return;
  if (typeof data.ffmpeg_available === 'boolean') ffmpegAvailable = data.ffmpeg_available;
  wasConnected = Boolean(data.connected);
  const connTxt = wasConnected ? `Verbunden (${data.ip})` : 'Getrennt';
  const baseCls = wasConnected ? 'badge connected' : 'badge disconnected';
  for (const id of ['connBadge', 'sysDongleConnBadge']) {
    const el = document.getElementById(id);
    if (!el) continue;
    const targetCls = id === 'connBadge' ? `${baseCls} badge-clickable` : baseCls;
    if (el.className !== targetCls || el.textContent !== connTxt) { el.className = targetCls; el.textContent = connTxt; }
  }
  const ipInput = document.getElementById('dongleIpInput');
  if (wasConnected && ipInput && data.ip && document.activeElement !== ipInput) ipInput.value = data.ip;
  const btnConn = document.getElementById('btnConnect');
  if (btnConn) {
    btnConn.textContent = wasConnected ? 'Trennen' : 'Verbinden';
    btnConn.className = wasConnected ? 'secondary sm' : 'primary sm';
  }

  const rawStr = data.signal?.strength || 0;
  const rawQual = data.signal?.quality || 0;
  const agc = Math.min(100, Math.max(0, Math.round(rawStr <= 100 ? rawStr : (rawStr * 100 / 255))));
  const snr = Math.min(100, Math.max(0, Math.round(rawQual <= 100 ? rawQual : (rawQual * 100 / 255))));
  const locked = Boolean(data.signal?.locked);
  for (const g of ['gaugeAgc', 'tunerGaugeAgc']) { const el = document.getElementById(g); if (el) el.style.width = `${agc}%`; }
  for (const g of ['gaugeSnr', 'tunerGaugeSnr']) { const el = document.getElementById(g); if (el) el.style.width = `${snr}%`; }
  _setTextCached('valAgc', `${agc}%`);
  _setTextCached('valSnr', `${snr}%`);
  _setTextCached('tunerValAgc', `${agc}%`);
  _setTextCached('tunerValSnr', `${snr}%`);
  for (const id of ['gaugeLock', 'tunerGaugeLock']) {
    const el = document.getElementById(id);
    if (el) { el.className = locked ? 'badge connected' : 'badge'; el.textContent = locked ? 'Lock' : 'Kein Lock'; }
  }

  if (typeof data.channels_count === 'number') _setTextCached('tabCountChannels', String(data.channels_count));
  const liveShow = data.streaming?.epg_now?.current_show || '';
  const dueChRefresh = (Date.now() - (_uiCache._lastChannelsAt || 0)) >= 60000;
  const epgChanged = (_uiCache._epgCount !== undefined && data.epg_count > _uiCache._epgCount)
    || (liveShow && _uiCache._activeShow && _uiCache._activeShow !== liveShow) || dueChRefresh;
  if (epgChanged && typeof loadChannels === 'function') { _uiCache._lastChannelsAt = Date.now(); loadChannels(); }
  if (liveShow) _uiCache._activeShow = liveShow;
  if (typeof data.epg_count === 'number') { _uiCache._epgCount = data.epg_count; _setTextCached('tabCountEpg', String(data.epg_count)); }

  if (data.system && typeof data.system.disk_free_mb === 'number') {
    const freeMb = data.system.disk_free_mb;
    const freeLabel = freeMb >= 1024 ? `Speicher: ${(freeMb / 1024).toFixed(1)} GB frei` : `Speicher: ${Math.round(freeMb)} MB frei`;
    const diskBadge = document.getElementById('diskFreeBadge');
    if (diskBadge && _uiCache._diskFreeLabel !== freeLabel) {
      _uiCache._diskFreeLabel = freeLabel;
      diskBadge.textContent = freeLabel;
      diskBadge.className = freeMb < 500 ? 'tag enc mono' : 'tag neutral mono';
    }
  }
  _updateProxyBadge(data.virtual_dongle);
  _updateStreamingMetrics(data.streaming);
  _updateRecordingAndScan(data);
};

async function pollStatus() {
  let nextDelay = 5000;
  try {
    const res = await fetch('/api/status');
    if (!res.ok) { _scheduleNextPoll(nextDelay); return; }
    const data = await res.json();
    if (window.swrCacheSet) window.swrCacheSet('status', data);
    nextDelay = _nextPollDelay(data);
    window.applyStatusSnapshot(data);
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
