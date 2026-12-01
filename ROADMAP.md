# Roadmap – WISI OR S2D Server & Control Center

Übersicht umgesetzter und geplanter Weiterentwicklungen für den **WISI OR S2D** (TiViCon TC711CXD / Schwaiger DSRD0100) DVB-over-IP-Server.

> **Aktueller Stand:** APIX-Protokoll (`0xF6`–`0xFB`), gebatchte AES-128-ECB-Entschlüsselung, Intel VA-API-Transcoding mit 0-ms-Codec-Cache, 5-seitige modulare Web-UI, Virtueller Dongle-Proxy (`8802/tcp`, `8800/udp`), SAT>IP-Server, Apple Safari HLS (`.m3u8`) inkl. AirPlay/iOS-Vollbild, PWA (`/sw.js`, PNG-Icons, `.mobileconfig` WebClip, `/clip` Mini-App), Idle-EPG-Crawler, Auto-Timer, Post-Processing, Prometheus `/metrics`, optionales Login sowie `setup.sh` & `update.sh` sind umgesetzt.

---

## Priorität 1 – Größter Alltags- & Apple-Nutzen (Kurzfristig)

- [x] **EPG-Detailbeschreibungen (`0xF6/0x35` & `0xF6/0x36`):** On-Demand-Abruf (`fetch_event_description()`), Cache & `GET /api/epg/detail` mit **Details**-Button in `/epg`.
- [x] **Automatischer Idle-EPG-Crawler:** Lädt fehlendes/veraltetes EPG langsam im Leerlauf nach (`ChannelManager.start_idle_epg_crawler()`), pausiert bei Stream/Aufnahme/Scan/Proxy/SAT>IP.
- [x] **SAT>IP-Server-Modus (`satip.py`):** SSDP `M-SEARCH` (UDP `1900`), UPnP XML (`/satip/desc.xml`, `DVBS2-1`) & RTSP/RTP MPEG-TS (`PT=33`) auf Port `554`/`8554` (`--no-satip`).
- [x] **Favoriten-Playlist, Bouquets & LCN:** `/playlist.m3u?fav=1`, Bouquet-Abruf (`0xF6/0x22+0x23` → `/api/bouquets`) & LCN (`0xF6/0x37` → `/api/channels/lcn`).
- [x] **Apple Safari HLS, AirPlay & iOS WebClip (`/clip`):** Live- & Aufnahme-HLS (`.m3u8` + Codec-Probe + 2s-IDR-Keyframes), Service Worker (`/sw.js`), `.mobileconfig` WebClips & Mini-App.
- [x] **Lokales HTTPS (`wisi-tv.local` + lokale Root-CA):** Paralleler HTTPS-Listener (`:8443`, `certs.py`), automatische SAN-Zertifikate für alle LAN-IPs & `.local`, `avahi-daemon` im Setup, Root-CA-Download (`/wisi-local-ca.crt`) & kombiniertes iOS-`.mobileconfig?https=1` (`com.apple.security.root` + Vollbild-WebClip).
- [x] **Vollständiges XMLTV (`GET /xmltv.xml`):** Standardkonformer EPG-Export inkl. Detailbeschreibungen (`generate_xmltv()`) & automatische `x-tvg-url`-Verknüpfung in `/playlist.m3u` für VLC, Kodi, TiviMate & Apple TV.
- [x] **Flash-Schutz für Mini-PCs (`/dev/shm` RAM-Disk):** Live-HLS-Segmente (`select_hls_root`) und Timeshift-Ringpuffer (`select_timeshift_location`) nutzen unter Linux automatisch `/dev/shm` mit dynamischem RAM-Limit statt Flash-/eMMC-Writes.
- [x] **Safari-HLS-Feinschliff (Timeshift, fMP4, Multi-Audio & QR-Handover):** Rolling-HLS-Timeshift (`-hls_list_size 150` im RAM), fMP4/CMAF-Container (`?fmt=fmp4` inkl. HEVC-Passthrough & Tonspurwahl `?audio=`), signierte AirPlay-Stream-Tokens (`?st=`) bei aktivem Login sowie Offline-QR-Code-Handover (`/api/qr` → `/clip/{prog_idx}`).

---

## Priorität 2 – TV-Standard, Aufnahmen & Alltagskomfort (Mittelfristig)

- [x] **Suchwort- & Serien-Auto-Timer (`auto_timers.py`):** Regex-/Stichwort-Regeln (`auto_timers.json`) mit Vor-/Nachlauf, Konflikt-/Duplikatschutz & Auto-Scan bei EPG-Update.
- [x] **Wiederkehrende Timer (`scheduler.py`):** Tägliche (`daily`) und wöchentliche (`weekly`) Timer-Wiederholung nach Aufnahmeabschluss.
- [x] **Automatische Nachbearbeitung (`postprocess.py`):** Kodi/Jellyfin/Plex `.nfo`-Metadaten, FFmpeg-`.jpg`-Thumbnails, optionales Auto-`.mp4`-Remux & Speicher-Quotas (`enforce_disk_quota`).
- [x] **SAT>IP Standard-Port `554` ohne Root & `pids=`-Filter:** `AmbientCapabilities=CAP_NET_BIND_SERVICE` in `setup/lib/service.sh`, dynamische `pids=`/`addpids=`/`delpids=`-Unterstützung und Interop-Tests mit TVHeadend/Kodi.
- [x] **Visuelle EPG-Timeline, Konflikt-Vorschläge & Mediathek-UI:** Horizontale Mehrkanal-Zeitleiste, Ausweichvorschlag (Nachtwiederholung) bei Single-Tuner-Konflikt, Thumbnail-Galerie & verlustfreier Anfang/Ende-Schnitt auf `/recordings` sowie optionaler NAS-Export (SMB/NFS).
- [x] **Tuner-Prioritäten & Benachrichtigungen:** Konfigurierbare Vorrang-Matrix (*Timer / Web-UI / App-Proxy / SAT>IP*), Webhooks (`ntfy.sh` / Telegram / Home Assistant) und optionale MQTT-Bridge.
- [x] **Hardware-Aus-Knopf (Energie sparen) & Auto-Wake (`power.py`, `setup/lib/power.sh`):** Systemd-Drop-in (`HandlePowerKey=suspend`), RTC-Wakealarm für geplante Aufnahmen, Aufnahmeschutz (`systemd-inhibit`) sowie Wake-on-LAN (`wol ug`/`g`) & Resume-Reconnect.

---

## Priorität 3 – Betriebssicherheit, App-Proxy & Infrastruktur

- [x] **Live-Steuerung für den Virtuellen Dongle-Proxy:** Proxy Ein/Aus & Client-Trennung im `/system`-Tab.
- [x] **Web-Update-UI & Optionales Login:** Git-Update-Prüfung, Start von `update.sh --yes` mit Aufnahmeschutz sowie optionaler Passwort-/Token-Schutz (`--password`, `WISI_UI_PASSWORD`).
- [x] **Prometheus-Telemetrie (`GET /metrics`):** Export von Dongle-, Signal-, Stream-, Aufnahme-, Proxy-, SAT>IP-, Disk- und Temperatur-Werten.
- [x] **1-Klick-Diagnosepaket, GitHub Actions CI & Container/`.deb`:** Anonymisiertes `GET /api/diagnostics.zip`, automatische CI-Checks (`unittest`, `mypy`, `ruff`, `shellcheck`), `scripts/build_deb.sh` sowie `Dockerfile`/`docker-compose.yml` mit `/dev/dri` VA-API-Passthrough.

---

## Priorität 4 – Hardware-Forschung *(Physische Hardware erforderlich)*

- [ ] **Transponder-Multiplexing prüfen:** Verifizieren, ob `0xF6/0x03` oder ein Full-TS-Modus mehrere Programme desselben Transponders gleichzeitig liefern kann.
- [ ] **CI+ / SAC Pay-TV Live-Validierung:** Abschluss des 3-stufigen DH-/SAC-Handshakes (`core/sac.py`, `0xFA/0x01..0x03`) gegen ein physisches Pay-TV-Modul.
- [ ] **Direkter USB-C-Host-Betrieb & SPI-Flash-Firmware-Analyse:** USB-C-Datenanbindung am Mini-PC und `CH341A` SOIC-8-Readout ([`research/docs/firmware_extraction_methods.md`](research/docs/firmware_extraction_methods.md)).
