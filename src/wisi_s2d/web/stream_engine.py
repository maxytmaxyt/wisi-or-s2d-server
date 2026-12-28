"""
stream_engine.py – Live-Streaming-Engine für Browser (mpegts.js) und VLC
========================================================================
Empfängt decodierte MPEG-TS-Pakete vom WISI Dongle über UDP, verteilt sie
gepuffert an aktive HTTP-Clients und leitet Chunks an die Aufnahme weiter.
"""
from __future__ import annotations

import logging
import os
from pathlib import Path
import queue
import shutil
import threading
import time
from typing import TYPE_CHECKING, Any

from ..core.models import ServiceEntry
from ..core.stream import stream
from ..core.ts_probe import TsStreamInfo
from ..protocol import protocol
from .scheduler import RECORDINGS_DIR

if TYPE_CHECKING:
    from .streamer import DongleManager

log = logging.getLogger("wisi.ui.stream_engine")

TIMESHIFT_MAX_BYTES = 256 * 1024 * 1024
TIMESHIFT_TRIM_KEEP_BYTES = 128 * 1024 * 1024
MIN_FREE_DISK_BYTES = 300 * 1024 * 1024
IDLE_AUTO_STOP_SECONDS = 45.0


def select_timeshift_location(fallback_dir: Path | None = None) -> tuple[Path, bool, int]:
    """Wählt unter Linux bevorzugt /dev/shm (RAM-Disk) gegen Flash-/eMMC-Verschleiß."""
    base_fallback = fallback_dir or RECORDINGS_DIR
    if os.name != "nt":
        shm = Path("/dev/shm")
        if shm.is_dir() and os.access(shm, os.W_OK | os.X_OK):
            try:
                free = shutil.disk_usage(shm).free
                if free >= 200 * 1024 * 1024:
                    cap = min(TIMESHIFT_MAX_BYTES, max(64 * 1024 * 1024, free // 3))
                    ram_dir = shm / "wisi_timeshift"
                    ram_dir.mkdir(parents=True, exist_ok=True)
                    return ram_dir / "_timeshift.ts", True, cap
            except OSError:
                pass
    return base_fallback / "_timeshift.ts", False, TIMESHIFT_MAX_BYTES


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
        self.codec_cache: dict[int, TsStreamInfo] = {}
        self.stream_stats: dict[str, Any] = {
            "is_streaming": False,
            "channel_name": "",
            "prog_idx": 0,
            "kbps": 0.0,
            "bytes": 0,
            "blocks": 0,
            "elapsed": 0.0,
            "pipeline": "",
        }
        self.timeshift_file: Any = None
        ts_path, ts_ram, ts_cap = select_timeshift_location()
        self.timeshift_path = ts_path
        self.timeshift_in_ram: bool = ts_ram
        self.timeshift_max_bytes: int = ts_cap
        self.timeshift_lock = threading.Lock()
        self._timeshift_bytes = 0
        self._timeshift_disk_full = False
        self.idle_auto_stop_sec: float = IDLE_AUTO_STOP_SECONDS
        self._last_client_seen_at: float = time.monotonic()
        self._last_idle_chk_at: float = 0.0
        if self.timeshift_path.is_file():
            try:
                self.timeshift_path.unlink()
            except OSError:
                pass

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
            if self.manager.dongle_proxy is not None:
                self.manager.dongle_proxy.clear_active_stream()

            with self.timeshift_lock:
                if self.timeshift_file:
                    try:
                        self.timeshift_file.close()
                    except Exception:
                        pass
                self._timeshift_bytes = 0
                self._timeshift_disk_full = False
                try:
                    self.timeshift_path.parent.mkdir(parents=True, exist_ok=True)
                    free_bytes = shutil.disk_usage(self.timeshift_path.parent).free
                    if free_bytes >= MIN_FREE_DISK_BYTES:
                        self.timeshift_file = open(self.timeshift_path, "wb")  # noqa: SIM115
                    else:
                        self._timeshift_disk_full = True
                        self.timeshift_file = None
                        log.warning("Weniger als 300 MB frei – Timeshift-Puffer pausiert.")
                except Exception as e:
                    log.warning("Konnte Timeshift-Puffer nicht öffnen: %s", e)
                    self.timeshift_file = None

            self.active_service = svc
            self._last_client_seen_at = time.monotonic()
            self._last_idle_chk_at = 0.0
            self.stream_stop_event.clear()
            self.stream_stats = {
                "is_streaming": True,
                "channel_name": svc.name,
                "prog_idx": svc.prog_idx,
                "kbps": 0.0,
                "bytes": 0,
                "blocks": 0,
                "elapsed": 0.0,
                "pipeline": "",
            }

            self.manager.ch_mgr.ensure_epg_for_service_async(svc)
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
                    self.stream_thread.join(timeout=1.5)
                self.stream_thread = None

            self.active_service = None
            self.stream_stats.update({
                "is_streaming": False,
                "channel_name": "",
                "prog_idx": 0,
                "kbps": 0.0,
                "bytes": 0,
                "blocks": 0,
                "elapsed": 0.0,
                "pipeline": "",
            })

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

    def _has_active_consumers(self) -> bool:
        with self.stream_clients_lock:
            if len(self.stream_clients) > 0:
                return True
        if self.manager.recording_active:
            return True
        hls_mgr = getattr(self.manager, "hls_mgr", None)
        if hls_mgr is not None:
            sess = getattr(hls_mgr, "_live_session", None)
            if sess is not None and not getattr(sess, "stopped", True):
                return True
        return False

    def _check_idle_timeout(self) -> None:
        now = time.monotonic()
        if (now - self._last_idle_chk_at) < 1.0:
            return
        self._last_idle_chk_at = now
        if self._has_active_consumers():
            self._last_client_seen_at = now
            return
        if self.idle_auto_stop_sec > 0 and (now - self._last_client_seen_at) >= self.idle_auto_stop_sec:
            log.info(
                "Keine aktiven Stream-Clients seit %.0f s – stoppe Leerlauf-Stream automatisch.",
                now - self._last_client_seen_at,
            )
            self.stream_stop_event.set()
            threading.Thread(target=self.stop_stream, daemon=True, name="wisi-idle-stop").start()

    def _run_stream_worker(self, svc: ServiceEntry) -> None:
        def on_chunk(chunk: bytes) -> None:
            if self.stream_stop_event.is_set():
                return
            self._check_idle_timeout()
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
                if self.timeshift_file and not self._timeshift_disk_full:
                    try:
                        if self._timeshift_bytes % (5 * 1024 * 1024) < len(chunk):
                            if shutil.disk_usage(self.timeshift_path.parent).free < MIN_FREE_DISK_BYTES:
                                self._timeshift_disk_full = True
                                self.timeshift_file.close()
                                self.timeshift_file = None
                                log.warning("Speicher < 300 MB – Timeshift-Puffer gestoppt.")
                                return
                        self.timeshift_file.write(chunk)
                        self._timeshift_bytes += len(chunk)
                        if self._timeshift_bytes >= self.timeshift_max_bytes:
                            self._rotate_timeshift_locked()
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
            with self.stream_clients_lock:
                for q in list(self.stream_clients):
                    try:
                        q.put_nowait(b"")
                    except Exception:
                        pass

    def subscribe_client(self) -> queue.Queue[bytes]:
        q: queue.Queue[bytes] = queue.Queue(maxsize=300)
        with self.stream_clients_lock:
            self.stream_clients.append(q)
        self._last_client_seen_at = time.monotonic()
        return q

    def unsubscribe_client(self, q: queue.Queue[bytes]) -> None:
        with self.stream_clients_lock:
            if q in self.stream_clients:
                self.stream_clients.remove(q)
            empty = len(self.stream_clients) == 0
        if empty:
            self._last_client_seen_at = time.monotonic()

    def _rotate_timeshift_locked(self) -> None:
        """Begrenzt den Timeshift-Puffer auf TIMESHIFT_MAX_BYTES (188B-TS-aligned)."""
        if not self.timeshift_file:
            return
        try:
            self.timeshift_file.flush()
            self.timeshift_file.close()
            self.timeshift_file = None
            keep = TIMESHIFT_TRIM_KEEP_BYTES - (TIMESHIFT_TRIM_KEEP_BYTES % protocol.TS_PKT_SIZE)
            tmp_path = self.timeshift_path.with_suffix(".tmp")
            with self.timeshift_path.open("rb") as fin:
                fin.seek(max(0, self.timeshift_path.stat().st_size - keep))
                tail = fin.read()
            offset = len(tail) % protocol.TS_PKT_SIZE
            if offset:
                tail = tail[offset:]
            tmp_path.write_bytes(tail)
            tmp_path.replace(self.timeshift_path)
            self._timeshift_bytes = len(tail)
            self.timeshift_file = open(self.timeshift_path, "ab")  # noqa: SIM115
            log.info("Timeshift-Puffer rotiert (%.1f MB behalten).", len(tail) / 1_048_576)
        except Exception as exc:
            log.warning("Timeshift-Rotation fehlgeschlagen: %s", exc)
            self._timeshift_bytes = 0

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
        active_dir = RECORDINGS_DIR
        sched = getattr(self.manager, "scheduler", None)
        if sched is not None and hasattr(sched, "get_active_recordings_dir"):
            active_dir = sched.get_active_recordings_dir()
        active_dir.mkdir(parents=True, exist_ok=True)
        target_ts = active_dir / f"{safe_name}_Timeshift_{timestamp}.ts"

        try:
            shutil.copyfile(self.timeshift_path, target_ts)
            log.info("Timeshift gespeichert: %s", target_ts)
            return True, f"Timeshift als Aufnahme gespeichert: {target_ts.name}"
        except Exception as e:
            return False, f"Konnte Timeshift nicht sichern: {e}"
