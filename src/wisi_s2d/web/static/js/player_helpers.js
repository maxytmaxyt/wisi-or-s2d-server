/**
 * player_helpers.js – Lazy mpegts.js Loader, Standby, Cleanup & Now-Playing EPG
 */
let activeProgIdx = null;
let activeChannelName = '';
let activeChannelFta = true;
let player = null;
let _mpegtsLoadPromise = null;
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
    } else if (progWrap) progWrap.style.display = 'none';
  } else {
    nowEl.textContent = 'Live-Signal wird geladen…';
    if (progWrap) progWrap.style.display = 'none';
  }
}

function isAppleSafariBrowser(videoEl) {
  const el = videoEl || document.getElementById('videoElement');
  if (!el || !el.canPlayType || !el.canPlayType('application/vnd.apple.mpegurl')) return false;
  const ua = navigator.userAgent || '';
  if (/iPad|iPhone|iPod/.test(ua) || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1)) return true;
  return /Safari/i.test(ua) && !/Chrome|Chromium|CriOS|Edg|EdgiOS|Firefox|FxiOS|OPR|OPiOS/i.test(ua);
}

function playVideoWithAudioFallback(videoEl, playPromise) {
  if (!videoEl || !playPromise || typeof playPromise.catch !== 'function') return;
  playPromise.catch((err) => {
    if (!videoEl.muted && err && (err.name === 'NotAllowedError' || err.name === 'AbortError')) {
      videoEl.muted = true;
      const p2 = videoEl.play();
      if (p2 && typeof p2.catch === 'function') p2.catch(() => {});
      showToast('Autoplay ohne Klick stummgeschaltet – Lautsprecher im Player aktivieren.', 'info');
    }
  });
}

function ensureMpegtsLoaded() {
  if (typeof window.mpegts !== 'undefined') return Promise.resolve(window.mpegts);
  if (_mpegtsLoadPromise) return _mpegtsLoadPromise;
  const src = document.getElementById('videoElement')?.getAttribute('data-mpegts-src') || '/static/mpegts.min.js';
  _mpegtsLoadPromise = new Promise((resolve, reject) => {
    const script = document.createElement('script');
    script.src = src;
    script.async = true;
    script.onload = () => resolve(window.mpegts);
    script.onerror = () => { _mpegtsLoadPromise = null; reject(new Error('mpegts.min.js Ladefehler')); };
    document.head.appendChild(script);
  });
  return _mpegtsLoadPromise;
}

function setStandbyVisible(v) {
  document.getElementById('videoStandby')?.classList.toggle('hidden', !v);
  document.getElementById('playerMetricsBox')?.classList.toggle('is-idle', Boolean(v));
}

function setTimeshiftEnabled(en) {
  const bar = document.getElementById('timeshiftBar');
  if (bar) { bar.classList.toggle('disabled-bar', !en); bar.classList.toggle('is-idle', !en); }
}

function _resetAudioTracksUI() {
  const sel = document.getElementById('audioTrackSelect');
  if (!sel) return;
  if (typeof _uiCache !== 'undefined') _uiCache._audioTracksKey = '';
  sel.innerHTML = '<option value="0">Ton: Auto</option>';
  sel.value = '0';
  sel.title = 'Tonspur wird erkannt…';
}

function _syncAudioTracksUI(tracks) {
  const sel = document.getElementById('audioTrackSelect');
  if (!sel || !Array.isArray(tracks) || tracks.length === 0) return;
  const key = tracks.map(t => `${t.index}:${t.label}`).join('|');
  if (typeof _uiCache !== 'undefined' && _uiCache._audioTracksKey === key) return;
  if (typeof _uiCache !== 'undefined') _uiCache._audioTracksKey = key;
  const prev = sel.value || '0';
  sel.innerHTML = tracks.map(t => `<option value="${Number(t.index)}">Ton: ${escapeHtml(t.label)}</option>`).join('');
  const hasPrev = tracks.some(t => String(t.index) === String(prev));
  sel.value = hasPrev ? prev : '0';
  sel.title = tracks.length > 1
    ? `${tracks.length} Tonspuren verfügbar (z. B. Sprache / Originalton)`
    : `Aktive Tonspur: ${tracks[0].label}`;
}

function destroyMpegtsPlayer() {
  if (_playerRetryTimer) { clearTimeout(_playerRetryTimer); _playerRetryTimer = null; }
  if (_stallTimer) { clearTimeout(_stallTimer); _stallTimer = null; }
  if (player) {
    try { player.pause(); player.unload(); player.detachMediaElement(); player.destroy(); } catch (e) {}
    player = null;
  }
}
