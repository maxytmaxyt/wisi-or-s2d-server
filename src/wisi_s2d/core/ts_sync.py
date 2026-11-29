"""
ts_sync.py – Hilfsfunktionen zur Synchronisation und Validierung von MPEG-TS-Paketen
===================================================================================
Überprüft Sequenznummern von UDP-Datagrammen und sucht 0x47-Sync-Bytes
für exakte 188-Byte-Paketausrichtung.
"""
from __future__ import annotations

from ..protocol import protocol


def align_ts_packets(
    data: bytes,
    last_seq: int,
    prev_payload: bytes | None = None,
) -> tuple[bytes, int, bool]:
    """
    Extrahiert aus einem empfangenen UDP-Block ausgerichtete TS-Pakete.

    Rückgabe:
        (ts_chunk, new_last_seq, retry_needed)
        - ts_chunk: Extrahierte Roh-TS-Pakete (Vielfaches von 188 Bytes)
        - new_last_seq: Aktualisierte Sequenznummer
        - retry_needed: True wenn Paket verworfen werden muss und Retry nötig ist
    """
    if len(data) < protocol.TS_PKT_SIZE * 4:
        return b"", last_seq, True

    if len(data) >= protocol.UDP_REQUEST_LEN + 64:
        extra = data[protocol.UDP_REQUEST_LEN : protocol.UDP_REQUEST_LEN + 64]
        seq = extra[12]
        has_extracsw = extra[:8] == b"EXTRACSW"
        payload = data[:protocol.UDP_REQUEST_LEN]

        # Einige Dongle-Firmwares (u. a. WISI OR S2D über LAN) schreiben keinen
        # Blockzähler in extra[12] (dort steht dauerhaft 0x00, ohne "EXTRACSW"-Header).
        # Sequenzprüfung daher nur anwenden, wenn EXTRACSW oder ein Zähler != 0 aktiv ist;
        # andernfalls Duplikate über Payload-Vergleich erkennen.
        if has_extracsw or seq != 0 or last_seq > 0:
            if last_seq < 0:
                last_seq = seq
            else:
                diff = (seq - last_seq) & 0xFF
                if 1 <= diff < 128:
                    last_seq = seq
                else:
                    # Duplikat oder Rücksprung: Block verwerfen
                    return b"", last_seq, True
        else:
            last_seq = 0
            if prev_payload is not None and payload == prev_payload:
                return b"", last_seq, True
    elif len(data) > protocol.UDP_REQUEST_LEN:
        payload = data[:protocol.UDP_REQUEST_LEN]
        if prev_payload is not None and payload == prev_payload:
            return b"", last_seq, True
    else:
        payload = data
        if prev_payload is not None and payload == prev_payload:
            return b"", last_seq, True

    sync_offset = payload.find(bytes([protocol.TS_SYNC]))
    while sync_offset >= 0:
        if (
            sync_offset + 3 * protocol.TS_PKT_SIZE < len(payload)
            and all(
                payload[sync_offset + i * protocol.TS_PKT_SIZE] == protocol.TS_SYNC
                for i in range(4)
            )
        ):
            break
        sync_offset = payload.find(bytes([protocol.TS_SYNC]), sync_offset + 1)

    if sync_offset < 0:
        return b"", last_seq, True

    ts_data = payload[sync_offset:]
    complete_len = len(ts_data) - len(ts_data) % protocol.TS_PKT_SIZE
    if complete_len == 0:
        return b"", last_seq, True

    return ts_data[:complete_len], last_seq, False
