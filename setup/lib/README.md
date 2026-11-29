# setup/lib/ – Modulare Setup-Bibliotheken

Hilfsmodule für `setup/main.sh`:

| Datei | Verantwortlichkeit |
|---|---|
| [`common.sh`](common.sh) | Logging-Helfer, Eingabeaufforderungen (`prompt_confirm`, `prompt_input`), `run_sudo` |
| [`os_detect.sh`](os_detect.sh) | Erkennung von OS/Distribution (`debian`, `fedora`, `arch`, `suse`, `alpine`, `macos`), Architektur & `systemd` |
| [`packages.sh`](packages.sh) | Systempakete (`python3`, `git`, `ffmpeg`, `NetworkManager`, `dnsmasq`, Intel VA-API Treiber) & `/dev/dri`-Gruppen |
| [`network.sh`](network.sh) | Dual-LAN-Einrichtung (WLAN fürs Heimnetz + NetworkManager Shared-DHCP `10.42.0.1/24` direkt zum Dongle) |
| [`python_env.sh`](python_env.sh) | Repo-Klon/Update, `.venv`-Erstellung & `pip install -e .` |
| [`service.sh`](service.sh) | Generierung und Aktivierung von `/etc/systemd/system/wisi-server.service` |
| [`update_ui.sh`](update_ui.sh) | Farb-UI, Banner & Fortschrittsausgabe für `update.sh` |
| [`update_checks.sh`](update_checks.sh) | Repo-/Service-Erkennung, Speicher-, Aufnahme-Schutz & GitHub-Diff-Vorschau für `update.sh` |
| [`update_health.sh`](update_health.sh) | Laufzeit-Backup, Test-Gate, Live-Health-Check & Auto-Rollback für `update.sh` |
