/**
 * connection.js – Dongle Verbinden, Trennen & Netzwerkerkennung
 */

async function connectOrDisconnectDongle() {
  if (wasConnected) await disconnectDongle();
  else await connectDongle();
}

async function connectDongle() {
  const ip = (document.getElementById('dongleIpInput')?.value || '').trim();
  showToast('Verbinde mit ' + (ip || 'Dongle') + ' …');
  try {
    const res = await fetch('/api/connect', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ ip }),
    });
    const data = await res.json();
    showToast(data.message, data.success ? 'success' : 'error');
    if (typeof loadChannels === 'function') await loadChannels();
    await pollStatus();
  } catch (err) { showToast('Verbindungsfehler: ' + err, 'error'); }
}

async function disconnectDongle() {
  try {
    const res = await fetch('/api/disconnect', { method: 'POST' });
    const data = await res.json();
    showToast(data.message);
    await pollStatus();
  } catch (err) { showToast('Fehler beim Trennen: ' + err, 'error'); }
}

async function discoverDongle() {
  showToast('Suche WISI Dongle im Netzwerk …');
  try {
    const res = await fetch('/api/discover', { method: 'POST' });
    const data = await res.json();
    if (data.devices && data.devices.length > 0) {
      const foundIp = data.devices[0].ip;
      const inp = document.getElementById('dongleIpInput');
      if (inp) inp.value = foundIp;
      showToast('Dongle gefunden: ' + foundIp, 'success');
    } else {
      showToast('Kein Dongle gefunden – prüfe Verbindung.', 'error');
    }
  } catch (err) { showToast('Fehler bei der Gerätesuche: ' + err, 'error'); }
}

window.addEventListener('DOMContentLoaded', () => {
  const cached = window.swrCacheGet?.('status');
  const inp = document.getElementById('dongleIpInput');
  if (cached?.ip && inp) inp.value = cached.ip;
});
