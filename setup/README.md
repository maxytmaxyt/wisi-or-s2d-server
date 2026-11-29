# setup/ – Automatisches Setup & 24/7-Bereitstellung

Modularer Installer für Linux/macOS (wird von [`../setup.sh`](../setup.sh) aufgerufen).

| Pfad | Inhalt |
|---|---|
| [`main.sh`](main.sh) | Einstiegspunkt und Orchestrierung der 4 Setup-Schritte (OS-Erkennung, Pakete, Netzwerk, `.venv` & systemd) |
| [`lib/`](lib/) | Modulare Shell-Bibliotheken ([`lib/README.md`](lib/README.md)) |

## Ausführen

```bash
bash setup.sh        # Interaktiv
bash setup.sh -y     # Mit Standardwerten ohne Rückfragen
```
