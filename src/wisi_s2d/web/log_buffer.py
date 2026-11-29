"""
log_buffer.py – In-Memory Ring-Buffer Logger für die System-Diagnose im Web-UI
==============================================================================
Sammelt die letzten Log-Meldungen der `wisi.*`-Logger für `GET /api/logs`.
"""
from __future__ import annotations

from collections import deque
import logging
import threading


class RingLogHandler(logging.Handler):
    """Thread-sicherer Ringpuffer für die letzten N Log-Zeilen."""

    def __init__(self, maxlen: int = 150) -> None:
        super().__init__()
        self._buf: deque[str] = deque(maxlen=maxlen)
        self._lock = threading.Lock()
        self.setFormatter(
            logging.Formatter("%(asctime)s  %(levelname)-7s  %(name)s: %(message)s", "%H:%M:%S")
        )

    def emit(self, record: logging.LogRecord) -> None:
        try:
            msg = self.format(record)
            with self._lock:
                self._buf.append(msg)
        except Exception:
            self.handleError(record)

    def get_lines(self, limit: int = 100) -> list[str]:
        with self._lock:
            items = list(self._buf)
        return items[-max(1, limit):]


ring_handler = RingLogHandler(maxlen=200)


def install_ring_handler() -> None:
    """Hängt den Ringpuffer einmalig an den `wisi`-Basislogger."""
    root_wisi = logging.getLogger("wisi")
    if ring_handler not in root_wisi.handlers:
        root_wisi.addHandler(ring_handler)
        if root_wisi.level == logging.NOTSET:
            root_wisi.setLevel(logging.INFO)
