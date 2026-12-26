/**
 * timers.js – Geplante Timer-Aufnahmen verwalten & anlegen
 */

async function loadTimers() {
  const div = document.getElementById('timersList');
  if (!div) return;
  try {
    const res = await fetch('/api/timers');
    const data = await res.json();
    if (!data.timers || data.timers.length === 0) {
      div.innerHTML = '<p class="empty-msg">Keine programmierten Timer vorhanden.</p>';
      return;
    }
    const statusMap = {
      recording: ['enc', '● Nimmt auf'],
      completed: ['fta', 'Beendet'],
      failed: ['enc', 'Fehler'],
      expired: ['neutral', 'Abgelaufen'],
    };
    div.innerHTML = data.timers.map(t => {
      const [badgeCls, badgeText] = statusMap[t.status] || ['scheduled', 'Geplant'];
      const repMap = { daily: ' · Täglich', weekly: ' · Wöchentlich' };
      const repLabel = repMap[t.repeat] || '';
      return `
        <div class="item-row">
          <div class="item-info">
            <div class="item-row-title"><span>${escapeHtml(t.title)}</span><span class="tag ${badgeCls}">${badgeText}</span></div>
            <div class="item-row-sub"><span>${escapeHtml(t.channel_name)}</span><span>· Start: ${escapeHtml(t.start_str)}</span><span>· ${escapeHtml(t.duration_minutes)} Min${escapeHtml(repLabel)}</span></div>
          </div>
          <div class="item-row-actions"><button class="danger sm" onclick="deleteTimer('${escapeHtml(t.id)}')">Löschen</button></div>
        </div>`;
    }).join('');
  } catch (err) {
    div.innerHTML = `<p class="empty-msg">Fehler beim Laden: ${escapeHtml(err)}</p>`;
  }
}

async function populateTimerChannels() {
  const sel = document.getElementById('timerChannelSelect');
  if (!sel) return;
  if (currentChannels.length === 0) {
    try {
      const chRes = await fetch('/api/channels');
      if (chRes.ok) currentChannels = (await chRes.json()).channels || [];
    } catch (e) {}
  }
  if (currentChannels.length === 0) {
    sel.innerHTML = '<option value="">Keine Sender geladen (erst Senderliste laden)</option>';
    return;
  }
  const prevVal = sel.value;
  sel.innerHTML = currentChannels.map(c => `<option value="${c.prog_idx}">${escapeHtml(c.name)} (${c.is_radio ? 'Radio' : 'TV'}, ${c.fta ? 'FTA' : 'Pay-TV'})</option>`).join('');
  if (prevVal) sel.value = prevVal;

  const autoSel = document.getElementById('autoTimerChannel');
  if (autoSel && autoSel.options.length <= 1) {
    autoSel.innerHTML = '<option value="all">Alle Sender</option>' + currentChannels.map(c => `<option value="${c.prog_idx}">${escapeHtml(c.name)}</option>`).join('');
  }

  const startInp = document.getElementById('timerStartInput');
  if (startInp && !startInp.value) {
    const d = new Date(Date.now() + 5 * 60 * 1000);
    d.setSeconds(0, 0);
    startInp.value = (new Date(d - d.getTimezoneOffset() * 60000)).toISOString().slice(0, 16);
  }
}

async function createTimer() {
  const progIdx = parseInt(document.getElementById('timerChannelSelect').value, 10);
  const title = document.getElementById('timerTitleInput').value.trim();
  const startVal = document.getElementById('timerStartInput').value;
  const dur = parseInt(document.getElementById('timerDurationInput').value, 10) || 60;
  const repeat = document.getElementById('timerRepeatSelect')?.value || 'once';
  if (isNaN(progIdx)) { showToast('Bitte einen Sender auswählen.', 'error'); return; }
  if (!startVal) { showToast('Bitte eine Startzeit angeben.', 'error'); return; }
  const startTs = new Date(startVal).getTime() / 1000;
  if (isNaN(startTs)) { showToast('Ungültiges Datum', 'error'); return; }

  try {
    const res = await fetch('/api/timers', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ prog_idx: progIdx, title: title || 'Aufnahme', start_time: startTs, duration_minutes: dur, repeat }),
    });
    const data = await res.json();
    showToast(data.message, data.success ? 'success' : 'error');
    if (data.success) { document.getElementById('timerTitleInput').value = ''; loadTimers(); }
    else if (Array.isArray(data.alternatives) && data.alternatives.length > 0) {
      const alt = data.alternatives[0];
      if (confirm(`${data.message}\n\nAusweichtermin programmieren?\n${alt.title} (${alt.channel_name}, ${alt.start_str})`)) {
        const altRes = await fetch('/api/timers', {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ prog_idx: alt.prog_idx, title: alt.title, start_time: alt.start_time, duration_minutes: alt.duration_minutes, repeat }),
        });
        const altData = await altRes.json();
        showToast(altData.message, altData.success ? 'success' : 'error');
        if (altData.success) loadTimers();
      }
    }
  } catch (err) { showToast('Timer-Fehler: ' + err, 'error'); }
}

async function deleteTimer(timerId) {
  if (!confirm('Diesen Timer wirklich löschen?')) return;
  try {
    const res = await fetch('/api/timers/' + encodeURIComponent(timerId), { method: 'DELETE' });
    const data = await res.json();
    showToast(data.message, data.success ? 'success' : 'error');
    loadTimers();
  } catch (err) { showToast('Fehler beim Löschen: ' + err, 'error'); }
}

window.addEventListener('DOMContentLoaded', () => { loadTimers(); populateTimerChannels(); });
