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
  const logBox = document.getElementById('updateLogBox');
  if (box) box.textContent = 'Prüfe Git-Repository…';
  try {
    const res = await fetch('/api/update/check');
    const data = await res.json();
    if (box) box.textContent = data.message || 'Unbekannt';
    if (logBox && data.log) { logBox.textContent = data.log; logBox.classList.remove('is-hidden'); }
  } catch (err) {
    if (box) box.textContent = 'Prüfung fehlgeschlagen: ' + err;
  }
}

async function triggerSelfUpdate() {
  if (!confirm('Server-Update über update.sh starten? Bei laufenden Aufnahmen wird automatisch blockiert.')) return;
  const box = document.getElementById('updateStatusBox');
  const logBox = document.getElementById('updateLogBox');
  try {
    const res = await fetch('/api/update/run', { method: 'POST' });
    const data = await res.json();
    showToast(data.message, data.success ? 'success' : 'error');
    if (data.success) {
      if (box) box.textContent = 'Update läuft im Hintergrund (Tests & Neustart)…';
      for (let i = 0; i < 20; i++) {
        await new Promise(r => setTimeout(r, 2000));
        try {
          const sr = await fetch('/api/update/status');
          const sd = await sr.json();
          if (logBox && sd.log) { logBox.textContent = sd.log; logBox.classList.remove('is-hidden'); }
          if (sd.update && !sd.update.available && sd.update.local) { window.location.reload(); return; }
        } catch (e) { if (box) box.textContent = 'Server startet neu – lade Seite neu…'; }
      }
    }
  } catch (err) { showToast('Update-Fehler: ' + err, 'error'); }
}

window.addEventListener('DOMContentLoaded', () => {
  loadSatipAdminStatus();
  loadHttpsAdminStatus();
});

async function loadHttpsAdminStatus() {
  const el = document.getElementById('httpsStatusSummary');
  if (!el) return;
  try {
    const res = await fetch('/api/https/status');
    const d = await res.json();
    const port = d.https?.port || 8443;
    const active = d.https?.enabled;
    const hosts = (d.dns_names || []).slice(0, 2).join(', ');
    el.textContent = active
      ? `HTTPS Aktiv (Port :${port}) · ${hosts} · CA gültig bis ${d.expires_at || '-'}`
      : `HTTPS bereit (Port :${port}) · Root-CA Fingerprint: ${(d.ca_fingerprint_sha256 || '').slice(0, 23)}…`;
  } catch (err) {
    el.textContent = 'HTTPS Statusfehler: ' + err;
  }
}

async function openHttpsPortal() {
  try {
    const d = await (await fetch('/api/https/status')).json();
    const port = d.https?.port || 8443;
    window.location.href = `https://${window.location.hostname}:${port}${window.location.pathname}`;
  } catch (err) { showToast('HTTPS-Wechsel fehlgeschlagen: ' + err, 'error'); }
}

async function regenerateHttpsCert() {
  try {
    const res = await fetch('/api/https/regenerate', { method: 'POST' });
    const d = await res.json();
    showToast(d.message || 'Zertifikat erneuert', d.success ? 'success' : 'error');
    loadHttpsAdminStatus();
  } catch (err) { showToast('Fehler: ' + err, 'error'); }
}
