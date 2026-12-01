/**
 * auto_timers.js – Auto-Timer-Regeln und Post-Processing-/Quota-Einstellungen
 */
async function loadAutoTimers() {
  const div = document.getElementById('autoTimersList');
  if (!div) return;
  try {
    const res = await fetch('/api/auto-timers');
    const data = await res.json();
    const rules = data.rules || [];
    if (rules.length === 0) { div.innerHTML = '<p class="empty-msg">Keine Auto-Timer-Regeln aktiv.</p>'; return; }
    div.innerHTML = rules.map(r => `
      <div class="item-row">
        <div>
          <div class="item-row-title"><span>${escapeHtml(r.query)}</span><span class="tag neutral">${r.prog_idx === null ? 'Alle' : 'CH ' + escapeHtml(r.prog_idx)}</span></div>
          <div class="item-row-sub">Vorlauf ${r.pad_before_min}m · Nachlauf ${r.pad_after_min}m</div>
        </div>
        <button class="danger sm" onclick="deleteAutoTimerRule('${escapeHtml(r.id)}')">Entfernen</button>
      </div>`).join('');
  } catch (err) { div.innerHTML = `<p class="empty-msg">${escapeHtml(err)}</p>`; }
}

async function createAutoTimerRule() {
  const query = document.getElementById('autoTimerQuery')?.value.trim();
  const progVal = document.getElementById('autoTimerChannel')?.value || 'all';
  const before = parseInt(document.getElementById('autoPadBefore')?.value || '3', 10);
  const after = parseInt(document.getElementById('autoPadAfter')?.value || '5', 10);
  if (!query) { showToast('Bitte Suchbegriff eingeben.', 'error'); return; }
  const res = await fetch('/api/auto-timers', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ query, prog_idx: progVal === 'all' ? null : parseInt(progVal, 10), pad_before_min: before, pad_after_min: after }),
  });
  const data = await res.json();
  showToast(`${data.message} (${(data.created_timers || []).length} Timer geplant)`, data.success ? 'success' : 'error');
  if (data.success) { document.getElementById('autoTimerQuery').value = ''; loadAutoTimers(); loadTimers(); }
}

async function deleteAutoTimerRule(ruleId) {
  const res = await fetch('/api/auto-timers/' + encodeURIComponent(ruleId), { method: 'DELETE' });
  const data = await res.json();
  showToast(data.message, data.success ? 'success' : 'error');
  loadAutoTimers();
}

async function scanAutoTimersNow() {
  const res = await fetch('/api/auto-timers/scan', { method: 'POST' });
  const data = await res.json();
  showToast(`EPG-Abgleich: ${data.created_count || 0} neue Timer geplant`, 'success');
  loadTimers();
}

async function loadServerSettings() {
  try {
    const res = await fetch('/api/settings');
    const data = await res.json();
    const s = data.settings || {};
    const setChk = (id, v) => { const el = document.getElementById(id); if (el) el.checked = !!v; };
    setChk('cfgWriteNfo', s.write_nfo);
    setChk('cfgWriteThumb', s.write_thumbnail);
    setChk('cfgAutoMp4', s.auto_remux_mp4);
    setChk('cfgQuotaCleanup', s.quota_auto_cleanup);
    const gb = document.getElementById('cfgMinFreeGb'); if (gb) gb.value = s.min_free_gb ?? 1.0;
    const nas = document.getElementById('cfgNasDir'); if (nas) nas.value = s.nas_export_dir || '';
    setChk('cfgNasAuto', s.nas_auto_export);
  } catch (e) {}
}

async function saveServerSettings() {
  const payload = {
    write_nfo: !!document.getElementById('cfgWriteNfo')?.checked,
    write_thumbnail: !!document.getElementById('cfgWriteThumb')?.checked,
    auto_remux_mp4: !!document.getElementById('cfgAutoMp4')?.checked,
    quota_auto_cleanup: !!document.getElementById('cfgQuotaCleanup')?.checked,
    min_free_gb: parseFloat(document.getElementById('cfgMinFreeGb')?.value || '1.0'),
    nas_export_dir: document.getElementById('cfgNasDir')?.value.trim() || '',
    nas_auto_export: !!document.getElementById('cfgNasAuto')?.checked,
  };
  const pw = document.getElementById('cfgUiPassword')?.value || '';
  if (pw) payload.new_password = pw;
  const res = await fetch('/api/settings', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) });
  const data = await res.json();
  showToast(data.success ? 'Einstellungen gespeichert' : (data.message || 'Fehler'), data.success ? 'success' : 'error');
  if (pw && document.getElementById('cfgUiPassword')) document.getElementById('cfgUiPassword').value = '';
}

async function disableUiAuth() {
  const res = await fetch('/api/settings', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ new_password: '', disable_auth: true }) });
  const data = await res.json();
  showToast(data.success ? 'Passwortschutz deaktiviert' : 'Fehler', data.success ? 'success' : 'error');
}

window.addEventListener('DOMContentLoaded', () => {
  loadAutoTimers();
  loadServerSettings();
  const sel = document.getElementById('autoTimerChannel');
  if (sel && currentChannels.length > 0) {
    sel.innerHTML = '<option value="all">Alle Sender</option>' + currentChannels.map(c => `<option value="${c.prog_idx}">${escapeHtml(c.name)}</option>`).join('');
  }
});
