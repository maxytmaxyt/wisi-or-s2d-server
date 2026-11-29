# research/scripts/ – Analyse- und Reverse-Engineering-Skripte

Einmal- und Hilfsskripte zur statischen Analyse der TV2Smart-APK/DEX-Dateien, Native-Libraries (`.so`), PCAP-Mitschnitte, USB-SCSI-Tests und Cloud-Update-Endpunkte.

## Kategorien

| Präfix | Zweck |
|---|---|
| `find_*.py`, `parse_*.py`, `inspect_*.py`, `list_*.py`, `search_*.py` | DEX-/Bytecode- und XML/API-Inspektion der Android-App (`classes*.dex`, `libsecure_module.so`) |
| `decompile_updater.py`, `sweep_*.py`, `probe_tivicon_cloud.py`, `test_cdms_query.py`, `test_wms_endpoints.py`, `test_buyer_updates.py` | Prüfung der TiViCon-Cloud-Update-Server (`wms`/`cdms`/`hwms`) |
| `scan_dongle_ports.py`, `scan_usb_now.py`, `record_usb_test.py`, `test_fa_read_commands.py`, `test_read10.py`, `test_scsi_commands.py`, `test_usb_*.py` | Direkte TCP-/UDP-/USB-SCSI-Diagnose gegen Testgeräte |
| `inspect_pcaps.py`, `check_schwaiger_page.py`, `debug_method_offsets.py` | PCAP-Inspektion und Metadaten-Checks |

> Diese Skripte sind reine Forschungsartefakte und werden vom produktiven Client (`src/wisi_s2d/`) nicht importiert.
