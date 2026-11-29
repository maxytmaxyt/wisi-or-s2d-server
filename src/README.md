# src/ – Quellcode

Hier liegt das einzige Top-Level-Python-Paket `wisi_s2d` (konfiguriert in [`../pyproject.toml`](../pyproject.toml)).

## Struktur

| Paket | Verantwortlichkeit | Doku |
|---|---|---|
| [`wisi_s2d/`](wisi_s2d/) | Paket-Root | [`wisi_s2d/README.md`](wisi_s2d/README.md) |
| `wisi_s2d/protocol/` | USBC/APIX-Frames, TCP-Transport & Keep-Alive | [`protocol/README.md`](wisi_s2d/protocol/README.md) |
| `wisi_s2d/core/` | Kanäle, DVB-S2-Scan, Tuning, UDP-Stream, TS-Sync, AES-Entschlüsselung & PMT-Codec-Probe | [`core/README.md`](wisi_s2d/core/README.md) |
| `wisi_s2d/cli/` | CLI-Kommandos (`wisi`, `wisi-ui`), Discovery & EPG-Export | [`cli/README.md`](wisi_s2d/cli/README.md) |
| `wisi_s2d/web/` | Starlette Control Center, Virtueller Dongle-Proxy (TCP 8802/UDP 8800), Transcoder & Timer-Scheduler | [`web/README.md`](wisi_s2d/web/README.md) |
| `wisi_s2d/web/static/` | Modulare Multi-Page-Weboberfläche (5 Unterseiten, CSS/JS-Module) | [`static/README.md`](wisi_s2d/web/static/README.md) |
| `wisi_s2d/tools/` | Konsolenmenü & PCAP-Parser | [`tools/README.md`](wisi_s2d/tools/README.md) |

## Import-Konvention

```python
import wisi_s2d.protocol.protocol as protocol
from wisi_s2d.core.decrypt import descramble_ts_block
```
