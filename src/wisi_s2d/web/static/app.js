/**
 * app.js – UI-Initialisierung, Tab-Navigation, ressourcensparendes Polling, EPG & Diagnose
 */
let currentChannels = [];
let currentFilter = 'all';
let cachedEpgData = {};
let pollTimerId = null;
let toastTimer = null;
let wasConnected = false;
let wasScanning = false;
let ffmpegAvailable = true;

// Progressive Channel-Rendering (begrenzt DOM-Knoten bei 400+ Sendern)
const CHANNEL_PAGE_SIZE = 80;
let filteredChannels = [];
let renderedChannelCount = 0;
let channelObserver = null;
let searchDebounceTimer = null;
let epgDebounceTimer = null;

// Dirty-Check Cache für pollStatus(), damit unveränderte DOM-Nodes nicht neu gestylt werden
const _uiCache = {};
function _setTextCached(id, text) {
  if (_uiCache[id] === text) return;
  const el = document.getElementById(id);
  if (el) {
    el.textContent = text;
    _uiCache[id] = text;
  }
}

function escapeHtml(val) {
  return String(val ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

function showToast(msg, variant = 'info') {
  const t = document.getElementById('toast');
  if (!t) return;
  if (toastTimer) {
    clearTimeout(toastTimer);
    toastTimer = null;
  }
  t.textContent = msg;
  t.className = variant === 'error' ? 'toast-error' : (variant === 'success' ? 'toast-success' : '');
  t.style.display = 'block';
  toastTimer = setTimeout(() => {
    t.style.display = 'none';
    toastTimer = null;
  }, 3600);
}

function parseEpgDateParts(rawDate) {
  const s = String(rawDate || '').trim();
  if (/^\d{5}$/.test(s)) {
    const mjd = parseInt(s, 10);
    if (mjd >= 40000 && mjd <= 99999) {
      const utcMs = Date.UTC(1858, 10, 17) + mjd * 86400000;
      const d = new Date(utcMs);
      const yyyy = d.getUTCFullYear();
      const mm = String(d.getUTCMonth() + 1).padStart(2, '0');
      const dd = String(d.getUTCDate()).padStart(2, '0');
      return { iso: `${yyyy}-${mm}-${dd}`, display: `${dd}.${mm}.${yyyy}` };
    }
  }
  const isoMatch = s.match(/^(\d{4})-(\d{2})-(\d{2})$/);
  if (isoMatch) {
    return { iso: s, display: `${isoMatch[3]}.${isoMatch[2]}.${isoMatch[1]}` };
  }
  const slashMatch = s.match(/^(\d{2})\/(\d{2})\/(\d{4})$/);
  if (slashMatch) {
    return {
      iso: `${slashMatch[3]}-${slashMatch[2]}-${slashMatch[1]}`,
      display: `${slashMatch[1]}.${slashMatch[2]}.${slashMatch[3]}`,
    };
  }
  return { iso: '', display: s };
}

function parseEpgDateTime(rawDate, timeStr) {
  const parts = parseEpgDateParts(rawDate);
  const t = String(timeStr || '').trim();
  if (!parts.iso || !/^\d{1,2}:\d{2}$/.test(t)) return 0;
  const hhmm = t.length === 4 ? '0' + t : t;
  const dt = new Date(`${parts.iso}T${hhmm}:00`);
  return isNaN(dt.getTime()) ? 0 : Math.floor(dt.getTime() / 1000);
}

function computeEndTime(timeStr, durStr) {
  const tm = String(timeStr || '').match(/^(\d{1,2}):(\d{2})$/);
  const dm = String(durStr || '').match(/^(\d{1,2}):(\d{2})$/);
  if (!tm || !dm) return '';
  const totalMins = parseInt(tm[1], 10) * 60 + parseInt(tm[2], 10) + parseInt(dm[1], 10) * 60 + parseInt(dm[2], 10);
  const endH = String(Math.floor((totalMins / 60) % 24)).padStart(2, '0');
  const endM = String(totalMins % 60).padStart(2, '0');
  return `${endH}:${endM}`;
}

function switchTab(tabId) {
  const targetBtn = document.querySelector(`.tab-btn[data-tab="tab-${tabId}"]`);
  const targetPane = document.getElementById('tab-' + tabId);

  document.querySelectorAll('.tab-btn[role="tab"]').forEach(b => {
    const active = b === targetBtn;
    b.classList.toggle('active', active);
    b.setAttribute('aria-selected', active ? 'true' : 'false');
    b.tabIndex = active ? 0 : -1;
  });

  document.querySelectorAll('.tab-pane[role="tabpanel"]').forEach(p => {
    const active = p === targetPane;
    p.classList.toggle('active', active);
    p.hidden = !active;
    if (active) p.setAttribute('tabindex', '0');
    else p.removeAttribute('tabindex');
  });

  if (targetBtn && typeof targetBtn.scrollIntoView === 'function') {
    targetBtn.scrollIntoView({ block: 'nearest', inline: 'nearest' });
  }

  if (tabId === 'recordings') {
    loadRecordings();
    loadTimers();
    populateTimerChannels();
  }
  if (tabId === 'info') {
    loadInfo();
    loadServerLogs();
  }
  if (tabId === 'epg') loadEpg();
}

function _nextPollDelay(data) {
  if (!data) return 5000;
  const activeWork = Boolean(
    (data.streaming && data.streaming.is_streaming) ||
    (data.recording && data.recording.active) ||
    (data.scan && data.scan.in_progress)
  );
  if (activeWork) return 2500;
  return data.connected ? 5000 : 10000;
}

function _scheduleNextPoll(delayMs) {
  if (pollTimerId) {
    clearTimeout(pollTimerId);
    pollTimerId = null;
  }
  if (!document.hidden) {
    pollTimerId = setTimeout(pollStatus, delayMs);
  }
}

async function pollStatus() {
  let nextDelay = 5000;
  try {
    const res = await fetch('/api/status');
    if (!res.ok) {
      _scheduleNextPoll(nextDelay);
      return;
    }
    const data = await res.json();
    nextDelay = _nextPollDelay(data);

    if (typeof data.ffmpeg_available === 'boolean') {
      ffmpegAvailable = data.ffmpeg_available;
    }

    // Connection badge & button (nur bei Änderung schreiben)
    wasConnected = Boolean(data.connected);
    const connKey = `${wasConnected}:${data.ip || ''}`;
    if (_uiCache._connKey !== connKey) {
      _uiCache._connKey = connKey;
      const badge = document.getElementById('connBadge');
      const btnConn = document.getElementById('btnConnect');
      if (wasConnected) {
        badge.className = 'badge connected';
        badge.textContent = `Verbunden (${data.ip})`;
        const ipInput = document.getElementById('dongleIpInput');
        if (ipInput && data.ip && document.activeElement !== ipInput) {
          ipInput.value = data.ip;
        }
        if (btnConn) {
          btnConn.textContent = 'Trennen';
          btnConn.className = 'secondary sm';
        }
      } else {
        badge.className = 'badge disconnected';
        badge.textContent = 'Getrennt';
        if (btnConn) {
          btnConn.textContent = 'Verbinden';
          btnConn.className = 'primary sm';
        }
      }
    }

    // Signal Gauges (0-100%)
    const rawStr = data.signal?.strength || 0;
    const rawQual = data.signal?.quality || 0;
    const agc = Math.min(100, Math.max(0, Math.round(rawStr <= 100 ? rawStr : (rawStr * 100 / 255))));
    const snr = Math.min(100, Math.max(0, Math.round(rawQual <= 100 ? rawQual : (rawQual * 100 / 255))));
    if (_uiCache._agc !== agc) {
      _uiCache._agc = agc;
      document.getElementById('gaugeAgc').style.width = `${agc}%`;
      document.getElementById('valAgc').textContent = `${agc}%`;
    }
    if (_uiCache._snr !== snr) {
      _uiCache._snr = snr;
      document.getElementById('gaugeSnr').style.width = `${snr}%`;
      document.getElementById('valSnr').textContent = `${snr}%`;
    }

    const locked = Boolean(data.signal?.locked);
    if (_uiCache._locked !== locked) {
      _uiCache._locked = locked;
      const lockBadge = document.getElementById('gaugeLock');
      lockBadge.className = locked ? 'badge connected' : 'badge';
      lockBadge.textContent = locked ? 'Lock' : 'Kein Lock';
    }

    if (typeof data.epg_count === 'number') {
      if (_uiCache._epgCount !== undefined && data.epg_count > _uiCache._epgCount) {
        loadChannels();
      }
      _uiCache._epgCount = data.epg_count;
      _setTextCached('tabCountEpg', String(data.epg_count));
    }

    // Virtual Dongle Proxy Badge (App-Entlastung)
    const vd = data.virtual_dongle;
    const proxyBadge = document.getElementById('proxyBadge');
    if (proxyBadge) {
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
          vdClass = 'badge';
        }
      }
      const vdKey = `${vdClass}:${vdText}`;
      if (_uiCache._vdKey !== vdKey) {
        _uiCache._vdKey = vdKey;
        if (vdText) {
          proxyBadge.style.display = 'inline-flex';
          proxyBadge.className = vdClass;
          proxyBadge.textContent = vdText;
        } else {
          proxyBadge.style.display = 'none';
        }
      }
    }

    if (data.system && typeof data.system.disk_free_mb === 'number') {
      const freeMb = data.system.disk_free_mb;
      const freeLabel = freeMb >= 1024
        ? `Speicher: ${(freeMb / 1024).toFixed(1)} GB frei`
        : `Speicher: ${Math.round(freeMb)} MB frei`;
      if (_uiCache._diskFreeLabel !== freeLabel) {
        _uiCache._diskFreeLabel = freeLabel;
        const diskBadge = document.getElementById('diskFreeBadge');
        if (diskBadge) {
          diskBadge.textContent = freeLabel;
          diskBadge.className = freeMb < 500 ? 'tag enc' : 'tag neutral';
        }
      }
    }

    // Streaming metrics
    if (data.streaming && data.streaming.is_streaming) {
      const kb = Math.round(data.streaming.kbps || 0);
      const mbit = (kb * 8 / 1024).toFixed(1);
      _setTextCached('metricBitrate', `${kb} KB/s (${mbit} Mbit/s)`);
      _setTextCached('metricBytes', `${(data.streaming.bytes / 1048576).toFixed(1)} MB`);
      const dur = Math.round(data.streaming.elapsed || data.streaming.elapsed_seconds || 0);
      const m = String(Math.floor(dur / 60)).padStart(2, '0');
      const s = String(dur % 60).padStart(2, '0');
      _setTextCached('metricDuration', `${m}:${s}`);

      const pipe = data.streaming.pipeline || '';
      if (_uiCache._pipeline !== pipe) {
        _uiCache._pipeline = pipe;
        const pipeBadge = document.getElementById('playerPipelineBadge');
        if (pipeBadge) {
          if (pipe) {
            pipeBadge.textContent = pipe;
            pipeBadge.style.display = 'inline-flex';
            pipeBadge.className = pipe.includes('VA-API') || pipe.includes('Direct') || pipe.includes('Copy') ? 'tag fta' : 'tag neutral';
          } else {
            pipeBadge.style.display = 'none';
          }
        }
      }
    } else if (activeProgIdx === null) {
      _setTextCached('metricBitrate', '0 KB/s');
      _setTextCached('metricBytes', '0.0 MB');
      _setTextCached('metricDuration', '00:00');
      if (_uiCache._pipeline) {
        _uiCache._pipeline = '';
        const pipeBadge = document.getElementById('playerPipelineBadge');
        if (pipeBadge) pipeBadge.style.display = 'none';
      }
    }

    // Recording state
    const isRec = Boolean(data.recording && data.recording.active);
    const recSec = isRec ? Math.round(data.recording.seconds || 0) : 0;
    const recMb = isRec ? ((data.recording.bytes || 0) / 1048576).toFixed(1) : '0.0';
    const recKey = isRec ? `1:${recSec}:${recMb}:${data.recording.path || ''}` : '0';
    if (_uiCache._recKey !== recKey) {
      _uiCache._recKey = recKey;
      const recBtn = document.getElementById('btnRecPlayer');
      const tabRecBadge = document.getElementById('tabRecBadge');
      const recBanner = document.getElementById('activeRecBanner');
      if (isRec) {
        if (recBtn) {
          recBtn.className = 'danger sm';
          recBtn.textContent = `Stopp (${recSec}s)`;
        }
        if (tabRecBadge) {
          tabRecBadge.style.display = 'inline-flex';
          tabRecBadge.className = 'tab-count rec-dot';
          tabRecBadge.textContent = `${recSec}s`;
        }
        if (recBanner) {
          recBanner.classList.add('visible');
          document.getElementById('activeRecTitle').textContent = `Aufnahme läuft: ${data.recording.path || ''}`;
          document.getElementById('activeRecMeta').textContent = `${recMb} MB • ${recSec} s`;
        }
      } else {
        if (recBtn) {
          recBtn.className = 'secondary sm';
          recBtn.textContent = 'Aufnahme';
        }
        if (tabRecBadge) tabRecBadge.style.display = 'none';
        if (recBanner) recBanner.classList.remove('visible');
      }
    }

    // Scan progress & completion
    const scanBox = document.getElementById('scanBox');
    if (data.scan && data.scan.in_progress) {
      wasScanning = true;
      if (scanBox) scanBox.style.display = 'block';
      const pct = data.scan.progress || 0;
      _setTextCached('scanStatusLabel', 'Suchlauf läuft…');
      document.getElementById('scanProgressBar').style.width = `${pct}%`;
      _setTextCached('scanProgressText', `${pct}%`);
      _setTextCached('scanTvCount', String(data.scan.tv_count || 0));
      _setTextCached('scanRadioCount', String(data.scan.radio_count || 0));
      if (data.scan.freq) {
        _setTextCached('scanFreqText', `${data.scan.freq} kHz (${data.scan.symbol_rate || 0} kS/s)`);
      }
    } else if (wasScanning) {
      wasScanning = false;
      _setTextCached('scanStatusLabel', 'Suchlauf abgeschlossen');
      document.getElementById('scanProgressBar').style.width = '100%';
      _setTextCached('scanProgressText', '100%');
      showToast('Sendersuchlauf abgeschlossen – Senderliste aktualisiert.', 'success');
      loadChannels();
    }
  } catch (err) {
    // Polling error silently ignored during transient server restarts
  } finally {
    _scheduleNextPoll(nextDelay);
  }
}

async function connectOrDisconnectDongle() {
  if (wasConnected) {
    await disconnectDongle();
  } else {
    await connectDongle();
  }
}

async function connectDongle() {
  const ip = document.getElementById('dongleIpInput').value.trim();
  showToast('Verbinde mit ' + ip + ' …');
  try {
    const res = await fetch('/api/connect', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({ ip })
    });
    const data = await res.json();
    showToast(data.message, data.success ? 'success' : 'error');
    await loadChannels();
    await pollStatus();
  } catch (err) {
    showToast('Verbindungsfehler: ' + err, 'error');
  }
}

async function disconnectDongle() {
  try {
    const res = await fetch('/api/disconnect', { method: 'POST' });
    const data = await res.json();
    showToast(data.message);
    await pollStatus();
  } catch (err) {
    showToast('Fehler beim Trennen: ' + err, 'error');
  }
}

async function discoverDongle() {
  showToast('Suche WISI Dongle im Netzwerk …');
  try {
    const res = await fetch('/api/discover', { method: 'POST' });
    const data = await res.json();
    if (data.devices && data.devices.length > 0) {
      const foundIp = data.devices[0].ip;
      document.getElementById('dongleIpInput').value = foundIp;
      showToast('Dongle gefunden: ' + foundIp, 'success');
    } else {
      showToast('Kein Dongle gefunden – prüfe Verbindung.', 'error');
    }
  } catch (err) {
    showToast('Fehler bei der Gerätesuche: ' + err, 'error');
  }
}

async function loadChannels() {
  try {
    const res = await fetch('/api/channels');
    if (!res.ok) return;
    const data = await res.json();
    currentChannels = data.channels || [];
    _setTextCached('tabCountChannels', String(currentChannels.length));
    updateFilterCounts();
    renderChannels();
    if (typeof populateTimerChannels === 'function') populateTimerChannels();
    if (typeof activeProgIdx === 'number' && activeProgIdx > 0 && typeof _syncPlayerNowPlaying === 'function') {
      const activeCh = currentChannels.find(c => c.prog_idx === activeProgIdx);
      if (activeCh && activeCh.current_show) _syncPlayerNowPlaying(activeCh);
    }
  } catch (e) {
    console.error(e);
  }
}

function updateFilterCounts() {
  const counts = {
    all: currentChannels.length,
    fav: currentChannels.filter(c => c.is_favorite).length,
    tv: currentChannels.filter(c => !c.is_radio).length,
    radio: currentChannels.filter(c => c.is_radio).length,
    fta: currentChannels.filter(c => c.fta).length,
    enc: currentChannels.filter(c => !c.fta).length,
  };
  const labels = { all: 'Alle', fav: '★ Favoriten', tv: 'TV', radio: 'Radio', fta: 'Frei', enc: 'Pay-TV' };
  document.querySelectorAll('.filter-pill[data-filter]').forEach(p => {
    const key = p.getAttribute('data-filter');
    if (key && labels[key]) {
      p.textContent = `${labels[key]} (${counts[key] ?? 0})`;
    }
  });
}

async function refreshChannels() {
  showToast('Lade Kanalliste frisch vom Dongle…');
  try {
    const res = await fetch('/api/channels/refresh', { method: 'POST' });
    const data = await res.json();
    showToast(data.message, data.success ? 'success' : 'error');
    await loadChannels();
  } catch (err) {
    showToast('Fehler beim Laden der Senderliste: ' + err, 'error');
  }
}

function setFilter(filt, el) {
  currentFilter = filt;
  document.querySelectorAll('.filter-pill').forEach(p => p.classList.remove('active'));
  el.classList.add('active');
  renderChannels();
}

function clearChannelSearch() {
  const inp = document.getElementById('channelSearch');
  if (inp) {
    inp.value = '';
    renderChannels();
    inp.focus();
  }
}

function debouncedRenderChannels() {
  if (searchDebounceTimer) clearTimeout(searchDebounceTimer);
  searchDebounceTimer = setTimeout(renderChannels, 130);
}

function debouncedRenderEpg() {
  if (epgDebounceTimer) clearTimeout(epgDebounceTimer);
  epgDebounceTimer = setTimeout(renderEpg, 140);
}

async function toggleFavorite(progIdx, btnEl) {
  try {
    const res = await fetch('/api/favorites/toggle', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({ prog_idx: progIdx })
    });
    const data = await res.json();
    if (!data.success) return;
    const ch = currentChannels.find(c => c.prog_idx === progIdx);
    if (ch) ch.is_favorite = Boolean(data.is_favorite);
    if (btnEl) {
      btnEl.classList.toggle('is-fav', Boolean(data.is_favorite));
      btnEl.textContent = data.is_favorite ? '★' : '☆';
    }
    updateFilterCounts();
    if (currentFilter === 'fav') renderChannels();
  } catch (err) {
    showToast('Favorit konnte nicht gespeichert werden: ' + err, 'error');
  }
}

function _buildChannelRowHtml(c) {
  const isPlaying = activeProgIdx === c.prog_idx;
  const rem = c.show_remaining_min ? ` (noch ${c.show_remaining_min}m)` : '';
  const epgText = c.current_show
    ? `▶ ${c.current_show}${c.current_time ? ' · ' + c.current_time : ''}${rem}`
    : `SID ${c.service_id}`;

  // Ruhigeres UI: nur Radio & Pay-TV als Extra-Badges markieren; Standard-FTA-TV bleibt schlicht
  const badges = [];
  if (c.is_radio) badges.push('<span class="tag radio">Radio</span>');
  if (!c.fta) badges.push('<span class="tag enc">Pay-TV</span>');

  return `
    <tr class="${isPlaying ? 'channel-active' : ''}" data-prog-idx="${c.prog_idx}">
      <td class="ch-lcn">${escapeHtml(c.lcn || '-')}</td>
      <td>
        <div class="ch-title-line">
          <button type="button" class="fav-btn ${c.is_favorite ? 'is-fav' : ''}" data-action="fav" data-prog-idx="${c.prog_idx}" title="Als Favorit markieren">${c.is_favorite ? '★' : '☆'}</button>
          <span class="ch-name">${escapeHtml(c.name)}</span>
          ${badges.join('')}
        </div>
        <div class="ch-epg" title="${escapeHtml(epgText)}">${escapeHtml(epgText)}</div>
      </td>
      <td class="ch-freq">${escapeHtml(c.freq)} ${escapeHtml(c.pol)}</td>
      <td class="col-act">
        <button type="button" class="sm ${isPlaying ? 'success' : 'primary'}" data-action="play" data-prog-idx="${c.prog_idx}">${isPlaying ? 'Aktiv' : 'Play'}</button>
      </td>
    </tr>
  `;
}

function _disconnectChannelObserver() {
  if (channelObserver) {
    channelObserver.disconnect();
    channelObserver = null;
  }
}

function _appendChannelChunk() {
  const tbody = document.getElementById('channelsTableBody');
  if (!tbody) return;

  const sentinel = document.getElementById('channelLoadSentinel');
  if (sentinel) sentinel.remove();

  const nextEnd = Math.min(filteredChannels.length, renderedChannelCount + CHANNEL_PAGE_SIZE);
  if (nextEnd <= renderedChannelCount) return;

  const chunkHtml = filteredChannels
    .slice(renderedChannelCount, nextEnd)
    .map(_buildChannelRowHtml)
    .join('');
  tbody.insertAdjacentHTML('beforeend', chunkHtml);
  renderedChannelCount = nextEnd;

  if (renderedChannelCount < filteredChannels.length) {
    tbody.insertAdjacentHTML(
      'beforeend',
      `<tr id="channelLoadSentinel"><td colspan="4" class="table-empty-cell">Lade weitere Sender (${renderedChannelCount} / ${filteredChannels.length})…</td></tr>`
    );
    const nextSentinel = document.getElementById('channelLoadSentinel');
    const wrapper = document.getElementById('channelsTableWrapper');
    if (nextSentinel && wrapper && 'IntersectionObserver' in window) {
      _disconnectChannelObserver();
      channelObserver = new IntersectionObserver((entries) => {
        if (entries.some(e => e.isIntersecting)) {
          _appendChannelChunk();
        }
      }, { root: wrapper, rootMargin: '120px' });
      channelObserver.observe(nextSentinel);
    }
  } else {
    _disconnectChannelObserver();
  }
}

/**
 * Aktualisiert die aktive Sender-Zeile in O(1), statt 440+ DOM-Zeilen neu zu bauen.
 */
function updateActiveChannelRow(prevIdx, nextIdx) {
  const tbody = document.getElementById('channelsTableBody');
  if (!tbody) return;
  if (prevIdx !== null && prevIdx !== undefined && prevIdx > 0) {
    const oldRow = tbody.querySelector(`tr[data-prog-idx="${prevIdx}"]`);
    if (oldRow) {
      oldRow.classList.remove('channel-active');
      const btn = oldRow.querySelector('button[data-action="play"]');
      if (btn) {
        btn.className = 'sm primary';
        btn.textContent = 'Play';
      }
    }
  }
  if (nextIdx !== null && nextIdx !== undefined && nextIdx > 0) {
    const newRow = tbody.querySelector(`tr[data-prog-idx="${nextIdx}"]`);
    if (newRow) {
      newRow.classList.add('channel-active');
      const btn = newRow.querySelector('button[data-action="play"]');
      if (btn) {
        btn.className = 'sm success';
        btn.textContent = 'Aktiv';
      }
    }
  }
}

function renderChannels() {
  const inp = document.getElementById('channelSearch');
  const clearBtn = document.getElementById('channelSearchClear');
  const q = inp ? inp.value.toLowerCase().trim() : '';
  if (clearBtn) clearBtn.style.display = q ? 'block' : 'none';

  _disconnectChannelObserver();
  const tbody = document.getElementById('channelsTableBody');
  filteredChannels = currentChannels.filter(c => {
    if (currentFilter === 'fav' && !c.is_favorite) return false;
    if (currentFilter === 'tv' && c.is_radio) return false;
    if (currentFilter === 'radio' && !c.is_radio) return false;
    if (currentFilter === 'fta' && !c.fta) return false;
    if (currentFilter === 'enc' && c.fta) return false;
    if (q) {
      return (c.name || '').toLowerCase().includes(q)
        || String(c.lcn).includes(q)
        || String(c.service_id).includes(q)
        || (c.current_show || '').toLowerCase().includes(q);
    }
    return true;
  });

  const countMeta = document.getElementById('channelVisibleCount');
  if (countMeta) {
    countMeta.textContent = currentChannels.length > 0
      ? `${filteredChannels.length}/${currentChannels.length}`
      : '';
  }

  tbody.innerHTML = '';
  renderedChannelCount = 0;

  if (filteredChannels.length === 0) {
    tbody.innerHTML = '<tr><td colspan="4" class="table-empty-cell">Keine Sender gefunden.</td></tr>';
    return;
  }

  _appendChannelChunk();
}

async function loadInfo() {
  const div = document.getElementById('infoTable');
  try {
    const res = await fetch('/api/info');
    const data = await res.json();
    const info = data.info || {};
    const vd = data.virtual_dongle || {};
    const val = (v) => (v !== undefined && v !== null && v !== '' ? escapeHtml(v) : '-');
    const hw = (info.hw_version_str !== undefined && info.hw_version_str !== '') ? info.hw_version_str : info.hw_version;
    const sw = (info.sw_version_str !== undefined && info.sw_version_str !== '') ? info.sw_version_str : info.sw_version;
    const ldr = (info.loader_version_str !== undefined && info.loader_version_str !== '') ? info.loader_version_str : info.loader_version;
    const vdState = vd.running
      ? `Aktiv (TCP :${vd.tcp_port || 8802} / UDP :${vd.udp_port || 8800})${vd.client_ip ? ' · App: ' + vd.client_ip : ''}`
      : (vd.last_error ? `Fehler: ${vd.last_error}` : 'Deaktiviert');

    const specs = [
      { label: 'Modellname', value: val(info.model_name) },
      { label: 'Tuner-Typ', value: `${val(info.tuner_name || 'DVB-S2')} (${val(info.tuner_type)})` },
      { label: 'Virtueller App-Dongle', value: escapeHtml(vdState) },
      { label: 'SVN-Revision', value: val(info.svn_revision), mono: true },
      { label: 'Hardware-Version', value: val(hw), mono: true },
      { label: 'Software-Version', value: val(sw), mono: true },
      { label: 'Loader-Version', value: val(ldr), mono: true },
      { label: 'Dongle MAC-Adresse', value: val(info.dongle_mac), mono: true },
      { label: 'Dongle IP-Adresse', value: val(info.dongle_ip), mono: true },
      { label: 'Client IP-Adresse', value: val(info.client_ip), mono: true },
      { label: 'CAS-Typ', value: val(info.cas_type), mono: true },
      { label: 'Seriennummer', value: val(info.serial_id), mono: true },
      { label: 'Chip-ID', value: val(info.chip_id), mono: true },
    ];

    div.innerHTML = `<div class="info-grid">${specs.map(s => `
      <div class="info-tile">
        <div class="info-tile-label">${escapeHtml(s.label)}</div>
        <div class="info-tile-val ${s.mono ? 'mono' : ''}">${s.value}</div>
      </div>
    `).join('')}</div>`;
  } catch (err) {
    div.innerHTML = `<p class="empty-msg">Fehler beim Laden: ${escapeHtml(err)}</p>`;
  }
}

async function loadServerLogs() {
  const out = document.getElementById('serverLogsOutput');
  if (!out) return;
  try {
    const res = await fetch('/api/logs?limit=120');
    const data = await res.json();
    const lines = data.lines || [];
    out.textContent = lines.length > 0 ? lines.join('\n') : '(Noch keine Log-Einträge)';
    out.scrollTop = out.scrollHeight;
  } catch (err) {
    out.textContent = 'Fehler beim Laden der Logs: ' + err;
  }
}

async function runOpcodeProbe() {
  const op = document.getElementById('probeOpcodeInput').value.trim();
  const out = document.getElementById('probeOutput');
  out.classList.add('visible');
  out.textContent = 'Sende Opcode ' + op + '…';
  try {
    const res = await fetch('/api/probe', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({ opcode: op })
    });
    const data = await res.json();
    out.textContent = JSON.stringify(data, null, 2);
  } catch (err) {
    out.textContent = 'Fehler: ' + err;
  }
}

async function runPcapAnalyze() {
  const pathVal = document.getElementById('pcapPathInput').value.trim();
  const out = document.getElementById('pcapOutput');
  if (!pathVal) {
    showToast('Bitte Pfad zur PCAP-Datei eingeben.', 'error');
    return;
  }
  out.classList.add('visible');
  out.textContent = 'Analysiere PCAP…';
  try {
    const res = await fetch('/api/pcap/analyze', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({ path: pathVal })
    });
    const data = await res.json();
    out.textContent = JSON.stringify(data, null, 2);
  } catch (err) {
    out.textContent = 'Fehler: ' + err;
  }
}

async function loadEpg() {
  try {
    const res = await fetch('/api/epg');
    const data = await res.json();
    cachedEpgData = data.epg || {};
    renderEpg();
  } catch (err) {
    document.getElementById('epgGrid').innerHTML = `<p class="empty-msg">EPG konnte nicht geladen werden: ${escapeHtml(err)}</p>`;
  }
}

function renderEpg() {
  const grid = document.getElementById('epgGrid');
  const q = (document.getElementById('epgSearch')?.value || '').toLowerCase().trim();
  const sids = Object.keys(cachedEpgData);

  if (sids.length === 0) {
    grid.innerHTML = '<p class="empty-msg">Keine EPG-Daten im Speicher. Klicke auf "EPG laden".</p>';
    return;
  }

  const chMap = new Map(currentChannels.map(c => [String(c.service_id), c]));
  const cards = [];
  for (const sid of sids) {
    const events = cachedEpgData[sid] || [];
    const ch = chMap.get(String(sid)) || { name: 'SID ' + sid };
    const matchedEvents = q
      ? events.filter(ev =>
          (ch.name || '').toLowerCase().includes(q) ||
          (ev.title || '').toLowerCase().includes(q)
        )
      : events;
    if (matchedEvents.length === 0) continue;

    cards.push(`
      <div class="epg-card">
        <div class="epg-card-header">
          <h4>${escapeHtml(ch.name)}</h4>
          <span class="tag neutral">SID ${escapeHtml(sid)}</span>
        </div>
        ${matchedEvents.slice(0, 5).map((ev, idx) => {
          const dateFmt = parseEpgDateParts(ev.date);
          const endTime = computeEndTime(ev.time, ev.duration);
          const timeRange = endTime ? `${ev.time}–${endTime}` : ev.time;
          return `
            <div class="epg-event-item ${idx === 0 ? 'is-first' : ''}">
              <div class="epg-event-meta">
                <div class="epg-time">${escapeHtml(dateFmt.display)} · ${escapeHtml(timeRange)} (${escapeHtml(ev.duration)})</div>
                <div class="epg-title">${escapeHtml(ev.title)}</div>
              </div>
              <button type="button" class="secondary sm"
                data-epg-sid="${escapeHtml(sid)}"
                data-epg-ch="${escapeHtml(ch.name)}"
                data-epg-title="${escapeHtml(ev.title)}"
                data-epg-date="${escapeHtml(ev.date)}"
                data-epg-time="${escapeHtml(ev.time)}"
                data-epg-dur="${escapeHtml(ev.duration)}"
                onclick="scheduleFromEpgButton(this)">
                Aufnehmen
              </button>
            </div>
          `;
        }).join('')}
      </div>
    `);
  }

  grid.innerHTML = cards.length > 0
    ? cards.join('')
    : '<p class="empty-msg">Keine passenden Sendungen gefunden.</p>';
}

async function refreshEpg() {
  const btn = document.getElementById('btnRefreshEpg');
  if (btn) btn.disabled = true;
  showToast('Lade EPG vom Dongle…');
  try {
    const res = await fetch('/api/epg/refresh', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({ limit: 30 })
    });
    const data = await res.json();
    showToast(data.message, data.success ? 'success' : 'error');
    await loadEpg();
    await loadChannels();
  } catch (err) {
    showToast('EPG-Aktualisierung fehlgeschlagen: ' + err, 'error');
  } finally {
    if (btn) btn.disabled = false;
  }
}

function startPolling() {
  if (!pollTimerId) {
    pollStatus();
  }
}

function stopPolling() {
  if (pollTimerId) {
    clearTimeout(pollTimerId);
    pollTimerId = null;
  }
}

document.addEventListener('visibilitychange', () => {
  if (document.hidden) {
    stopPolling();
  } else {
    startPolling();
  }
});

window.addEventListener('DOMContentLoaded', () => {
  const tbody = document.getElementById('channelsTableBody');
  if (tbody) {
    tbody.addEventListener('click', (e) => {
      const favBtn = e.target.closest('button[data-action="fav"]');
      if (favBtn) {
        const progIdx = parseInt(favBtn.getAttribute('data-prog-idx'), 10);
        if (!isNaN(progIdx)) toggleFavorite(progIdx, favBtn);
        return;
      }
      const btn = e.target.closest('button[data-action="play"]');
      if (!btn) return;
      const progIdx = parseInt(btn.getAttribute('data-prog-idx'), 10);
      const ch = currentChannels.find(c => c.prog_idx === progIdx);
      if (ch) playChannel(ch.prog_idx, ch.name, ch.fta);
    });
  }

  // Tastaturnavigation für Tabs (ArrowLeft / ArrowRight / Home / End)
  const tablist = document.querySelector('nav.tabs[role="tablist"]');
  if (tablist) {
    tablist.addEventListener('keydown', (e) => {
      const tabs = Array.from(tablist.querySelectorAll('.tab-btn[role="tab"]'));
      const curIdx = tabs.indexOf(document.activeElement);
      if (curIdx === -1) return;
      let nextIdx = -1;
      if (e.key === 'ArrowRight') nextIdx = (curIdx + 1) % tabs.length;
      else if (e.key === 'ArrowLeft') nextIdx = (curIdx - 1 + tabs.length) % tabs.length;
      else if (e.key === 'Home') nextIdx = 0;
      else if (e.key === 'End') nextIdx = tabs.length - 1;
      if (nextIdx >= 0) {
        e.preventDefault();
        const nextTab = tabs[nextIdx];
        const tabId = (nextTab.getAttribute('data-tab') || '').replace(/^tab-/, '');
        if (tabId) switchTab(tabId);
        nextTab.focus();
      }
    });
  }

  loadChannels();
  startPolling();
});
