# Roadmap – WISI OR S2D Server & Control Center

Ausblick auf geplante Weiterentwicklungen für den **WISI OR S2D** (TiViCon TC711CXD / Schwaiger DSRD0100) DVB-over-IP-Server.

> **Aktueller Stand (v0.3 / Commit `5132858`):** APIX-Protokoll (`0xF6`/`0xF8`/`0xF9`/`0xFA`/`0xFB`), gebatchte AES-128-ECB-Entschlüsselung, Intel VA-API-Transcoding mit 0-ms-Codec-Cache, 5-seitige modulare Web-UI (`/`, `/epg`, `/tuner`, `/recordings`, `/system`), Virtueller Dongle-Proxy (`8802/tcp`, `8800/udp`) für App-Offloading sowie `setup.sh` + `update.sh` (mit Aufnahme-Schutz, Test-Gate & Auto-Rollback) sind produktiv im Einsatz.

---

## Phase 1 – Streaming, EPG & Empfang (Kurzfristig)

- [ ] **EPG-Detailbeschreibungen (`0xF6/0x35` & `0xF6/0x36`):** Langtexte zu Sendungen über die bereits vorhandenen Protokoll-Builder (`cmd_evtdesc_size` / `cmd_evtdesc_data`) on-demand im Web-EPG laden und als Aufnahme-Info speichern.
- [ ] **Automatischer Idle-EPG-Crawler:** Aktualisiert EPG-Daten im Leerlauf rotierend im Hintergrund (pausiert automatisch bei Live-Streams, Timern oder App-Proxy-Betrieb).
- [ ] **SAT>IP-Server-Modus (SSDP + RTSP auf Port `554`/`1900`):** Macht den Wyse 3040 nativ kompatibel mit Smart-TVs, Kodi, TVHeadend, Enigma2 und Standard-SAT>IP-Clients.
- [ ] **Favoriten-Playlist & Bouquet-Sync:** `/playlist.m3u?fav=1` für Favoriten-Sender in VLC/Kodi sowie Abruf der Dongle-Bouquets (`0xF6/0x23..0x25`) und LCN-Sortierung (`0xF6/0x37`).
- [ ] **Transponder-Multiplexing prüfen:** Untersuchen, ob über Full-TS/PID-Filter mehrere Sender desselben Transponders (gleiche Frequenz/Polarisation, z. B. `ZDF HD` + `3sat HD`) gleichzeitig gestreamt bzw. aufgenommen werden können.

---

## Phase 2 – Intelligente Aufnahmen & Medienarchiv (Mittelfristig)

- [ ] **Suchwort- & Serien-Auto-Timer:** Automatische Timer-Erstellung bei passenden EPG-Titeln (inkl. konfigurierbarem Vor- und Nachlauf z. B. `+2 min / +10 min`).
- [ ] **Wiederkehrende Timer & EPG-Zeitleiste:** Tägliche/wöchentliche Timer in `scheduler.py` sowie übersichtliche Programm-Timeline mit visueller Konfliktwarnung.
- [ ] **Automatische Nachbearbeitung (Plex / Jellyfin / Kodi):** Optionales Auto-Remux nach `.mp4` direkt nach Aufnahmeende, Vorschaubild-Erzeugung und `.nfo`-Metadaten.
- [ ] **Speicher-Quotas & NAS-Export:** Konfigurierbare Aufbewahrungsregeln bei knappem Speicher sowie direkte Ablage/Synchronisation auf SMB-/NFS-Freigaben.

---

## Phase 3 – App-Proxy, Sicherheit & Home-Integration (Mittelfristig)

- [ ] **Live-Steuerung für den Virtuellen Dongle-Proxy:** UI-Schalter im `/system`-Tab (Proxy ein/aus, verbundenen App-Client trennen, Durchsatz-Verlauf) und Option zum Bevorzugen von Web-UI vs. App-Client.
- [ ] **Web-Update-UI:** Integration von `./update.sh --check` und Update-Start inklusive Live-Ausgabe direkt im `/system`-Tab.
- [ ] **Optionales Login & PWA-Modus:** Passwort-/Token-Schutz für Zugriff per WireGuard/VPN von unterwegs sowie Web-App-Manifest zum Installieren auf Smartphone/Tablet.
- [ ] **Home Assistant & Telemetrie:** Bereitstellung von `/metrics` (Prometheus) bzw. MQTT-Status (Tuner-Lock, AGC/SNR, aktive Aufnahme, Wyse CPU-Temperatur & freier Speicher).

---

## Phase 4 – Hardware-Forschung & Tiefenintegration (Langfristig)

- [ ] **CI+ / SAC Pay-TV Live-Validierung:** Abschluss des 3-stufigen Diffie-Hellman-/SAC-Handshakes (`core/sac.py`, `0xFA/0x01..0x03`, Seed `LukeRanDolphCI+1`) gegen ein physisches Pay-TV-Modul zur dynamischen `CCK`-Schlüsselübergabe.
- [ ] **Direkter USB-C-Host-Betrieb:** Evaluieren einer direkten USB-C-Datenanbindung des WISI OR S2D am Mini-PC (geringere Latenz, kein Ethernet-Port am Dongle nötig).
- [ ] **SPI-Flash-Firmware-Analyse:** Hardware-Readout des 8-MB-SPI-Flashs (CH341A SOIC-8 Clip, siehe [`research/docs/firmware_extraction_methods.md`](research/docs/firmware_extraction_methods.md)) zur Dokumentation versteckter ALi-SoC-Funktionen (z. B. unverschlüsselter Raw-TS-Modus oder Full-Mux-Dump).

---

*Ideen oder Messwerte aus neuen Mitschnitten können jederzeit über [`research/docs/`](research/docs/) dokumentiert und über das modulare Plugin-/Backend-Design ergänzt werden.*
