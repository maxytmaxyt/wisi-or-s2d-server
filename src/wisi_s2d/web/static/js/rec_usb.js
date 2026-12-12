async function loadStoragePanel() {
  const list = document.getElementById('usbDevicesList');
  try {
    const res = await fetch('/api/storage/status');
    const data = await res.json();
    if (data.storage) { window.REC_STATE.storage = data.storage; updateDiskStatusUi(); }
    if (!list) return;
    if (!data.usb_supported) { list.innerHTML = `<div class="empty-msg">${escapeHtml(data.usb_error || 'Nur auf Linux-Server verfügbar.')}</div>`; return; }
    const devs = data.usb_devices || [];
    if (!devs.length) { list.innerHTML = '<div class="empty-msg">Kein USB-Stick erkannt. Stick einstecken und erneut suchen.</div>'; return; }
    list.innerHTML = devs.map(d => {
      const parts = d.partitions && d.partitions.length ? d.partitions : [{ path: d.path, fstype: '', size_gb: d.size_gb, label: '', mountpoint: '', fat32_warning: false }];
      const pHtml = parts.map(p => `<div class="usb-part-row">
        <div><span class="mono">${escapeHtml(p.path)}</span> · ${p.size_gb} GB · <strong>${escapeHtml(p.fstype || 'unformatiert')}</strong> ${p.mountpoint ? `<span class="tag fta">${escapeHtml(p.mountpoint)}</span>` : ''} ${p.fat32_warning ? '<span class="tag radio">FAT32 (max 4 GB/Datei!)</span>' : ''}</div>
        <div class="sys-btn-row">
          ${p.fstype ? `<button type="button" class="primary sm" data-usb-dev="${escapeHtml(p.path)}" data-usb-fmt="0" data-usb-gb="${p.size_gb}" data-usb-model="${escapeHtml(d.model)}">Als Aufnahme-Stick einhängen</button>` : ''}
          <button type="button" class="danger sm" data-usb-dev="${escapeHtml(p.path)}" data-usb-fmt="1" data-usb-gb="${p.size_gb}" data-usb-model="${escapeHtml(d.model)}">Als ext4 formatieren &amp; aktivieren</button>
        </div>
      </div>`).join('');
      return `<div class="usb-device-card"><div class="storage-card-head"><strong>${escapeHtml(d.model)} (${d.size_gb} GB)</strong><span class="tag neutral mono">${escapeHtml(d.path)}</span></div>${pHtml}</div>`;
    }).join('');
  } catch (e) { if (list) list.innerHTML = `<div class="empty-msg">Fehler: ${escapeHtml(e)}</div>`; }
}

async function setStorageTarget(target) {
  const res = await fetch('/api/storage/target', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ target }) });
  const data = await res.json();
  showToast(data.message || 'Ziel gespeichert', data.success ? 'success' : 'error');
  if (data.storage) { window.REC_STATE.storage = data.storage; updateDiskStatusUi(); renderStorageDropzones(); }
}

async function prepareUsbStick(devPath, formatExt4, sizeGb, model) {
  if (formatExt4 && !confirm(`ACHTUNG: Alle Daten auf ${devPath} (${model}, ${sizeGb} GB) werden gelöscht und als ext4 für >4 GB Aufnahmen formatiert. Fortfahren?`)) return;
  showToast(formatExt4 ? 'Formatiere USB-Stick als ext4…' : 'Richte USB-Stick ein…');
  const label = document.getElementById('usbLabelInput')?.value.trim() || 'WISI_REC';
  const res = await fetch('/api/storage/usb/prepare', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ device: devPath, format_ext4: !!formatExt4, confirm_format: !!formatExt4, label, set_active: true, persist_fstab: true }),
  });
  const data = await res.json();
  showToast(data.message || (data.success ? 'USB-Stick bereit' : 'Fehler'), data.success ? 'success' : 'error');
  loadStoragePanel();
  loadRecordings(false);
}

document.addEventListener('click', ev => {
  const btn = ev.target.closest('#usbDevicesList button[data-usb-dev]');
  if (!btn) return;
  prepareUsbStick(btn.dataset.usbDev, btn.dataset.usbFmt === '1', btn.dataset.usbGb, btn.dataset.usbModel);
});
