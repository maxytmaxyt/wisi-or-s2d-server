"""
pwa.py – Safari/iOS Web-App-Installation, Service Worker, WebClip (.mobileconfig)
         & Instant Mini-Player (App-Clip-Modus)
=================================================================================
Erzeugt:
  - Standardkonforme RGBA-PNG-App-Icons (180x180, 192x192, 512x512) per stdlib zlib
  - Service Worker (/sw.js) für vollständige PWA-Installation (Chrome/Edge/Android/Safari)
  - Apple .mobileconfig WebClip-Profil (/wisi-s2d.mobileconfig) für iOS Vollbild-Installation
  - Apple App-Site-Association (/.well-known/apple-app-site-association)
  - Eigenständiger Instant-Mini-Player (/clip & /clip/{prog_idx}) mit Safari-HLS
"""
from __future__ import annotations

import base64
from functools import lru_cache
import html
import json
import os
import struct
import uuid
import zlib

_UUID_PROFILE = str(uuid.uuid5(uuid.NAMESPACE_DNS, "wisi-or-s2d-webclip-profile"))
_UUID_CLIP = str(uuid.uuid5(uuid.NAMESPACE_DNS, "wisi-or-s2d-webclip-payload"))
_UUID_MINI_PROFILE = str(uuid.uuid5(uuid.NAMESPACE_DNS, "wisi-or-s2d-miniclip-profile"))
_UUID_MINI_CLIP = str(uuid.uuid5(uuid.NAMESPACE_DNS, "wisi-or-s2d-miniclip-payload"))
_UUID_ROOT_CA = str(uuid.uuid5(uuid.NAMESPACE_DNS, "wisi-or-s2d-local-root-ca"))


def _png_chunk(tag: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(tag + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)


@lru_cache(maxsize=8)
def render_png_icon(size: int = 192) -> bytes:
    """Erzeugt ein crisp PNG-App-Icon (RGBA) ohne externe Bildbibliothek."""
    s = max(64, min(512, int(size)))
    bg = bytes((17, 24, 39, 255))       # #111827
    card = bytes((30, 41, 59, 255))     # #1e293b
    blue = bytes((59, 130, 246, 255))   # #3b82f6
    green = bytes((34, 197, 94, 255))   # #22c55e

    rows: list[bytes] = []
    m_x0, m_x1 = int(s * 0.14), int(s * 0.86)
    m_y0, m_y1 = int(s * 0.24), int(s * 0.78)
    border = max(2, s // 26)
    cx, cy = int(s * 0.42), int(s * 0.60)
    r_dot2 = max(3, int(s * 0.055)) ** 2
    r_a1_min, r_a1_max = int(s * 0.14) ** 2, int(s * 0.20) ** 2
    r_a2_min, r_a2_max = int(s * 0.27) ** 2, int(s * 0.33) ** 2

    for y in range(s):
        row = bytearray([0])  # PNG filter type 0
        for x in range(s):
            px = bg
            if m_x0 <= x <= m_x1 and m_y0 <= y <= m_y1:
                on_border = (
                    x < m_x0 + border
                    or x > m_x1 - border
                    or y < m_y0 + border
                    or y > m_y1 - border
                )
                px = blue if on_border else card
                dx = x - cx
                dy = cy - y
                dist2 = dx * dx + dy * dy
                if dist2 <= r_dot2:
                    px = green
                elif dx >= 0 and dy >= 0 and (r_a1_min <= dist2 <= r_a1_max or r_a2_min <= dist2 <= r_a2_max):
                    px = green
            elif int(s * 0.32) <= x <= int(s * 0.68) and int(s * 0.83) <= y <= int(s * 0.87):
                px = blue
            row.extend(px)
        rows.append(bytes(row))

    ihdr = struct.pack(">IIBBBBB", s, s, 8, 6, 0, 0, 0)
    raw = zlib.compress(b"".join(rows), level=6)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", raw)
        + _png_chunk(b"IEND", b"")
    )


def render_manifest_json(start_url: str = "/", short_name: str = "WISI S2D", name: str = "WISI OR S2D Control Center") -> str:
    payload = {
        "id": start_url,
        "name": name,
        "short_name": short_name,
        "description": "DVB-S2 Live-TV, Safari HLS, EPG & Aufnahmen für WISI OR S2D",
        "start_url": start_url,
        "scope": "/",
        "display": "standalone",
        "display_override": ["standalone", "minimal-ui"],
        "background_color": "#0a0e17",
        "theme_color": "#111827",
        "orientation": "any",
        "icons": [
            {"src": "/icon-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any maskable"},
            {"src": "/icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any maskable"},
            {"src": "/static/icon.svg", "sizes": "any", "type": "image/svg+xml"},
        ],
        "shortcuts": [
            {"name": "Live TV", "short_name": "TV", "url": "/"},
            {"name": "Mini-Player (App Clip)", "short_name": "Clip", "url": "/clip"},
            {"name": "EPG", "short_name": "EPG", "url": "/epg"},
            {"name": "Aufnahmen", "short_name": "Rec", "url": "/recordings"},
        ],
    }
    return json.dumps(payload, indent=2, ensure_ascii=False) + "\n"


def render_service_worker_js() -> str:
    return """const CACHE_NAME = 'wisi-s2d-shell-v2';
const SHELL_URLS = ['/', '/epg', '/tuner', '/recordings', '/system', '/clip', '/static/icon.svg'];

self.addEventListener('install', (event) => {
  self.skipWaiting();
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) => cache.addAll(SHELL_URLS)).catch(() => {})
  );
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(keys.filter((k) => k !== CACHE_NAME).map((k) => caches.delete(k)))
    ).then(() => self.clients.claim())
  );
});

self.addEventListener('fetch', (event) => {
  const url = new URL(event.request.url);
  if (event.request.method !== 'GET') return;
  if (
    url.pathname.startsWith('/api/') ||
    url.pathname.startsWith('/satip/') ||
    url.pathname.startsWith('/live/') ||
    url.pathname.startsWith('/movie/') ||
    url.pathname === '/playlist.m3u' ||
    url.pathname === '/playlist.m3u8' ||
    url.pathname === '/xmltv.xml' ||
    url.pathname === '/xmltv.xml.gz' ||
    url.pathname === '/epg.xml' ||
    url.pathname === '/player_api.php' ||
    url.pathname === '/get.php' ||
    url.pathname === '/xmltv.php' ||
    url.pathname === '/discover.json' ||
    url.pathname.startsWith('/lineup') ||
    url.pathname === '/metrics'
  ) {
    return;
  }
  event.respondWith(
    fetch(event.request)
      .then((res) => {
        if (res && res.ok && url.pathname.startsWith('/static/')) {
          const clone = res.clone();
          caches.open(CACHE_NAME).then((c) => c.put(event.request, clone)).catch(() => {});
        }
        return res;
      })
      .catch(() => caches.match(event.request))
  );
});
"""


def render_mobileconfig(
    base_url: str,
    target_path: str = "/",
    label: str = "WISI OR S2D",
    ca_der_bytes: bytes | None = None,
) -> bytes:
    """Erstellt ein iOS/iPadOS .mobileconfig WebClip-Profil (optional inkl. Root-CA)."""
    clean_base = base_url.rstrip("/")
    clean_path = target_path if target_path.startswith("/") else f"/{target_path}"
    full_url = f"{clean_base}{clean_path}"
    icon_b64 = base64.b64encode(render_png_icon(180)).decode("ascii")
    safe_label = html.escape(label)
    safe_url = html.escape(full_url)
    is_mini = clean_path.startswith("/clip")
    prof_uuid = _UUID_MINI_PROFILE if is_mini else _UUID_PROFILE
    clip_uuid = _UUID_MINI_CLIP if is_mini else _UUID_CLIP
    kind_slug = "miniclip" if is_mini else "webclip"

    ca_payload_xml = ""
    if ca_der_bytes:
        ca_b64 = base64.b64encode(ca_der_bytes).decode("ascii")
        ca_payload_xml = f"""    <dict>
      <key>PayloadCertificateFileName</key>
      <string>wisi-local-ca.cer</string>
      <key>PayloadContent</key>
      <data>{ca_b64}</data>
      <key>PayloadDescription</key>
      <string>Lokale Root-CA für sicheres HTTPS im Heimnetz (Einstellungen → Info → Zertifikatsvertrauenseinstellungen aktivieren)</string>
      <key>PayloadDisplayName</key>
      <string>WISI OR S2D Local CA</string>
      <key>PayloadIdentifier</key>
      <string>de.wisi.s2d.rootca.{_UUID_ROOT_CA}</string>
      <key>PayloadType</key>
      <string>com.apple.security.root</string>
      <key>PayloadUUID</key>
      <string>{_UUID_ROOT_CA}</string>
      <key>PayloadVersion</key>
      <integer>1</integer>
    </dict>
"""

    plist = f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>PayloadContent</key>
  <array>
{ca_payload_xml}    <dict>
      <key>FullScreen</key>
      <true/>
      <key>Icon</key>
      <data>{icon_b64}</data>
      <key>IgnoreManifestScope</key>
      <true/>
      <key>IsRemovable</key>
      <true/>
      <key>Label</key>
      <string>{safe_label}</string>
      <key>PayloadDescription</key>
      <string>Startet WISI OR S2D als iOS Vollbild-Web-App</string>
      <key>PayloadDisplayName</key>
      <string>{safe_label} WebClip</string>
      <key>PayloadIdentifier</key>
      <string>de.wisi.s2d.{kind_slug}.{clip_uuid}</string>
      <key>PayloadType</key>
      <string>com.apple.webClip.managed</string>
      <key>PayloadUUID</key>
      <string>{clip_uuid}</string>
      <key>PayloadVersion</key>
      <integer>1</integer>
      <key>Precomposed</key>
      <true/>
      <key>URL</key>
      <string>{safe_url}</string>
    </dict>
  </array>
  <key>PayloadDisplayName</key>
  <string>{safe_label} (iOS App-Installation)</string>
  <key>PayloadIdentifier</key>
  <string>de.wisi.s2d.profile.{kind_slug}.{prof_uuid}</string>
  <key>PayloadOrganization</key>
  <string>WISI OR S2D Server</string>
  <key>PayloadRemovalDisallowed</key>
  <false/>
  <key>PayloadType</key>
  <string>Configuration</string>
  <key>PayloadUUID</key>
  <string>{prof_uuid}</string>
  <key>PayloadVersion</key>
  <integer>1</integer>
</dict>
</plist>
"""
    return plist.encode("utf-8")


def render_aasa_json() -> str:
    clip_id = os.environ.get("WISI_APPLE_APPCLIP_ID", "").strip()
    apps = [clip_id] if clip_id else []
    payload = {
        "appclips": {"apps": apps},
        "applinks": {"details": []},
    }
    return json.dumps(payload, indent=2) + "\n"


def render_clip_page(
    channels: list[dict[str, object]],
    initial_prog_idx: int | None = None,
    *,
    https_enabled: bool = True,
) -> str:
    """Rendert den leichtgewichtigen Instant-Mini-Player (/clip) inkl. Safari-HLS."""
    opts_list: list[str] = []
    for c in channels:
        raw_idx = c.get("prog_idx")
        if isinstance(raw_idx, int):
            sel = "selected" if initial_prog_idx == raw_idx else ""
            opts_list.append(
                f'<option value="{raw_idx}" {sel}>{html.escape(str(c.get("name", "")))}</option>'
            )
    opts = "\n".join(opts_list) if opts_list else '<option value="">Noch keine Sender geladen</option>'
    clip_mc_href = "/wisi-s2d.mobileconfig?https=1&clip=1" if https_enabled else "/wisi-s2d.mobileconfig?clip=1"
    return f"""<!DOCTYPE html>
<html lang="de">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
  <meta name="apple-mobile-web-app-capable" content="yes">
  <meta name="mobile-web-app-capable" content="yes">
  <meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
  <meta name="apple-mobile-web-app-title" content="WISI Clip">
  <meta name="theme-color" content="#0a0e17">
  <link rel="manifest" href="/clip/manifest.webmanifest">
  <link rel="apple-touch-icon" sizes="180x180" href="/icon-180.png">
  <title>WISI S2D – Instant Mini-Player</title>
  <style>
    @keyframes clipIn{{from{{opacity:0;transform:translateY(8px)}}to{{opacity:1;transform:none}}}}
    *{{box-sizing:border-box}}body{{margin:0;background:#0e121b radial-gradient(ellipse 85% 340px at 50% -90px,rgba(32,180,243,.11),transparent 72%);color:#eaf0f8;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',system-ui,sans-serif;padding:env(safe-area-inset-top) 16px 24px}}
    .wrap{{max-width:780px;margin:16px auto;background:linear-gradient(180deg,#181f2c,#141a26);border:1px solid rgba(160,185,220,.13);border-radius:18px;padding:16px;box-shadow:inset 0 1px 0 rgba(255,255,255,.055),0 16px 38px -14px rgba(0,0,0,.68);display:flex;flex-direction:column;gap:13px;animation:clipIn .24s cubic-bezier(.22,1,.36,1) both}}
    .top{{display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap}}
    h1{{margin:0;font-size:16px;letter-spacing:-.015em}}
    .badge{{background:rgba(32,180,243,.15);border:1px solid rgba(32,180,243,.28);color:#7cd4fd;padding:3px 10px;border-radius:999px;font-size:12px;font-weight:600}}
    video{{width:100%;aspect-ratio:16/9;background:#04070c;border-radius:12px;border:1px solid rgba(160,185,220,.13);display:block}}
    .bar{{display:flex;gap:8px;flex-wrap:wrap;align-items:center}}
    select,button,a.btn{{padding:9px 13px;border-radius:9px;border:1px solid rgba(160,185,220,.15);font-size:13.5px;text-decoration:none;transition:all .15s ease}}
    select{{flex:1;min-width:180px;background:#1b2333;color:#fff;outline:none}}
    select:focus{{border-color:#20b4f3;box-shadow:0 0 0 3px rgba(32,180,243,.15)}}
    button,.btn{{background:linear-gradient(180deg,#29baf7,#149be0);color:#09101a;border:0;cursor:pointer;font-weight:700}}
    button:active,.btn:active{{transform:scale(.98)}}
    button.sec,.btn.sec{{background:#1b2333;border:1px solid rgba(160,185,220,.16);color:#e2e8f0;font-weight:600}}
    button.sec:hover,.btn.sec:hover{{background:#232d40}}
    .note{{font-size:12px;color:#8f9eb3;line-height:1.45}}
  </style>
</head>
<body>
  <div class="wrap">
    <div class="top">
      <div style="display:flex;align-items:center;gap:9px;"><h1>WISI S2D Mini-Player</h1><span class="badge">Instant Clip</span></div>
      <div class="bar"><a class="btn sec" href="{clip_mc_href}">iOS Clip laden</a><a class="btn sec" href="/">Voll-App</a></div>
    </div>
    <video id="clipVideo" controls playsinline webkit-playsinline x-webkit-airplay="allow"></video>
    <div class="bar">
      <select id="clipSelect" aria-label="Sender auswählen" onchange="startClipChannel()">{opts}</select>
      <button type="button" onclick="startClipChannel()">▶ Play</button>
      <button type="button" class="sec" onclick="stopClip(true)">Stopp</button>
    </div>
    <div id="clipMsg" class="note">Bereit – nutzt automatisch natives Apple HLS (.m3u8) auf Safari/iOS bzw. MSE auf Desktop.</div>
  </div>
  <script src="/static/mpegts.min.js" defer></script>
  <script>
    let clipPlayer=null;
    const isAppleHls=()=>{{const v=document.getElementById('clipVideo'),u=navigator.userAgent||'';if(!v||!v.canPlayType('application/vnd.apple.mpegurl'))return false;if(/iPad|iPhone|iPod/.test(u)||(navigator.platform==='MacIntel'&&navigator.maxTouchPoints>1))return true;return /Safari/i.test(u)&&!/Chrome|Chromium|CriOS|Edg|EdgiOS|Firefox|FxiOS|OPR|OPiOS/i.test(u);}};
    function _playClip(v,p){{if(p&&p.catch)p.catch(e=>{{if(!v.muted&&e&&(e.name==='NotAllowedError'||e.name==='AbortError')){{v.muted=true;v.play().catch(()=>{{}});}}}});}}
    function stopClip(sendStop){{if(clipPlayer){{try{{clipPlayer.destroy();}}catch(e){{}}clipPlayer=null;}}const v=document.getElementById('clipVideo');if(v){{v.pause();v.removeAttribute('src');v.load();}}if(sendStop)fetch('/api/stream/stop',{{method:'POST'}}).catch(()=>{{}});}}
    function startClipChannel(isAuto){{const idx=document.getElementById('clipSelect').value;const v=document.getElementById('clipVideo');const msg=document.getElementById('clipMsg');if(!idx||!v)return;stopClip(false);v.muted=!!isAuto;if(isAppleHls()||typeof mpegts==='undefined'||!mpegts.getFeatureList().mseLivePlayback){{const url=`/api/hls/${{idx}}/index.m3u8`;msg.textContent='Starte Safari HLS Stream…';v.src=url;_playClip(v,v.play());}}else{{msg.textContent='Starte MSE Live-Stream…';clipPlayer=mpegts.createPlayer({{type:'mse',isLive:true,url:`/api/stream/${{idx}}`}});clipPlayer.attachMediaElement(v);clipPlayer.load();_playClip(v,clipPlayer.play());}}}}
    window.addEventListener('DOMContentLoaded',()=>{{if('serviceWorker'in navigator)navigator.serviceWorker.register('/sw.js').catch(()=>{{}});if(document.getElementById('clipSelect').value)startClipChannel(true);}});
  </script>
</body>
</html>
"""
