"""
ts_probe.py – Schnelle MPEG-TS PAT/PMT-Analyse im Speicher
===========================================================
Erkennt anhand von PAT (PID 0x0000) und PMT die Video- und Audio-Codecs
eines Live-Streams in < 1 ms ohne externen Prozess-Aufruf.
"""
from __future__ import annotations

from dataclasses import dataclass

from ..protocol import protocol

# Bekannte MPEG-TS Stream-Type-Konstanten (ISO/IEC 13818-1)
_VIDEO_CODECS: dict[int, str] = {
    0x01: "mpeg1",
    0x02: "mpeg2",
    0x10: "mpeg4",
    0x1B: "h264",
    0x24: "hevc",
}

_AUDIO_CODECS: dict[int, str] = {
    0x03: "mp2",
    0x04: "mp2",
    0x0F: "aac",
    0x11: "aac",
    0x81: "ac3",
}


@dataclass(frozen=True)
class TsStreamInfo:
    """Erkannte Video-/Audio-Codecs aus einer MPEG-TS PMT."""

    video_codec: str | None = None
    audio_codec: str | None = None
    pmt_pid: int | None = None


def _extract_section(pkt: bytes) -> bytes | None:
    """Extrahiert die PSI-Sektion (ab Table-ID) aus einem TS-Paket mit PUSI=1."""
    if len(pkt) < protocol.TS_PKT_SIZE or pkt[0] != protocol.TS_SYNC:
        return None
    pusi = (pkt[1] & 0x40) != 0
    if not pusi:
        return None
    adapt = (pkt[3] >> 4) & 0x03
    if adapt not in (1, 3):
        return None
    off = 4
    if adapt == 3:
        off += 1 + pkt[4]
    if off >= protocol.TS_PKT_SIZE:
        return None
    pointer = pkt[off]
    sec_start = off + 1 + pointer
    if sec_start + 3 > protocol.TS_PKT_SIZE:
        return None
    return pkt[sec_start:]


def _parse_pat_pmt_pids(sec: bytes, target_sid: int = 0) -> list[int]:
    """Parst eine PAT-Sektion (table_id 0x00) und liefert PMT-PIDs."""
    if len(sec) < 8 or sec[0] != 0x00:
        return []
    sec_len = ((sec[1] & 0x0F) << 8) | sec[2]
    end = min(len(sec), 3 + sec_len - 4)
    pos = 8
    matched: list[int] = []
    fallback: list[int] = []
    while pos + 4 <= end:
        prog_num = (sec[pos] << 8) | sec[pos + 1]
        pid = ((sec[pos + 2] & 0x1F) << 8) | sec[pos + 3]
        if prog_num != 0:
            if target_sid and prog_num == target_sid:
                matched.append(pid)
            else:
                fallback.append(pid)
        pos += 4
    return matched or fallback


def _parse_pmt_codecs(sec: bytes) -> tuple[str | None, str | None]:
    """Parst eine PMT-Sektion (table_id 0x02) und liefert (video_codec, audio_codec)."""
    if len(sec) < 12 or sec[0] != 0x02:
        return None, None
    sec_len = ((sec[1] & 0x0F) << 8) | sec[2]
    end = min(len(sec), 3 + sec_len - 4)
    prog_info_len = ((sec[10] & 0x0F) << 8) | sec[11]
    pos = 12 + prog_info_len

    video_codec: str | None = None
    audio_codec: str | None = None
    while pos + 5 <= end:
        stype = sec[pos]
        es_info_len = ((sec[pos + 3] & 0x0F) << 8) | sec[pos + 4]
        if stype in _VIDEO_CODECS and video_codec is None:
            video_codec = _VIDEO_CODECS[stype]
        elif stype in _AUDIO_CODECS and audio_codec is None:
            audio_codec = _AUDIO_CODECS[stype]
        elif stype == 0x06 and audio_codec is None:
            # Private PES data (häufig AC-3 / E-AC-3 Descriptor 0x6A / 0x7A)
            desc = sec[pos + 5 : min(end, pos + 5 + es_info_len)]
            if b"\x6a" in desc or b"\x7a" in desc:
                audio_codec = "ac3"
        pos += 5 + es_info_len
    return video_codec, audio_codec


def probe_ts_codecs(data: bytes, service_id: int = 0) -> TsStreamInfo | None:
    """
    Durchsucht rohe MPEG-TS-Daten nach PAT & PMT und gibt `TsStreamInfo` zurück,
    sobald eine PMT gefunden wurde (sonst `None`).
    """
    n_pkts = len(data) // protocol.TS_PKT_SIZE
    pmt_pids: set[int] = set()
    pmt_sections: list[tuple[int, bytes]] = []

    for i in range(n_pkts):
        off = i * protocol.TS_PKT_SIZE
        pkt = data[off : off + protocol.TS_PKT_SIZE]
        if pkt[0] != protocol.TS_SYNC:
            continue
        pid = ((pkt[1] & 0x1F) << 8) | pkt[2]
        if pid == 0x0000:
            sec = _extract_section(pkt)
            if sec:
                pmt_pids.update(_parse_pat_pmt_pids(sec, target_sid=service_id))
        elif pid != 0x1FFF:
            sec = _extract_section(pkt)
            if sec and sec[0] == 0x02:
                pmt_sections.append((pid, sec))

    if not pmt_pids:
        return None

    for pid, sec in pmt_sections:
        if pid in pmt_pids:
            v_codec, a_codec = _parse_pmt_codecs(sec)
            if v_codec is not None or a_codec is not None:
                return TsStreamInfo(video_codec=v_codec, audio_codec=a_codec, pmt_pid=pid)

    return None
