"""
stream_engine.py – Live-Streaming-Engine für Browser (mpegts.js) und VLC
========================================================================
Empfängt decodierte MPEG-TS-Pakete vom WISI Dongle über UDP, verteilt sie
gepuffert an aktive HTTP-Clients und leitet Chunks an die Aufnahme weiter.
"""
from __future__ import annotations

import logging
import queue
import shutil
import threading
import time
from typing import TYPE_CHECKING, Any

from ..core.models import ServiceEntry
from ..core.stream import stream
from .scheduler import RECORDINGS_DIR

if TYPE_CHECKING:
    from .streamer import DongleManager

log = logging.getLogger("wisi.ui.stream_engine")


class StreamEngine:
    """Verwaltet den aktiven UDP-Empfang und die Verteilung an HTTP-Clients."""

    def __init__(self, manager: DongleManager) -> None:
        self.manager = manager
        self.active_service: ServiceEntry | None = None
        self.stream_stop_event = threading.Event()
        self.stream_thread: threading.Thread | None = None
        self.stream_clients: list[queue.Queue[bytes]] = []
        self.stream_clients_lock = threading.Lock()
        self._op_lock = threading.RLock()
        self.stream_stats: dict[str, Any] = {
            "is_streaming": False,
            "channel_name": "",
            "prog_idx": 0,
            "kbps": 0.0,
            "bytes": 0,
            "blocks": 0,
            "elapsed": 0.0,
        }
        self.timeshift_file: Any = None
        self.timeshift_path = RECORDINGS_DIR / "_timeshift.ts"
        self.timeshift_lock = threading.Lock()

    def start_stream(self, prog_idx: int) -> bool:
        with self._op_lock:
            if not self.manager.tcp_sock:
                ok, _ = self.manager.connect()
                if not ok:
                    return False

            svc = next((s for s in self.manager.services if s.prog_idx == prog_idx), None)
            if svc is None:
                svc = ServiceEntry(
                    pat_index=0,
                    prog_idx=prog_idx,
                    service_id=0,
                    name=f"Kanal 0x{prog_idx:08X}",
                )

            if (
                self.active_service
                and self.active_service.prog_idx == prog_idx
                and self.stream_thread
                and self.stream_thread.is_alive()
            ):
                return True

            self.stop_stream()

            with self.timeshift_lock:
                if self.timeshift_file:
                    try:
                        self.timeshift_file.close()
                    except Exception:
                        pass
                try:
                    self.timeshift_path.parent.mkdir(parents=True, exist_ok=True)
                    self.timeshift_file = open(self.timeshift_path, "wb")  # noqa: SIM115
                except Exception as e:
                    log.warning("Konnte Timeshift-Puffer nicht öffnen: %s", e)
                    self.timeshift_file = None

            self.active_service = svc
            self.stream_stop_event.clear()
            self.stream_stats = {
                "is_streaming": True,
                "channel_name": svc.name,
                "prog_idx": svc.prog_idx,
                "kbps": 0.0,
                "bytes": 0,
                "blocks": 0,
                "elapsed": 0.0,
            }

            self.stream_thread = threading.Thread(
                target=self._run_stream_worker,
                args=(svc,),
                daemon=True,
            )
            self.stream_thread.start()
            return True

    def stop_stream(self) -> None:
        with self._op_lock:
            self.stream_stop_event.set()
            # Offene HTTP-Clients sofort aufwecken, damit StreamingResponses ohne Wartezeit beenden
            with self.stream_clients_lock:
                for q in self.stream_clients:
                    try:
                        q.put_nowait(b"")
                    except Exception:
                        pass
            if self.stream_thread:
                if self.stream_thread.is_alive():
                    self.stream_thread.join(timeout=3.0)
                self.stream_thread = None

            self.active_service = None
            self.stream_stats["is_streaming"] = False

            if self.manager.recording_active:
                self.manager.stop_recording()

            with self.timeshift_lock:
                if self.timeshift_file:
                    try:
                        self.timeshift_file.close()
                    except Exception:
                        pass
                    self.timeshift_file = None

            with self.stream_clients_lock:
                for q in self.stream_clients:
                    try:
                        q.put_nowait(b"")
                    except Exception:
                        pass
                self.stream_clients.clear()

    def _run_stream_worker(self, svc: ServiceEntry) -> None:
        def on_chunk(chunk: bytes) -> None:
            if self.stream_stop_event.is_set():
                return
            with self.stream_clients_lock:
                for q in list(self.stream_clients):
                    try:
                        if q.qsize() > 200:
                            try:
                                q.get_nowait()
                            except queue.Empty:
                                pass
                        q.put_nowait(chunk)
                    except Exception:
                        pass

            self.manager.scheduler.write_chunk(chunk)
            with self.timeshift_lock:
                if self.timeshift_file:
                    try:
                        self.timeshift_file.write(chunk)
                        self.timeshift_file.flush()
                    except Exception:
                        pass

        def on_status(stats: dict[str, object]) -> None:
            self.stream_stats.update(stats)
            if "elapsed_seconds" in stats:
                self.stream_stats["elapsed"] = stats["elapsed_seconds"]
            self.stream_stats["is_streaming"] = True

        sock = self.manager.tcp_sock
        if sock is None:
            self.stream_stats["is_streaming"] = False
            return

        try:
            stream(
                tcp_sock=sock,
                lock=self.manager.lock,
                svc=svc,
                output_path="",
                duration_s=0.0,
                keepalive_active=True,
                decrypt_after=False,
                stop_event=self.stream_stop_event,
                chunk_callback=on_chunk,
                status_callback=on_status,
                live_decrypt=True,
            )
        except Exception as e:
            log.error("Streaming-Thread-Fehler: %s", e)
        finally:
            self.stream_stats["is_streaming"] = False

    def subscribe_client(self) -> queue.Queue[bytes]:
        q: queue.Queue[bytes] = queue.Queue(maxsize=300)
        with self.stream_clients_lock:
            self.stream_clients.append(q)
        return q

    def unsubscribe_client(self, q: queue.Queue[bytes]) -> None:
        with self.stream_clients_lock:
            if q in self.stream_clients:
                self.stream_clients.remove(q)

    def save_timeshift_as_recording(self) -> tuple[bool, str]:
        """Sichert den aktuellen Timeshift-Puffer als eigenständige Aufnahme."""
        with self.timeshift_lock:
            if self.timeshift_file:
                try:
                    self.timeshift_file.flush()
                except Exception:
                    pass
        if not self.timeshift_path.is_file() or self.timeshift_path.stat().st_size == 0:
            return False, "Kein aktiver Timeshift-Puffer vorhanden"

        svc_name = self.active_service.name if self.active_service else "Timeshift"
        safe_name = "".join(c if c.isalnum() or c in " -_" else "_" for c in svc_name)
        timestamp = time.strftime("%Y%m%d_%H%M%S")
        target_ts = self.timeshift_path.parent / f"{safe_name}_Timeshift_{timestamp}.ts"

        try:
            shutil.copyfile(self.timeshift_path, target_ts)
            log.info("Timeshift gespeichert: %s", target_ts)
            return True, f"Timeshift als Aufnahme gespeichert: {target_ts.name}"
        except Exception as e:
            return False, f"Konnte Timeshift nicht sichern: {e}"
