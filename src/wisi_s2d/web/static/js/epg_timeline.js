/**
 * epg_timeline.js – Horizontale Mehrkanal-EPG-Zeitleiste
 */
let epgViewMode = 'cards';

function setEpgView(mode) {
  epgViewMode = mode === 'timeline' ? 'timeline' : 'cards';
  const grid = document.getElementById('epgGrid');
  const tl = document.getElementById('epgTimeline');
  const bCards = document.getElementById('btnEpgCards');
  const bTl = document.getElementById('btnEpgTimeline');
  if (grid) grid.style.display = epgViewMode === 'cards' ? 'grid' : 'none';
  if (tl) tl.style.display = epgViewMode === 'timeline' ? 'block' : 'none';
  if (bCards) bCards.className = epgViewMode === 'cards' ? 'primary sm' : 'secondary sm';
  if (bTl) bTl.className = epgViewMode === 'timeline' ? 'primary sm' : 'secondary sm';
  if (epgViewMode === 'timeline') renderEpgTimeline();
}

function _parseEventSpanSec(ev) {
  const start = parseEpgDateTime(ev.date, ev.time);
  if (!start) return null;
  let dur = 1800;
  if (ev.duration && String(ev.duration).includes(':')) {
    const p = String(ev.duration).split(':');
    const mins = (parseInt(p[0], 10) || 0) * 60 + (parseInt(p[1], 10) || 0);
    if (mins > 0) dur = mins * 60;
  }
  return [start, start + dur];
}

function renderEpgTimeline() {
  const tl = document.getElementById('epgTimeline');
  if (!tl) return;
  const q = (document.getElementById('epgSearch')?.value || '').toLowerCase().trim();
  const sids = Object.keys(cachedEpgData || {});
  if (sids.length === 0) { tl.innerHTML = '<p class="empty-msg">Keine EPG-Daten für Zeitleiste.</p>'; return; }

  const nowSec = Math.floor(Date.now() / 1000);
  const winStart = nowSec - (nowSec % 1800) - 1800;
  const winSpan = 4 * 3600;
  const winEnd = winStart + winSpan;
  const nowPct = Math.max(0, Math.min(100, ((nowSec - winStart) / winSpan) * 100));

  const ticks = [];
  for (let t = winStart; t < winEnd; t += 1800) {
    const pct = ((t - winStart) / winSpan) * 100;
    const d = new Date(t * 1000);
    const lbl = `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`;
    ticks.push(`<div class="epg-tl-tick" style="left:${pct.toFixed(2)}%;">${lbl}</div>`);
  }

  const chMap = new Map(currentChannels.map(c => [String(c.service_id), c]));
  const rows = [];
  for (const sid of sids) {
    const ch = chMap.get(String(sid)) || { name: 'SID ' + sid, prog_idx: 0 };
    const events = (cachedEpgData[sid] || []).filter(ev => {
      if (q && !(ch.name || '').toLowerCase().includes(q) && !(ev.title || '').toLowerCase().includes(q)) return false;
      const span = _parseEventSpanSec(ev);
      return span && span[1] > winStart && span[0] < winEnd;
    });
    if (events.length === 0) continue;
    const slots = events.map(ev => {
      const [s, e] = _parseEventSpanSec(ev);
      const cs = Math.max(s, winStart);
      const ce = Math.min(e, winEnd);
      const left = ((cs - winStart) / winSpan) * 100;
      const width = Math.max(2, ((ce - cs) / winSpan) * 100);
      const isLive = s <= nowSec && nowSec < e;
      return `<div class="epg-tl-slot ${isLive ? 'is-live' : ''}" style="left:${left.toFixed(2)}%;width:${width.toFixed(2)}%;" title="${escapeHtml(ev.time + ' · ' + ev.title)}" data-epg-sid="${escapeHtml(sid)}" data-epg-ch="${escapeHtml(ch.name)}" data-epg-title="${escapeHtml(ev.title)}" data-epg-date="${escapeHtml(ev.date)}" data-epg-time="${escapeHtml(ev.time)}" data-epg-dur="${escapeHtml(ev.duration)}" onclick="scheduleFromEpgButton(this)"><strong>${escapeHtml(ev.title)}</strong><span>${escapeHtml(ev.time)}</span></div>`;
    }).join('');
    rows.push(`<div class="epg-tl-row"><div class="epg-tl-ch" title="${escapeHtml(ch.name)}">${escapeHtml(ch.name)}</div><div class="epg-tl-track"><div class="epg-tl-now" style="left:${nowPct.toFixed(2)}%;"></div>${slots}</div></div>`);
  }
  tl.innerHTML = rows.length > 0
    ? `<div class="epg-tl-inner"><div class="epg-tl-row epg-tl-hdr"><div class="epg-tl-ch">Sender</div><div class="epg-tl-track">${ticks.join('')}<div class="epg-tl-now" style="left:${nowPct.toFixed(2)}%;"></div></div></div>${rows.join('')}</div>`
    : '<p class="empty-msg">Keine Sendungen im aktuellen 4h-Fenster.</p>';
}
