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
  return /Safari/i.test(ua) && !/Chrome|Chromium|CriOS|Edg|Firefox|FxiOS/i.test(ua);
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

function setStandbyVisible(v) { document.getElementById('videoStandby')?.classList.toggle('hidden', !v); }

function setTimeshiftEnabled(en) {
  const bar = document.getElementById('timeshiftBar');
  if (bar) { bar.classList.toggle('disabled-bar', !en); bar.classList.toggle('is-idle', !en); }
}

function destroyMpegtsPlayer() {
  if (_playerRetryTimer) { clearTimeout(_playerRetryTimer); _playerRetryTimer = null; }
  if (_stallTimer) { clearTimeout(_stallTimer); _stallTimer = null; }
  if (player) {
    try { player.pause(); player.unload(); player.detachMediaElement(); player.destroy(); } catch (e) {}
    player = null;
  }
}
