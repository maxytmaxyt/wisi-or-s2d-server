/**
 * epg.js – Programmzeitschrift (EPG), chronologische Sortierung & Timerprogrammierung
 */
let cachedEpgData = {};
let epgDebounceTimer = null;

function debouncedRenderEpg() {
  if (epgDebounceTimer) clearTimeout(epgDebounceTimer);
  epgDebounceTimer = setTimeout(renderEpg, 140);
}

function _upcomingSortedEvents(rawEvents) {
  const cutoff = Math.floor(Date.now() / 1000) - 300;
  const items = [];
  for (const ev of (rawEvents || [])) {
    const sp = typeof _parseEventSpanSec === 'function' ? _parseEventSpanSec(ev) : null;
    if (sp && sp[1] <= cutoff) continue;
    items.push({ ev, start: sp ? sp[0] : 0 });
  }
  items.sort((a, b) => a.start - b.start);
  return items.map(x => x.ev);
}

function _renderEpgEventRow(ch, sid, ev, idx) {
  const dateFmt = parseEpgDateParts(ev.date);
  const endTime = computeEndTime(ev.time, ev.duration);
  const timeRange = endTime ? `${ev.time}–${endTime}` : ev.time;
  return `<div class="epg-event-item ${idx === 0 ? 'is-first' : ''}">
    <div class="epg-event-meta">
      <div class="epg-time">${escapeHtml(dateFmt.display)} · ${escapeHtml(timeRange)} (${escapeHtml(ev.duration)})</div>
      <div class="epg-title">${escapeHtml(ev.title)}</div>
      <div class="epg-desc-box" style="display:none;"></div>
    </div>
    <div style="display:flex;gap:6px;flex-shrink:0;">
      <button type="button" class="secondary sm" data-epg-prog="${escapeHtml(ch.prog_idx || 0)}" data-epg-evt="${escapeHtml(ev.event_id || 0)}" onclick="showEpgDetail(this)">Details</button>
      <button type="button" class="secondary sm" data-epg-sid="${escapeHtml(sid)}" data-epg-ch="${escapeHtml(ch.name)}" data-epg-title="${escapeHtml(ev.title)}" data-epg-date="${escapeHtml(ev.date)}" data-epg-time="${escapeHtml(ev.time)}" data-epg-dur="${escapeHtml(ev.duration)}" onclick="scheduleFromEpgButton(this)">Aufnehmen</button>
    </div></div>`;
}

async function loadEpg() {
  const grid = document.getElementById('epgGrid');
  if (!grid) return;
  try {
    if (currentChannels.length === 0) {
      const chCache = window.swrCacheGet ? window.swrCacheGet('channels') : null;
      if (chCache && chCache.channels) currentChannels = chCache.channels;
      else {
        const chRes = await fetch('/api/channels');
        if (chRes.ok) currentChannels = (await chRes.json()).channels || [];
      }
    }
    const cachedEpg = window.swrCacheGet ? window.swrCacheGet('epg') : null;
    if (cachedEpg && cachedEpg.epg) { cachedEpgData = cachedEpg.epg; renderEpg(); }
    const res = await fetch('/api/epg');
    const data = await res.json();
    if (window.swrCacheSet) window.swrCacheSet('epg', data);
    cachedEpgData = data.epg || {};
    renderEpg();
  } catch (err) {
    grid.innerHTML = `<p class="empty-msg">EPG konnte nicht geladen werden: ${escapeHtml(err)}</p>`;
  }
}

function renderEpg() {
  const grid = document.getElementById('epgGrid');
  if (!grid) return;
  const q = (document.getElementById('epgSearch')?.value || '').toLowerCase().trim();
  const ordered = [];
  const seenSid = new Set();
  for (const ch of currentChannels) {
    const sid = String(ch.service_id);
    if (!seenSid.has(sid)) { seenSid.add(sid); ordered.push({ sid, ch }); }
  }
  for (const sid of Object.keys(cachedEpgData || {})) {
    if (!seenSid.has(String(sid))) ordered.push({ sid: String(sid), ch: { name: 'SID ' + sid, prog_idx: 0 } });
  }

  const cards = [];
  for (const { sid, ch } of ordered) {
    const upcoming = _upcomingSortedEvents(cachedEpgData[sid] || []);
    const nameMatch = Boolean(q && (ch.name || '').toLowerCase().includes(q));
    const matched = q ? (nameMatch ? upcoming : upcoming.filter(ev => (ev.title || '').toLowerCase().includes(q))) : upcoming;
    if (matched.length === 0 && !(nameMatch && !ch.is_radio)) continue;

    const bodyHtml = matched.length > 0
      ? matched.slice(0, 5).map((ev, idx) => _renderEpgEventRow(ch, sid, ev, idx)).join('')
      : `<div class="epg-event-item"><div class="epg-event-meta"><div class="epg-title" style="color:var(--text-muted);font-weight:500;">Noch kein aktueller EPG vom Transponder geladen</div></div><div style="display:flex;gap:6px;"><button type="button" class="secondary sm" onclick="refreshEpg([${Number(ch.prog_idx) || 0}])">Abrufen</button><a href="/?play_prog=${escapeHtml(ch.prog_idx || 0)}" class="btn-link"><span class="btn-like secondary sm">Live</span></a></div></div>`;
    cards.push(`<div class="epg-card"><div class="epg-card-header"><h4>${escapeHtml(ch.name)}</h4><span class="tag neutral">SID ${escapeHtml(sid)}</span></div>${bodyHtml}</div>`);
  }
  grid.innerHTML = cards.length > 0 ? cards.join('') : '<p class="empty-msg">Keine passenden Sendungen gefunden. Klicke auf "EPG laden".</p>';
  if (typeof epgViewMode !== 'undefined' && epgViewMode === 'timeline' && typeof renderEpgTimeline === 'function') renderEpgTimeline();
}

async function refreshEpg(progIdxsOverride) {
  const btn = document.getElementById('btnRefreshEpg');
  if (btn) { btn.disabled = true; btn.textContent = 'Lade EPG…'; }
  const q = (document.getElementById('epgSearch')?.value || '').trim();
  const payload = Array.isArray(progIdxsOverride) && progIdxsOverride.length
    ? { prog_idxs: progIdxsOverride }
    : (q ? { query: q } : { limit: null });
  showToast(payload.query ? `Suche EPG für „${payload.query}“…` : 'Lade aktuellen EPG vom Dongle…');
  const liveTimer = setInterval(loadEpg, 1800);
  try {
    const res = await fetch('/api/epg/refresh', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    const data = await res.json();
    showToast(data.message, data.success ? 'success' : 'error');
    await loadEpg();
  } catch (err) {
    showToast('EPG-Aktualisierung fehlgeschlagen: ' + err, 'error');
  } finally {
    clearInterval(liveTimer);
    if (btn) { btn.disabled = false; btn.textContent = 'EPG laden'; }
  }
}

window.addEventListener('DOMContentLoaded', () => loadEpg());
