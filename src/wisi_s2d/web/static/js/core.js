/**
 * core.js – Gemeinsame Hilfsfunktionen, animierter Toast, Cache & EPG-Datums-Parser
 */
let currentChannels = [];
let filteredChannels = [];
let ffmpegAvailable = true;
let wasConnected = false;
let wasScanning = false;
let toastTimer = null;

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
  const vCls = variant === 'error' ? 'toast-error' : (variant === 'success' ? 'toast-success' : '');
  t.className = vCls ? `${vCls} is-visible` : 'is-visible';
  toastTimer = setTimeout(() => {
    t.classList.remove('is-visible');
    toastTimer = null;
  }, 3600);
}

function focusPageSearch() {
  const inp = document.getElementById('channelSearch')
    || document.getElementById('epgSearch')
    || document.getElementById('recSearchInput');
  if (inp) {
    inp.focus();
    if (typeof inp.select === 'function') inp.select();
  }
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
  if (isoMatch) return { iso: s, display: `${isoMatch[3]}.${isoMatch[2]}.${isoMatch[1]}` };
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
