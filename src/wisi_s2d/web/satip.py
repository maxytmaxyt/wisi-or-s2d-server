"""
satip.py – Leichtgewichtiger SAT>IP-Server (SSDP + UPnP XML + RTSP/RTP)
=======================================================================
Stellt den WISI OR S2D als virtuellen SAT>IP-Tuner (`DVBS2-1`) im Heimnetz
bereit (z. B. für TVHeadend, Kodi, VLC oder Sat>IP-Receiver).

Protokolle:
  - SSDP M-SEARCH Responder auf UDP 1900 (`urn:ses-com:device:SatIpServer:1`)
  - UPnP Device Descriptor unter HTTP `GET /satip/desc.xml`
  - RTSP Control auf TCP 554 (mit Fallback auf TCP 8554 ohne Root-Rechte)
  - RTP MPEG-TS Streaming (RFC 3550 PT=33, 7×188 B = 1316 B pro Paket)
    über UDP Unicast oder RTSP-over-TCP Interleaved (`$`)
"""
from __future__ import annotations

from dataclasses import dataclass, field
import logging
import os
import socket
import struct
import threading
import time
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qs, urlparse
import uuid

from ..core.models import Channel, ServiceEntry
from ..protocol.protocol import TS_PKT_SIZE

if TYPE_CHECKING:
    from .streamer import DongleManager

log = logging.getLogger("wisi.satip")

SSDP_MCAST = "239.255.255.250"
SSDP_PORT = 1900
SATIP_ST = "urn:ses-com:device:SatIpServer:1"
RTP_MAX_TS_PACKETS = 7
RTP_PAYLOAD_TYPE_MP2T = 33
_SERVER_UUID = str(uuid.uuid5(uuid.NAMESPACE_DNS, "wisi-or-s2d-satip-server"))


def build_satip_description_xml(
    host: str,
    http_port: int = 8888,
    friendly_name: str = "WISI OR S2D SAT>IP Server",
    udn: str = _SERVER_UUID,
) -> str:
    """Erzeugt das SAT>IP UPnP Device Descriptor XML (/satip/desc.xml)."""
    safe_host = host if host and host != "0.0.0.0" else "127.0.0.1"
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<root xmlns="urn:schemas-upnp-org:device-1-0" '
        'xmlns:satip="urn:ses-com:satip">\n'
        "  <specVersion><major>1</major><minor>0</minor></specVersion>\n"
        "  <device>\n"
        f"    <deviceType>{SATIP_ST}</deviceType>\n"
        f"    <friendlyName>{friendly_name}</friendlyName>\n"
        "    <manufacturer>WISI / wisi-s2d-client</manufacturer>\n"
        "    <modelName>OR S2D</modelName>\n"
        "    <modelNumber>1.0</modelNumber>\n"
        f"    <UDN>uuid:{udn}</UDN>\n"
        f"    <presentationURL>http://{safe_host}:{http_port}/</presentationURL>\n"
        "    <satip:X_SATIPCAP>DVBS2-1</satip:X_SATIPCAP>\n"
        "  </device>\n"
        "</root>\n"
    )


def build_rtp_packet(payload: bytes, seq: int, timestamp: int, ssrc: int) -> bytes:
    """Verpackt bis zu 7×188 B MPEG-TS-Pakete in ein 12-Byte RFC-3550-RTP-Paket (PT=33)."""
    header = struct.pack(
        ">BBHII",
        0x80,
        RTP_PAYLOAD_TYPE_MP2T & 0x7F,
        seq & 0xFFFF,
        timestamp & 0xFFFFFFFF,
        ssrc & 0xFFFFFFFF,
    )
    return header + payload


def parse_rtsp_request(raw: str) -> tuple[str, str, dict[str, str]]:
    """Parst Methode, URI und kleingeschriebene Header aus einem RTSP-Request."""
    lines = [ln for ln in raw.replace("\r\n", "\n").split("\n") if ln]
    if not lines:
        return "", "", {}
    parts = lines[0].split(" ", 2)
    method = parts[0].upper()
    uri = parts[1] if len(parts) > 1 else "*"
    headers: dict[str, str] = {}
    for ln in lines[1:]:
        if ":" in ln:
            k, v = ln.split(":", 1)
            headers[k.strip().lower()] = v.strip()
    return method, uri, headers


def match_service_for_satip(
    channels: list[Channel],
    services: list[ServiceEntry],
    uri: str,
) -> ServiceEntry | None:
    """Ordnet einen SAT>IP-RTSP-URI (`?prog_idx=`, `?sid=`, `?freq=&pol=`) einem Dienst zu."""
    parsed = urlparse(uri)
    qs = parse_qs(parsed.query)
    if "prog_idx" in qs:
        try:
            target_idx = int(qs["prog_idx"][0], 0)
            for svc in services:
                if svc.prog_idx == target_idx:
                    return svc
        except ValueError:
            pass
    if "sid" in qs:
        try:
            target_sid = int(qs["sid"][0], 0)
            for svc in services:
                if svc.service_id == target_sid:
                    return svc
        except ValueError:
            pass
    if "freq" in qs:
        try:
            freq = int(float(qs["freq"][0]))
            pol = (qs.get("pol", [""])[0] or "").upper()[:1]
            for ch in channels:
                if abs(ch.freq - freq) <= 2 and (not pol or ch.pol.upper() == pol):
                    for svc in services:
                        if svc.prog_idx == ch.prog_idx or svc.service_id == ch.service_id:
                            return svc
        except ValueError:
            pass
    return services[0] if services else None


def _parse_pid_tokens(raw_val: str) -> tuple[str, set[int]]:
    """Parst ein SAT>IP-PID-Argument ('all', 'none' oder '0,17,100,101')."""
    text = raw_val.strip().lower()
    if text == "all":
        return "all", set()
    if text == "none" or not text:
        return "none", set()
    pids: set[int] = set()
    for part in text.split(","):
        p = part.strip()
        if p.isdigit():
            val = int(p)
            if 0 <= val <= 8191:
                pids.add(val)
    return "set", pids


def apply_satip_pid_params(current: set[int] | None, uri: str) -> set[int] | None:
    """Aktualisiert aktives PID-Set (`None` = alle PIDs) anhand pids=/addpids=/delpids=."""
    parsed = urlparse(uri)
    qs = parse_qs(parsed.query)
    next_pids = None if current is None else set(current)

    if "pids" in qs:
        mode, vals = _parse_pid_tokens(qs["pids"][-1])
        next_pids = None if mode == "all" else (set() if mode == "none" else vals)

    if "addpids" in qs:
        mode, vals = _parse_pid_tokens(qs["addpids"][-1])
        if mode == "all":
            next_pids = None
        elif next_pids is not None:
            next_pids.update(vals)

    if "delpids" in qs:
        mode, vals = _parse_pid_tokens(qs["delpids"][-1])
        if mode == "all":
            next_pids = set()
        elif next_pids is not None:
            next_pids.difference_update(vals)

    return next_pids


def filter_ts_packets_by_pids(chunk: bytes, allowed_pids: set[int] | None) -> bytes:
    """Filtert 188-Byte MPEG-TS-Pakete anhand der erlaubten SAT>IP-PIDs."""
    if allowed_pids is None:
        return chunk
    if not allowed_pids:
        return b""
    limit = len(chunk) - (len(chunk) % TS_PKT_SIZE)
    out = bytearray()
    for off in range(0, limit, TS_PKT_SIZE):
        if chunk[off] != 0x47:
            continue
        pid = ((chunk[off + 1] & 0x1F) << 8) | chunk[off + 2]
        if pid in allowed_pids:
            out.extend(chunk[off : off + TS_PKT_SIZE])
    return bytes(out)


@dataclass
class _RtspSession:
    session_id: str
    ssrc: int
    interleaved: bool = False
    client_ip: str = ""
    client_rtp_port: int = 0
    service: ServiceEntry | None = None
    active_pids: set[int] | None = None
    stop_event: threading.Event = field(default_factory=threading.Event)
    thread: threading.Thread | None = None


class SatIpServer:
    """SAT>IP-Server (SSDP Discovery + RTSP/RTP MPEG-TS Auslieferung)."""

    def __init__(
        self,
        manager: DongleManager,
        bind_host: str = "0.0.0.0",
        rtsp_port: int = 554,
        fallback_rtsp_port: int = 8554,
        http_port: int = 8888,
        enable_ssdp: bool = True,
    ) -> None:
        self.manager = manager
        self.bind_host = bind_host
        self.preferred_rtsp_port = rtsp_port
        self.fallback_rtsp_port = fallback_rtsp_port
        self.http_port = http_port
        self.enable_ssdp = enable_ssdp

        self.rtsp_port: int = rtsp_port
        self._stop_event = threading.Event()
        self._lock = threading.Lock()
        self._running = False
        self._rtsp_sock: socket.socket | None = None
        self._ssdp_sock: socket.socket | None = None
        self._sessions: dict[str, _RtspSession] = {}
        self._threads: list[threading.Thread] = []
        self._packets_sent = 0
        self._last_error = ""

    def start(self) -> bool:
        with self._lock:
            if self._running:
                return True
            self._stop_event.clear()
            self._last_error = ""

            bound_sock: socket.socket | None = None
            for port_candidate in dict.fromkeys([self.preferred_rtsp_port, self.fallback_rtsp_port]):
                if port_candidate < 0:
                    continue
                sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                try:
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                    sock.bind((self.bind_host, port_candidate))
                    sock.listen(16)
                    sock.settimeout(0.5)
                    bound_sock = sock
                    self.rtsp_port = sock.getsockname()[1]
                    break
                except OSError as exc:
                    sock.close()
                    self._last_error = str(exc)

            if bound_sock is None:
                log.warning("SAT>IP RTSP-Listener konnte nicht gebunden werden: %s", self._last_error)
                return False

            self._rtsp_sock = bound_sock
            if self.enable_ssdp:
                self._start_ssdp_listener()

            self._running = True
            t_rtsp = threading.Thread(target=self._rtsp_accept_loop, name="wisi-satip-rtsp", daemon=True)
            self._threads = [t_rtsp]
            t_rtsp.start()
            if self._ssdp_sock is not None:
                t_ssdp = threading.Thread(target=self._ssdp_loop, name="wisi-satip-ssdp", daemon=True)
                self._threads.append(t_ssdp)
                t_ssdp.start()
            log.info("SAT>IP-Server aktiv (RTSP :%d, SSDP %s)", self.rtsp_port, "an" if self._ssdp_sock else "aus")
            return True

    def _start_ssdp_listener(self) -> None:
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind(("", SSDP_PORT))
            mreq = struct.pack("4sl", socket.inet_aton(SSDP_MCAST), socket.INADDR_ANY)
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, mreq)
            sock.settimeout(0.5)
            self._ssdp_sock = sock
        except OSError as exc:
            log.debug("SSDP UDP 1900 übersprungen: %s", exc)
            self._ssdp_sock = None

    def stop(self) -> None:
        self._stop_event.set()
        with self._lock:
            sessions = list(self._sessions.values())
            self._sessions.clear()
            self._running = False
        for sess in sessions:
            sess.stop_event.set()
        for attr in ("_rtsp_sock", "_ssdp_sock"):
            sock = getattr(self, attr, None)
            if sock is not None:
                try:
                    sock.close()
                except OSError:
                    pass
                setattr(self, attr, None)
        for t in self._threads:
            if t.is_alive() and threading.current_thread() is not t:
                t.join(timeout=1.5)
        self._threads = []

    def is_streaming(self) -> bool:
        with self._lock:
            return any(not s.stop_event.is_set() and s.thread is not None and s.thread.is_alive() for s in self._sessions.values())

    def get_status(self) -> dict[str, Any]:
        with self._lock:
            active_sessions = [
                {
                    "session_id": s.session_id,
                    "client_ip": s.client_ip,
                    "channel": s.service.name if s.service else "",
                    "prog_idx": s.service.prog_idx if s.service else 0,
                    "interleaved": s.interleaved,
                    "pids": "all" if s.active_pids is None else sorted(s.active_pids),
                }
                for s in self._sessions.values()
                if not s.stop_event.is_set()
            ]
            return {
                "running": self._running,
                "rtsp_port": self.rtsp_port if self._running else 0,
                "ssdp_active": self._ssdp_sock is not None,
                "active_sessions": len(active_sessions),
                "sessions": active_sessions,
                "rtp_packets": self._packets_sent,
                "last_error": self._last_error,
            }

    def _ssdp_loop(self) -> None:
        while not self._stop_event.is_set():
            sock = self._ssdp_sock
            if sock is None:
                break
            try:
                data, addr = sock.recvfrom(4096)
            except TimeoutError:
                continue
            except OSError:
                break
            text = data.decode("utf-8", errors="ignore")
            if "M-SEARCH" not in text:
                continue
            if SATIP_ST not in text and "ssdp:all" not in text and "upnp:rootdevice" not in text:
                continue
            local_ip = self._guess_local_ip(addr[0])
            resp = (
                "HTTP/1.1 200 OK\r\n"
                "CACHE-CONTROL: max-age=1800\r\n"
                "EXT:\r\n"
                f"LOCATION: http://{local_ip}:{self.http_port}/satip/desc.xml\r\n"
                "SERVER: Linux/1.0 UPnP/1.1 WISI-S2D/1.0\r\n"
                f"ST: {SATIP_ST}\r\n"
                f"USN: uuid:{_SERVER_UUID}::{SATIP_ST}\r\n"
                "BOOTID.UPNP.ORG: 1\r\n"
                "CONFIGID.UPNP.ORG: 1\r\n\r\n"
            ).encode("utf-8")
            try:
                sock.sendto(resp, addr)
            except OSError:
                pass

    @staticmethod
    def _guess_local_ip(remote_ip: str) -> str:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect((remote_ip, 80))
            return str(s.getsockname()[0])
        except OSError:
            return "127.0.0.1"
        finally:
            s.close()

    def _rtsp_accept_loop(self) -> None:
        while not self._stop_event.is_set():
            srv = self._rtsp_sock
            if srv is None:
                break
            try:
                conn, addr = srv.accept()
            except TimeoutError:
                continue
            except OSError:
                break
            threading.Thread(target=self._handle_rtsp_client, args=(conn, addr), daemon=True).start()

    def _send_rtsp(self, conn: socket.socket, status_line: str, cseq: str, extra: dict[str, str] | None = None, body: str = "") -> None:
        lines = [f"RTSP/1.0 {status_line}", f"CSeq: {cseq}", "Server: WISI-S2D-SATIP/1.0"]
        for k, v in (extra or {}).items():
            lines.append(f"{k}: {v}")
        if body:
            lines.append(f"Content-Length: {len(body.encode('utf-8'))}")
        payload = ("\r\n".join(lines) + "\r\n\r\n" + body).encode("utf-8")
        conn.sendall(payload)

    def _handle_rtsp_client(self, conn: socket.socket, addr: tuple[str, int]) -> None:
        client_ip = addr[0]
        conn.settimeout(10.0)
        session: _RtspSession | None = None
        tcp_send_lock = threading.Lock()
        try:
            while not self._stop_event.is_set():
                buf = bytearray()
                while b"\r\n\r\n" not in buf and b"\n\n" not in buf:
                    try:
                        chunk = conn.recv(4096)
                    except TimeoutError:
                        chunk = b""
                    if not chunk:
                        return
                    buf.extend(chunk)
                    if len(buf) > 32768:
                        return
                method, uri, headers = parse_rtsp_request(buf.decode("utf-8", errors="ignore"))
                cseq = headers.get("cseq", "1")
                if method == "OPTIONS":
                    self._send_rtsp(conn, "200 OK", cseq, {"Public": "OPTIONS, DESCRIBE, SETUP, PLAY, TEARDOWN, GET_PARAMETER"})
                elif method == "DESCRIBE":
                    local_ip = conn.getsockname()[0]
                    sdp = (
                        "v=0\r\n"
                        f"o=- 1 1 IN IP4 {local_ip}\r\n"
                        "s=SatIPServer:1 0,0,0\r\n"
                        "t=0 0\r\n"
                        "m=video 0 RTP/AVP 33\r\n"
                        "c=IN IP4 0.0.0.0\r\n"
                        "a=control:stream=1\r\n"
                        "a=fmtp:33\r\n"
                    )
                    self._send_rtsp(conn, "200 OK", cseq, {"Content-Type": "application/sdp"}, body=sdp)
                elif method == "SETUP":
                    transport = headers.get("transport", "")
                    sid = uuid.uuid4().hex[:12].upper()
                    ssrc = int.from_bytes(os.urandom(4), "big")
                    interleaved = "TCP" in transport.upper() or "interleaved" in transport.lower()
                    client_rtp = 0
                    for part in transport.split(";"):
                        if part.strip().lower().startswith("client_port="):
                            ports = part.split("=", 1)[1].split("-")[0]
                            client_rtp = int(ports)
                    svc = match_service_for_satip(self.manager.channels, self.manager.services, uri)
                    init_pids = apply_satip_pid_params(None, uri)
                    session = _RtspSession(
                        session_id=sid,
                        ssrc=ssrc,
                        interleaved=interleaved,
                        client_ip=client_ip,
                        client_rtp_port=client_rtp,
                        service=svc,
                        active_pids=init_pids,
                    )
                    with self._lock:
                        self._sessions[sid] = session
                    resp_tr = (
                        "RTP/AVP/TCP;unicast;interleaved=0-1"
                        if interleaved
                        else f"RTP/AVP;unicast;client_port={client_rtp}-{client_rtp + 1};server_port=50000-50001"
                    )
                    self._send_rtsp(conn, "200 OK", cseq, {"Session": f"{sid};timeout=60", "Transport": resp_tr})
                elif method == "PLAY":
                    sess_id = headers.get("session", "").split(";")[0].strip()
                    sess = self._sessions.get(sess_id) or session
                    if sess is None:
                        self._send_rtsp(conn, "454 Session Not Found", cseq)
                        continue
                    svc = match_service_for_satip(self.manager.channels, self.manager.services, uri) or sess.service
                    if svc is None or not self.manager.is_connected():
                        self._send_rtsp(conn, "503 Service Unavailable", cseq)
                        continue
                    allowed, _reason = self.manager.can_preempt("satip", svc.prog_idx)
                    if not allowed:
                        self._send_rtsp(conn, "453 Not Enough Bandwidth", cseq)
                        continue
                    sess.service = svc
                    sess.active_pids = apply_satip_pid_params(sess.active_pids, uri)
                    self._send_rtsp(conn, "200 OK", cseq, {"Session": sess.session_id, "RTP-Info": f"url={uri}"})
                    if sess.thread is None or not sess.thread.is_alive():
                        sess.thread = threading.Thread(
                            target=self._stream_rtp_worker,
                            args=(sess, conn, tcp_send_lock),
                            daemon=True,
                        )
                        sess.thread.start()
                elif method == "GET_PARAMETER":
                    self._send_rtsp(conn, "200 OK", cseq, {"Session": headers.get("session", "")})
                elif method == "TEARDOWN":
                    sess_id = headers.get("session", "").split(";")[0].strip()
                    sess = self._sessions.pop(sess_id, session)
                    if sess is not None:
                        sess.stop_event.set()
                    self._send_rtsp(conn, "200 OK", cseq)
                    return
                else:
                    self._send_rtsp(conn, "405 Method Not Allowed", cseq)
        except OSError:
            pass
        finally:
            if session is not None:
                session.stop_event.set()
                with self._lock:
                    self._sessions.pop(session.session_id, None)
            try:
                conn.close()
            except OSError:
                pass

    def _stream_rtp_worker(self, sess: _RtspSession, rtsp_conn: socket.socket, tcp_lock: threading.Lock) -> None:
        assert sess.service is not None
        if not self.manager.start_stream(sess.service.prog_idx):
            sess.stop_event.set()
            return
        sub_q = self.manager.subscribe_client()
        udp_sock = None if sess.interleaved else socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        seq = 1
        ts_clk = 0
        carry = bytearray()
        try:
            while not self._stop_event.is_set() and not sess.stop_event.is_set():
                try:
                    chunk = sub_q.get(timeout=0.5)
                except Exception:
                    continue
                if not chunk:
                    break
                filtered = filter_ts_packets_by_pids(chunk, sess.active_pids)
                if not filtered:
                    continue
                carry.extend(filtered)
                max_payload = RTP_MAX_TS_PACKETS * TS_PKT_SIZE
                while len(carry) >= max_payload:
                    payload = bytes(carry[:max_payload])
                    del carry[:max_payload]
                    rtp = build_rtp_packet(payload, seq, ts_clk, sess.ssrc)
                    seq = (seq + 1) & 0xFFFF
                    ts_clk = (ts_clk + 3600) & 0xFFFFFFFF
                    if sess.interleaved:
                        frame = b"$\x00" + struct.pack(">H", len(rtp)) + rtp
                        with tcp_lock:
                            rtsp_conn.sendall(frame)
                    elif udp_sock is not None and sess.client_rtp_port > 0:
                        udp_sock.sendto(rtp, (sess.client_ip, sess.client_rtp_port))
                    with self._lock:
                        self._packets_sent += 1
                    time.sleep(0)
        except OSError:
            pass
        finally:
            sess.stop_event.set()
            self.manager.unsubscribe_client(sub_q)
            if udp_sock is not None:
                try:
                    udp_sock.close()
                except OSError:
                    pass
