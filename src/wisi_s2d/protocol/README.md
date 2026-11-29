# src/wisi_s2d/protocol/ – APIX / USBC Protokollschicht

Kapselt das USB-BOT-über-TCP/UDP-Framing (`USBC` 31 B CBW / `USBS` 13 B CSW) des WISI OR S2D Dongles.

## Dateien

| Datei | Verantwortlichkeit |
|---|---|
| [`protocol.py`](protocol.py) | Konstanten (`TCP_PORT=8802`, `UDP_PORT=8800`, `UDP_REQUEST_LEN=48128`), `build_usbc()` & TCP/UDP-Befehlsbuilder |
| [`connection.py`](connection.py) | `recv_exactly()`, `send_recv()`, `connect()`, `disconnect()` über TCP Port 8802 |
| [`keepalive.py`](keepalive.py) | `_keepalive_worker()` – periodischer `0xF6/0x16`-Ping & Verbindungsabbruch-Signal (`on_dead`) |
| `__init__.py` | Paket-Marker |
