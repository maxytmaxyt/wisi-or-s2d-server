# tests/ – Test-Suite

## Ausführen

```bash
python -m unittest discover -s tests -v
# oder mit pytest:
pytest tests/ -v
```

## Dateien & Testklassen (64 Tests)

| Datei | Testklassen | Abgedeckte Bereiche |
|---|---|---|
| [`test_wisi_tools.py`](test_wisi_tools.py) | `ProtocolFrameTests` | USBC/APIX-Frames, `prog_idx`-Offsets, DVB-S2-Scan/SAC-Builder, `0x48` Radio- vs. Pay-TV-Erkennung, EPG-Header-Strip, AES-128-ECB-Entschlüsselung |
| [`test_discovery_and_pcap.py`](test_discovery_and_pcap.py) | `DiscoveryTests`, `PcapTests`, `ServiceDatabaseTests` | `TV2S`-Discovery-Framing, PCAP-Parser (`0xF9/0x0A`), `load_services()`-Lifecycle |
| [`test_ui_and_fixes.py`](test_ui_and_fixes.py) | `ChannelParsingFixTests`, `DongleInfoParserTests`, `DongleManagerTests`, `WebAppStructureTests`, `BugfixRegressionTests` | Kanal-/Dongle-Info-Parser, Aufnahmen & Timer, alle 5 Unterseiten (`/`, `/epg`, `/tuner`, `/recordings`, `/system`) & Dateigrößenprüfung (`<= 120` Zeilen), TS-Sync (`seq=0`), Codec-Probe & VA-API/CPU-Fallback, Live-EPG-Fenster & `&`-Sanitizer, Favoriten & Ring-Logs, Timer-Konflikte, **Virtueller Dongle-Proxy** & **`update.sh`-Validierung** |
| [`test_roadmap_features.py`](test_roadmap_features.py) | `RoadmapFeatureTests` | EPG-Details (`0xF6/0x35+0x36`), Idle-EPG-Crawler, `?fav=1` M3U & `/xmltv.xml`, `/dev/shm` Flash-Schutz, Bouquets & LCN, SAT>IP RTSP/RTP & XML, Auto-Timer, tägliche/wöchentliche Timer, `.nfo` & Quota, Prometheus `/metrics`, Safari HLS (`fMP4`, Multi-Audio, AirPlay `?st=`), PWA/Service-Worker, `.mobileconfig`, `/clip`, Offline-QR (`/api/qr`), lokales HTTPS/Root-CA TLS-Handshake & optionaler Auth-Schutz |

> Alle Netzwerk-, Socket- und Hardware-Tests laufen deterministisch mit lokalen Loopback-Sockets bzw. Mocks ohne physischen Dongle.
