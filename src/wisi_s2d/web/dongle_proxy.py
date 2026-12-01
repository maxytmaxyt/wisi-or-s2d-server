"""
dongle_proxy.py – Virtueller WISI OR S2D Dongle-Proxy (TCP 8802 / UDP 8800)
===========================================================================
Ermöglicht es der offiziellen App (TV2Smart / WISI OR S2D), diesen Server im
Heimnetz als echten WISI-Dongle zu erkennen und direkt zu nutzen.

Vorteil:
  - Steuerbefehle (0xF6/0xF8/0xFA) werden transparent über die bestehende
    TCP-8802-Verbindung zum echten Dongle gemultiplext.
  - UDP-Streamblöcke (0xF9/0x01, 48.205 B) werden roh und verschlüsselt
    durchgereicht: AES-128-ECB-Entschlüsselung und Video-Decodierung laufen
    komplett auf dem Handy/Tablet/TV-Gerät (0 % Transcoding-/Crypto-Last auf dem Mini-PC).
"""
from __future__ import annotations

import json
import logging
import socket
import struct
import threading
import time
from typing import TYPE_CHECKING, Any

from ..core.prepare import reset_prepared_prog_idx
from ..protocol import protocol

if TYPE_CHECKING:
    from .streamer import DongleManager

log = logging.getLogger("wisi.proxy")

_TV2S_MAGIC = 0x54563253
_TV2S_VERSION = 0x0100
_TV2S_OPCODE_DISCOVER = 0x0001
_MAX_WRITE_PAYLOAD = 16 * 1024 * 1024

# Destruktive Befehle, die ein App-Client nicht hinter dem Rücken des Servers auslösen darf.
_BLOCKED_OPCODES: set[tuple[int, int]] = {
    (0xF6, 0x06),  # CMD_REMOVE_CH_LIST
    (0xF6, 0x40),  # CMD_TUNER_FACTORY_RESET_REBOOT
    (0xFA, 0x04),  # CMD_UPDATE_DONGLE_START (Flash)
    (0xFA, 0x05),  # Firmware chunk write
    (0xFA, 0x06),  # Firmware flash status/commit
}


def _build_usbs(tag: bytes, residue: int = 0, status: int = 0) -> bytes:
    """Erstellt einen 13-Byte USBS Command Status Wrapper."""
    safe_tag = tag if len(tag) == 4 else protocol.MAGIC_TAG
    return b"USBS" + safe_tag + struct.pack("<IB", residue & 0xFFFFFFFF, status & 0xFF)


def _recv_exact_or_eof(sock: socket.socket, n: int, timeout: float) -> bytes:
    """Liest exakt `n` Bytes vom Socket; bricht bei EOF oder Timeout sauber ab."""
    if n <= 0:
        return b""
    sock.settimeout(timeout)
    buf = bytearray()
    try:
        while len(buf) < n:
            chunk = sock.recv(n - len(buf))
            if not chunk:
                break
            buf.extend(chunk)
    except (TimeoutError, OSError):
        pass
    return bytes(buf)


class DongleProxyServer:
    """Emuliert einen WISI OR S2D Netzwerk-Dongle auf TCP 8802 & UDP 8800."""

    def __init__(
        self,
        manager: DongleManager,
        bind_host: str = "0.0.0.0",
        tcp_port: int = protocol.TCP_PORT,
        udp_port: int = protocol.UDP_PORT,
        upstream_udp_port: int = protocol.UDP_PORT,
    ) -> None:
        self.manager = manager
        self.bind_host = bind_host
        self.tcp_port = tcp_port
        self.udp_port = udp_port
        self.upstream_udp_port = upstream_udp_port

        self._stop_event = threading.Event()
        self._state_lock = threading.Lock()

        self._tcp_server: socket.socket | None = None
        self._app_udp_sock: socket.socket | None = None
        self._upstream_udp_sock: socket.socket | None = None
        self._disc_udp_sock: socket.socket | None = None

        self._threads: list[threading.Thread] = []
        self._tcp_clients: dict[socket.socket, str] = {}
        self._client_ip: str = ""
        self._last_udp_client: tuple[str, int] | None = None
        self._active_prog_idx: int = 0
        self._active_channel: str = ""
        self._last_udp_at: float = 0.0
        self._udp_blocks: int = 0
        self._udp_bytes: int = 0
        self._kbps: float = 0.0
        self._rate_window_start: float = 0.0
        self._rate_window_bytes: int = 0
        self._running: bool = False
        self._last_error: str = ""

    def start(self) -> bool:
        """Startet TCP-Steuerproxy (8802), UDP-Stream-Relay (8800) und UDP-Discovery."""
        with self._state_lock:
            if self._running:
                return True
            self._stop_event.clear()
            self._last_error = ""

            try:
                tcp_srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                tcp_srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                tcp_srv.bind((self.bind_host, self.tcp_port))
                tcp_srv.listen(8)
                tcp_srv.settimeout(0.5)
                self._tcp_server = tcp_srv
                self.tcp_port = tcp_srv.getsockname()[1]

                app_udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                app_udp.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                app_udp.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 8 * 1024 * 1024)
                app_udp.bind((self.bind_host, self.udp_port))
                app_udp.settimeout(0.5)
                self._app_udp_sock = app_udp
                self.udp_port = app_udp.getsockname()[1]

                up_udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                up_udp.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 8 * 1024 * 1024)
                up_udp.bind(("", 0))
                up_udp.settimeout(0.5)
                self._upstream_udp_sock = up_udp
            except OSError as exc:
                self._last_error = str(exc)
                log.warning("Virtueller Dongle-Proxy konnte nicht gebunden werden: %s", exc)
                self._close_sockets()
                return False

            # Optionaler TV2S UDP-Discovery-Responder auf Port 8802
            try:
                disc_udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                disc_udp.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                disc_udp.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
                disc_udp.bind((self.bind_host, self.tcp_port))
                disc_udp.settimeout(0.5)
                self._disc_udp_sock = disc_udp
            except OSError as exc:
                log.debug("TV2S UDP Discovery-Listener auf :%d übersprungen: %s", self.tcp_port, exc)
                self._disc_udp_sock = None

            self._running = True
            self._threads = [
                threading.Thread(target=self._tcp_accept_loop, name="wisi-proxy-tcp", daemon=True),
                threading.Thread(target=self._udp_rx_app_loop, name="wisi-proxy-udp-in", daemon=True),
                threading.Thread(target=self._udp_rx_upstream_loop, name="wisi-proxy-udp-out", daemon=True),
            ]
            if self._disc_udp_sock is not None:
                self._threads.append(
                    threading.Thread(target=self._udp_discovery_loop, name="wisi-proxy-disc", daemon=True)
                )
            for t in self._threads:
                t.start()

            log.info(
                "Virtueller WISI Dongle-Proxy aktiv (TCP :%d, UDP :%d) – App-Entschlüsselung bereit",
                self.tcp_port,
                self.udp_port,
            )
            return True

    def stop(self) -> None:
        """Stoppt alle Listener-Sockets und Hintergrund-Threads sauber."""
        self._stop_event.set()
        self._close_sockets()
        for t in self._threads:
            if t.is_alive() and threading.current_thread() is not t:
                t.join(timeout=2.0)
        self._threads = []
        with self._state_lock:
            self._running = False
            self._client_ip = ""
            self._last_udp_client = None
            self._active_prog_idx = 0
            self._active_channel = ""
            self._kbps = 0.0

    def _close_sockets(self) -> None:
        with self._state_lock:
            clients = list(self._tcp_clients.keys())
            self._tcp_clients.clear()
        for cs in clients:
            try:
                cs.close()
            except OSError:
                pass
        for sock_attr in ("_tcp_server", "_app_udp_sock", "_upstream_udp_sock", "_disc_udp_sock"):
            sock = getattr(self, sock_attr, None)
            if sock is not None:
                try:
                    sock.close()
                except OSError:
                    pass
                setattr(self, sock_attr, None)

    def clear_active_stream(self) -> None:
        """Setzt die App-Kanalanzeige zurück, wenn die Web-UI/Aufnahme übernimmt."""
        with self._state_lock:
            self._active_prog_idx = 0
            self._active_channel = ""
            self._kbps = 0.0

    def disconnect_clients(self) -> int:
        """Trennt verbundene App-Clients sauber, ohne den Proxy-Listener zu beenden."""
        with self._state_lock:
            clients = list(self._tcp_clients.keys())
            self._tcp_clients.clear()
            self._client_ip = ""
            self._last_udp_client = None
            self._active_prog_idx = 0
            self._active_channel = ""
            self._kbps = 0.0
        for cs in clients:
            try:
                cs.close()
            except OSError:
                pass
        return len(clients)

    def get_status(self) -> dict[str, Any]:
        """Liefert den aktuellen Status des Virtuellen Dongle-Proxys für /api/status."""
        with self._state_lock:
            now = time.monotonic()
            udp_recent = self._last_udp_at > 0 and (now - self._last_udp_at) < 4.0
            kbps = self._kbps if udp_recent else 0.0
            active_ip = self._client_ip
            if not active_ip and self._tcp_clients:
                active_ip = next(iter(self._tcp_clients.values()))
            if not active_ip and self._last_udp_client and udp_recent:
                active_ip = self._last_udp_client[0]
            return {
                "enabled": True,
                "running": self._running,
                "tcp_port": self.tcp_port,
                "udp_port": self.udp_port,
                "client_connected": bool(self._tcp_clients) or udp_recent,
                "client_ip": active_ip,
                "active_channel": self._active_channel,
                "prog_idx": self._active_prog_idx,
                "udp_blocks": self._udp_blocks,
                "udp_bytes": self._udp_bytes,
                "kbps": round(kbps, 1),
                "streaming": udp_recent,
                "last_error": self._last_error,
            }

    # -------------------------------------------------------------------------
    # TCP Control Loop (Port 8802)
    # -------------------------------------------------------------------------
    def _tcp_accept_loop(self) -> None:
        while not self._stop_event.is_set():
            srv = self._tcp_server
            if srv is None:
                break
            try:
                conn, addr = srv.accept()
            except TimeoutError:
                continue
            except OSError:
                break
            threading.Thread(
                target=self._handle_tcp_client,
                args=(conn, addr),
                name=f"wisi-proxy-client-{addr[0]}",
                daemon=True,
            ).start()

    def _handle_tcp_client(self, conn: socket.socket, addr: tuple[str, int]) -> None:
        peer_ip = addr[0]
        try:
            local_ip = conn.getsockname()[0]
        except OSError:
            local_ip = peer_ip

        conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        seen_apix = False
        try:
            while not self._stop_event.is_set():
                conn.settimeout(30.0)
                try:
                    cbw = _recv_exact_or_eof(conn, 31, timeout=30.0)
                except OSError:
                    break
                if len(cbw) == 0:
                    # PortScan / sofortiges Trennen nach Verbindungsaufbau ohne Fehler beenden
                    break
                if len(cbw) < 31 or cbw[:4] != b"USBC" or cbw[16:20] != b"APIX":
                    log.debug("Ungültiger TCP-Header von %s (%dB)", peer_ip, len(cbw))
                    break

                if not seen_apix:
                    seen_apix = True
                    with self._state_lock:
                        self._tcp_clients[conn] = peer_ip
                        self._client_ip = peer_ip
                    log.info("App-Client verbunden (Virtueller Dongle): %s", peer_ip)

                tag = cbw[4:8]
                data_len = struct.unpack_from(">I", cbw, 8)[0]
                flags = cbw[12]
                prefix = cbw[15]
                opcode = cbw[20]
                inline = cbw[21:31]

                write_payload = b""
                if (flags & 0x80) == 0 and data_len > 0:
                    if data_len > _MAX_WRITE_PAYLOAD:
                        log.warning("Zu großer Write-Payload von %s (%d B)", peer_ip, data_len)
                        break
                    write_payload = _recv_exact_or_eof(conn, data_len, timeout=10.0)
                    if len(write_payload) < data_len:
                        break

                resp = self._dispatch_apix_command(
                    cbw=cbw,
                    tag=tag,
                    data_len=data_len,
                    flags=flags,
                    prefix=prefix,
                    opcode=opcode,
                    inline=inline,
                    write_payload=write_payload,
                    local_ip=local_ip,
                    peer_ip=peer_ip,
                )
                if resp is None:
                    break
                conn.sendall(resp)
        except OSError as exc:
            if seen_apix:
                log.debug("App-Client %s getrennt: %s", peer_ip, exc)
        finally:
            try:
                conn.close()
            except OSError:
                pass
            if seen_apix:
                with self._state_lock:
                    self._tcp_clients.pop(conn, None)
                    self._client_ip = next(iter(self._tcp_clients.values()), "")
                log.info("App-Client getrennt: %s", peer_ip)

    def _dispatch_apix_command(
        self,
        *,
        cbw: bytes,
        tag: bytes,
        data_len: int,
        flags: int,
        prefix: int,
        opcode: int,
        inline: bytes,
        write_payload: bytes,
        local_ip: str,
        peer_ip: str,
    ) -> bytes | None:
        is_read = bool(flags & 0x80)
        usbs_ok = _build_usbs(tag)

        # 1. Destruktive Kommandos blockieren
        if (prefix, opcode) in _BLOCKED_OPCODES:
            log.warning("App-Client %s versuchte blockierten Opcode 0x%02X/0x%02X", peer_ip, prefix, opcode)
            if is_read and data_len > 0:
                payload = bytes([prefix, opcode]).ljust(data_len, b"\x00")[:data_len]
                return payload + usbs_ok
            return usbs_ok

        # 2. 0xF6/0x17 Disconnect (b21 == 0x01) lokal quittieren, damit Wyse->Dongle bestehen bleibt
        if prefix == 0xF6 and opcode == 0x17 and inline[0] == 0x01:
            with self._state_lock:
                self._active_prog_idx = 0
                self._active_channel = ""
                self._kbps = 0.0
            payload = bytes([0xF6, 0x17, 0x00, 0x00]).ljust(data_len, b"\x00")[:data_len] if is_read else b""
            return payload + usbs_ok

        # 3. 0xF8/0x07 Stream Stop: aktive Timer-Aufnahme schützen
        if prefix == 0xF8 and opcode == 0x07:
            with self._state_lock:
                self._active_prog_idx = 0
                self._active_channel = ""
                self._kbps = 0.0
            if self.manager.recording_active:
                log.info("App-Stop 0xF8/0x07 ignoriert – laufende Aufnahme geschützt.")
                return usbs_ok
            reset_prepared_prog_idx()

        # 4. 0xF6/0x03 Kanalwechsel koordinieren
        if prefix == 0xF6 and opcode == 0x03:
            mode = inline[3]
            req_prog_idx = struct.unpack_from(">I", inline, 4)[0] if mode in (0x02, 0x04) else 0
            allowed_prio, prio_reason = self.manager.can_preempt("app_proxy", req_prog_idx)
            if not allowed_prio:
                log.info("App-Tune 0x%08X abgelehnt – %s", req_prog_idx, prio_reason)
                return bytes([0xF6, 0x03, 0x00, 0x00])[:data_len].ljust(data_len, b"\x00") + usbs_ok
            if self.manager.recording_active:
                rec_prog = self.manager.active_service.prog_idx if self.manager.active_service else -1
                if req_prog_idx != rec_prog:
                    log.info(
                        "App-Tune 0x%08X abgelehnt – geplante Aufnahme läuft auf 0x%08X.",
                        req_prog_idx,
                        rec_prog,
                    )
                    return bytes([0xF6, 0x03, 0x00, 0x00])[:data_len].ljust(data_len, b"\x00") + usbs_ok
                is_fta = 0 if (self.manager.active_service and self.manager.active_service.is_encrypted) else 1
                return bytes([0xF6, 0x03, 0x01, is_fta])[:data_len].ljust(data_len, b"\x00") + usbs_ok

            if self.manager.stream_thread and self.manager.stream_thread.is_alive():
                log.info("App übernimmt Tuner (0x%08X) – beende Web-UI-Stream zur CPU-Entlastung.", req_prog_idx)
                self.manager.stop_stream()

            ch_obj = next((c for c in self.manager.channels if c.prog_idx == req_prog_idx), None)
            with self._state_lock:
                self._active_prog_idx = req_prog_idx
                self._active_channel = ch_obj.name if ch_obj else (f"0x{req_prog_idx:08X}" if req_prog_idx else "")
                self._udp_blocks = 0
                self._udp_bytes = 0
                self._rate_window_start = 0.0
                self._rate_window_bytes = 0

        # 5. Auf echten Dongle weiterleiten
        expected_rx = (data_len + protocol.USBS_LEN) if is_read else protocol.USBS_LEN
        timeout = max(4.0, min(20.0, 2.5 + expected_rx / 40000.0))
        raw_resp = self._forward_tcp_to_dongle(cbw + write_payload, expected_rx, timeout=timeout)
        if raw_resp is None:
            return None

        # 6. Bei 0xFA/0x08 (Phase-3 Info) Dongle-IP & Client-IP auf die Wyse-Netzwerkkarte umschreiben
        if prefix == 0xFA and opcode == 0x08 and len(raw_resp) >= 16:
            buf = bytearray(raw_resp)
            try:
                buf[8:12] = socket.inet_aton(local_ip)
                buf[12:16] = socket.inet_aton(peer_ip)
                raw_resp = bytes(buf)
            except OSError:
                pass

        return raw_resp

    def _forward_tcp_to_dongle(self, wire_req: bytes, expected_rx: int, timeout: float = 5.0) -> bytes | None:
        if not self.manager.tcp_sock:
            ok, _ = self.manager.connect()
            if not ok or not self.manager.tcp_sock:
                return None
        sock = self.manager.tcp_sock
        try:
            with self.manager.lock:
                if not self.manager.tcp_sock:
                    return None
                sock = self.manager.tcp_sock
                sock.sendall(wire_req)
                raw = protocol.recv_exactly(sock, expected_rx, timeout=timeout)
            if len(raw) < expected_rx:
                log.debug(
                    "Dongle-TCP-Antwort unvollständig (%d/%d B)",
                    len(raw),
                    expected_rx,
                )
                return raw if raw else None
            return raw
        except OSError as exc:
            log.warning("Dongle-TCP-Forward Fehler: %s", exc)
            self.manager._keepalive_dead.set()
            return None

    # -------------------------------------------------------------------------
    # UDP Raw-TS Relay Loops (Port 8800)
    # -------------------------------------------------------------------------
    def _udp_rx_app_loop(self) -> None:
        while not self._stop_event.is_set():
            app_udp = self._app_udp_sock
            up_udp = self._upstream_udp_sock
            if app_udp is None or up_udp is None:
                break
            try:
                pkt, client_addr = app_udp.recvfrom(65535)
            except TimeoutError:
                continue
            except OSError:
                break

            if len(pkt) < 31 or pkt[:4] != b"USBC" or pkt[16:20] != b"APIX":
                continue

            prefix = pkt[15]
            opcode = pkt[20]
            if prefix != 0xF9:
                continue

            with self._state_lock:
                self._last_udp_client = client_addr
                self._last_udp_at = time.monotonic()
                if not self._client_ip:
                    self._client_ip = client_addr[0]

            # Aktive geplante Aufnahme darf nicht durch App-Pulls auf :8800 gestört werden
            if self.manager.recording_active and self.manager.stream_thread and self.manager.stream_thread.is_alive():
                if opcode == 0x02:
                    try:
                        app_udp.sendto(_build_usbs(pkt[4:8]), client_addr)
                    except OSError:
                        pass
                continue

            try:
                up_udp.sendto(pkt, (self.manager.ip, self.upstream_udp_port))
            except OSError as exc:
                log.debug("UDP-Relay → Dongle Fehler: %s", exc)

    def _udp_rx_upstream_loop(self) -> None:
        while not self._stop_event.is_set():
            up_udp = self._upstream_udp_sock
            app_udp = self._app_udp_sock
            if up_udp is None or app_udp is None:
                break
            try:
                resp, _ = up_udp.recvfrom(65535)
            except TimeoutError:
                continue
            except OSError:
                break

            with self._state_lock:
                target = self._last_udp_client
                now = time.monotonic()
                if len(resp) > 64:
                    self._udp_blocks += 1
                    self._udp_bytes += len(resp)
                    self._last_udp_at = now
                    if self._rate_window_start <= 0:
                        self._rate_window_start = now
                        self._rate_window_bytes = len(resp)
                    else:
                        self._rate_window_bytes += len(resp)
                        dt = now - self._rate_window_start
                        if dt >= 1.0:
                            self._kbps = (self._rate_window_bytes / 1024.0) / dt
                            self._rate_window_start = now
                            self._rate_window_bytes = 0

            if target is not None:
                try:
                    app_udp.sendto(resp, target)
                except OSError as exc:
                    log.debug("UDP-Relay → App Fehler: %s", exc)

    # -------------------------------------------------------------------------
    # Optionaler TV2S UDP Discovery Responder (Port 8802)
    # -------------------------------------------------------------------------
    def _udp_discovery_loop(self) -> None:
        while not self._stop_event.is_set():
            sock = self._disc_udp_sock
            if sock is None:
                break
            try:
                pkt, addr = sock.recvfrom(4096)
            except TimeoutError:
                continue
            except OSError:
                break
            if len(pkt) < 16:
                continue
            magic, version, opcode, seq_id, plen = struct.unpack_from(">IHHII", pkt)
            if magic != _TV2S_MAGIC or opcode != _TV2S_OPCODE_DISCOVER or plen != len(pkt) - 16:
                continue
            info = self.manager.dongle_info
            body = json.dumps(
                {
                    "status": "OK",
                    "device_name": str(info.get("model_name") or "WISI OR S2D"),
                    "tuner_type": str(info.get("tuner_name") or "DVB-S2"),
                    "mac": str(info.get("dongle_mac") or "00:25:ff:01:01:03"),
                    "control_port": self.tcp_port,
                    "stream_port": self.udp_port,
                    "busy": bool(self.manager.recording_active),
                },
                separators=(",", ":"),
            ).encode("utf-8")
            reply = struct.pack(">IHHII", _TV2S_MAGIC, version or _TV2S_VERSION, _TV2S_OPCODE_DISCOVER, seq_id, len(body)) + body
            try:
                sock.sendto(reply, addr)
            except OSError:
                pass
