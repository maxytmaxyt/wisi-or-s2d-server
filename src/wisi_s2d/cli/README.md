# src/wisi_s2d/cli/ – CLI-Einstiegspunkte

Dieses Paket enthält alle CLI-Subkommandos. Haupteinstieg ist [`main.py`](main.py).

## Dateien

| Datei | Beschreibung |
|---|---|
| [`main.py`](main.py) | Haupt-CLI (`wisi`) – verarbeitet Argumente und delegiert an Submodule |
| [`ui.py`](ui.py) | Starter für Web-UI & Virtuellen Dongle-Proxy (`wisi --ui`, `wisi-ui`, inkl. `--auto-connect`, `--no-dongle-proxy`) |
| [`client.py`](client.py) | Stream-Client (`--stream`, `--decrypt`) |
| [`channels.py`](channels.py) | Kanalliste abrufen und tabellarisch ausgeben (`--channels`) |
| [`decrypt.py`](decrypt.py) | Gespeicherte `.ts`-Streamdateien entschlüsseln (`--decrypt-ts`) |
| [`common.py`](common.py) | `load_services()`-Helfer |
| [`discovery.py`](discovery.py) | `discover_dongles()` via DHCP-Leases & TCP-8802-Probe (überspringt lokale Host-IPs) |
| [`epg.py`](epg.py) | EPG-Daten (`0xF6/0x30+0x31`) als JSON exportieren (inkl. MJD-Datum & `&`-Sanitizing) |
| [`menu.py`](menu.py) | Kompatibilitäts-Wrapper auf `tools.menu` |
| [`pcap.py`](pcap.py) | PCAP-Analyse (`--pcap`) |
| [`probe.py`](probe.py) | APIX-Opcode-Test (`--probe-opcode`) |

## Einstiegspunkte (`pyproject.toml`)

- `wisi = "wisi_s2d.cli.main:main"`
- `wisi-ui = "wisi_s2d.cli.ui:main"`
