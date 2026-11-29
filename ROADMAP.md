# Roadmap – WISI OR S2D Server & Control Center

Übersicht umgesetzter und noch ausstehender (hardwareabhängiger) Weiterentwicklungen für den **WISI OR S2D** (TiViCon TC711CXD / Schwaiger DSRD0100) DVB-over-IP-Server.

> **Aktueller Stand:** APIX-Protokoll (`0xF6`/`0xF8`/`0xF9`/`0xFA`/`0xFB`), gebatchte AES-128-ECB-Entschlüsselung, Intel VA-API-Transcoding mit 0-ms-Codec-Cache, 5-seitige modulare Web-UI (`/`, `/epg`, `/tuner`, `/recordings`, `/system`), Virtueller Dongle-Proxy (`8802/tcp`, `8800/udp`), SAT>IP-Server (`RTSP`/`RTP`/`SSDP`), Idle-EPG-Crawler, Auto-Timer, Post-Processing, Prometheus `/metrics`, PWA-Manifest, optionales Login sowie `setup.sh` & `update.sh` sind umgesetzt.

---

## Phase 1 – Streaming, EPG & Empfang

- [x] **EPG-Detailbeschreibungen (`0xF6/0x35` & `0xF6/0x36`):** On-Demand-Abruf über `fetch_event_description()`, gecacht unter `GET /api/epg/detail` mit **Details**-Button in `/epg`.
- [x] **Automatischer Idle-EPG-Crawler:** Lädt fehlendes/veraltetes EPG langsam im Leerlauf nach (`ChannelManager.start_idle_epg_crawler()`) und pausiert automatisch bei Live-Streams, Aufnahmen, Suchlauf, App-Proxy oder SAT>IP.
- [x] **SAT>IP-Server-Modus (`satip.py`):** SSDP `M-SEARCH` Responder (UDP `1900`), UPnP XML (`/satip/desc.xml`, `DVBS2-1`) und RTSP/RTP MPEG-TS (`PT=33`) auf Port `554` (Fallback `8554` ohne Root-Rechte; deaktivierbar per `--no-satip`).
- [x] **Favoriten-Playlist, Bouquets & LCN:** `/playlist.m3u?fav=1` für Favoriten-Export in VLC/Kodi, Bouquet-Abruf (`0xF6/0x22+0x23` → `/api/bouquets`) und LCN-Setzen (`0xF6/0x37` → `/api/channels/lcn`).
- [ ] **Transponder-Multiplexing am Dongle prüfen *(Hardware-Test nötig)*:** Mit physischem Dongle verifizieren, ob `0xF6/0x03` oder ein Full-TS-Modus mehrere Programme desselben Transponders gleichzeitig liefern kann.

---

## Phase 2 – Intelligente Aufnahmen & Medienarchiv

- [x] **Suchwort- & Serien-Auto-Timer (`auto_timers.py`):** Regex-/Stichwort-Regeln in `auto_timers.json` mit Vor-/Nachlauf, Konflikt-/Duplikatschutz und automatischem Abgleich bei EPG-Updates (`/api/auto-timers*`).
- [x] **Wiederkehrende Timer (`scheduler.py`):** Tägliche (`daily`) und wöchentliche (`weekly`) Timer-Wiederholung nach sauberem Aufnahmeabschluss inkl. UI-Auswahl auf `/recordings`.
- [x] **Automatische Nachbearbeitung (`postprocess.py`):** Kodi/Jellyfin/Plex `.nfo`-Metadatendateien, optionale FFmpeg-`.jpg`-Thumbnails und optionales Auto-Remux nach `.mp4` über `/api/settings`.
- [x] **Speicher-Quotas (`enforce_disk_quota`):** Konfigurierbare Mindest-Speicherreserve (`min_free_gb`) zum automatischen Aufräumen ältester Aufnahmen (schützt Timeshift & aktive Aufnahme).
- [ ] **Visuelle EPG-Timeline & direkter NAS-Sync *(Optional)*:** Horizontale Mehrkanal-Zeitleiste im UI sowie automatischer SMB/NFS-Export nach Aufnahmeende.

---

## Phase 3 – App-Proxy, Sicherheit & Home-Integration

- [x] **Live-Steuerung für den Virtuellen Dongle-Proxy:** Proxy Start/Stopp (`POST /api/proxy/toggle`) und Client-Trennung (`POST /api/proxy/disconnect-client`) direkt im `/system`-Tab.
- [x] **Web-Update-UI:** Git-Update-Prüfung (`GET /api/update/check`) und Start von `update.sh --yes` mit Aufnahmeschutz (`POST /api/update/run`) direkt im `/system`-Tab.
- [x] **Optionales Login & PWA-Modus:** Passwort-/Token-Schutz (`auth.py`, standardmäßig deaktiviert; aktiv über `--password`, `WISI_UI_PASSWORD` oder `/recordings`-Einstellungen) plus `/manifest.webmanifest` & `icon.svg`.
- [x] **Prometheus-Telemetrie (`GET /metrics`):** Metriken für Dongle, Lock/AGC/SNR, Streams, Aufnahmen, Proxy, SAT>IP, freien Speicher und Linux-CPU-Temperatur.
- [ ] **Optionale MQTT-Status-Bridge:** Direkte MQTT-Publikation als Alternative zum Prometheus-Pull-Endpoint `/metrics`.

---

## Phase 4 – Hardware-Forschung & Tiefenintegration *(Physische Hardware erforderlich)*

- [ ] **CI+ / SAC Pay-TV Live-Validierung:** Abschluss des 3-stufigen Diffie-Hellman-/SAC-Handshakes (`core/sac.py`, `0xFA/0x01..0x03`, Seed `LukeRanDolphCI+1`) gegen ein physisches Pay-TV-Modul zur dynamischen `CCK`-Schlüsselübergabe.
- [ ] **Direkter USB-C-Host-Betrieb:** Evaluieren einer direkten USB-C-Datenanbindung des WISI OR S2D am Mini-PC (geringere Latenz, kein Ethernet-Port am Dongle nötig).
- [ ] **SPI-Flash-Firmware-Analyse:** Hardware-Readout des 8-MB-SPI-Flashs (CH341A SOIC-8 Clip, siehe [`research/docs/firmware_extraction_methods.md`](research/docs/firmware_extraction_methods.md)) zur Dokumentation versteckter ALi-SoC-Funktionen (z. B. unverschlüsselter Raw-TS-Modus oder Full-Mux-Dump).

---

*Ideen oder Messwerte aus neuen Mitschnitten können jederzeit über [`research/docs/`](research/docs/) dokumentiert und über das modulare Plugin-/Backend-Design ergänzt werden.*
