/**
 * epg.js – Programmzeitschrift (EPG) & 1-Klick-Timerprogrammierung
 */
let cachedEpgData = {};
let epgDebounceTimer = null;

function debouncedRenderEpg() {
  if (epgDebounceTimer) clearTimeout(epgDebounceTimer);
  epgDebounceTimer = setTimeout(renderEpg, 140);
}

async function loadEpg() {
  const grid = document.getElementById('epgGrid');
  if (!grid) return;
  try {
    if (currentChannels.length === 0) {
      const chRes = await fetch('/api/channels');
      if (chRes.ok) currentChannels = (await chRes.json()).channels || [];
    }
    const res = await fetch('/api/epg');
    const data = await res.json();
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
    const matched = q ? events.filter(ev => (ch.name || '').toLowerCase().includes(q) || (ev.title || '').toLowerCase().includes(q)) : events;
    if (matched.length === 0) continue;

    cards.push(`
      <div class="epg-card">
        <div class="epg-card-header"><h4>${escapeHtml(ch.name)}</h4><span class="tag neutral">SID ${escapeHtml(sid)}</span></div>
        ${matched.slice(0, 5).map((ev, idx) => {
          const dateFmt = parseEpgDateParts(ev.date);
          const endTime = computeEndTime(ev.time, ev.duration);
          const timeRange = endTime ? `${ev.time}–${endTime}` : ev.time;
          return `
            <div class="epg-event-item ${idx === 0 ? 'is-first' : ''}">
              <div class="epg-event-meta">
                <div class="epg-time">${escapeHtml(dateFmt.display)} · ${escapeHtml(timeRange)} (${escapeHtml(ev.duration)})</div>
                <div class="epg-title">${escapeHtml(ev.title)}</div>
                <div class="epg-desc-box" style="display:none;"></div>
              </div>
              <div style="display:flex;gap:6px;flex-shrink:0;">
                <button type="button" class="secondary sm" data-epg-prog="${escapeHtml(ch.prog_idx || 0)}" data-epg-evt="${escapeHtml(ev.event_id || 0)}" onclick="showEpgDetail(this)">Details</button>
                <button type="button" class="secondary sm" data-epg-sid="${escapeHtml(sid)}" data-epg-ch="${escapeHtml(ch.name)}" data-epg-title="${escapeHtml(ev.title)}" data-epg-date="${escapeHtml(ev.date)}" data-epg-time="${escapeHtml(ev.time)}" data-epg-dur="${escapeHtml(ev.duration)}" onclick="scheduleFromEpgButton(this)">Aufnehmen</button>
              </div>
            </div>`;
        }).join('')}
      </div>`);
  }
  grid.innerHTML = cards.length > 0 ? cards.join('') : '<p class="empty-msg">Keine passenden Sendungen gefunden.</p>';
  if (typeof epgViewMode !== 'undefined' && epgViewMode === 'timeline' && typeof renderEpgTimeline === 'function') renderEpgTimeline();
}

async function refreshEpg() {
  const btn = document.getElementById('btnRefreshEpg');
  if (btn) btn.disabled = true;
  showToast('Lade EPG vom Dongle…');
  try {
    const res = await fetch('/api/epg/refresh', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ limit: 30 }),
    });
    const data = await res.json();
    showToast(data.message, data.success ? 'success' : 'error');
    await loadEpg();
  } catch (err) {
    showToast('EPG-Aktualisierung fehlgeschlagen: ' + err, 'error');
  } finally {
    if (btn) btn.disabled = false;
  }
}

window.addEventListener('DOMContentLoaded', () => loadEpg());
