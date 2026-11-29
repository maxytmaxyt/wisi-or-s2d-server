# research/assets/ – Binäre Analyse-Artefakte

Ablageort für aufgezeichnete Netzwerk-Mitschnitte (`.pcap`) und App-Artefakte zur Protokoll-Analyse.

| Datei | Beschreibung |
|---|---|
| `capture_pcapdroid_2026-10-11.pcap` | PCAPdroid-Mitschnitt mit `0xF9/0x0A`-Requests und vollständigen EPG-Abfragen (`0xF6/0x30+0x31`, `0x32+0x33`, `0x35+0x36`) |
| `PCAPdroid_12_Okt._16_16_04.pcap` | Kanallisten-Mitschnitt (TCP `0xF6/0x20+0x21+0x22`, 440 Sender) |
| `PCAPdroid_12_Okt._16_28_17.pcap` | Live-Stream-Mitschnitt (`0xF6/0x03`, `0xF9/0x01`, fragmentierte 48.205-B-Blöcke, `0xF8/0x07`) |
| `TV2Smart_3.M20260803.0-rev-a14aeb377_APKPure.xapk` | Analysiertes TV2Smart Android-XAPK |
| `quellcode_app.zip` | Dekompilierter App-Quellcode für statische DEX-Analysen |

> Hinweis: Je nach Git-/LFS-Konfiguration können große Binärdateien lokal als Platzhalter (0 Byte) vorliegen.
