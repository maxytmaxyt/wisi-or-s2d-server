# research/docs/ – Technische Dokumentation & Analysen

Verifizierte Referenzdokumente zum WISI OR S2D / TiViCon TC711CXD Protokoll, Streaming, Firmware-Infrastruktur und APK-Analyse.

## Dateien

| Datei | Inhalt |
|---|---|
| [`DETAILS.md`](DETAILS.md) | Vollständige APIX-Referenz (`0xF6`, `0xF8`, `0xF9`, `0xFA`, `0xFB`), Hardware & AES-128-ECB-Link-Verschlüsselung |
| [`PROTOCOL.md`](PROTOCOL.md) | Kompakte Befehlsreferenz (USBC CBW / USBS CSW & alle Opcodes) |
| [`stream.md`](stream.md) | Ablauf A–Z vom Verbindungsaufbau über UDP-Pull bis Teardown |
| [`apk_reverse_engineering.md`](apk_reverse_engineering.md) | TV2Smart-APK-Analyse (`libsecure_module.so`, `SubnetDevices`/`PortScan(8802)`-Discovery, ephemerer UDP-Port, Live-LAN-Funde) |
| [`apk-erkenntnisse-18.10.26.md`](apk-erkenntnisse-18.10.26.md) | `0xF9/0x01` vs. `0xF9/0x0A` (Speedtest) & Puffergrößen |
| [`pcap_analysis.md`](pcap_analysis.md) | Auswertung der 3 PCAPdroid-Mitschnitte |
| [`firmware_and_cloud_architecture.md`](firmware_and_cloud_architecture.md) | ALi-`.abs`-Aufbau & TiViCon-Cloud (`wms`/`cdms`/`hdms`) |
| [`firmware_extraction_methods.md`](firmware_extraction_methods.md) | Wege zur Firmware-Extraktion (SPI-Flash, USB-C, OTA) |
| [`SUMMARY.md`](SUMMARY.md) | Gesamtzusammenfassung der Hardware- und Protokollanalyse |
| [`AGENTS.md`](AGENTS.md) | Projekthinweise für die Analyse-Dokumentation |
