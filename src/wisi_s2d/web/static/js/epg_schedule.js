/**
 * epg_schedule.js – 1-Klick-Timerprogrammierung aus der EPG-Ansicht
 */

function scheduleFromEpgButton(btn) {
  scheduleFromEpg(
    btn.getAttribute('data-epg-sid'),
    btn.getAttribute('data-epg-ch') || '',
    btn.getAttribute('data-epg-title') || '',
    btn.getAttribute('data-epg-date') || '',
    btn.getAttribute('data-epg-time') || '',
    btn.getAttribute('data-epg-dur') || ''
  );
}

async function scheduleFromEpg(sid, chName, title, dateStr, timeStr, durStr) {
  const ch = currentChannels.find(c => String(c.service_id) === String(sid));
  if (!ch || !ch.prog_idx) {
    showToast('Kanal nicht gefunden (Senderliste laden).', 'error');
    return;
  }
  let startTs = parseEpgDateTime(dateStr, timeStr);
  const nowSec = Math.floor(Date.now() / 1000);
  if (!startTs || startTs < nowSec) startTs = nowSec;
  let durationMins = 60;
  if (durStr && durStr.includes(':')) {
    const p = durStr.split(':');
    const parsed = (parseInt(p[0], 10) * 60) + parseInt(p[1], 10);
    if (!isNaN(parsed) && parsed > 0) durationMins = parsed;
  }
  showToast('Programmiere Timer für ' + title + '…');
  try {
    const res = await fetch('/api/timers', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        prog_idx: ch.prog_idx,
        title: title || (chName + ' Sendung'),
        start_time: startTs,
        duration_minutes: durationMins,
      }),
    });
    const data = await res.json();
    showToast(data.message, data.success ? 'success' : 'error');
  } catch (err) {
    showToast('Timer-Fehler: ' + err, 'error');
  }
}
