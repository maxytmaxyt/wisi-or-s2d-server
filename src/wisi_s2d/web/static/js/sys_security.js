/**
 * sys_security.js – Fernzugriff-Schutz, API-Token & MyFRITZ!-HTTPS-Zertifikat
 */
async function loadSecurityCard() {
  const badge = document.getElementById('secAuthBadge');
  const tokInput = document.getElementById('sysApiToken');
  const hostInput = document.getElementById('sysExternalHost');
  if (!badge && !tokInput && !hostInput) return;
  try {
    const [setRes, httpsRes] = await Promise.all([
      fetch('/api/settings'),
      fetch('/api/https/status'),
    ]);
    const setData = await setRes.json();
    const s = setData.settings || {};
    const authOn = !!s.auth_enabled;
    window._wisiApiToken = s.api_token || '';
    if (badge) {
      badge.textContent = authOn ? 'Geschützt' : 'Offen (Kein Passwort)';
      badge.className = `tag ${authOn ? 'ok' : 'warn'} mono`;
    }
    if (tokInput) tokInput.value = s.api_token || '';
    const httpsData = await httpsRes.json();
    if (hostInput) hostInput.value = s.external_host || httpsData.external_host || '';
    if (typeof updateIptvUrls === 'function') updateIptvUrls();
  } catch (_) {
    if (badge) badge.textContent = 'Statusfehler';
  }
}

async function saveSysPassword() {
  const input = document.getElementById('sysUiPassword');
  const pw = (input?.value || '').trim();
  if (!pw) { showToast('Bitte ein Passwort eingeben', 'error'); return; }
  if (pw.length < 6) { showToast('Mindestens 6 Zeichen empfohlen', 'error'); return; }
  try {
    const res = await fetch('/api/settings', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ new_password: pw }),
    });
    const d = await res.json();
    showToast(d.success ? 'Passwort & API-Token gespeichert' : (d.message || 'Fehler'), d.success ? 'success' : 'error');
    if (d.success && input) input.value = '';
    await loadSecurityCard();
  } catch (err) {
    showToast('Fehler beim Speichern: ' + err, 'error');
  }
}

async function disableSysPassword() {
  if (!confirm('Passwortschutz wirklich deaktivieren? Bei aktiver Portfreigabe wäre der Server ungeschützt!')) return;
  try {
    const res = await fetch('/api/settings', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ new_password: '', disable_auth: true }),
    });
    const d = await res.json();
    showToast(d.success ? 'Passwortschutz deaktiviert' : (d.message || 'Fehler'), d.success ? 'success' : 'error');
    await loadSecurityCard();
  } catch (err) {
    showToast('Fehler: ' + err, 'error');
  }
}

async function saveExternalHttpsHost() {
  const input = document.getElementById('sysExternalHost');
  const extHost = (input?.value || '').trim();
  try {
    const res = await fetch('/api/https/regenerate', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ external_host: extHost }),
    });
    const d = await res.json();
    showToast(d.message || 'Zertifikat aktualisiert', d.success ? 'success' : 'error');
    if (typeof loadHttpsAdminStatus === 'function') loadHttpsAdminStatus();
    await loadSecurityCard();
  } catch (err) {
    showToast('HTTPS-Fehler: ' + err, 'error');
  }
}

window.addEventListener('DOMContentLoaded', () => {
  loadSecurityCard();
});
