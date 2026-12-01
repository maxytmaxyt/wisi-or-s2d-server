# scripts/ – Plattform- & Betriebs-Hilfsskripte

Hilfsskripte für Service-Betrieb, Dongle-Suche und Zielplattformen außerhalb des Debian-Hauptinstallers (`setup/`).

| Datei | Beschreibung |
|---|---|
| [`detect_dongle.py`](detect_dongle.py) | Eigenständiges Suchskript für den WISI-Dongle im lokalen Netz |
| [`offline_install.sh`](offline_install.sh) | Vollautomatischer Offline-USB-Installer für Debian 13 (`.deb`s + Wheels + Code + Service) |
| [`build_deb.sh`](build_deb.sh) | Baut ein installierbares Debian `.deb`-Paket (`dist/wisi-or-s2d-server_*.deb`) |
| [`setup_raspberry_pi.sh`](setup_raspberry_pi.sh) | Setup-Helfer für Raspberry Pi (Debian/Raspberry Pi OS) |
| [`start_windows_service.bat`](start_windows_service.bat) | Startskript für den Web-Server unter Windows |
| [`wisi-server.service`](wisi-server.service) | Referenz-systemd-Unit (`wisi_s2d.cli.ui --host 0.0.0.0 --port 8888 --no-browser --auto-connect`) |
