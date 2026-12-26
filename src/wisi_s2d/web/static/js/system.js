/**
 * system.js – Hardware-Details, APIX Opcode-Diagnose, PCAP-Analyse & Live-Logs
 */

async function loadInfo() {
  const div = document.getElementById('infoTable');
  if (!div) return;
  const _render = data => {
    const info = data.info || {};
    const vd = data.virtual_dongle || {};
    const val = v => (v !== undefined && v !== null && v !== '' ? escapeHtml(v) : '-');
    const hw = (info.hw_version_str || info.hw_version);
    const sw = (info.sw_version_str || info.sw_version);
    const ldr = (info.loader_version_str || info.loader_version);
    const vdState = vd.running
      ? `Aktiv (TCP :${vd.tcp_port || 8802} / UDP :${vd.udp_port || 8800})${vd.client_ip ? ' · App: ' + vd.client_ip : ''}`
      : (vd.last_error ? `Fehler: ${vd.last_error}` : 'Deaktiviert');
    const specs = [
      { label: 'Modellname', value: val(info.model_name) },
      { label: 'Tuner-Typ', value: `${val(info.tuner_name || 'DVB-S2')} (${val(info.tuner_type)})` },
      { label: 'Virtueller App-Dongle', value: escapeHtml(vdState) },
      { label: 'SVN-Revision', value: val(info.svn_revision), mono: true },
      { label: 'Hardware-Version', value: val(hw), mono: true },
      { label: 'Software-Version', value: val(sw), mono: true },
      { label: 'Loader-Version', value: val(ldr), mono: true },
      { label: 'Dongle MAC-Adresse', value: val(info.dongle_mac), mono: true },
      { label: 'Dongle IP-Adresse', value: val(info.dongle_ip), mono: true },
      { label: 'Client IP-Adresse', value: val(info.client_ip), mono: true },
      { label: 'CAS-Typ', value: val(info.cas_type), mono: true },
      { label: 'Seriennummer', value: val(info.serial_id), mono: true },
      { label: 'Chip-ID', value: val(info.chip_id), mono: true },
    ];
    div.innerHTML = `<div class="info-grid">${specs.map(s => `<div class="info-tile"><div class="info-tile-label">${escapeHtml(s.label)}</div><div class="info-tile-val ${s.mono ? 'mono' : ''}">${s.value}</div></div>`).join('')}</div>`;
  };
  try {
    const cached = window.swrCacheGet ? window.swrCacheGet('sysinfo') : null;
    if (cached && cached.info) _render(cached);
    const res = await fetch('/api/info');
    const data = await res.json();
    if (window.swrCacheSet) window.swrCacheSet('sysinfo', data);
    _render(data);
  } catch (err) {
    div.innerHTML = `<p class="empty-msg">Fehler beim Laden: ${escapeHtml(err)}</p>`;
  }
}

async function loadServerLogs() {
  const out = document.getElementById('serverLogsOutput');
  if (!out) return;
  try {
    const res = await fetch('/api/logs?limit=120');
    const data = await res.json();
    const lines = data.lines || [];
    out.textContent = lines.length > 0 ? lines.join('\n') : '(Noch keine Log-Einträge)';
    out.scrollTop = out.scrollHeight;
  } catch (err) {
    out.textContent = 'Fehler beim Laden der Logs: ' + err;
  }
}

async function runOpcodeProbe() {
  const op = document.getElementById('probeOpcodeInput').value.trim();
  const out = document.getElementById('probeOutput');
  out.classList.add('visible');
  out.textContent = 'Sende Opcode ' + op + '…';
  try {
    const res = await fetch('/api/probe', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ opcode: op }),
    });
    out.textContent = JSON.stringify(await res.json(), null, 2);
  } catch (err) { out.textContent = 'Fehler: ' + err; }
}

async function runPcapAnalyze() {
  const pathVal = document.getElementById('pcapPathInput').value.trim();
  const out = document.getElementById('pcapOutput');
  if (!pathVal) { showToast('Bitte Pfad zur PCAP-Datei eingeben.', 'error'); return; }
  out.classList.add('visible');
  out.textContent = 'Analysiere PCAP…';
  try {
    const res = await fetch('/api/pcap/analyze', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ path: pathVal }),
    });
    out.textContent = JSON.stringify(await res.json(), null, 2);
  } catch (err) { out.textContent = 'Fehler: ' + err; }
}

function setSystemTab(tab) {
  const valid = ['general', 'power', 'updates', 'notify', 'diag', 'all'];
  const active = valid.includes(tab) ? tab : 'general';
  try { localStorage.setItem('wisi_sys_tab', active); } catch (e) {}
  document.querySelectorAll('.sys-subtab[data-sys-nav]').forEach(btn => {
    btn.classList.toggle('active', btn.dataset.sysNav === active);
  });
  const panels = document.querySelectorAll('.sys-panel[data-sys-tab]');
  panels.forEach(panel => {
    panel.classList.toggle('is-hidden', active !== 'all' && panel.dataset.sysTab !== active);
  });
  if (typeof window.retriggerPanelAnim === 'function') window.retriggerPanelAnim(panels);
}

window.addEventListener('DOMContentLoaded', () => {
  let savedTab = 'general';
  try { savedTab = localStorage.getItem('wisi_sys_tab') || 'general'; } catch (e) {}
  if (document.querySelector('.sys-subnav')) setSystemTab(savedTab);
  loadInfo();
  loadServerLogs();
});
