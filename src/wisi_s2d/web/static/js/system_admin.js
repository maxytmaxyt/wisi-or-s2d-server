/**
 * system_admin.js – Proxy-Steuerung, SAT>IP-Status & Web-Self-Update
 */
async function loadSatipAdminStatus() {
  const el = document.getElementById('satipStatusSummary');
  if (!el) return;
  try {
    const res = await fetch('/api/satip/status');
    const data = await res.json();
    const s = data.satip || {};
    el.textContent = s.running
      ? `SAT>IP Aktiv · RTSP :${s.rtsp_port} · SSDP ${s.ssdp_active ? 'an' : 'aus'} · Clients: ${s.active_sessions} · RTP-Pakete: ${s.rtp_packets}`
      : `SAT>IP Inaktiv (${s.last_error || 'deaktiviert'})`;
  } catch (err) {
    el.textContent = 'SAT>IP Statusfehler: ' + err;
  }
}

async function toggleProxy(enable) {
  try {
    const res = await fetch('/api/proxy/toggle', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ enabled: !!enable }),
    });
    const data = await res.json();
    showToast(data.message, data.success ? 'success' : 'error');
    if (typeof loadInfo === 'function') loadInfo();
  } catch (err) { showToast('Proxy-Fehler: ' + err, 'error'); }
}

async function disconnectProxyClient() {
  try {
    const res = await fetch('/api/proxy/disconnect-client', { method: 'POST' });
    const data = await res.json();
    showToast(data.message, data.success ? 'success' : 'error');
    if (typeof loadInfo === 'function') loadInfo();
  } catch (err) { showToast('Fehler: ' + err, 'error'); }
}

async function checkForUpdates() {
  const box = document.getElementById('updateStatusBox');
  if (box) box.textContent = 'Prüfe Git-Repository…';
  try {
    const res = await fetch('/api/update/check');
    const data = await res.json();
    if (box) box.textContent = data.message || 'Unbekannt';
  } catch (err) {
    if (box) box.textContent = 'Prüfung fehlgeschlagen: ' + err;
  }
}

async function triggerSelfUpdate() {
  if (!confirm('Server-Update über update.sh starten? Bei laufenden Aufnahmen wird automatisch blockiert.')) return;
  try {
    const res = await fetch('/api/update/run', { method: 'POST' });
    const data = await res.json();
    showToast(data.message, data.success ? 'success' : 'error');
  } catch (err) { showToast('Update-Fehler: ' + err, 'error'); }
}

window.addEventListener('DOMContentLoaded', () => {
  loadSatipAdminStatus();
});
