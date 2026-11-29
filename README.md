# WISI OR S2D – DVB-over-IP Client & Web Control Center

Offener Python-Client und modernes Web-Dashboard für den **WISI OR S2D** DVB-S2-Satelliten-Dongle (baugleich mit **Schwaiger DSRD0100** / TiViCon TC711CXD) – ohne App-Zwang.

## Highlights

- **Live-TV & Radio im Browser** – HTML5-Player (MSE / HLS / MPEG-TS) inkl. Hardware-Transkodierung (**Intel VA-API** + CPU-Fallback)
- **Multi-Client & VLC** – gleichzeitiges Streaming und M3U-Playlist (`/playlist.m3u`)
- **Aufnahmen, Timer & Timeshift** – programmierbare Aufnahmen, Pause/Spulen und `.ts`→`.mp4`-Konvertierung
- **EPG, Sendersuchlauf & Signal** – Programmführer, DVB-S2-Scan und Live-AGC/SNR-Werte
- **Automatische AES-128-ECB-Entschlüsselung** – entschlüsselt den Dongle-Stream transparent im Hintergrund

---

## Schnell-Setup (Debian 12/13, Mini-PC / 24/7-Betrieb)

Richtet Systempakete, `.venv`, **Dual-LAN** (Mainboard-LAN direkt zum Dongle per DHCP `10.42.0.1/24` + USB-LAN/WLAN fürs Heimnetz), Firewall-Freigabe (`8888/tcp`) und den 24/7-Hintergrunddienst (`wisi-server`) automatisch ein:

```bash
curl -fsSL https://raw.githubusercontent.com/maxytmaxyt/wisi-or-s2d-server/main/setup.sh | bash
```

*(Ohne Rückfragen mit Standardwerten: `... | bash -s -- -y`)*

Danach ist die Oberfläche im gesamten Heimnetz erreichbar unter:
- **Web-Dashboard:** `http://<Mini-PC-IP>:8888`
- **VLC / IPTV Playlist:** `http://<Mini-PC-IP>:8888/playlist.m3u`

<details>
<summary>Alternative Installation (lokal / Raspberry Pi / Windows)</summary>

```bash
# Linux / macOS manuell (Python 3.10+)
python3 -m venv .venv
source .venv/bin/activate
pip install -e .
wisi --ui
```

- **Raspberry Pi:** [`scripts/setup_raspberry_pi.sh`](scripts/setup_raspberry_pi.sh)
- **Windows:** [`scripts/start_windows_service.bat`](scripts/start_windows_service.bat)

</details>

---

## Wichtigste Befehle

```bash
wisi --ui                        # Web-Oberfläche starten (Port 8888)
wisi --discover                  # Dongle im Netzwerk suchen
wisi --channels                  # Kanalliste anzeigen
wisi --stream --pat-idx 4 --duration 60 --output aufnahme.ts --decrypt
```

Alle Optionen zeigt `wisi --help`.

---

## Tests & Weiterführende Doku

```bash
pytest tests/ -v
```

- **Architektur, Hardware & Firmware-Analyse:** [`research/docs/SUMMARY.md`](research/docs/SUMMARY.md)
- **Protokoll & APIX-Opcodes:** [`research/docs/PROTOCOL.md`](research/docs/PROTOCOL.md) · [`research/docs/DETAILS.md`](research/docs/DETAILS.md)
- **Cloud- & Firmware-Extraktion:** [`research/docs/firmware_extraction_methods.md`](research/docs/firmware_extraction_methods.md)
