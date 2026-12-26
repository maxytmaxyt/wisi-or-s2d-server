/**
 * player_handover.js – Offline-QR-Übergabe auf /clip/{prog_idx} für iPhone/iPad
 */
function openQrHandover() {
  const box = document.getElementById('qrHandoverBox');
  if (!box) return;
  if (box.style.display === 'block') {
    box.style.display = 'none';
    return;
  }
  const idx = activeProgIdx && activeProgIdx > 0 ? String(activeProgIdx) : '';
  const targetUrl = idx
    ? `${window.location.origin}/clip/${encodeURIComponent(idx)}`
    : `${window.location.origin}/clip`;
  const qrImgSrc = `/api/qr?url=${encodeURIComponent(targetUrl)}`;
  box.innerHTML = `
    <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;">
      <strong style="font-size:0.83rem;">Sender direkt auf dem Handy öffnen (App Clip)</strong>
      <button type="button" class="secondary sm" onclick="document.getElementById('qrHandoverBox').style.display='none'">Schließen</button>
    </div>
    <img src="${qrImgSrc}" alt="QR Code für ${escapeHtml(targetUrl)}" width="176" height="176" style="border-radius:10px;background:#fff;padding:6px;">
    <div style="font-size:0.75rem;color:var(--text-muted);margin-top:8px;word-break:break-all;">
      <a href="${escapeHtml(targetUrl)}" target="_blank" style="color:var(--primary);">${escapeHtml(targetUrl)}</a>
    </div>`;
  box.style.display = 'block';
}
