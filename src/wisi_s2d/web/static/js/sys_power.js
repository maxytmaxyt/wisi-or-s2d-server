/**
 * sys_power.js – Energie-sparen-Steuerung, RTC-Wakealarm & Wake-on-LAN Status
 */
async function loadPowerStatus() {
  const el = document.getElementById('powerStatusSummary');
  if (!el) return;
  try {
    const res = await fetch('/api/power/status');
    const data = await res.json();
    const p = data.power || {};
    const nextTxt = p.next_wake_str ? `${p.next_wake_str} (${p.next_wake_title || 'Timer'})` : 'kein geplanter Timer';
    el.textContent =
      `Aus-Knopf: ${p.logind_configured ? 'Energie sparen aktiv' : 'noch nicht eingerichtet'} · `
      + `RTC-Wake: ${nextTxt} · `
      + `LAN: ${p.lan_iface || '-'} (${p.mac_address || '-'}, WoL: ${p.wol_mode || '-'})`;
    const wm = document.getElementById('cfgWakeMargin');
    if (wm) wm.value = p.power_wake_margin_sec ?? 120;
    const pr = document.getElementById('cfgProtectRec');
    if (pr) pr.checked = p.power_protect_recording !== false;
    const sl = document.getElementById('cfgSleepAfterTimer');
    if (sl) sl.checked = !!p.power_sleep_after_timer;
  } catch (err) {
    el.textContent = 'Energie-Statusfehler: ' + err;
  }
}

async function savePowerSettings() {
  const payload = {
    power_wake_margin_sec: parseInt(document.getElementById('cfgWakeMargin')?.value || '120', 10) || 120,
    power_protect_recording: !!document.getElementById('cfgProtectRec')?.checked,
    power_sleep_after_timer: !!document.getElementById('cfgSleepAfterTimer')?.checked,
  };
  try {
    const res = await fetch('/api/settings', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    const d = await res.json();
    showToast(d.success ? 'Energie-Einstellungen gespeichert' : (d.message || 'Fehler'), d.success ? 'success' : 'error');
    loadPowerStatus();
  } catch (err) { showToast('Fehler: ' + err, 'error'); }
}

async function installSystemPower() {
  if (!confirm('Systemdateien (/etc/systemd/logind.conf.d/99-wisi-power.conf, Sleep-Hook & WoL) auf dem Server einrichten?')) return;
  try {
    const res = await fetch('/api/power/install-system', { method: 'POST' });
    const d = await res.json();
    showToast(d.message, d.success ? 'success' : 'error');
    loadPowerStatus();
  } catch (err) { showToast('Fehler: ' + err, 'error'); }
}

async function triggerSuspendNow() {
  if (!confirm('Server jetzt in Energie sparen (Suspend-to-RAM) versetzen?\n\nAnstehende Aufnahmen wecken ihn über RTC automatisch auf.')) return;
  try {
    const res = await fetch('/api/power/suspend', { method: 'POST' });
    const d = await res.json();
    showToast(d.message, d.success ? 'success' : 'error');
  } catch (err) { showToast('Suspend-Fehler: ' + err, 'error'); }
}

window.addEventListener('DOMContentLoaded', () => loadPowerStatus());
