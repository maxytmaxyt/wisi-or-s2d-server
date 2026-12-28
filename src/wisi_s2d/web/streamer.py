"""
streamer.py – Hintergrund-Streaming-Engine und Gerätesteuerung für die WISI Web-UI
==================================================================================
DongleManager – Verwaltet TCP/UDP-Verbindungen, Senderliste, EPG, Tuner-Suchlauf,
                Live-Streaming über HTTP (für Browser-Player & VLC) und Aufnahmen.
"""
from __future__ import annotations

from collections.abc import Callable
import logging
from pathlib import Path
import queue
import socket
import threading
import time
from typing import Any

from ..protocol.keepalive import _keepalive_worker
from ..core.models import Channel, ServiceEntry
from ..protocol import protocol
from ..core.scan import fetch_dongle_info
from .auto_timers import AutoTimerManager
from .channels_mgr import ChannelManager
from .dongle_proxy import DongleProxyServer
from .hls import HlsManager
from .notifications import NotificationManager
from .playlist import generate_m3u_playlist
from .power import PowerManager
from .satip import SatIpServer
from .scanner import TunerScanner
from .scheduler import RECORDINGS_DIR, TIMERS_FILE, RecordingScheduler, TimerEntry
from .settings_mgr import SettingsManager
from .stream_engine import StreamEngine

log = logging.getLogger("wisi.ui.streamer")


class DongleManager:
    """Zentrale Steuerungs- und Streaming-Klasse für die Web-Oberfläche."""

    def __init__(self, default_ip: str = protocol.DEFAULT_IP):
        self.ip = default_ip
        self.tcp_sock: socket.socket | None = None
        self.lock = threading.RLock()
        self.keepalive_stop = threading.Event()
        self.keepalive_thread: threading.Thread | None = None

        self.dongle_info: dict[str, object] = {
            "model_name": "WISI OR S2D",
            "tuner_type": 26,
            "tuner_name": "DVB-S2",
        }

        # Signal-Monitoring & 24/7 Watchdog
        self.signal_strength: int = 0
        self.signal_quality: int = 0
        self.signal_locked: bool = False
        self._signal_stop = threading.Event()
        self._signal_thread: threading.Thread | None = None
        self._keepalive_dead = threading.Event()
        self.auto_reconnect: bool = False
        self._manual_disconnect: bool = False
        self._reconnect_thread: threading.Thread | None = None
        self._reconnect_stop = threading.Event()

        # Subsysteme
        self.settings_mgr = SettingsManager()
        self.notifier = NotificationManager(self)
        self.power = PowerManager(self)
        self.ch_mgr = ChannelManager(self)
        self.scheduler = RecordingScheduler(self)
        self.auto_timers = AutoTimerManager(self)
        self.ch_mgr.on_epg_updated = lambda: self.auto_timers.scan_epg_and_schedule()
        self.scanner = TunerScanner(self)
        self.engine = StreamEngine(self)
        self.hls_mgr = HlsManager(self)
        self.dongle_proxy: DongleProxyServer | None = None
        self.satip_server: SatIpServer | None = None
        self.https_enabled: bool = False
        self.https_port: int = 0
        self.started_at: float = time.time()
        self._https_reload_cb: Callable[[], bool] | None = None

    def reload_https(self) -> bool:
        cb = self._https_reload_cb
        if cb is None:
            return False
        try:
            return bool(cb())
        except Exception as exc:
            log.warning("HTTPS-Reload fehlgeschlagen: %s", exc)
            return False

    def get_https_status(self) -> dict[str, Any]:
        return {
            "enabled": self.https_enabled,
            "port": self.https_port,
            "external_host": self.settings_mgr.settings.external_host,
        }

    def start_dongle_proxy(self, bind_host: str = "0.0.0.0") -> bool:
        """Startet den Virtuellen WISI-Dongle-Proxy (TCP 8802 / UDP 8800) für App-Clients."""
        if self.dongle_proxy is None:
            self.dongle_proxy = DongleProxyServer(self, bind_host=bind_host)
        return self.dongle_proxy.start()

    def stop_dongle_proxy(self) -> None:
        """Stoppt den Virtuellen Dongle-Proxy sauber."""
        if self.dongle_proxy is not None:
            self.dongle_proxy.stop()

    def disconnect_dongle_proxy_clients(self) -> int:
        if self.dongle_proxy is None:
            return 0
        return self.dongle_proxy.disconnect_clients()

    def get_dongle_proxy_status(self) -> dict[str, Any]:
        """Liefert den aktuellen Status des Virtuellen Dongle-Proxys."""
        if self.dongle_proxy is None:
            return {
                "enabled": False,
                "running": False,
                "tcp_port": protocol.TCP_PORT,
                "udp_port": protocol.UDP_PORT,
                "client_connected": False,
                "client_ip": "",
                "active_channel": "",
                "prog_idx": 0,
                "udp_blocks": 0,
                "udp_bytes": 0,
                "kbps": 0.0,
                "streaming": False,
                "last_error": "",
            }
        return self.dongle_proxy.get_status()

    def start_satip(self, bind_host: str = "0.0.0.0", http_port: int = 8888, rtsp_port: int = 554) -> bool:
        if self.satip_server is None:
            self.satip_server = SatIpServer(self, bind_host=bind_host, rtsp_port=rtsp_port, http_port=http_port)
        return self.satip_server.start()

    def stop_satip(self) -> None:
        if self.satip_server is not None:
            self.satip_server.stop()

    def is_satip_streaming(self) -> bool:
        return self.satip_server is not None and self.satip_server.is_streaming()

    def get_satip_status(self) -> dict[str, Any]:
        if self.satip_server is None:
            return {"running": False, "rtsp_port": 0, "ssdp_active": False, "active_sessions": 0, "sessions": [], "rtp_packets": 0, "last_error": ""}
        return self.satip_server.get_status()

    def get_active_tuner_consumer(self) -> tuple[str, int]:
        """Liefert (aktueller_verbraucher, aktiver_prog_idx) für die Tuner-Prioritätsmatrix."""
        active_prog = self.active_service.prog_idx if self.active_service else 0
        if self.recording_active:
            return "timer", active_prog
        if self.is_satip_streaming() and self.satip_server is not None:
            sessions = self.satip_server.get_status().get("sessions", [])
            sat_prog = int(sessions[0].get("prog_idx", 0)) if sessions else active_prog
            return "satip", sat_prog
        proxy_st = self.get_dongle_proxy_status()
        if proxy_st.get("streaming"):
            return "app_proxy", int(proxy_st.get("prog_idx", 0))
        if self.stream_thread and self.stream_thread.is_alive():
            with self.engine.stream_clients_lock:
                if self.engine.stream_clients:
                    return "web_ui", active_prog
        return "", 0

    def can_preempt(self, requester: str, target_prog_idx: int = 0) -> tuple[bool, str]:
        """Prüft anhand der Prioritätsmatrix, ob `requester` den Tuner übernehmen darf."""
        current, cur_prog = self.get_active_tuner_consumer()
        if not current or current == requester:
            return True, ""
        if target_prog_idx and cur_prog and target_prog_idx == cur_prog:
            return True, ""
        prio = self.settings_mgr.settings.tuner_priority
        req_rank = prio.index(requester) if requester in prio else 99
        cur_rank = prio.index(current) if current in prio else 99
        if req_rank <= cur_rank:
            return True, ""
        labels = {"timer": "Timer-Aufnahme", "app_proxy": "App-Proxy", "satip": "SAT>IP", "web_ui": "Web-UI"}
        return False, f"Tuner durch höhere Priorität belegt ({labels.get(current, current)})."

    # -------------------------------------------------------------------------
    # Delegierte Eigenschaften & Methoden (Kanäle & EPG)
    # -------------------------------------------------------------------------
    @property
    def channels(self) -> list[Channel]:
        return self.ch_mgr.channels

    @channels.setter
    def channels(self, val: list[Channel]) -> None:
        self.ch_mgr.channels = val

    @property
    def services(self) -> list[ServiceEntry]:
        return self.ch_mgr.services

    @services.setter
    def services(self, val: list[ServiceEntry]) -> None:
        self.ch_mgr.services = val

    @property
    def epg_data(self) -> dict[int, list[dict]]:
        return self.ch_mgr.epg_data

    def refresh_channels(self) -> list[Channel]:
        return self.ch_mgr.refresh_channels()

    def refresh_epg(
        self,
        limit: int | None = None,
        *,
        prog_idxs: list[int] | None = None,
        query: str | None = None,
    ) -> dict[int, list[dict]]:
        return self.ch_mgr.refresh_epg(limit, prog_idxs=prog_idxs, query=query)

    # -------------------------------------------------------------------------
    # Delegierte Eigenschaften & Methoden (Streaming Engine)
    # -------------------------------------------------------------------------
    @property
    def active_service(self) -> ServiceEntry | None:
        return self.engine.active_service

    @active_service.setter
    def active_service(self, val: ServiceEntry | None) -> None:
        self.engine.active_service = val

    @property
    def stream_stats(self) -> dict[str, Any]:
        return self.engine.stream_stats

    @property
    def stream_thread(self) -> threading.Thread | None:
        return self.engine.stream_thread

    def start_stream(self, prog_idx: int) -> bool:
        return self.engine.start_stream(prog_idx)

    def stop_stream(self) -> None:
        self.hls_mgr.stop_live()
        self.engine.stop_stream()

    def subscribe_client(self) -> queue.Queue[bytes]:
        return self.engine.subscribe_client()

    def unsubscribe_client(self, q: queue.Queue[bytes]) -> None:
        self.engine.unsubscribe_client(q)

    # -------------------------------------------------------------------------
    # Delegierte Eigenschaften & Methoden (Aufnahmen & Timer)
    # -------------------------------------------------------------------------
    @property
    def recording_active(self) -> bool:
        return self.scheduler.recording_active

    @property
    def recording_path(self) -> Path | None:
        return self.scheduler.recording_path

    @property
    def recording_start_time(self) -> float:
        return self.scheduler.recording_start_time

    @property
    def recording_bytes(self) -> int:
        return self.scheduler.recording_bytes

    @property
    def timers(self) -> list[TimerEntry]:
        return self.scheduler.timers

    @property
    def timers_lock(self) -> threading.RLock:
        return self.scheduler.timers_lock

    @property
    def active_timer_id(self) -> str | None:
        return self.scheduler.active_timer_id

    def start_recording(self, prog_idx: int | None = None, filename: str | None = None) -> tuple[bool, str]:
        return self.scheduler.start_recording(prog_idx, filename)

    def stop_recording(self) -> tuple[bool, str]:
        return self.scheduler.stop_recording()

    def list_recordings(self, probe: bool = True) -> list[dict[str, Any]]:
        return self.scheduler.list_recordings(probe=probe)

    def delete_recording(self, filename: str, location: str = "", folder: str = "") -> tuple[bool, str]:
        return self.scheduler.delete_recording(filename, location=location, folder=folder)

    def add_timer(
        self,
        prog_idx: int,
        title: str = "",
        start_time: float = 0.0,
        duration_minutes: int = 60,
        repeat: str = "once",
    ) -> tuple[bool, str, TimerEntry | None]:
        return self.scheduler.add_timer(prog_idx, title, start_time, duration_minutes, repeat=repeat)

    def delete_timer(self, timer_id: str) -> tuple[bool, str]:
        return self.scheduler.delete_timer(timer_id)

    def list_timers(self) -> list[dict[str, Any]]:
        return self.scheduler.list_timers()

    # -------------------------------------------------------------------------
    # Delegierte Eigenschaften & Methoden (Tuner & Scan)
    # -------------------------------------------------------------------------
    @property
    def scan_in_progress(self) -> bool:
        return self.scanner.scan_in_progress

    @property
    def scan_status(self) -> dict[str, Any]:
        return self.scanner.scan_status

    def tune_transponder(
        self, freq_mhz: int, sr_ks: int = 22000, pol: str = "H", sat_lon: int = 192
    ) -> tuple[bool, str]:
        return self.scanner.tune_transponder(freq_mhz, sr_ks, pol, sat_lon)

    def start_scan(
        self, scan_type: int = 0, network_scan: bool = False, search_range: int = 0
    ) -> tuple[bool, str]:
        return self.scanner.start_scan(scan_type, network_scan, search_range)

    def stop_scan(self) -> tuple[bool, str]:
        return self.scanner.stop_scan()

    def generate_m3u(
        self,
        base_url: str,
        only_favorites: bool = False,
        *,
        only_fta: bool = False,
        channel_type: str = "all",
        only_hd: bool = False,
        stream_mode: str = "raw",
        auth_query: str = "",
    ) -> str:
        return generate_m3u_playlist(
            self.channels,
            self.services,
            base_url,
            favorites=self.ch_mgr.favorites,
            only_favorites=only_favorites,
            only_fta=only_fta,
            channel_type=channel_type,
            only_hd=only_hd,
            stream_mode=stream_mode,
            auth_query=auth_query,
        )

    # -------------------------------------------------------------------------
    # Verbindung
    # -------------------------------------------------------------------------
    def is_connected(self) -> bool:
        return self.tcp_sock is not None

    def get_dongle_info(self) -> dict[str, object]:
        """Liefert Dongle-Informationen und fragt sie bei Bedarf frisch ab."""
        if self.tcp_sock and not self.dongle_info.get("chip_id"):
            try:
                info = fetch_dongle_info(self.tcp_sock, self.lock)
                if info.get("chip_id") or info.get("sw_version"):
                    self.dongle_info = info
            except Exception as e:
                log.warning("Fehler beim Abruf der Dongle-Info: %s", e)
        return self.dongle_info

    def connect(self, ip: str | None = None) -> tuple[bool, str]:
        if ip:
            self.ip = ip.strip()

        self._manual_disconnect = False
        self._reconnect_stop.set()

        if self.tcp_sock is not None:
            self._disconnect_preserve_mode()

        with self.lock:
            if self.tcp_sock is not None:
                self._disconnect_internal()

            log.info("Verbinde mit WISI Dongle unter %s …", self.ip)
            sock = protocol.connect(self.ip)
            if sock is None:
                return False, f"TCP-Verbindung zu {self.ip}:8802 fehlgeschlagen"

            self.tcp_sock = sock
            self._keepalive_dead.clear()

            try:
                self.dongle_info = fetch_dongle_info(self.tcp_sock, self.lock)
            except Exception as exc:
                log.warning("Hardware-Info Abruf fehlgeschlagen: %s", exc)

            self.keepalive_stop.clear()
            self.keepalive_thread = threading.Thread(
                target=_keepalive_worker,
                args=(self.tcp_sock, self.lock, self.keepalive_stop, self._keepalive_dead),
                daemon=True,
            )
            self.keepalive_thread.start()

        self.refresh_channels()

        self._signal_stop.clear()
        self._signal_thread = threading.Thread(target=self._signal_monitor_loop, daemon=True)
        self._signal_thread.start()
        self.ch_mgr.start_idle_epg_crawler()
        self.notifier.notify("dongle_connected", "Dongle verbunden", f"Verbunden mit {self.ip}")

        return True, "Erfolgreich verbunden"

    def _disconnect_preserve_mode(self) -> None:
        self.stop_stream()
        self._signal_stop.set()
        self.keepalive_stop.set()
        with self.lock:
            self._disconnect_internal()

    def disconnect(self) -> None:
        self._manual_disconnect = True
        self._reconnect_stop.set()
        self.power.release_sleep_inhibitor()
        # Stream & Hintergrund-Loops außerhalb von self.lock stoppen, damit
        # stream_thread beim Senden von 0xF8/0x07 (cmd_stream_release) nicht
        # gegen self.lock blockiert.
        self._disconnect_preserve_mode()

    def _trigger_auto_reconnect(self) -> None:
        """Startet bei Verbindungsabbruch im 24/7-Betrieb eine Hintergrund-Wiederverbindung."""
        self.notifier.notify("dongle_disconnected", "Dongle getrennt", f"Verbindung zu {self.ip} verloren")
        self._disconnect_preserve_mode()
        if not self.auto_reconnect or self._manual_disconnect:
            return
        if self._reconnect_thread and self._reconnect_thread.is_alive():
            return
        self._reconnect_stop.clear()

        def _reconnect_worker() -> None:
            from ..cli import discovery

            log.warning("Dongle-Verbindung verloren – starte automatische Wiederverbindung …")
            while not self._reconnect_stop.wait(3.0):
                if self._manual_disconnect or self.tcp_sock is not None:
                    return
                ok, _ = self.connect(self.ip)
                if ok:
                    log.info("Auto-Reconnect erfolgreich (%s)", self.ip)
                    return
                try:
                    devs = discovery.discover_dongles(current_ip=self.ip)
                    if devs and not self._manual_disconnect:
                        ok2, _ = self.connect(str(devs[0]["ip"]))
                        if ok2:
                            log.info("Auto-Reconnect über Discovery erfolgreich (%s)", self.ip)
                            return
                except Exception as exc:
                    log.debug("Auto-Reconnect fehlgeschlagen: %s", exc)

        self._reconnect_thread = threading.Thread(target=_reconnect_worker, daemon=True)
        self._reconnect_thread.start()

    def _disconnect_internal(self) -> None:
        self.ch_mgr.stop_idle_epg_crawler()
        self.stop_stream()
        self.scanner.stop_monitor()
        self._signal_stop.set()
        if self._signal_thread is not None and threading.current_thread() is not self._signal_thread:
            self._signal_thread.join(timeout=2.0)
            self._signal_thread = None
        self.signal_locked = False
        self.signal_strength = 0
        self.signal_quality = 0

        if self.keepalive_thread is not None and threading.current_thread() is not self.keepalive_thread:
            self.keepalive_stop.set()
            self.keepalive_thread.join(timeout=2.0)
            self.keepalive_thread = None

        if self.tcp_sock is not None:
            protocol.disconnect(self.tcp_sock)
            self.tcp_sock = None

    def _signal_monitor_loop(self) -> None:
        consecutive_errors = 0
        while not self._signal_stop.is_set():
            self.power.check_wall_clock_resume()
            if not self.tcp_sock or self._keepalive_dead.is_set():
                if self._keepalive_dead.is_set() and not self._manual_disconnect:
                    threading.Thread(target=self._trigger_auto_reconnect, daemon=True).start()
                break
            try:
                with self.lock:
                    if not self.tcp_sock:
                        break
                    r = protocol.send_recv(self.tcp_sock, protocol.cmd_signal(), 17, "0x02 signal")
                if len(r) >= 5:
                    consecutive_errors = 0
                    strength = min(100, max(0, int(r[3])))
                    quality = min(100, max(0, int(r[4])))
                    self.signal_strength = strength
                    self.signal_quality = quality
                    # 0xF6/0x02 liefert r[2]=0x00 nach 0xF6/0x03-Tune auf WISI OR S2D;
                    # Lock ist aktiv, sobald Bit 0 gesetzt ist oder SNR/Qualität > 0.
                    self.signal_locked = bool(r[2] & 0x01) or quality > 0
                else:
                    consecutive_errors += 1
            except Exception as exc:
                consecutive_errors += 1
                log.debug("Signal-Poll fehlgeschlagen (%d): %s", consecutive_errors, exc)
            if consecutive_errors >= 3 and not self._manual_disconnect:
                threading.Thread(target=self._trigger_auto_reconnect, daemon=True).start()
                break
            if self._signal_stop.wait(2.5):
                break


__all__ = [
    "DongleManager",
    "RECORDINGS_DIR",
    "TIMERS_FILE",
    "TimerEntry",
]
