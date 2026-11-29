# src/wisi_s2d/core/ – Kernlogik (Tuning, Streaming & Entschlüsselung)

Domänenlogik für Senderdaten, DVB-S2-Scan, UDP-MPEG-TS-Streaming, Synchronisation, Codec-Erkennung und AES-128-ECB-Entschlüsselung.

## Dateien

| Datei | Verantwortlichkeit |
|---|---|
| [`models.py`](models.py) | `Channel`, `ServiceEntry`, `FALLBACK_SERVICE`, `channel_to_service()` (`0x40xxxxxx`=TV, `0x48xxxxxx`=Radio) |
| [`channels.py`](channels.py) | `fetch_channel_list()` (`0xF6/0x20+0x21+0x22`), `parse_chlist_xml()`, `channels_to_services()` |
| [`prepare.py`](prepare.py) | `prepare_channel()` – Kanalwechsel (`0xF6/0x03`), `ch_Info` (`0x32/0x33`) & Signalprüfung (`0x02`) |
| [`stream.py`](stream.py) | `stream()` – UDP-Pull (`0xF9/0x01`), `0xF9/0x02`-Init, Ephemeral-Port-Fallback & Teardown (`0xF8/0x07`) |
| [`ts_sync.py`](ts_sync.py) | `align_ts_packets()` – 188-B-TS-Ausrichtung & Sequenz-/Payload-Duplikatsprüfung |
| [`ts_probe.py`](ts_probe.py) | `probe_ts_codecs()` – schneller PAT/PMT-Codec-Scanner (H.264/HEVC/MPEG-2/Audio) für Smart-Transcoding |
| [`decrypt.py`](decrypt.py) | `descramble_ts_block()` (gebatchtes AES-128-ECB) & `decrypt_ts_file()` |
| [`scan.py`](scan.py) | DVB-S2 LNB/DiSEqC/Satellit/Transponder/Suchlauf-Befehle (`0xF6/0x01..0x12`) & Status-Parser (`0x02`) |
| [`dongle_info.py`](dongle_info.py) | `fetch_dongle_info()` – 3-stufige Hardware-/Firmware-Abfrage (`0xFA/0x00`, `0x07`, `0x08`) |
| [`sac.py`](sac.py) | CI+/SAC-Handshake-Framing (`0xFA/0x01..0x03`, Seed `LukeRanDolphCI+1`) |
