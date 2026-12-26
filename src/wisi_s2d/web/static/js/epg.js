/**
 * epg.js – Programmzeitschrift (EPG), chronologische Sortierung & Timerprogrammierung
 */
let cachedEpgData = {};
let epgDebounceTimer = null;

function debouncedRenderEpg() {
  if (epgDebounceTimer) clearTimeout(epgDebounceTimer);
  epgDebounceTimer = setTimeout(renderEpg, 130);
}

function _upcomingSortedEvents(rawEvents) {
  return typeof filterEpgEventsByMode === 'function' ? filterEpgEventsByMode(rawEvents) : (rawEvents || []).map(ev => ({ ev, start: 0, isLive: false }));
}

function _renderEpgEventRow(ch, sid, item, idx) {
  const { ev, isLive } = item;
  const dateFmt = parseEpgDateParts(ev.date);
  const endTime = computeEndTime(ev.time, ev.duration);
  const timeRange = endTime ? `${ev.time}–${endTime}` : ev.time;
  const liveTag = isLive ? '<span class="tag fta">LIVE</span>' : '';
  return `<div class="epg-event-item ${isLive || idx === 0 ? 'is-first' : ''}">
    <div class="epg-event-meta">
      <div class="epg-time">${liveTag}<span>${escapeHtml(dateFmt.display)} · ${escapeHtml(timeRange)} (${escapeHtml(ev.duration)})</span></div>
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
      const chCache = window.swrCacheGet?.('channels');
      if (chCache?.channels) currentChannels = chCache.channels;
      else {
        const chRes = await fetch('/api/channels');
        if (chRes.ok) currentChannels = (await chRes.json()).channels || [];
      }
    }
    const cachedEpg = window.swrCacheGet?.('epg');
    if (cachedEpg?.epg) { cachedEpgData = cachedEpg.epg; renderEpg(); }
    const res = await fetch('/api/epg');
    const data = await res.json();
    window.swrCacheSet?.('epg', data);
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
  const favOnly = typeof epgQuickFilter !== 'undefined' && epgQuickFilter === 'fav';
  const ordered = [], seenSid = new Set();
  for (const ch of currentChannels) {
    if (favOnly && !ch.is_favorite) continue;
    const sid = String(ch.service_id);
    if (!seenSid.has(sid)) { seenSid.add(sid); ordered.push({ sid, ch }); }
  }
  if (!favOnly) {
    for (const sid of Object.keys(cachedEpgData || {})) {
      if (!seenSid.has(String(sid))) ordered.push({ sid: String(sid), ch: { name: 'SID ' + sid, prog_idx: 0 } });
    }
  }
  const cards = [];
  for (const { sid, ch } of ordered) {
    const upcoming = _upcomingSortedEvents(cachedEpgData[sid] || []);
    const nameMatch = Boolean(q && (ch.name || '').toLowerCase().includes(q));
    const matched = q ? (nameMatch ? upcoming : upcoming.filter(x => (x.ev.title || '').toLowerCase().includes(q))) : upcoming;
    if (matched.length === 0 && !(nameMatch && !ch.is_radio)) continue;
    const lcnPill = ch.lcn ? `<span class="tag neutral mono">#${escapeHtml(ch.lcn)}</span>` : '';
    const liveLink = ch.prog_idx ? `<a href="/?play_prog=${escapeHtml(ch.prog_idx)}" class="btn-link"><span class="btn-like secondary sm">▶ Live</span></a>` : `<span class="tag neutral">SID ${escapeHtml(sid)}</span>`;
    const bodyHtml = matched.length > 0
      ? matched.slice(0, 5).map((it, idx) => _renderEpgEventRow(ch, sid, it, idx)).join('')
      : `<div class="epg-event-item"><div class="epg-event-meta"><div class="epg-title" style="color:var(--text-muted);font-weight:500;">Noch kein EPG im Puffer geladen</div></div><button type="button" class="secondary sm" onclick="refreshEpg([${Number(ch.prog_idx) || 0}])">Abrufen</button></div>`;
    cards.push(`<div class="epg-card"><div class="epg-card-header"><div class="epg-card-title">${lcnPill}<h4>${escapeHtml(ch.name)}</h4></div>${liveLink}</div>${bodyHtml}</div>`);
  }
  _setTextCached('epgVisibleMeta', `${cards.length} Sender`);
  grid.innerHTML = cards.length > 0 ? cards.join('') : '<p class="empty-msg">Keine passenden Sendungen gefunden. Klicke oben auf „EPG laden“ oder wechsle den Filter.</p>';
  if (typeof epgViewMode !== 'undefined' && epgViewMode === 'timeline' && typeof renderEpgTimeline === 'function') renderEpgTimeline();
}

async function refreshEpg(progIdxsOverride) {
  const btn = document.getElementById('btnRefreshEpg');
  if (btn) { btn.disabled = true; btn.textContent = 'Lade EPG…'; }
  const q = (document.getElementById('epgSearch')?.value || '').trim();
  const payload = Array.isArray(progIdxsOverride) && progIdxsOverride.length ? { prog_idxs: progIdxsOverride } : (q ? { query: q } : { limit: null });
  showToast(payload.query ? `Suche EPG für „${payload.query}“…` : 'Lade aktuellen EPG vom Dongle…');
  const liveTimer = setInterval(loadEpg, 1800);
  try {
    const res = await fetch('/api/epg/refresh', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) });
    const data = await res.json();
    showToast(data.message, data.success ? 'success' : 'error');
    await loadEpg();
  } catch (err) { showToast('EPG-Aktualisierung fehlgeschlagen: ' + err, 'error'); }
  finally { clearInterval(liveTimer); if (btn) { btn.disabled = false; btn.textContent = 'EPG laden'; } }
}

window.addEventListener('DOMContentLoaded', () => loadEpg());
