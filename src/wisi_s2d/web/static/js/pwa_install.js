/**
 * pwa_install.js – Service Worker, PWA-Installation & iOS WebClip / Mini-App
 */
let _deferredInstallPrompt = null;

function isIosDevice() {
  return /iPad|iPhone|iPod/.test(navigator.userAgent) ||
    (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
}

function isStandaloneMode() {
  return window.matchMedia('(display-mode: standalone)').matches || window.navigator.standalone === true;
}

window.addEventListener('beforeinstallprompt', (e) => {
  e.preventDefault();
  _deferredInstallPrompt = e;
  const btn = document.getElementById('btnInstallApp');
  if (btn) btn.style.display = 'inline-flex';
});

window.addEventListener('appinstalled', () => {
  _deferredInstallPrompt = null;
  const btn = document.getElementById('btnInstallApp');
  if (btn) btn.style.display = 'none';
  showToast('WISI OR S2D wurde als App installiert.', 'success');
});

async function promptInstallApp() {
  if (_deferredInstallPrompt) {
    _deferredInstallPrompt.prompt();
    try { await _deferredInstallPrompt.userChoice; } catch (e) {}
    _deferredInstallPrompt = null;
    return;
  }
  if (isIosDevice()) {
    const httpsNote = window.location.protocol !== 'https:'
      ? 'Hinweis: Für PWA/Service-Worker zuerst HTTPS-Profil inkl. Root-CA laden & unter Einstellungen → Info → Zertifikatsvertrauenseinstellungen aktivieren.\n\n'
      : '';
    if (confirm(httpsNote + 'iOS 26 Installation:\n• Safari Teilen → „Zum Home-Bildschirm“, ODER\n• OK klicken → iOS HTTPS + App-Profil (.mobileconfig) laden (binnen 8 Min. unter Einstellungen → Allgemein → VPN & Geräteverwaltung installieren)?')) {
      window.location.href = '/wisi-s2d.mobileconfig?https=1';
    }
    return;
  }
  const isMacSafari = /^((?!chrome|android).)*safari/i.test(navigator.userAgent);
  if (isMacSafari) {
    showToast('macOS Safari: Ablage → „Zum Dock hinzufügen…“ wählen oder /clip nutzen.', 'success');
  } else {
    showToast('Chrome/Edge: Install-Symbol in der Adressleiste klicken oder /clip öffnen.', 'info');
  }
}

window.addEventListener('DOMContentLoaded', () => {
  if ('serviceWorker' in navigator) {
    navigator.serviceWorker.register('/sw.js', { scope: '/' }).catch(() => {});
  }
  const btn = document.getElementById('btnInstallApp');
  if (btn && isStandaloneMode()) btn.style.display = 'none';
});
