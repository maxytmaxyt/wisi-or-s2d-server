# WISI OR S2D – DVB-over-IP Client, Virtueller Dongle & Web Control Center

Offener Python-Client, **Virtueller Dongle-Proxy** und modulares **Web Control Center** für den **WISI OR S2D** DVB-S2-Satelliten-Dongle (baugleich mit **Schwaiger DSRD0100** / **TiViCon TC711CXD**).

## Highlights

- **Virtueller Dongle-Proxy (TCP `:8802` / UDP `:8800`):** Gibt sich im Heimnetz für die offizielle **TV2Smart / WISI OR S2D App** als echter Dongle aus. Rohe AES-128-ECB-TS-Blöcke werden direkt an die App durchgereicht, sodass Entschlüsselung und Video-Decodierung mit **0 % CPU-/Transcoding-Last** auf dem Smartphone/Tablet/TV laufen.
- **SAT>IP-Server (`RTSP` + `SSDP`):** Stellt den Dongle über `/satip/desc.xml` und RTSP/RTP (`PT=33`, Port `554` / Fallback `8554`) für TVHeadend, Kodi & SAT>IP-Clients bereit (`--no-satip` zum Deaktivieren).
- **Modulare Web-UI mit 5 Unterseiten, Safari-HLS & PWA/App-Clip:** Live TV (`/`), EPG (`/epg` inkl. Detailabruf & Idle-EPG-Crawler), Tuner (`/tuner`), Aufnahmen & Auto-/Serien-Timer (`/recordings` inkl. `.nfo`/`.jpg`/`.mp4`/Quota), System (`/system` inkl. Proxy-Steuerung, Web-Update & Prometheus `/metrics`), natives Apple **HLS (`.m3u8`)** inkl. AirPlay/iOS-Vollbild, **PWA** (`/sw.js`), **iOS WebClip (`.mobileconfig`)** & Instant-Mini-Player (`/clip`) sowie optionaler Passwortschutz (`--password`).
- **IPTV-Apps & Multi-Client:** M3U/M3U8-Playlists (`/playlist.m3u`, `?fta=1`, `?fav=1`, `?type=tv|radio`, `?hd=1`, `?mode=raw|hls|auto|transcode`), XMLTV-EPG (`/xmltv.xml`, `/xmltv.xml.gz`, `/epg.xml`), automatische Senderlogos (`/api/logo/{id}.png`), **Xtream Codes API** (`/player_api.php`, `/get.php`, `/xmltv.php`, `/live/`, `/movie/`) & **HDHomeRun** (`/discover.json`, `/lineup.json`) für TiviMate, Kodi, VLC, IPTV Smarters, UHF, Plex & Jellyfin.
- **24/7-Betrieb & Flash-Schutz:** Auto-Reconnect, Keep-Alive-Watchdog, `/dev/shm` RAM-Disk für Timeshift & Live-HLS (schont Mini-PC-eMMC) und lokales HTTPS (`:8443` + Root-CA/.mobileconfig).

---

## Schnell-Setup (Debian 12/13, Mini-PC / 24/7-Betrieb)

Richtet Systempakete, `.venv`, **Dual-LAN** (Mainboard-LAN direkt zum Dongle per DHCP `10.42.0.1/24` + USB-LAN/WLAN fürs Heimnetz) und den systemd-Dienst (`wisi-server`) automatisch ein:

```bash
curl -fsSL https://raw.githubusercontent.com/maxytmaxyt/wisi-or-s2d-server/main/setup.sh | bash
```

*(Ohne Rückfragen: `... | bash -s -- -y`)*

Im Heimnetz erreichbar unter:
- **Web-Dashboard:** `http://<Mini-PC-IP>:8888`
- **M3U-Playlist:** `http://<Mini-PC-IP>:8888/playlist.m3u`
- **App / Virtueller Dongle:** `<Mini-PC-IP>:8802` (TCP) & `:8800` (UDP)

---

## Wichtigste Befehle & Verzeichnisstruktur

```bash
./update.sh                      # Sicheres Update (Aufnahme-Schutz, Test-Gate, Health-Check, Rollback)
./update.sh --check              # Nur prüfen, ob auf GitHub neue Commits vorliegen
./update.sh --rollback           # Sofortiger Rollback auf vorherigen Stand
wisi --ui                        # Web-Oberfläche + App-Proxy + SAT>IP-Server
wisi --ui --no-dongle-proxy      # Nur Web-Oberfläche (ohne TCP 8802 / UDP 8800 Proxy)
wisi --ui --no-satip             # SAT>IP-Server deaktivieren
wisi --ui --password GEHEIM      # Optionales UI-Passwort aktivieren
wisi --discover                  # Dongle im Netzwerk suchen
wisi --channels                  # Kanalliste anzeigen
python -m unittest discover -s tests -v   # 64 Unit- & Integrationstests
```

- [`src/`](src/) – Python-Paket [`wisi_s2d`](src/wisi_s2d/) (`protocol/`, `core/`, `cli/`, `web/`, `tools/`)
- [`setup/`](setup/) – Modulare Installations- & Netzwerk-Skripte (`setup.sh` → `setup/main.sh`)
- [`scripts/`](scripts/) – Plattform-Helfer (Raspberry Pi, Windows, systemd-Unit, Dongle-Finder)
- [`tests/`](tests/) – Test-Suite (64 Tests)
- [`research/`](research/) – Reverse-Engineering-Dokumentation (`PROTOCOL.md`, `DETAILS.md`, `stream.md`, `apk_reverse_engineering.md`)
- [`ROADMAP.md`](ROADMAP.md) – Umgesetzte & hardwareabhängige Meilensteine
