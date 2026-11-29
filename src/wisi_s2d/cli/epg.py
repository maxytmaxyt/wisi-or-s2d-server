"""EPG-Daten des Dongles abrufen und als JSON speichern."""
from __future__ import annotations

import argparse
import json
import logging
import re
import struct
import sys
import threading
import xml.etree.ElementTree as ET
from collections.abc import Sequence
from datetime import date, timedelta
from pathlib import Path

# Allow `python src/wisi_s2d/cli/epg.py` without installing the package:
_src = str(Path(__file__).resolve().parents[2])
_pkg = str(Path(__file__).resolve().parent)
sys.path = [p for p in sys.path if Path(p).resolve() != Path(_pkg).resolve()]
if _src not in sys.path:
    sys.path.insert(0, _src)
if not __package__:
    __package__ = "wisi_s2d.cli"

from ..core.models import ServiceEntry
from ..protocol import protocol
from ..protocol.keepalive import _keepalive_worker
from .common import DEFAULT_IP, load_services

log = logging.getLogger("wisi.epg")
_MJD_EPOCH = date(1858, 11, 17)


def normalize_epg_date(raw_date: str) -> str:
    """Konvertiert DVB Modified Julian Date (z. B. '61358') nach ISO YYYY-MM-DD."""
    s = raw_date.strip()
    if s.isdigit() and 40000 <= int(s) <= 99999:
        return (_MJD_EPOCH + timedelta(days=int(s))).isoformat()
    return s


# ---------------------------------------------------------------------------
# EPG laden (0xF6/0x30 + 0xF6/0x31)
# ---------------------------------------------------------------------------
def _fetch_epg_for_service(
    sock,
    lock: threading.Lock | threading.RLock,
    svc: ServiceEntry,
) -> list[dict]:
    """Lädt EPG-XML für einen Dienst. Gibt Liste von Event-Dicts zurück."""
    with lock:
        r = protocol.send_recv(sock, protocol.cmd_epg_size(svc.prog_idx), 6, "0x30 epg-size")
    if len(r) < 6:
        return []
    size = struct.unpack(">I", r[2:6])[0]
    if size == 0:
        return []

    with lock:
        r = protocol.send_recv(
            sock, protocol.cmd_epg_data(svc.prog_idx, 0, size), size, "0x31 epg-data"
        )
    xml_bytes = r[:size]
    start = xml_bytes.find(b"<")
    if start < 0:
        return []
    try:
        text = xml_bytes[start:].rstrip(b"\x00").decode("utf-8", errors="replace")
        try:
            root = ET.fromstring(text)
        except ET.ParseError:
            sanitized = re.sub(
                r"&(?!(?:amp|lt|gt|quot|apos|#\d+|#x[0-9a-fA-F]+);)",
                "&amp;",
                text,
            )
            root = ET.fromstring(sanitized)
    except ET.ParseError:
        return []

    events = []
    for ch_el in root.findall("ch"):
        for evt_el in ch_el.findall("evt"):
            events.append({
                "event_id": int(evt_el.get("id", 0)),
                "title": evt_el.get("des", ""),
                "date": normalize_epg_date(evt_el.get("date", "")),
                "time": evt_el.get("time", ""),
                "duration": evt_el.get("dur", ""),
            })
    return events


def _sanitize_xml(text: str) -> str:
    return re.sub(
        r"&(?!(?:amp|lt|gt|quot|apos|#\d+|#x[0-9a-fA-F]+);)",
        "&amp;",
        text,
    )


def fetch_event_description(
    sock,
    lock: threading.Lock | threading.RLock,
    prog_idx: int,
    event_id: int = 0,
) -> str:
    """Lädt die Langbeschreibung eines EPG-Events über 0xF6/0x35 + 0xF6/0x36."""
    with lock:
        r = protocol.send_recv(
            sock,
            protocol.cmd_evtdesc_size(prog_idx, event_id),
            6,
            "0x35 evtdesc-size",
        )
    if len(r) < 6:
        return ""
    size = struct.unpack(">I", r[2:6])[0]
    if size <= 0 or size > 256 * 1024:
        return ""

    with lock:
        raw = protocol.send_recv(
            sock,
            protocol.cmd_evtdesc_data(prog_idx, size, event_id),
            size,
            "0x36 evtdesc-data",
        )
    text = raw[:size].rstrip(b"\x00").decode("utf-8", errors="replace").strip()
    if not text:
        return ""
    if "<" in text and ">" in text:
        xml_part = text[text.find("<") :]
        try:
            root = ET.fromstring(_sanitize_xml(xml_part))
            parts: list[str] = []
            for elem in root.iter():
                for attr in ("des", "desc", "detail", "text"):
                    val = (elem.get(attr) or "").strip()
                    if val and val not in parts:
                        parts.append(val)
                if elem.text and elem.text.strip():
                    val = elem.text.strip()
                    if val not in parts:
                        parts.append(val)
            if parts:
                return "\n".join(parts)
        except ET.ParseError:
            pass
    return text


def enrich_with_epg(
    sock,
    lock: threading.Lock | threading.RLock,
    services: list[ServiceEntry],
    stop_event: threading.Event,
) -> dict[int, list[dict]]:
    """Lädt EPG für alle Dienste. Gibt {service_id: [events]} zurück."""
    result: dict[int, list[dict]] = {}
    for i, svc in enumerate(services):
        if stop_event.is_set():
            break
        events = _fetch_epg_for_service(sock, lock, svc)
        if events:
            result[svc.service_id] = events
        if (i + 1) % 10 == 0:
            log.info(
                "EPG: %d/%d Dienste abgefragt (%d mit Daten)",
                i + 1, len(services), len(result),
            )
    return result


# ---------------------------------------------------------------------------
# run / main
# ---------------------------------------------------------------------------
def run(ip: str, output: str, limit: int | None = None) -> int:
    if limit is not None and limit < 1:
        raise ValueError("--limit muss mindestens 1 sein.")
    services = load_services(ip)
    if limit is not None:
        services = services[:limit]

    sock = protocol.connect(ip)
    if sock is None:
        raise ConnectionError(f"Verbindung zu {ip}:8802 fehlgeschlagen.")

    lock = threading.Lock()
    stop = threading.Event()
    keepalive = threading.Thread(
        target=_keepalive_worker, args=(sock, lock, stop), daemon=True
    )
    keepalive.start()
    try:
        events_by_service = enrich_with_epg(sock, lock, services, threading.Event())
    finally:
        stop.set()
        keepalive.join(timeout=4.0)
        protocol.disconnect(sock)

    payload = {
        "device_ip": ip,
        "service_count": len(services),
        "services_with_epg": len(events_by_service),
        "channels": [
            {
                "pat_index": svc.pat_index,
                "service_id": svc.service_id,
                "prog_idx": svc.prog_idx,
                "name": svc.name,
                "events": events_by_service.get(svc.service_id, []),
            }
            for svc in services
        ],
    }
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    if output == "-":
        print(text)
    else:
        Path(output).write_text(text + "\n", encoding="utf-8")
        print(f"EPG für {len(services)} Sender nach {output} gespeichert.")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ip", default=DEFAULT_IP, help="IP-Adresse des Dongles")
    parser.add_argument("--output", default="epg.json", help="Zieldatei oder - für stdout")
    parser.add_argument("--limit", type=int, help="Nur die ersten N Sender abfragen")
    args = parser.parse_args(argv)
    try:
        return run(args.ip, args.output, args.limit)
    except (ConnectionError, OSError, ValueError) as exc:
        log.error("%s", exc)
        return 1


if __name__ == "__main__":
    sys.exit(main())
