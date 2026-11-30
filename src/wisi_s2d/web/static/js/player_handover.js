/**
 * player_handover.js – Offline-QR-Übergabe auf /clip/{prog_idx} für iPhone/iPad
 */
function openQrHandover() {
  const box = document.getElementById('qrHandoverBox');
  if (!box) return;
  if (box.style.display !== 'none') {
    box.style.display = 'none';
    return;
  }
  const idx = activeProgIdx && activeProgIdx > 0 ? String(activeProgIdx) : '';
  const targetUrl = idx
    ? `${window.location.origin}/clip/${encodeURIComponent(idx)}`
    : `${window.location.origin}/clip`;
  const qrImgSrc = `/api/qr?url=${encodeURIComponent(targetUrl)}`;
  box.innerHTML = `
    <div style="font-size:0.82rem;font-weight:600;margin-bottom:8px;">Sender direkt auf dem Handy öffnen (App Clip)</div>
    <img src="${qrImgSrc}" alt="QR Code für ${escapeHtml(targetUrl)}" width="180" height="180" style="border-radius:8px;background:#fff;padding:4px;">
    <div style="font-size:0.75rem;color:var(--text-muted);margin-top:6px;word-break:break-all;">
      <a href="${escapeHtml(targetUrl)}" target="_blank">${escapeHtml(targetUrl)}</a>
    </div>`;
  box.style.display = 'block';
}
