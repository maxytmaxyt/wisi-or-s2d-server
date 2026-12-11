/**
 * epg_timeline.js – Horizontale Mehrkanal-EPG-Zeitleiste
 */
let epgViewMode = 'cards';
let tlOffsetHours = 0;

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

function shiftTimeline(deltaHours) {
  tlOffsetHours = deltaHours === 0 ? 0 : Math.max(-4, Math.min(48, tlOffsetHours + deltaHours));
  renderEpgTimeline();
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
  const ordered = [];
  const seen = new Set();
  for (const ch of currentChannels) {
    const sid = String(ch.service_id);
    if (!seen.has(sid) && (cachedEpgData[sid] || []).length > 0) { seen.add(sid); ordered.push({ sid, ch }); }
  }
  for (const sid of Object.keys(cachedEpgData || {})) {
    if (!seen.has(String(sid)) && (cachedEpgData[sid] || []).length > 0) ordered.push({ sid: String(sid), ch: { name: 'SID ' + sid, prog_idx: 0 } });
  }
  if (ordered.length === 0) { tl.innerHTML = '<p class="empty-msg">Keine EPG-Daten für Zeitleiste. Klicke auf "EPG laden".</p>'; return; }

  const nowSec = Math.floor(Date.now() / 1000);
  const winStart = (nowSec - (nowSec % 1800) - 1800) + tlOffsetHours * 3600;
  const winSpan = 4 * 3600;
  const winEnd = winStart + winSpan;
  const showNow = nowSec >= winStart && nowSec <= winEnd;
  const nowPct = ((nowSec - winStart) / winSpan) * 100;
  const nowLineHtml = showNow ? `<div class="epg-tl-now" style="left:${nowPct.toFixed(2)}%;"></div>` : '';

  const ticks = [];
  for (let t = winStart; t < winEnd; t += 1800) {
    const pct = ((t - winStart) / winSpan) * 100;
    const d = new Date(t * 1000);
    const lbl = `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`;
    ticks.push(`<div class="epg-tl-tick" style="left:${pct.toFixed(2)}%;">${lbl}</div>`);
  }

  const rows = [];
  for (const { sid, ch } of ordered) {
    const nameMatch = Boolean(q && (ch.name || '').toLowerCase().includes(q));
    const events = (cachedEpgData[sid] || []).filter(ev => {
      if (q && !nameMatch && !(ev.title || '').toLowerCase().includes(q)) return false;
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
    rows.push(`<div class="epg-tl-row"><div class="epg-tl-ch" title="${escapeHtml(ch.name)}">${escapeHtml(ch.name)}</div><div class="epg-tl-track">${nowLineHtml}${slots}</div></div>`);
  }

  const navBar = `<div style="display:flex;justify-content:space-between;align-items:center;padding:8px 10px;border-bottom:1px solid var(--border);gap:8px;flex-wrap:wrap;"><span style="font-size:.78rem;color:var(--text-muted);">${rows.length}/${ordered.length} Sender im 4h-Fenster</span><div style="display:flex;gap:6px;"><button type="button" class="secondary sm" onclick="shiftTimeline(-2)">◀ -2h</button><button type="button" class="secondary sm" onclick="shiftTimeline(0)">Jetzt</button><button type="button" class="secondary sm" onclick="shiftTimeline(2)">+2h ▶</button></div></div>`;
  tl.innerHTML = navBar + (rows.length > 0
    ? `<div class="epg-tl-inner"><div class="epg-tl-row epg-tl-hdr"><div class="epg-tl-ch">Sender</div><div class="epg-tl-track">${ticks.join('')}${nowLineHtml}</div></div>${rows.join('')}</div>`
    : '<p class="empty-msg">Keine Sendungen in diesem 4h-Fenster. Nutze -2h/+2h oder "EPG laden".</p>');
}
