/**
 * epg_detail.js – Schnellfilter & Abruf der erweiterten EPG-Sendungsbeschreibungen (0xF6/0x35+0x36)
 */
let epgQuickFilter = 'all';

function setEpgQuickFilter(mode, btn) {
  epgQuickFilter = mode || 'all';
  document.querySelectorAll('[data-epg-filter]').forEach(b => b.classList.toggle('active', b === btn));
  if (typeof renderEpg === 'function') renderEpg();
}

function filterEpgEventsByMode(rawEvents) {
  const nowSec = Math.floor(Date.now() / 1000);
  const cutoff = nowSec - 300;
  const items = [];
  for (const ev of (rawEvents || [])) {
    const sp = typeof _parseEventSpanSec === 'function' ? _parseEventSpanSec(ev) : null;
    if (sp && sp[1] <= cutoff) continue;
    if (epgQuickFilter === 'live' && (!sp || !(sp[0] <= nowSec && nowSec < sp[1]))) continue;
    if (epgQuickFilter === 'prime') {
      const m = String(ev.time || '').match(/^(\d{1,2}):(\d{2})$/);
      const mins = m ? parseInt(m[1], 10) * 60 + parseInt(m[2], 10) : -1;
      if (mins < 1195 || mins > 1350) continue;
    }
    items.push({ ev, start: sp ? sp[0] : 0, isLive: Boolean(sp && sp[0] <= nowSec && nowSec < sp[1]) });
  }
  items.sort((a, b) => a.start - b.start);
  return items;
}

async function showEpgDetail(btn) {
  const row = btn.closest('.epg-event-item');
  const box = row ? row.querySelector('.epg-desc-box') : null;
  if (!box) return;
  if (box.dataset.loaded === '1') {
    box.style.display = box.style.display === 'none' ? 'block' : 'none';
    return;
  }
  const progIdx = btn.dataset.epgProg || '0';
  const eventId = btn.dataset.epgEvt || '0';
  btn.disabled = true;
  box.style.display = 'block';
  box.textContent = 'Lade Beschreibung…';
  try {
    const res = await fetch(`/api/epg/detail?prog_idx=${encodeURIComponent(progIdx)}&event_id=${encodeURIComponent(eventId)}`);
    const data = await res.json();
    box.textContent = (data.description || '').trim() || 'Keine weitere Beschreibung vom Sender verfügbar.';
    box.dataset.loaded = '1';
  } catch (err) {
    box.textContent = 'Fehler beim Laden: ' + err;
  } finally {
    btn.disabled = false;
  }
}
