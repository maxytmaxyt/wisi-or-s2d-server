/**
 * sys_iptv.js – Interaktiver M3U-, XMLTV-, Xtream- & HDHomeRun-Builder im System-Tab
 */
function buildIptvM3uQuery() {
  const params = new URLSearchParams();
  if (document.getElementById('iptvOnlyFta')?.checked) params.set('fta', '1');
  if (document.getElementById('iptvOnlyFav')?.checked) params.set('fav', '1');
  if (document.getElementById('iptvOnlyTv')?.checked) params.set('type', 'tv');
  if (document.getElementById('iptvOnlyHd')?.checked) params.set('hd', '1');
  const mode = document.getElementById('iptvStreamMode')?.value || 'raw';
  if (mode && mode !== 'raw') params.set('mode', mode);
  return { params, mode };
}

function updateIptvUrls() {
  const m3uInput = document.getElementById('iptvM3uUrl');
  const epgInput = document.getElementById('iptvEpgUrl');
  const xtreamInput = document.getElementById('iptvXtreamHost');
  const dlLink = document.getElementById('iptvM3uDownload');
  if (!m3uInput && !epgInput && !xtreamInput) return;

  const origin = location.origin;
  const apiTok = window._wisiApiToken || '';
  const { params, mode } = buildIptvM3uQuery();
  if (apiTok) params.set('token', apiTok);
  const ext = mode === 'hls' ? 'm3u8' : 'm3u';
  const qs = params.toString();
  const rel = `/playlist.${ext}${qs ? '?' + qs : ''}`;
  const full = origin + rel;
  const epgQs = apiTok ? `?token=${encodeURIComponent(apiTok)}` : '';

  if (m3uInput) m3uInput.value = full;
  if (epgInput) epgInput.value = `${origin}/xmltv.xml${epgQs}`;
  if (xtreamInput) xtreamInput.value = origin;
  if (dlLink) {
    const dlParams = new URLSearchParams(params);
    dlParams.set('download', '1');
    dlLink.href = `/playlist.${ext}?${dlParams.toString()}`;
    dlLink.setAttribute('download', `wisi_channels.${ext}`);
  }

  const qrBox = document.getElementById('iptvQrBox');
  const qrImg = document.getElementById('iptvQrImg');
  if (qrBox && qrImg && !qrBox.classList.contains('is-hidden')) {
    qrImg.src = `/api/qr?url=${encodeURIComponent(full)}`;
  }
}

function copyIptvField(id, label) {
  const el = document.getElementById(id);
  if (!el || !el.value) return;
  if (typeof window.copyText === 'function') window.copyText(el.value, label || 'Kopiert');
}

function copyIptvEpgGz() {
  if (typeof window.copyIptvUrl === 'function') {
    const apiTok = window._wisiApiToken || '';
    const qs = apiTok ? `?token=${encodeURIComponent(apiTok)}` : '';
    window.copyIptvUrl(`/xmltv.xml.gz${qs}`, 'Gzip-EPG-URL kopiert');
  }
}

function toggleIptvQr() {
  const qrBox = document.getElementById('iptvQrBox');
  const qrImg = document.getElementById('iptvQrImg');
  const m3uInput = document.getElementById('iptvM3uUrl');
  if (!qrBox || !qrImg || !m3uInput) return;
  const willShow = qrBox.classList.contains('is-hidden');
  qrBox.classList.toggle('is-hidden', !willShow);
  if (willShow) qrImg.src = `/api/qr?url=${encodeURIComponent(m3uInput.value)}`;
}

document.addEventListener('DOMContentLoaded', () => {
  updateIptvUrls();
});
