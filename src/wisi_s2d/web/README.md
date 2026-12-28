# src/wisi_s2d/web/ – Web Control Center & Virtueller Dongle-Proxy

Starlette-Backend für Web-Dashboard, Multi-Client-HTTP-Streaming, Aufnahmen, Timer, Tuner-Scan und App-Proxy.

## Module

| Datei | Verantwortlichkeit |
|---|---|
| [`app.py`](app.py) | Starlette-App, systemd-Watchdog (`sd_notify`), dauerhaftes Auto-Connect & hot-reloadfähiger HTTPS-Listener (`:8443`) |
| [`pages.py`](pages.py) | Modulares HTML-Templating für `/`, `/epg`, `/tuner`, `/recordings`, `/system` |
| [`dongle_proxy.py`](dongle_proxy.py) | `DongleProxyServer` – Virtueller WISI Dongle auf TCP `8802` / UDP `8800` (0-%-CPU-App-Entlastung) |
| [`satip.py`](satip.py) | `SatIpServer` – SSDP (UDP `1900`), UPnP `/satip/desc.xml` & RTSP/RTP MPEG-TS (`PT=33`) |
| [`state.py`](state.py) | Gemeinsame `DongleManager`-Instanz & `STATIC_DIR` |
| [`streamer.py`](streamer.py) | `DongleManager` – zentrale Steuerung, Signal-Monitor & 24/7-Auto-Reconnect |
| [`stream_engine.py`](stream_engine.py) | `StreamEngine` – UDP-Verteilung, Codec-Cache & begrenzter Timeshift-Puffer (256 MB) |
| [`hls.py`](hls.py) | `HlsManager` – Apple Safari / iOS HLS (`.ts` & `fMP4`/HEVC, Multi-Audio, Timeshift-Puffer, `/dev/shm` RAM-Disk) |
| [`pwa.py`](pwa.py) | PNG-Icons, Service Worker (`/sw.js`), `.mobileconfig` WebClip + CA, AASA & Mini-App (`/clip`) |
| [`qr.py`](qr.py) | `render_qr_svg()` – Offline-QR-Code-SVG (ISO 18004) für Sender-Handover (`/api/qr`) |
| [`certs.py`](certs.py) | Lokale ECDSA-Root-CA & automatische LAN-/MyFRITZ!-SAN-TLS-Zertifikate (`recordings/certs/`) |
| [`transcoder.py`](transcoder.py) | `smart_stream_generator()` – PMT-basiertes Remuxing/VA-API-Deinterlacing + CPU-Fallback |
| [`channels_mgr.py`](channels_mgr.py) | `ChannelManager` – Kanalliste, Live-/Idle-EPG-Crawler, Details (`0xF6/0x35+0x36`), Bouquets & Favoriten |
| [`scheduler.py`](scheduler.py) | `RecordingScheduler` – Aufnahmen, wiederkehrende Timer, Konfliktschutz & Post-Processing-Trigger |
| [`auto_timers.py`](auto_timers.py) | `AutoTimerManager` – Suchwort-/Regex-Auto-Timer (`auto_timers.json`) |
| [`postprocess.py`](postprocess.py) | `.nfo`-Metadaten, FFmpeg-Thumbnails, Auto-MP4-Remux & Speicher-Quota (`min_free_gb`) |
| [`settings_mgr.py`](settings_mgr.py) | `SettingsManager` – Persistente Server-/HTTPS-/Post-Processing-/Auth-Einstellungen (`settings.json`) |
| [`auth.py`](auth.py) | `OptionalAuthMiddleware`, `LoginRateLimiter` (Brute-Force-Schutz), HSTS & Security-Header |
| [`telemetry.py`](telemetry.py) | `render_prometheus_metrics()` – Prometheus Exposition (`GET /metrics`) |
| [`scanner.py`](scanner.py) | `TunerScanner` – Transponder-Tuning & Hintergrund-Sendersuchlauf |
| [`playlist.py`](playlist.py) | `generate_m3u_playlist()` & `generate_xmltv()` – M3U- (`?fta=1`, `?fav=1`, `?type=`, `?hd=1`, `?mode=`) & XMLTV-Export mit Logos |
| [`logos.py`](logos.py) | `render_channel_logo_png()` – reiner Stdlib-PNG-Senderlogo-Generator (`/api/logo/{prog_idx}.png`) |
| [`iptv_compat.py`](iptv_compat.py) | Xtream Codes API (`/player_api.php`, `/get.php`, `/xmltv.php`, `/live/`, `/movie/`) & HDHomeRun (`/discover.json`, `/lineup.json`) |
| [`log_buffer.py`](log_buffer.py) | `RingLogHandler` – In-Memory-Logpuffer für `/api/logs` |
| [`api_stream.py`](api_stream.py) | REST: Status, Verbindung, Discovery, Info, Kanäle, EPG, Stream (`GET`/`HEAD`/`.ts`), Logos, Playlists, Favoriten, Logs |
| [`api_record.py`](api_record.py) | REST: Aufnahmen, Timer, Timeshift-Save, Tuner & Suchlauf |
| [`api_admin.py`](api_admin.py) | REST: Health (`/api/health`), EPG-Details, Bouquets, Auto-Timer, Settings, Proxy, SAT>IP, HTTPS-SAN, Update, Auth & `/metrics` |
| [`static/`](static/) | Modulare Frontend-Unterseiten, Styles & Skripte ([`static/README.md`](static/README.md)) |
