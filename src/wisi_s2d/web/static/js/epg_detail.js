/**
 * epg_detail.js – Abruf der erweiterten EPG-Sendungsbeschreibungen (0xF6/0x35+0x36)
 */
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
