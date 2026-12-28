"""Tests für die aus ROADMAP.md umgesetzten Software-Funktionen."""
from __future__ import annotations

import asyncio
import json
import os
import queue
import socket
import struct
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from wisi_s2d.cli import epg as epg_cli
from wisi_s2d.core.channels import fetch_bouquets, parse_bouquet_xml, set_channel_lcn
from wisi_s2d.core.models import Channel, ServiceEntry
from wisi_s2d.protocol import protocol
from wisi_s2d.web.app import app
from wisi_s2d.web.auto_timers import AutoTimerManager
from wisi_s2d.web.postprocess import enforce_disk_quota, write_nfo_sidecar
from wisi_s2d.web.satip import SatIpServer, build_rtp_packet, build_satip_description_xml
from wisi_s2d.web.scheduler import TimerEntry
from wisi_s2d.web.settings_mgr import SettingsManager
from wisi_s2d.web.state import manager


async def _asgi_request(
    method: str,
    target: str,
    body: bytes = b"",
    headers: list[tuple[bytes, bytes]] | None = None,
    scheme: str = "http",
) -> tuple[int, dict[str, str], bytes]:
    path, _, qs = target.partition("?")
    sent = False
    disconnect_ev = asyncio.Event()

    async def receive() -> dict[str, object]:
        nonlocal sent
        if sent:
            await disconnect_ev.wait()
            return {"type": "http.disconnect"}
        sent = True
        return {"type": "http.request", "body": body, "more_body": False}

    status = 500
    resp_headers: dict[str, str] = {}
    chunks: list[bytes] = []

    async def send(msg: dict[str, object]) -> None:
        nonlocal status, resp_headers
        if msg["type"] == "http.response.start":
            status = int(msg["status"])  # type: ignore[arg-type]
            for k, v in msg.get("headers", []):  # type: ignore[attr-defined]
                resp_headers[k.decode("latin1").lower()] = v.decode("latin1")
        elif msg["type"] == "http.response.body":
            chunks.append(bytes(msg.get("body", b"")))  # type: ignore[arg-type]

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method.upper(),
        "scheme": scheme,
        "path": path,
        "raw_path": path.encode("ascii"),
        "query_string": qs.encode("ascii"),
        "headers": headers or [],
        "client": ("127.0.0.1", 12345),
        "server": ("127.0.0.1", 8443 if scheme == "https" else 8888),
    }
    try:
        await app(scope, receive, send)
    finally:
        disconnect_ev.set()
    return status, resp_headers, b"".join(chunks)


def _http_call(
    method: str,
    target: str,
    body: bytes = b"",
    headers: list[tuple[bytes, bytes]] | None = None,
    scheme: str = "http",
) -> tuple[int, dict[str, str], bytes]:
    return asyncio.run(_asgi_request(method, target, body=body, headers=headers, scheme=scheme))


class _FakeTcpSocket:
    def __init__(self, responses: list[bytes]) -> None:
        self._stream = bytearray(b"".join(responses))
        self.sent: list[bytes] = []

    def sendall(self, data: bytes) -> None:
        self.sent.append(data)

    def recv(self, n: int) -> bytes:
        if not self._stream:
            return b""
        chunk = bytes(self._stream[:n])
        del self._stream[:n]
        return chunk

    def settimeout(self, _t: float | None) -> None:
        return None


def _usbs(status: int = 0) -> bytes:
    return b"USBS" + protocol.MAGIC_TAG + struct.pack("<IB", 0, status)


class RoadmapFeatureTests(unittest.TestCase):
    def setUp(self) -> None:
        self.orig_channels = list(manager.channels)
        self.orig_services = list(manager.services)
        self.orig_epg = dict(manager.epg_data)
        self.orig_favs = set(manager.ch_mgr.favorites)
        self.orig_timers = list(manager.scheduler.timers)
        self.orig_rules = list(manager.auto_timers.rules)

    def tearDown(self) -> None:
        manager.channels = self.orig_channels
        manager.services = self.orig_services
        manager.ch_mgr.epg_data = self.orig_epg
        manager.ch_mgr.favorites = self.orig_favs
        manager.scheduler.timers = self.orig_timers
        manager.auto_timers.rules = self.orig_rules
        os.environ.pop("WISI_UI_PASSWORD", None)
        os.environ.pop("WISI_UI_TOKEN", None)

    def test_epg_detail_fetch_and_endpoint(self) -> None:
        from datetime import datetime, timezone

        xml_desc = (
            b'\xf66<event_desc s_id="12020" evt_id="20682" name="The Bikeriders" short_txt="" '
            b'ext_txt="Kathy f\xc3\xbchlt sich zu Benny aus dem Motorradclub &quot;The Vandals&quot; hingezogen" >\n'
            b"</event_desc>\x00"
        )
        r1 = b"\xf6\x35" + struct.pack(">I", len(xml_desc)) + _usbs()
        r2 = xml_desc + _usbs()
        fake = _FakeTcpSocket([r1, r2])
        text = epg_cli.fetch_event_description(fake, threading.Lock(), 0x40B7008F, 20682)
        self.assertIn('Motorradclub "The Vandals" hingezogen', text)
        self.assertNotIn("<event_desc", text)
        self.assertNotIn("6<", text)
        self.assertEqual(len(fake.sent), 2)
        self.assertEqual(fake.sent[0][15:21], b"\xf6APIX\x35")
        self.assertEqual(fake.sent[1][15:21], b"\xf6APIX\x36")

        # UTC -> Lokalzeit Konvertierung konsistent mit System-Zeitzone
        ldate, ltime = epg_cli.convert_utc_to_local_epg("2026-12-11", "21:30")
        expected_local = datetime(2026, 12, 11, 21, 30, tzinfo=timezone.utc).astimezone()
        self.assertEqual(ldate, expected_local.strftime("%Y-%m-%d"))
        self.assertEqual(ltime, expected_local.strftime("%H:%M"))

        manager.ch_mgr._epg_desc_cache[(100, 7)] = "Gecachte Sendungsinfo"
        st, _hdrs, raw = _http_call("GET", "/api/epg/detail?prog_idx=100&event_id=7")
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(raw.decode())["description"], "Gecachte Sendungsinfo")

    def test_idle_epg_crawler_respects_busy_and_crawls_idle(self) -> None:
        svc = ServiceEntry(0, 0x101, 28106, 100, 100, 101, 0x1B, 102, 0x03, 0, "Das Erste HD")
        manager.services = [svc]
        manager.ch_mgr.epg_data = {}
        manager.ch_mgr._epg_attempted.clear()

        with (
            patch.object(manager, "tcp_sock", new=object()),
            patch.object(manager, "signal_locked", new=True),
            patch.object(
                epg_cli,
                "_fetch_epg_for_service",
                return_value=[{"event_id": 1, "title": "Tagesschau", "date": "2026-11-29", "time": "20:00", "duration": "00:15"}],
            ),
            patch.object(manager.ch_mgr, "_save_epg_locked"),
        ):
            manager.engine.active_service = svc
            self.assertFalse(manager.ch_mgr.crawl_next_idle_epg())
            manager.engine.active_service = None
            self.assertTrue(manager.ch_mgr.crawl_next_idle_epg())
            self.assertEqual(manager.ch_mgr.epg_data[28106][0]["title"], "Tagesschau")

    def test_favorites_m3u_and_bouquets_and_lcn(self) -> None:
        ch1 = Channel(101, 1, 1, 11362, "H", 22000, 1, "Fav One", True, "TV")
        ch2 = Channel(102, 2, 1, 11362, "H", 22000, 2, "Other Two", True, "TV")
        manager.channels = [ch1, ch2]
        manager.ch_mgr.favorites = {101}

        st, _hdrs, raw = _http_call("GET", "/playlist.m3u?fav=1")
        self.assertEqual(st, 200)
        text = raw.decode()
        self.assertIn("Fav One", text)
        self.assertNotIn("Other Two", text)

        bq_xml = b'<bouquets><bouquet name="HD Sender"><ch prog_idx="101"/><ch prog_idx="0x66"/></bouquet></bouquets>'
        parsed = parse_bouquet_xml(bq_xml)
        self.assertEqual(parsed[0]["name"], "HD Sender")
        self.assertEqual(parsed[0]["prog_indices"], [101, 102])

        fake_bq = _FakeTcpSocket([
            b"\xf6\x22" + struct.pack(">I", len(bq_xml)) + _usbs(),
            bq_xml + _usbs(),
            _usbs(0),
        ])
        items = fetch_bouquets(fake_bq, threading.Lock())
        self.assertEqual(len(items), 1)
        self.assertTrue(set_channel_lcn(fake_bq, threading.Lock(), 101, 5))

    def test_satip_rtsp_rtp_and_xml_descriptor(self) -> None:
        xml = build_satip_description_xml("192.168.178.10", 8888)
        self.assertIn("<satip:X_SATIPCAP>DVBS2-1</satip:X_SATIPCAP>", xml)

        pkt = build_rtp_packet(b"\x47" * 188, seq=42, timestamp=90000, ssrc=0x11223344)
        self.assertEqual(pkt[0], 0x80)
        self.assertEqual(pkt[1], 33)
        self.assertEqual(len(pkt), 12 + 188)

        svc = ServiceEntry(0, 777, 777, 100, 100, 101, 0x1B, 102, 0x03, 0, "SATIP Test")
        manager.services = [svc]
        manager.channels = [Channel(777, 777, 1, 11362, "H", 22000, 1, "SATIP Test", True, "TV")]
        q: queue.Queue[bytes] = queue.Queue()
        q.put((b"\x47" + b"\x00" * 187) * 7)
        q.put(b"")

        srv = SatIpServer(manager, bind_host="127.0.0.1", rtsp_port=0, fallback_rtsp_port=0, enable_ssdp=False)
        with (
            patch.object(manager, "is_connected", return_value=True),
            patch.object(manager, "start_stream", return_value=True),
            patch.object(manager, "subscribe_client", return_value=q),
            patch.object(manager, "unsubscribe_client"),
        ):
            self.assertTrue(srv.start())
            try:
                sock = socket.create_connection(("127.0.0.1", srv.rtsp_port), timeout=2.0)
                sock.sendall(b"OPTIONS * RTSP/1.0\r\nCSeq: 1\r\n\r\n")
                self.assertIn(b"RTSP/1.0 200 OK", sock.recv(2048))

                sock.sendall(b"SETUP rtsp://127.0.0.1/?prog_idx=777 RTSP/1.0\r\nCSeq: 2\r\nTransport: RTP/AVP/TCP;unicast;interleaved=0-1\r\n\r\n")
                setup_resp = sock.recv(2048).decode()
                self.assertIn("Session:", setup_resp)
                sess_id = next(ln for ln in setup_resp.splitlines() if ln.startswith("Session:")).split(":")[1].split(";")[0].strip()

                sock.sendall(f"PLAY rtsp://127.0.0.1/?prog_idx=777 RTSP/1.0\r\nCSeq: 3\r\nSession: {sess_id}\r\n\r\n".encode())
                play_buf = sock.recv(4096)
                if b"$\x00" not in play_buf:
                    play_buf += sock.recv(4096)
                self.assertIn(b"$\x00", play_buf)
                idx = play_buf.index(b"$\x00")
                rtp_len = struct.unpack_from(">H", play_buf, idx + 2)[0]
                self.assertEqual(rtp_len, 12 + 7 * 188)
                sock.close()
            finally:
                srv.stop()

    def test_auto_timers_and_recurring_timers(self) -> None:
        svc = ServiceEntry(0, 501, 28006, 100, 100, 101, 0x1B, 102, 0x03, 0, "ZDF HD")
        manager.services = [svc]
        manager.channels = [Channel(501, 28006, 1, 11362, "H", 22000, 2, "ZDF HD", True, "TV")]
        manager.scheduler.timers = []
        future_start = time.time() + 7200
        ev_date = time.strftime("%Y-%m-%d", time.localtime(future_start))
        ev_time = time.strftime("%H:%M", time.localtime(future_start))
        manager.ch_mgr.epg_data = {
            28006: [{"event_id": 9, "title": "Heute Journal", "date": ev_date, "time": ev_time, "duration": "00:30"}]
        }

        with tempfile.TemporaryDirectory() as tmp:
            at = AutoTimerManager(manager, rules_file=Path(tmp) / "auto.json")
            with patch.object(manager.scheduler, "_save_timers"):
                ok, _, _rule = at.add_rule("Journal", prog_idx=501, pad_before_min=2, pad_after_min=5)
                self.assertTrue(ok)
                created = at.scan_epg_and_schedule()
                self.assertEqual(len(created), 1)
                self.assertEqual(created[0]["duration_minutes"], 37)
                self.assertEqual(at.scan_epg_and_schedule(), [])

        daily = TimerEntry("t1", 501, "ZDF HD", "Daily Show", future_start, 30, "completed", repeat="daily")
        manager.scheduler.timers = [daily]
        manager.scheduler._schedule_next_repeat_locked(daily)
        self.assertEqual(len(manager.scheduler.timers), 2)
        self.assertEqual(manager.scheduler.timers[1].start_time, future_start + 86400)

    def test_postprocess_nfo_and_quota_cleanup_and_settings(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rec_dir = Path(tmp)
            old_ts = rec_dir / "old_show.ts"
            new_ts = rec_dir / "new_show.ts"
            ts_shift = rec_dir / "_timeshift.ts"
            old_ts.write_bytes(b"A" * 1024)
            new_ts.write_bytes(b"B" * 1024)
            ts_shift.write_bytes(b"C" * 1024)
            os.utime(old_ts, (1000, 1000))
            os.utime(new_ts, (2000, 2000))

            nfo = write_nfo_sidecar(new_ts, title="Tatort", channel_name="Das Erste HD")
            self.assertTrue(nfo.is_file())
            self.assertIn("<title>Tatort</title>", nfo.read_text(encoding="utf-8"))

            fake_usage = type("U", (), {"free": 100 * 1024 * 1024})()
            with patch("wisi_s2d.web.postprocess.shutil.disk_usage", side_effect=[fake_usage, fake_usage, type("U", (), {"free": 5 * 1024**3})()]):
                deleted = enforce_disk_quota(rec_dir, min_free_gb=1.0, active_path=new_ts)
            self.assertEqual(deleted, ["old_show.ts"])
            self.assertFalse(old_ts.exists())
            self.assertTrue(new_ts.exists())
            self.assertTrue(ts_shift.exists())

            sm = SettingsManager(rec_dir / "settings.json")
            pub = sm.update({"write_nfo": False, "quota_auto_cleanup": True, "min_free_gb": 2.5})
            self.assertFalse(pub["write_nfo"])
            self.assertTrue(pub["quota_auto_cleanup"])
            self.assertEqual(pub["min_free_gb"], 2.5)

    def test_metrics_manifest_update_check_and_optional_auth(self) -> None:
        st, _hdrs, raw = _http_call("GET", "/metrics")
        self.assertEqual(st, 200)
        text = raw.decode()
        self.assertIn("wisi_dongle_connected", text)
        self.assertIn("wisi_satip_running", text)

        st2, _hdrs2, raw2 = _http_call("GET", "/manifest.webmanifest")
        self.assertEqual(st2, 200)
        self.assertEqual(json.loads(raw2.decode())["short_name"], "WISI S2D")

        st3, _hdrs3, raw3 = _http_call("GET", "/api/update/check")
        self.assertEqual(st3, 200)
        self.assertTrue(json.loads(raw3.decode())["success"])

        os.environ["WISI_UI_PASSWORD"] = "geheim123"
        os.environ["WISI_UI_TOKEN"] = "tok-abc"
        self.assertEqual(_http_call("GET", "/api/status")[0], 401)
        self.assertEqual(_http_call("GET", "/api/status?token=tok-abc")[0], 200)

        login_st, login_hdrs, _ = _http_call(
            "POST",
            "/api/auth/login",
            body=json.dumps({"password": "geheim123"}).encode(),
            headers=[(b"content-type", b"application/json")],
        )
        self.assertEqual(login_st, 200)
        cookie_hdr = login_hdrs.get("set-cookie", "").split(";", 1)[0]
        self.assertIn("wisi_session=", cookie_hdr)
        self.assertEqual(
            _http_call("GET", "/api/status", headers=[(b"cookie", cookie_hdr.encode())])[0],
            200,
        )

    def test_safari_hls_pwa_app_clip_and_mobileconfig(self) -> None:
        from wisi_s2d.web.hls import _build_ffmpeg_live_hls_cmd

        cmd_h264 = _build_ffmpeg_live_hls_cmd("ffmpeg", Path("/tmp/hls"), video_codec="h264", is_radio=False)
        self.assertIn("copy", cmd_h264)
        self.assertIn("aac", cmd_h264)
        self.assertIn("hls", cmd_h264)

        cmd_mpeg2 = _build_ffmpeg_live_hls_cmd("ffmpeg", Path("/tmp/hls"), video_codec=None, is_radio=False)
        self.assertIn("-g", cmd_mpeg2)
        self.assertIn("50", cmd_mpeg2)

        with patch.object(manager.hls_mgr, "get_live_playlist", return_value=(True, "#EXTM3U\n#EXTINF:2.0,\nseg_00001.ts\n")):
            st, hdrs, raw = _http_call("GET", "/api/hls/101/index.m3u8")
            self.assertEqual(st, 200)
            self.assertIn("application/vnd.apple.mpegurl", hdrs.get("content-type", ""))
            self.assertIn("seg_00001.ts", raw.decode())

        st_sw, hdrs_sw, raw_sw = _http_call("GET", "/sw.js")
        self.assertEqual(st_sw, 200)
        self.assertIn("CACHE_NAME", raw_sw.decode())
        self.assertEqual(hdrs_sw.get("service-worker-allowed"), "/")

        st_ico, hdrs_ico, raw_ico = _http_call("GET", "/icon-192.png")
        self.assertEqual(st_ico, 200)
        self.assertEqual(hdrs_ico.get("content-type"), "image/png")
        self.assertTrue(raw_ico.startswith(b"\x89PNG\r\n\x1a\n"))

        st_mc, hdrs_mc, raw_mc = _http_call("GET", "/wisi-s2d.mobileconfig?clip=1")
        self.assertEqual(st_mc, 200)
        self.assertIn("x-apple-aspen-config", hdrs_mc.get("content-type", ""))
        self.assertIn(b"com.apple.webClip.managed", raw_mc)
        self.assertIn(b"/clip", raw_mc)
        self.assertIn(b"<key>IgnoreManifestScope</key>\n      <true/>", raw_mc)

        _, _, raw_mc_main = _http_call("GET", "/wisi-s2d.mobileconfig")
        self.assertNotEqual(raw_mc, raw_mc_main)

        os.environ["WISI_APPLE_APPCLIP_ID"] = "TEAM123.de.wisi.s2d.Clip"
        st_aasa, _, raw_aasa = _http_call("GET", "/.well-known/apple-app-site-association")
        self.assertEqual(st_aasa, 200)
        self.assertIn("TEAM123.de.wisi.s2d.Clip", json.loads(raw_aasa.decode())["appclips"]["apps"])

        st_clip, _, raw_clip = _http_call("GET", "/clip")
        self.assertEqual(st_clip, 200)
        clip_html = raw_clip.decode()
        self.assertIn("webkit-playsinline", clip_html)
        self.assertIn("x-webkit-airplay", clip_html)
        self.assertIn("/clip/manifest.webmanifest", clip_html)
        self.assertNotIn("autoplay muted", clip_html)
        self.assertIn('<video id="clipVideo" controls playsinline', clip_html)
        self.assertIn("EdgiOS|Firefox|FxiOS|OPR|OPiOS", clip_html)

        with patch.object(manager, "https_enabled", True):
            st_clip_https, _, raw_clip_https = _http_call("GET", "/clip")
            self.assertEqual(st_clip_https, 200)
            self.assertIn("/wisi-s2d.mobileconfig?https=1&clip=1", raw_clip_https.decode())

        st_home, _, raw_home = _http_call("GET", "/")
        self.assertEqual(st_home, 200)
        home_html = raw_home.decode()
        self.assertIn("apple-mobile-web-app-capable", home_html)
        self.assertIn("apple-touch-icon", home_html)
        self.assertIn("pwa_install.js", home_html)
        self.assertNotIn("autoplay muted", home_html)
        self.assertIn('<video id="videoElement" controls playsinline', home_html)

        helpers_js = (
            Path(__file__).resolve().parent.parent / "src" / "wisi_s2d" / "web" / "static" / "js" / "player_helpers.js"
        ).read_text(encoding="utf-8")
        self.assertIn("playVideoWithAudioFallback", helpers_js)
        self.assertIn("EdgiOS|Firefox|FxiOS|OPR|OPiOS", helpers_js)

    def test_local_https_ca_san_cert_tls_handshake_and_mobileconfig(self) -> None:
        import ssl
        from wisi_s2d.web import certs

        with tempfile.TemporaryDirectory() as tmp:
            cert_dir = Path(tmp)
            bundle = certs.ensure_server_cert(cert_dir=cert_dir, extra_hosts=["10.42.0.1", "custom.local"])
            self.assertTrue(bundle.ca_cert_path.is_file())
            self.assertTrue(bundle.server_cert_path.is_file())
            self.assertIn("wisi-tv.local", bundle.dns_names)
            self.assertIn("custom.local", bundle.dns_names)
            self.assertIn("10.42.0.1", bundle.ip_addresses)

            # Echter TLS-Handshake mit Verifikation über unsere lokale Root-CA
            srv_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            srv_ctx.load_cert_chain(str(bundle.server_cert_path), str(bundle.server_key_path))
            cli_ctx = ssl.create_default_context(cafile=str(bundle.ca_cert_path))

            listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            listener.bind(("127.0.0.1", 0))
            listener.listen(1)
            port = listener.getsockname()[1]

            def _accept_once() -> None:
                c, _ = listener.accept()
                with srv_ctx.wrap_socket(c, server_side=True) as tls_c:
                    _ = tls_c.recv(16)
                    tls_c.sendall(b"OK-TLS")

            t = threading.Thread(target=_accept_once, daemon=True)
            t.start()
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=2.0) as raw_s:
                    with cli_ctx.wrap_socket(raw_s, server_hostname="wisi-tv.local") as tls_s:
                        tls_s.sendall(b"PING")
                        self.assertEqual(tls_s.recv(16), b"OK-TLS")
            finally:
                listener.close()
                t.join(timeout=1.0)

            with (
                patch.object(certs, "DEFAULT_CERT_DIR", cert_dir),
                patch("wisi_s2d.web.api_admin.get_ca_der_bytes", lambda: certs.get_ca_der_bytes(cert_dir)),
                patch("wisi_s2d.web.api_admin.get_ca_pem_bytes", lambda: certs.get_ca_pem_bytes(cert_dir)),
                patch("wisi_s2d.web.api_admin.get_cert_info", lambda: certs.get_cert_info(cert_dir)),
                patch("wisi_s2d.web.api_admin.ensure_server_cert", lambda **kw: certs.ensure_server_cert(cert_dir=cert_dir, **kw)),
            ):
                st_ca, hdrs_ca, raw_ca = _http_call("GET", "/wisi-local-ca.crt")
                self.assertEqual(st_ca, 200)
                self.assertIn("x-x509-ca-cert", hdrs_ca.get("content-type", ""))
                self.assertIn(b"BEGIN CERTIFICATE", raw_ca)

                st_hs, _, raw_hs = _http_call("GET", "/api/https/status")
                self.assertEqual(st_hs, 200)
                self.assertTrue(json.loads(raw_hs.decode())["ready"])

                st_reg, _, raw_reg = _http_call("POST", "/api/https/regenerate")
                self.assertEqual(st_reg, 200)
                self.assertTrue(json.loads(raw_reg.decode())["success"])

                st_mc, _, raw_mc = _http_call("GET", "/wisi-s2d.mobileconfig?https=1")
                self.assertEqual(st_mc, 200)
                self.assertIn(b"com.apple.security.root", raw_mc)
                self.assertIn(b"wisi-local-ca.cer", raw_mc)
                self.assertIn(b"https://127.0.0.1:8443/", raw_mc)

    def test_xmltv_export_and_m3u_x_tvg_url(self) -> None:
        ch1 = Channel(101, 28106, 1, 11362, "H", 22000, 1, "Das Erste HD", True, "TV")
        ch2 = Channel(102, 28006, 1, 11362, "H", 22000, 2, "ZDF HD", True, "TV")
        manager.channels = [ch1, ch2]
        manager.ch_mgr.favorites = {101}
        future_start = time.time() + 3600
        ev_date = time.strftime("%Y-%m-%d", time.localtime(future_start))
        ev_time = time.strftime("%H:%M", time.localtime(future_start))
        manager.ch_mgr.epg_data = {
            28106: [{"event_id": 42, "title": "Tagesschau & Wetter", "date": ev_date, "time": ev_time, "duration": "00:15"}],
            28006: [{"event_id": 99, "title": "heute", "date": ev_date, "time": ev_time, "duration": "00:20"}],
        }
        manager.ch_mgr._epg_desc_cache[(101, 42)] = "Aktuelle Nachrichten mit Stefan & Co."

        st_m3u, _, raw_m3u = _http_call("GET", "/playlist.m3u")
        self.assertEqual(st_m3u, 200)
        self.assertIn('x-tvg-url="http://127.0.0.1:8888/xmltv.xml"', raw_m3u.decode())

        st_xml, hdrs_xml, raw_xml = _http_call("GET", "/xmltv.xml")
        self.assertEqual(st_xml, 200)
        self.assertIn("application/xml", hdrs_xml.get("content-type", ""))
        xml_txt = raw_xml.decode()
        self.assertIn('<channel id="wisi.28106">', xml_txt)
        self.assertIn("<title lang=\"de\">Tagesschau &amp; Wetter</title>", xml_txt)
        self.assertIn("<desc lang=\"de\">Aktuelle Nachrichten mit Stefan &amp; Co.</desc>", xml_txt)
        self.assertIn('<channel id="wisi.28006">', xml_txt)

        st_fav, _, raw_fav = _http_call("GET", "/xmltv.xml?fav=1")
        self.assertEqual(st_fav, 200)
        self.assertIn("Das Erste HD", raw_fav.decode())
        self.assertNotIn("ZDF HD", raw_fav.decode())

    def test_ram_disk_flash_protection_preference(self) -> None:
        from wisi_s2d.web import hls, stream_engine

        fake_usage = type("U", (), {"free": 512 * 1024 * 1024})()
        with tempfile.TemporaryDirectory() as fake_shm:
            shm_path = Path(fake_shm)
            with (
                patch.object(hls.os, "name", "posix"),
                patch.object(hls, "Path", side_effect=lambda p: shm_path if p == "/dev/shm" else Path(p)),
                patch.object(hls.os, "access", return_value=True),
                patch.object(hls.shutil, "disk_usage", return_value=fake_usage),
            ):
                root, using_ram = hls.select_hls_root("wisi_hls_test")
                self.assertTrue(using_ram)
                self.assertEqual(root, shm_path / "wisi_hls_test")

            with (
                patch.object(stream_engine.os, "name", "posix"),
                patch.object(stream_engine, "Path", side_effect=lambda p: shm_path if p == "/dev/shm" else Path(p)),
                patch.object(stream_engine.os, "access", return_value=True),
                patch.object(stream_engine.shutil, "disk_usage", return_value=fake_usage),
            ):
                ts_path, ts_ram, ts_cap = stream_engine.select_timeshift_location()
                self.assertTrue(ts_ram)
                self.assertEqual(ts_path.parent, shm_path / "wisi_timeshift")
                self.assertGreaterEqual(ts_cap, 64 * 1024 * 1024)

        st, _, raw_st = _http_call("GET", "/api/status")
        self.assertEqual(st, 200)
        sys_info = json.loads(raw_st.decode())["system"]
        self.assertIn("timeshift_in_ram", sys_info)
        self.assertIn("hls_in_ram", sys_info)

    def test_hls_fmp4_multi_audio_stream_tokens_and_qr_handover(self) -> None:
        from wisi_s2d.web.hls import _build_ffmpeg_live_hls_cmd, rewrite_playlist_tokens
        from wisi_s2d.web.qr import build_qr_matrix

        cmd_fmp4 = _build_ffmpeg_live_hls_cmd(
            "ffmpeg", Path("/tmp/hls"), video_codec="hevc", is_radio=False, segment_type="fmp4", audio_idx=2, list_size=150
        )
        self.assertIn("fmp4", cmd_fmp4)
        self.assertIn("init.mp4", cmd_fmp4)
        self.assertIn("hvc1", cmd_fmp4)
        self.assertIn("0:a:2?", cmd_fmp4)
        self.assertIn("150", cmd_fmp4)

        rewritten = rewrite_playlist_tokens('#EXTM3U\n#EXT-X-MAP:URI="init.mp4"\nseg_00001.m4s\n', stream_token="abc.123")
        self.assertIn('URI="init.mp4?st=abc.123"', rewritten)
        self.assertIn("seg_00001.m4s?st=abc.123", rewritten)

        os.environ["WISI_UI_PASSWORD"] = "secret123"
        st_tok, _, raw_tok = _http_call("GET", "/api/auth/stream-token")
        self.assertEqual(st_tok, 401)
        login_st, login_hdrs, _ = _http_call(
            "POST",
            "/api/auth/login",
            body=json.dumps({"password": "secret123"}).encode(),
            headers=[(b"content-type", b"application/json")],
        )
        self.assertEqual(login_st, 200)
        cookie_hdr = login_hdrs.get("set-cookie", "").split(";", 1)[0]
        st_tok2, _, raw_tok2 = _http_call("GET", "/api/auth/stream-token", headers=[(b"cookie", cookie_hdr.encode())])
        self.assertEqual(st_tok2, 200)
        stoken = json.loads(raw_tok2.decode())["token"]
        self.assertTrue(stoken)
        with patch.object(manager.hls_mgr, "get_live_playlist", return_value=(True, f"#EXTM3U\nseg_00001.ts?st={stoken}\n")):
            self.assertEqual(_http_call("GET", f"/api/hls/101/index.m3u8?st={stoken}")[0], 200)
        # Stream-Token darf Admin-Einstellungen NICHT freischalten
        self.assertEqual(_http_call("GET", f"/api/settings?st={stoken}")[0], 401)
        os.environ.pop("WISI_UI_PASSWORD", None)

        mat = build_qr_matrix("https://wisi-tv.local:8443/clip/101")
        self.assertGreaterEqual(len(mat), 25)
        self.assertEqual(len(mat), len(mat[0]))
        self.assertTrue(mat[0][0] and mat[0][6] and mat[6][0] and mat[6][6])
        self.assertTrue(mat[len(mat) - 8][8])

        st_qr, hdrs_qr, raw_qr = _http_call("GET", "/api/qr?prog_idx=101")
        self.assertEqual(st_qr, 200)
        self.assertIn("image/svg+xml", hdrs_qr.get("content-type", ""))
        self.assertIn(b"<svg", raw_qr)

    def test_audio_track_pmt_detection_live_epg_and_fast_tune(self) -> None:
        from datetime import datetime, timedelta
        import threading
        from wisi_s2d.core import prepare as prepare_mod
        from wisi_s2d.core.models import ServiceEntry
        from wisi_s2d.core.ts_probe import TsAudioTrack, TsStreamInfo, _parse_pmt_codecs
        from wisi_s2d.web.transcoder import start_ffmpeg_process

        # PMT mit H.264-Video + 3 Tonspuren (deu MP2, eng AC3, deu AD MP2)
        es_entries = (
            bytes([0x1B, 0xE1, 0x01, 0xF0, 0x00])
            + bytes([0x04, 0xE1, 0x02, 0xF0, 0x06, 0x0A, 0x04]) + b"deu\x00"
            + bytes([0x06, 0xE1, 0x03, 0xF0, 0x09, 0x6A, 0x01, 0x00, 0x0A, 0x04]) + b"eng\x00"
            + bytes([0x04, 0xE1, 0x04, 0xF0, 0x06, 0x0A, 0x04]) + b"deu\x03"
        )
        sec_len = 9 + len(es_entries) + 4
        pmt_sec = bytes([0x02, 0xB0 | ((sec_len >> 8) & 0x0F), sec_len & 0xFF, 0x00, 0x65, 0xC1, 0x00, 0x00, 0xE1, 0x01, 0xF0, 0x00]) + es_entries + b"\x00\x00\x00\x00"
        v_codec, a_codec, tracks = _parse_pmt_codecs(pmt_sec)
        self.assertEqual(v_codec, "h264")
        self.assertEqual(a_codec, "mp2")
        self.assertEqual([t.display_label for t in tracks], ["Deutsch (MP2)", "Englisch (AC3)", "Deutsch (AD, MP2)"])

        with patch("wisi_s2d.web.transcoder.subprocess.Popen") as popen_mock:
            popen_mock.return_value.pid = 12345
            start_ffmpeg_process("ffmpeg", mode="copy_aac", audio_idx=1)
            cmd = popen_mock.call_args.args[0]
            self.assertIn("0:a:1?", cmd)
            self.assertIn("131072", cmd)

        now_dt = datetime.now()
        start_dt = now_dt - timedelta(minutes=5)
        svc = ServiceEntry(pat_index=1, prog_idx=0x4011, service_id=17500, name="Comedy Test")
        orig_epg = manager.ch_mgr.epg_data.get(17500)
        orig_svc = manager.engine.active_service
        orig_stats = dict(manager.engine.stream_stats)
        orig_cache = manager.engine.codec_cache.get(0x4011)
        try:
            manager.ch_mgr.epg_data[17500] = [
                {"event_id": 1, "title": "Futurama", "date": start_dt.strftime("%Y-%m-%d"), "time": start_dt.strftime("%H:%M"), "duration": "00:30"},
            ]
            manager.engine.active_service = svc
            manager.engine.stream_stats["is_streaming"] = True
            manager.engine.codec_cache[0x4011] = TsStreamInfo(
                video_codec="h264", audio_codec="mp2", pmt_pid=256,
                audio_tracks=(TsAudioTrack(0, 258, "mp2", "deu"), TsAudioTrack(1, 259, "ac3", "eng")),
            )
            st, _, raw = _http_call("GET", "/api/status")
            self.assertEqual(st, 200)
            payload = json.loads(raw.decode())
            self.assertEqual(payload["streaming"]["epg_now"]["current_show"], "Futurama")
            self.assertEqual(len(payload["streaming"]["audio_tracks"]), 2)
            self.assertEqual(payload["streaming"]["audio_tracks"][0]["label"], "Deutsch (MP2)")
        finally:
            if orig_epg is None:
                manager.ch_mgr.epg_data.pop(17500, None)
            else:
                manager.ch_mgr.epg_data[17500] = orig_epg
            manager.engine.active_service = orig_svc
            manager.engine.stream_stats.clear()
            manager.engine.stream_stats.update(orig_stats)
            if orig_cache is None:
                manager.engine.codec_cache.pop(0x4011, None)
            else:
                manager.engine.codec_cache[0x4011] = orig_cache

        calls: list[str] = []

        def fake_send_recv(_sock, _cmd, _min_len, label=""):
            calls.append(label)
            if "prepare" in label:
                return b"\xf6\x03\x01\x01"
            if "signal" in label:
                return b"\xf6\x02\x01\x31\x31" + b"\x00" * 12  # SNR/Stärke 49% (< 50%)
            return b""

        with (
            patch("wisi_s2d.core.prepare.protocol.send_recv", side_effect=fake_send_recv),
            patch("wisi_s2d.core.prepare.time.sleep") as sleep_mock,
        ):
            prepare_mod.prepare_channel(None, threading.RLock(), svc, fast=True)  # type: ignore[arg-type]
        self.assertEqual(calls, ["0x03 prepare", "0x02 signal"])
        sleep_mock.assert_not_called()

    def test_satip_pid_filter_and_interop(self) -> None:
        import queue
        import socket
        import struct
        import time
        from wisi_s2d.core.models import ServiceEntry
        from wisi_s2d.web.satip import SatIpServer, apply_satip_pid_params, filter_ts_packets_by_pids
        from wisi_s2d.web.streamer import DongleManager

        self.assertIsNone(apply_satip_pid_params(None, "rtsp://h/?pids=all"))
        pids = apply_satip_pid_params(None, "rtsp://h/?pids=0,100")
        self.assertEqual(pids, {0, 100})
        pids = apply_satip_pid_params(pids, "rtsp://h/?addpids=101,102&delpids=100")
        self.assertEqual(pids, {0, 101, 102})

        def _pkt(pid: int) -> bytes:
            return bytes([0x47, 0x40 | ((pid >> 8) & 0x1F), pid & 0xFF, 0x10]) + b"\xaa" * 184

        raw_chunk = _pkt(0) + _pkt(100) + _pkt(101) + _pkt(999)
        filtered = filter_ts_packets_by_pids(raw_chunk, pids)
        self.assertEqual(len(filtered), 2 * 188)
        kept_pids = [((filtered[i + 1] & 0x1F) << 8) | filtered[i + 2] for i in range(0, len(filtered), 188)]
        self.assertEqual(kept_pids, [0, 101])

        dm = DongleManager()
        dm.services = [ServiceEntry(pat_index=0, prog_idx=0x4011, service_id=101, name="ZDF HD")]
        srv = SatIpServer(dm, bind_host="127.0.0.1", rtsp_port=0, fallback_rtsp_port=-1, enable_ssdp=False)
        self.assertTrue(srv.start())
        ts_q: queue.Queue[bytes] = queue.Queue()
        ts_q.put((_pkt(0) + _pkt(100) + _pkt(101)) * 4)
        try:
            with (
                patch.object(dm, "is_connected", return_value=True),
                patch.object(dm, "start_stream", return_value=True),
                patch.object(dm, "subscribe_client", return_value=ts_q),
                patch.object(dm, "unsubscribe_client"),
            ):
                with socket.create_connection(("127.0.0.1", srv.rtsp_port), timeout=3.0) as cli:
                    def _rtsp(req: str) -> str:
                        cli.sendall(req.encode("utf-8"))
                        buf = b""
                        while b"\r\n\r\n" not in buf:
                            buf += cli.recv(4096)
                        return buf.decode("utf-8")

                    self.assertIn("200 OK", _rtsp("OPTIONS rtsp://127.0.0.1/ RTSP/1.0\r\nCSeq: 1\r\n\r\n"))
                    self.assertIn("m=video 0 RTP/AVP 33", _rtsp("DESCRIBE rtsp://127.0.0.1/ RTSP/1.0\r\nCSeq: 2\r\n\r\n"))
                    setup_resp = _rtsp(
                        "SETUP rtsp://127.0.0.1/?prog_idx=0x4011&pids=0,100 RTSP/1.0\r\nCSeq: 3\r\nTransport: RTP/AVP/TCP;unicast;interleaved=0-1\r\n\r\n"
                    )
                    sess_id = [ln.split(":", 1)[1].split(";")[0].strip() for ln in setup_resp.splitlines() if ln.lower().startswith("session:")][0]
                    play_resp = _rtsp(f"PLAY rtsp://127.0.0.1/?addpids=101&delpids=100 RTSP/1.0\r\nCSeq: 4\r\nSession: {sess_id}\r\n\r\n")
                    self.assertIn("200 OK", play_resp)
                    time.sleep(0.1)
                    raw_rtp = cli.recv(8192)
                    self.assertTrue(raw_rtp.startswith(b"$"))
                    plen = struct.unpack(">H", raw_rtp[2:4])[0]
                    ts_payload = raw_rtp[16 : 4 + plen]
                    recv_pids = [((ts_payload[i + 1] & 0x1F) << 8) | ts_payload[i + 2] for i in range(0, len(ts_payload), 188)]
                    self.assertIn(101, recv_pids)
                    self.assertNotIn(100, recv_pids)
                    cli.sendall(f"TEARDOWN rtsp://127.0.0.1/ RTSP/1.0\r\nCSeq: 5\r\nSession: {sess_id}\r\n\r\n".encode())
        finally:
            srv.stop()

    def test_conflict_alternatives_trim_thumb_and_nas_export(self) -> None:
        from datetime import datetime, timedelta
        from wisi_s2d.core.models import ServiceEntry
        from wisi_s2d.web import scheduler

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            rec_dir = tmp_path / "recs"
            nas_dir = tmp_path / "nas_share"
            rec_dir.mkdir()

            sample_rec = rec_dir / "Film_Test.ts"
            sample_rec.write_bytes(b"TSDATA" * 100)
            sample_rec.with_suffix(".nfo").write_text("<movie/>", encoding="utf-8")
            thumb_jpg = sample_rec.with_suffix(".jpg")
            thumb_jpg.write_bytes(b"\xff\xd8\xff\xe0FAKEJPEG")

            def fake_ff(cmd, **_kw):
                out_file = Path(cmd[-1])
                out_file.write_bytes(b"CUTTS" * 40)
                return type("R", (), {"returncode": 0, "stderr": ""})()

            with (
                patch.object(scheduler, "RECORDINGS_DIR", rec_dir),
                patch("wisi_s2d.web.api_record.RECORDINGS_DIR", rec_dir),
                patch("wisi_s2d.web.postprocess.find_ffmpeg", return_value="ffmpeg"),
                patch("wisi_s2d.web.postprocess.subprocess.run", side_effect=fake_ff),
            ):
                st_t, _, raw_t = _http_call("GET", "/api/recordings/thumb/Film_Test.ts")
                self.assertEqual(st_t, 200)
                self.assertTrue(raw_t.startswith(b"\xff\xd8\xff"))

                st_trim, _, raw_trim = _http_call(
                    "POST",
                    "/api/recordings/trim",
                    body=json.dumps({"filename": "Film_Test.ts", "start_sec": 10, "end_sec": 120}).encode(),
                    headers=[(b"content-type", b"application/json")],
                )
                self.assertEqual(st_trim, 200)
                self.assertEqual(json.loads(raw_trim.decode())["filename"], "Film_Test_cut.ts")
                self.assertTrue((rec_dir / "Film_Test_cut.ts").is_file())

                ok_nas, _, _ = (
                    *_http_call(
                        "POST",
                        "/api/recordings/export",
                        body=json.dumps({"filename": "Film_Test.ts", "target_dir": str(nas_dir)}).encode(),
                        headers=[(b"content-type", b"application/json")],
                    ),
                )
                self.assertEqual(ok_nas, 200)
                self.assertTrue((nas_dir / "Film_Test.ts").is_file())
                self.assertTrue((nas_dir / "Film_Test.nfo").is_file())
                self.assertTrue((nas_dir / "Film_Test.jpg").is_file())

        # Single-Tuner Konflikt -> Ausweich-Wiederholung
        svc = ServiceEntry(pat_index=0, prog_idx=0x40B7, service_id=19991, name="ARD HD")
        orig_services = list(manager.ch_mgr.services)
        orig_epg = manager.ch_mgr.epg_data.get(19991)
        now_dt = datetime.now()
        prime_dt = now_dt + timedelta(hours=2)
        night_dt = now_dt + timedelta(hours=6)
        created_ids: list[str] = []
        try:
            manager.ch_mgr.services.append(svc)
            manager.ch_mgr.epg_data[19991] = [
                {"event_id": 10, "title": "Tatort: Nachtzug", "date": night_dt.strftime("%Y-%m-%d"), "time": night_dt.strftime("%H:%M"), "duration": "01:30"},
            ]
            st1, _, d1 = _http_call(
                "POST",
                "/api/timers",
                body=json.dumps({"prog_idx": 0x40B7, "title": "Block", "start_time": prime_dt.timestamp(), "duration_minutes": 60}).encode(),
                headers=[(b"content-type", b"application/json")],
            )
            self.assertEqual(st1, 200)
            t_block = json.loads(d1.decode())["timer"]
            if t_block:
                created_ids.append(t_block["id"])

            st_conf, _, raw_conf = _http_call(
                "POST",
                "/api/timers",
                body=json.dumps({"prog_idx": 0x40B7, "title": "Tatort: Nachtzug", "start_time": prime_dt.timestamp() + 600, "duration_minutes": 60}).encode(),
                headers=[(b"content-type", b"application/json")],
            )
            self.assertEqual(st_conf, 409)
            conf_json = json.loads(raw_conf.decode())
            self.assertTrue(conf_json["conflict"])
            self.assertGreaterEqual(len(conf_json["alternatives"]), 1)
            self.assertIn("Tatort", conf_json["alternatives"][0]["title"])
        finally:
            for tid in created_ids:
                manager.delete_timer(tid)
            manager.ch_mgr.services = orig_services
            if orig_epg is None:
                manager.ch_mgr.epg_data.pop(19991, None)
            else:
                manager.ch_mgr.epg_data[19991] = orig_epg

    def test_tuner_priority_notifications_mqtt_and_diagnostics_zip(self) -> None:
        import io
        import socket
        import threading
        import zipfile
        from wisi_s2d.web import log_buffer
        from wisi_s2d.web.notifications import build_mqtt_connect_packet, build_mqtt_publish_packet, publish_mqtt_messages

        # Tuner-Priorität: Web-UI vor App-Proxy umschalten
        orig_prio = list(manager.settings_mgr.settings.tuner_priority)
        orig_thread = manager.engine.stream_thread
        orig_svc = manager.engine.active_service
        try:
            manager.settings_mgr.settings.tuner_priority = ["timer", "web_ui", "app_proxy", "satip"]
            fake_t = threading.Thread(target=lambda: None)
            fake_t.start()
            fake_t.join()
            with patch.object(manager.engine, "stream_thread", type("T", (), {"is_alive": staticmethod(lambda: True)})()):
                q = manager.subscribe_client()
                try:
                    allowed, reason = manager.can_preempt("app_proxy", target_prog_idx=999)
                    self.assertFalse(allowed)
                    self.assertIn("Web-UI", reason)
                finally:
                    manager.unsubscribe_client(q)
        finally:
            manager.settings_mgr.settings.tuner_priority = orig_prio
            manager.engine.stream_thread = orig_thread
            manager.engine.active_service = orig_svc

        # MQTT v3.1.1 Pakete + lokaler TCP-Broker-Empfang
        self.assertTrue(build_mqtt_connect_packet(username="u", password="p").startswith(b"\x10"))
        self.assertTrue(build_mqtt_publish_packet("wisi_s2d/state", b'{"ok":1}').startswith(b"\x31"))

        received_mqtt = bytearray()
        srv_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv_sock.bind(("127.0.0.1", 0))
        srv_sock.listen(1)
        port = srv_sock.getsockname()[1]

        def _fake_broker() -> None:
            conn, _ = srv_sock.accept()
            with conn:
                conn.recv(512)
                conn.sendall(b"\x20\x02\x00\x00")  # CONNACK accepted
                while True:
                    chunk = conn.recv(4096)
                    if not chunk:
                        break
                    received_mqtt.extend(chunk)

        bt = threading.Thread(target=_fake_broker, daemon=True)
        bt.start()
        ok_mq, _ = publish_mqtt_messages("127.0.0.1", port, [("wisi_s2d/state", '{"ok":true}', True)])
        bt.join(timeout=2.0)
        srv_sock.close()
        self.assertTrue(ok_mq)
        self.assertIn(b"wisi_s2d/state", received_mqtt)

        # Diagnose-ZIP & Secret-Anonymisierung
        orig_token = manager.settings_mgr.settings.api_token
        orig_tg = manager.settings_mgr.settings.notify_telegram_bot_token
        orig_wh = manager.settings_mgr.settings.notify_webhook_url
        try:
            manager.settings_mgr.settings.api_token = "super-secret-api-token"
            manager.settings_mgr.settings.notify_telegram_bot_token = "123456:ABC_SecretBotToken"
            manager.settings_mgr.settings.notify_webhook_url = "https://ntfy.sh/secret-topic"
            log_buffer.ring_handler.emit(
                __import__("logging").LogRecord("wisi.test", 20, "", 1, "url=/api/hls/1?st=tok123 bot999999:XYZSecretBot12345", (), None)
            )
            st_z, hdrs_z, raw_z = _http_call("GET", "/api/diagnostics.zip")
            self.assertEqual(st_z, 200)
            self.assertIn("application/zip", hdrs_z.get("content-type", ""))
            with zipfile.ZipFile(io.BytesIO(raw_z), "r") as zf:
                names = set(zf.namelist())
                self.assertEqual(names, {"status.json", "system_env.json", "settings_redacted.json", "timers.json", "auto_timers.json", "logs.txt"})
                settings_red = zf.read("settings_redacted.json").decode("utf-8")
                self.assertNotIn("super-secret-api-token", settings_red)
                self.assertNotIn("ABC_SecretBotToken", settings_red)
                self.assertNotIn("ntfy.sh/secret-topic", settings_red)
                logs_txt = zf.read("logs.txt").decode("utf-8")
                self.assertNotIn("tok123", logs_txt)
                self.assertNotIn("XYZSecretBot12345", logs_txt)
        finally:
            manager.settings_mgr.settings.api_token = orig_token
            manager.settings_mgr.settings.notify_telegram_bot_token = orig_tg
            manager.settings_mgr.settings.notify_webhook_url = orig_wh

        root = Path(__file__).resolve().parents[1]
        self.assertTrue((root / "Dockerfile").is_file())
        self.assertTrue((root / ".github" / "workflows" / "ci.yml").is_file())
        self.assertIn("CAP_NET_BIND_SERVICE", (root / "setup" / "lib" / "service.sh").read_text(encoding="utf-8"))
        self.assertNotIn(b"\r\n", (root / "scripts" / "build_deb.sh").read_bytes())
        self.assertLessEqual(len((root / "scripts" / "build_deb.sh").read_text(encoding="utf-8").splitlines()), 125)

    def test_power_management_rtc_wake_wol_resume_and_system_files(self) -> None:
        from wisi_s2d.web.power import (
            _cli_sync_rtc,
            build_wol_magic_packet,
            get_next_timer_wake_epoch,
            write_rtc_wakealarm,
        )

        wake_ep, wake_ev = get_next_timer_wake_epoch(
            [
                {"id": "a", "status": "completed", "start_time": 2_000_000_500},
                {"id": "b", "status": "scheduled", "title": "Tagesschau", "start_time": 2_000_001_000},
                {"id": "c", "status": "scheduled", "title": "Spaetfilm", "start_time": 2_000_005_000},
            ],
            now=2_000_000_000,
            margin_sec=120,
        )
        self.assertEqual(wake_ep, 2_000_000_880)
        self.assertIsNotNone(wake_ev)

        pkt = build_wol_magic_packet("aa:bb:cc:dd:ee:ff")
        self.assertEqual(len(pkt), 102)
        self.assertEqual(pkt[:6], b"\xff" * 6)
        self.assertEqual(pkt[6:], bytes.fromhex("aabbccddeeff") * 16)

        with tempfile.TemporaryDirectory() as tmp:
            tmp_p = Path(tmp)
            rtc_file = tmp_p / "wakealarm"
            rtc_file.write_text("0\n", encoding="ascii")
            ok_rtc, _ = write_rtc_wakealarm(2_000_000_880, wakealarm_path=rtc_file)
            self.assertTrue(ok_rtc)
            self.assertEqual(rtc_file.read_text(encoding="ascii").strip(), "2000000880")

            timers_json = tmp_p / "timers.json"
            timers_json.write_text(
                json.dumps([{"id": "1", "status": "scheduled", "title": "Doku", "start_time": int(time.time()) + 600}]),
                encoding="utf-8",
            )
            with patch("wisi_s2d.web.power.RTC_WAKEALARM_PATH", rtc_file):
                self.assertEqual(_cli_sync_rtc(timers_json), 0)
            self.assertGreater(int(rtc_file.read_text(encoding="ascii").strip()), int(time.time()))

        st_p, _, raw_p = _http_call("GET", "/api/power/status")
        self.assertEqual(st_p, 200)
        p_json = json.loads(raw_p.decode())["power"]
        self.assertIn("mac_address", p_json)
        self.assertIn("power_wake_margin_sec", p_json)

        orig_rec = manager.scheduler.recording_active
        try:
            manager.scheduler.recording_active = True
            st_susp, _, _ = _http_call("POST", "/api/power/suspend")
            self.assertEqual(st_susp, 409)
        finally:
            manager.scheduler.recording_active = orig_rec

        # Loopback-Aufruf vom Sleep-Hook /api/power/resumed ist auch bei aktivem Passwortschutz erlaubt
        os.environ["WISI_UI_PASSWORD"] = "pw123"
        try:
            st_res, _, raw_res = _http_call("POST", "/api/power/resumed")
            self.assertEqual(st_res, 200)
            self.assertTrue(json.loads(raw_res.decode())["resumed"])
        finally:
            os.environ.pop("WISI_UI_PASSWORD", None)

        root = Path(__file__).resolve().parents[1]
        power_sh = root / "setup" / "lib" / "power.sh"
        power_raw = power_sh.read_bytes()
        self.assertNotIn(b"\r\n", power_raw)
        self.assertLessEqual(len(power_raw.decode("utf-8").splitlines()), 125)
        power_txt = power_raw.decode("utf-8")
        self.assertIn("HandlePowerKey=suspend", power_txt)
        self.assertIn("HandlePowerKeyLongPress=poweroff", power_txt)
        self.assertIn("wisi-wol.service", power_txt)
        self.assertIn("wisi-resume.service", power_txt)
        self.assertIn("/usr/lib/systemd/system-sleep/wisi-power", power_txt)
        self.assertNotIn(") &", power_txt)

    def test_native_ios_swiftui_project_structure(self) -> None:
        import plistlib
        import struct

        root = Path(__file__).resolve().parents[1]
        ios_dir = root / "ios" / "WisiTV"
        app_dir = ios_dir / "WisiTV"
        self.assertTrue((ios_dir / "project.yml").is_file())
        self.assertTrue((root / ".github" / "workflows" / "build-ios.yml").is_file())

        plist_data = plistlib.loads((app_dir / "Info.plist").read_bytes())
        self.assertTrue(plist_data["NSAppTransportSecurity"]["NSAllowsLocalNetworking"])
        self.assertIn("audio", plist_data["UIBackgroundModes"])
        self.assertIn("_http._tcp", plist_data["NSBonjourServices"])

        proj_yml = (ios_dir / "project.yml").read_text(encoding="utf-8")
        self.assertIn("CODE_SIGNING_ALLOWED: NO", proj_yml)
        self.assertIn("AVKit.framework", proj_yml)

        wf_yml = (root / ".github" / "workflows" / "build-ios.yml").read_text(encoding="utf-8")
        self.assertIn("macos-latest", wf_yml)
        self.assertIn("xcodegen generate", wf_yml)
        self.assertIn("WisiTV-unsigned.ipa", wf_yml)

        icon_path = app_dir / "Assets.xcassets" / "AppIcon.appiconset" / "AppIcon.png"
        icon_raw = icon_path.read_bytes()
        self.assertTrue(icon_raw.startswith(b"\x89PNG\r\n\x1a\n"))
        w, h, bit_depth, color_type = struct.unpack(">IIBB", icon_raw[16:26])
        self.assertEqual((w, h, bit_depth, color_type), (1024, 1024, 8, 2))

        for json_file in (app_dir / "Assets.xcassets").rglob("Contents.json"):
            json.loads(json_file.read_text(encoding="utf-8"))

        swift_files = sorted(app_dir.rglob("*.swift"))
        self.assertGreaterEqual(len(swift_files), 8)
        for sf in swift_files:
            self.assertNotIn("ContentView_Preview", sf.read_text(encoding="utf-8"))

    def test_epg_prunes_stale_sorts_and_filters_query(self) -> None:
        from wisi_s2d.core.models import Channel, ServiceEntry
        from wisi_s2d.web.channels_mgr import prune_and_sort_events

        now_ts = time.time()
        past_ts = now_ts - 7200
        cur_ts = now_ts - 600
        fut_ts = now_ts + 7200
        raw_events = [
            {
                "event_id": 1,
                "title": "Uralt Show",
                "date": time.strftime("%Y-%m-%d", time.localtime(past_ts)),
                "time": time.strftime("%H:%M", time.localtime(past_ts)),
                "duration": "00:30",
            },
            {
                "event_id": 3,
                "title": "Spaete Show",
                "date": time.strftime("%Y-%m-%d", time.localtime(fut_ts)),
                "time": time.strftime("%H:%M", time.localtime(fut_ts)),
                "duration": "00:45",
            },
            {
                "event_id": 2,
                "title": "Aktuelle Show",
                "date": time.strftime("%Y-%m-%d", time.localtime(cur_ts)),
                "time": time.strftime("%H:%M", time.localtime(cur_ts)),
                "duration": "01:00",
            },
        ]
        cleaned = prune_and_sort_events(raw_events, now=now_ts)
        self.assertEqual([e["title"] for e in cleaned], ["Aktuelle Show", "Spaete Show"])

        ch1 = Channel(101, 28800, 1, 12188, "H", 27500, 10, "RTL Television", True, "TV")
        ch2 = Channel(102, 28810, 1, 12188, "H", 27500, 11, "RTLZWEI", True, "TV")
        ch3 = Channel(103, 17500, 1, 12545, "H", 22000, 12, "ProSieben", True, "TV")
        manager.channels = [ch1, ch2, ch3]
        manager.services = [
            ServiceEntry(0, 101, 28800, 100, 100, 101, 0x1B, 102, 0x03, 0, "RTL Television"),
            ServiceEntry(1, 102, 28810, 100, 100, 101, 0x1B, 102, 0x03, 0, "RTLZWEI"),
            ServiceEntry(2, 103, 17500, 200, 200, 201, 0x1B, 202, 0x03, 0, "ProSieben"),
        ]
        siblings = manager.ch_mgr._same_transponder_services(manager.services[0])
        self.assertEqual([s.prog_idx for s in siblings], [102])

        manager.ch_mgr.epg_data = {28800: raw_events}
        st_epg, _, raw_epg = _http_call("GET", "/api/epg")
        self.assertEqual(st_epg, 200)
        epg_payload = json.loads(raw_epg.decode())["epg"]
        self.assertEqual([e["title"] for e in epg_payload["28800"]], ["Aktuelle Show", "Spaete Show"])

        with (
            patch.object(manager, "tcp_sock", new=object()),
            patch.object(manager.ch_mgr, "_save_epg_locked"),
            patch.object(
                epg_cli,
                "enrich_with_epg",
                return_value={
                    28810: [raw_events[2]],
                },
            ) as mock_enrich,
        ):
            st_ref, _, raw_ref = _http_call(
                "POST",
                "/api/epg/refresh",
                body=json.dumps({"query": "rtl"}).encode(),
                headers=[(b"content-type", b"application/json")],
            )
            self.assertEqual(st_ref, 200)
            called_svcs = mock_enrich.call_args[0][2]
            self.assertEqual({s.prog_idx for s in called_svcs}, {101, 102})

        root = Path(__file__).resolve().parents[1] / "src" / "wisi_s2d" / "web" / "static" / "js"
        self.assertIn("_upcomingSortedEvents", (root / "epg.js").read_text(encoding="utf-8"))
        self.assertIn("shiftTimeline", (root / "epg_timeline.js").read_text(encoding="utf-8"))

    def test_live_tv_resume_and_offline_zip_upload_update(self) -> None:
        import zipfile
        from wisi_s2d.web import pages, zip_update

        root = Path(__file__).resolve().parents[1] / "src" / "wisi_s2d" / "web"
        self.assertIn("_onServerStreamingSync", (root / "static" / "js" / "player_events.js").read_text(encoding="utf-8"))
        self.assertIn("wisi_web_playing", (root / "static" / "js" / "player_core.js").read_text(encoding="utf-8"))
        self.assertIn("wisi_web_playing", (root / "static" / "js" / "player_actions.js").read_text(encoding="utf-8"))

        sys_html = pages.render_page("system")
        self.assertIn("offlineZipInput", sys_html)
        self.assertIn("uploadOfflineZip", sys_html)
        self.assertIn("sys_zip_upload.js", sys_html)
        self.assertIn("sys-subnav", sys_html)
        self.assertIn("setSystemTab", sys_html)
        self.assertIn("data-sys-tab=\"updates\"", sys_html)

        with tempfile.TemporaryDirectory() as tmp:
            tmp_p = Path(tmp)
            target_dir = tmp_p / "server"
            (target_dir / "src" / "wisi_s2d").mkdir(parents=True)
            (target_dir / "src" / "wisi_s2d" / "old_stale.py").write_text("x=1\n", encoding="utf-8")
            (target_dir / "recordings").mkdir(parents=True)
            timers_file = target_dir / "recordings" / "timers.json"
            timers_file.write_text('[{"id":"keep-me"}]', encoding="utf-8")

            good_zip = tmp_p / "offline.zip"
            with zipfile.ZipFile(good_zip, "w") as zf:
                zf.writestr("repo/src/wisi_s2d/__init__.py", "# ok\n")
                zf.writestr("repo/update.sh", "#!/bin/bash\r\necho ok\r\n")
                zf.writestr("repo/recordings/timers.json", "[]")
                zf.writestr("debs/dummy.deb", "ignored")

            res = zip_update.apply_offline_zip(good_zip, target_dir)
            self.assertIn("src", res["replaced_dirs"])
            self.assertFalse((target_dir / "src" / "wisi_s2d" / "old_stale.py").exists())
            self.assertTrue((target_dir / "src" / "wisi_s2d" / "__init__.py").is_file())
            self.assertNotIn(b"\r\n", (target_dir / "update.sh").read_bytes())
            # Aufnahmen & Timer auf dem Server dürfen niemals überschrieben werden
            self.assertEqual(timers_file.read_text(encoding="utf-8"), '[{"id":"keep-me"}]')

            bad_zip = tmp_p / "traversal.zip"
            with zipfile.ZipFile(bad_zip, "w") as zf:
                zf.writestr("../evil.txt", "nope")
            with self.assertRaises(ValueError):
                zip_update.apply_offline_zip(bad_zip, target_dir)

            with (
                patch("wisi_s2d.web.api_admin.apply_offline_zip", return_value={"replaced_dirs": ["src"], "updated_files": 1, "wheels_installed": False}),
                patch("wisi_s2d.web.api_admin.schedule_service_restart") as mock_restart,
            ):
                orig_rec = manager.scheduler.recording_active
                try:
                    manager.scheduler.recording_active = True
                    st_409, _, _ = _http_call("POST", "/api/update/upload-zip?restart=0", body=good_zip.read_bytes())
                    self.assertEqual(st_409, 409)
                finally:
                    manager.scheduler.recording_active = orig_rec

                st_200, _, raw_200 = _http_call("POST", "/api/update/upload-zip?restart=0", body=good_zip.read_bytes())
                self.assertEqual(st_200, 200)
                self.assertTrue(json.loads(raw_200.decode())["success"])
                mock_restart.assert_not_called()

    def test_deploy_offline_zip_script_builds_and_preserves_deps(self) -> None:
        import importlib.util
        import zipfile

        root = Path(__file__).resolve().parents[1]
        script_path = root / "scripts" / "deploy_offline_zip.py"
        spec = importlib.util.spec_from_file_location("deploy_offline_zip", script_path)
        self.assertIsNotNone(spec)
        assert spec is not None and spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        with tempfile.TemporaryDirectory() as tmp:
            tmp_p = Path(tmp)
            deps_zip = tmp_p / "existing.zip"
            with zipfile.ZipFile(deps_zip, "w") as zf:
                zf.writestr("debs/sample.deb", b"deb-bytes")
                zf.writestr("wheels/sample.whl", b"whl-bytes")
                zf.writestr("README_USB_INSTALL.txt", "USB Anleitung\n")
                zf.writestr("repo/src/old.py", "stale\n")

            out_zip = tmp_p / "built.zip"
            stats = mod.build_offline_zip(root, out_zip, include_deps=True, deps_source_zip=deps_zip)
            self.assertGreater(stats["repo_files"], 20)
            self.assertEqual(stats["deps_files"], 3)
            with zipfile.ZipFile(out_zip, "r") as zchk:
                self.assertIsNone(zchk.testzip())
                names = set(zchk.namelist())
                self.assertIn("offline_install.sh", names)
                self.assertIn("debs/sample.deb", names)
                self.assertIn("wheels/sample.whl", names)
                self.assertIn("repo/src/wisi_s2d/__init__.py", names)
                self.assertNotIn("repo/src/old.py", names)
                self.assertNotIn(b"\r\n", zchk.read("offline_install.sh"))

            from contextlib import redirect_stdout
            import io

            with (
                patch.object(mod.shutil, "which", side_effect=lambda cmd: cmd),
                patch.object(mod.subprocess, "run", return_value=type("R", (), {"returncode": 0})()) as mock_run,
                redirect_stdout(io.StringIO()),
            ):
                rc = mod.deploy_via_scp_and_ssh(
                    out_zip,
                    host="192.168.179.2",
                    user="max",
                    target_dir="/root/wisi-or-s2d-server",
                )
                self.assertEqual(rc, 0)
                self.assertEqual(mock_run.call_count, 2)
                self.assertEqual(mock_run.call_args_list[0][0][0][0], "scp")
                self.assertEqual(mock_run.call_args_list[1][0][0][:2], ["ssh", "-t"])

    def test_usb_storage_lsblk_safety_and_prepare(self) -> None:
        import shutil
        from typing import Any
        from wisi_s2d.web.storage import (
            parse_lsblk_output,
            prepare_usb_recording_drive,
            update_fstab_content,
        )

        lsblk_sample = json.dumps({
            "blockdevices": [
                {
                    "name": "mmcblk0",
                    "path": "/dev/mmcblk0",
                    "type": "disk",
                    "size": 7_800_000_000,
                    "tran": "mmc",
                    "rm": False,
                    "hotplug": False,
                    "children": [
                        {"name": "mmcblk0p1", "path": "/dev/mmcblk0p1", "type": "part", "size": 500_000_000, "fstype": "vfat", "mountpoint": "/boot/efi"},
                        {"name": "mmcblk0p2", "path": "/dev/mmcblk0p2", "type": "part", "size": 7_000_000_000, "fstype": "ext4", "mountpoint": "/"},
                    ],
                },
                {
                    "name": "sda",
                    "path": "/dev/sda",
                    "type": "disk",
                    "size": 64_000_000_000,
                    "tran": "usb",
                    "rm": True,
                    "hotplug": True,
                    "vendor": "SanDisk",
                    "model": "Ultra Fit",
                    "children": [
                        {"name": "sda1", "path": "/dev/sda1", "type": "part", "size": 63_900_000_000, "fstype": "vfat", "label": "STICK", "uuid": "ABCD-1234", "mountpoint": ""},
                    ],
                },
            ]
        })

        devs = parse_lsblk_output(lsblk_sample, disk_usage_fn=lambda _p: shutil.disk_usage("."))
        self.assertEqual(len(devs), 1)
        self.assertEqual(devs[0]["path"], "/dev/sda")
        self.assertEqual(devs[0]["partitions"][0]["path"], "/dev/sda1")
        self.assertTrue(devs[0]["partitions"][0]["fat32_warning"])

        with tempfile.TemporaryDirectory() as tmp:
            tmp_p = Path(tmp)
            mnt_p = tmp_p / "mnt_usb"
            fstab_p = tmp_p / "fstab"
            fstab_p.write_text("# existing\nUUID=1111 / ext4 defaults 0 1\n", encoding="utf-8")

            calls: list[list[str]] = []

            def fake_runner(cmd: list[str], **_kwargs: Any) -> Any:
                calls.append(list(cmd))
                name = os.path.basename(cmd[0])
                if "lsblk" in name:
                    return type("R", (), {"returncode": 0, "stdout": lsblk_sample, "stderr": ""})()
                if "blkid" in name:
                    return type("R", (), {"returncode": 0, "stdout": "9999-8888\n", "stderr": ""})()
                return type("R", (), {"returncode": 0, "stdout": "", "stderr": ""})()

            orig_rec_dir = manager.settings_mgr.settings.recording_dir
            try:
                # 1. Systemdisk darf niemals akzeptiert werden
                ok_sys, msg_sys, _ = prepare_usb_recording_drive("/dev/mmcblk0p2", manager.settings_mgr, runner=fake_runner, mount_point=mnt_p, fstab_path=fstab_p)
                self.assertFalse(ok_sys)
                self.assertIn("geschützt", msg_sys)

                # 2. Formatierung ohne Bestätigung blockiert
                ok_nocfm, _, _ = prepare_usb_recording_drive("/dev/sda1", manager.settings_mgr, format_ext4=True, confirm_format=False, runner=fake_runner, mount_point=mnt_p, fstab_path=fstab_p)
                self.assertFalse(ok_nocfm)

                # 3. Sicheres ext4 Formatieren + Einrichten + fstab
                ok_fmt, _, det = prepare_usb_recording_drive("/dev/sda1", manager.settings_mgr, format_ext4=True, confirm_format=True, label="WISI_REC", runner=fake_runner, mount_point=mnt_p, fstab_path=fstab_p)
                self.assertTrue(ok_fmt)
                self.assertEqual(det["fstype"], "ext4")
                self.assertEqual(det["uuid"], "9999-8888")
                self.assertTrue(any("mkfs.ext4" in c[0] for c in calls))
                self.assertEqual(manager.settings_mgr.settings.recording_dir, str(mnt_p / "recordings"))
                fstab_txt = fstab_p.read_text(encoding="utf-8")
                self.assertIn("UUID=9999-8888", fstab_txt)
                self.assertIn("nofail", fstab_txt)
                # Zweites Update darf keine doppelten Einträge erzeugen
                updated = update_fstab_content(fstab_txt, "7777", "/dev/sda1", "ext4", mnt_p)
                self.assertEqual(updated.count("# wisi-s2d-usb"), 1)
            finally:
                manager.settings_mgr.update({"recording_dir": orig_rec_dir})

    def test_recording_probe_subfolders_and_visual_move_api(self) -> None:
        from wisi_s2d.web import api_record, scheduler
        from wisi_s2d.web.pages import render_page
        from wisi_s2d.web.storage import probe_recording_metadata

        rec_page = render_page("recordings")
        self.assertIn("sys-subnav", rec_page)
        self.assertIn("recDropzones", rec_page)
        self.assertIn("usbDevicesList", rec_page)
        self.assertIn("recMoveModal", rec_page)

        with tempfile.TemporaryDirectory() as tmp:
            tmp_p = Path(tmp)
            internal_dir = tmp_p / "internal_recs"
            usb_dir = tmp_p / "usb_recs"
            internal_dir.mkdir(parents=True, exist_ok=True)
            usb_dir.mkdir(parents=True, exist_ok=True)

            # Gültiger 188-Byte MPEG-TS Sync Stream + Sidecars
            pkt = b"\x47\x00\x00\x10" + b"\xab" * 184
            good_ts = internal_dir / "Film_Abend.ts"
            good_ts.write_bytes(pkt * 40)
            good_ts.with_suffix(".nfo").write_text("<movie><title>Film</title></movie>", encoding="utf-8")
            good_ts.with_suffix(".jpg").write_bytes(b"JPG")

            tiny_ts = internal_dir / "Defekt.ts"
            tiny_ts.write_bytes(b"short")

            meta_ok = probe_recording_metadata(good_ts, run_ffmpeg=False)
            self.assertTrue(meta_ok["ts_head_ok"])
            self.assertTrue(meta_ok["ts_tail_ok"])
            meta_bad = probe_recording_metadata(tiny_ts, run_ffmpeg=False)
            self.assertEqual(meta_bad["completeness"], "incomplete")

            orig_rec_dir = manager.settings_mgr.settings.recording_dir
            try:
                manager.settings_mgr.update({"recording_dir": str(usb_dir)})
                with (
                    patch.object(scheduler, "RECORDINGS_DIR", internal_dir),
                    patch.object(api_record, "RECORDINGS_DIR", internal_dir),
                ):
                    st_f, _, raw_f = _http_call(
                        "POST",
                        "/api/recordings/folder",
                        body=json.dumps({"folder": "Filme", "location": "usb"}).encode(),
                        headers=[(b"content-type", b"application/json")],
                    )
                    self.assertEqual(st_f, 200)
                    self.assertTrue((usb_dir / "Filme").is_dir())

                    st_m, _, raw_m = _http_call(
                        "POST",
                        "/api/recordings/move",
                        body=json.dumps({
                            "filename": "Film_Abend.ts",
                            "src_location": "internal",
                            "dest_location": "usb",
                            "dest_folder": "Filme",
                        }).encode(),
                        headers=[(b"content-type", b"application/json")],
                    )
                    self.assertEqual(st_m, 200)
                    self.assertTrue(json.loads(raw_m.decode())["success"])
                    self.assertFalse(good_ts.exists())
                    self.assertTrue((usb_dir / "Filme" / "Film_Abend.ts").is_file())
                    self.assertTrue((usb_dir / "Filme" / "Film_Abend.nfo").is_file())
                    self.assertTrue((usb_dir / "Filme" / "Film_Abend.jpg").is_file())

                    st_l, _, raw_l = _http_call("GET", "/api/recordings?probe=0")
                    self.assertEqual(st_l, 200)
                    items = json.loads(raw_l.decode())["recordings"]
                    moved = next(i for i in items if i["filename"] == "Film_Abend.ts")
                    self.assertEqual(moved["location"], "usb")
                    self.assertEqual(moved["folder"], "Filme")
                    self.assertEqual(moved["rel_path"], "Filme/Film_Abend.ts")

                    st_s, _, _ = _http_call("GET", "/api/storage/status")
                    self.assertEqual(st_s, 200)

                    st_t, _, raw_t = _http_call(
                        "POST",
                        "/api/storage/target",
                        body=json.dumps({"target": "internal"}).encode(),
                        headers=[(b"content-type", b"application/json")],
                    )
                    self.assertEqual(st_t, 200)
                    self.assertEqual(json.loads(raw_t.decode())["storage"]["active_target"], "internal")
            finally:
                manager.settings_mgr.update({"recording_dir": orig_rec_dir})

    def test_update_status_and_build_info_sync(self) -> None:
        from wisi_s2d.web import api_admin

        with tempfile.TemporaryDirectory() as tmp:
            fake_repo = Path(tmp)
            (fake_repo / ".git").mkdir()
            sha_same = "3bcbf8b000000000000000000000000000000001"
            (fake_repo / ".wisi_build_info.json").write_text(
                json.dumps({"sha": sha_same, "short": "3bcbf8b", "branch": "main"}),
                encoding="utf-8",
            )
            fake_log = fake_repo / "wisi_update.log"
            fake_log.write_text("Schritt 1\nUpdate fertig\n", encoding="utf-8")

            def _fake_co(cmd: list[str], **_kw: object) -> str:
                if "rev-parse" in cmd and "--short" in cmd and "HEAD" in cmd:
                    return "4f141d4"
                if "rev-parse" in cmd and "HEAD" in cmd:
                    return "4f141d4000000000000000000000000000000000"
                if "@{u}" in cmd:
                    return "origin/main"
                if "rev-parse" in cmd and "--short" in cmd:
                    return "3bcbf8b"
                if "rev-parse" in cmd:
                    return sha_same
                return "0"

            with (
                patch.object(api_admin, "_REPO_ROOT", fake_repo),
                patch.object(api_admin, "_UPDATE_LOG_PATH", fake_log),
                patch.object(api_admin.subprocess, "check_output", side_effect=_fake_co),
                patch.object(api_admin.subprocess, "run", return_value=type("R", (), {"returncode": 0})()),
            ):
                chk = api_admin._check_git_update_sync()
                self.assertFalse(chk["available"])
                self.assertEqual(chk["behind"], 0)
                self.assertEqual(chk["local"], "3bcbf8b")

                st_code, _, raw_st = _http_call("GET", "/api/update/status")
                self.assertEqual(st_code, 200)
                st_json = json.loads(raw_st.decode())
                self.assertTrue(st_json["success"])
                self.assertIn("Update fertig", st_json["log"])
                self.assertFalse(st_json["update"]["available"])

    def test_fast_navigation_asset_cache_and_recordings_ui_theme(self) -> None:
        from wisi_s2d.web.pages import _ASSET_VERSION, render_page

        html_tv = render_page("tv")
        html_rec = render_page("recordings")
        self.assertIn(f"core.js?v={_ASSET_VERSION}", html_tv)
        self.assertIn(f"core.js?v={_ASSET_VERSION}", html_rec)
        self.assertIn("nav_fast.js", html_rec)
        self.assertIn("sys-header-card", html_rec)
        self.assertIn("sys-subnav", html_rec)
        self.assertIn("loadRecordings(false)", html_rec)

        st_static, hdrs_static, _ = _http_call("GET", "/static/css/tokens.css")
        self.assertEqual(st_static, 200)
        self.assertIn("max-age=86400", hdrs_static.get("cache-control", ""))

        st_fast, _, raw_fast = _http_call("GET", "/api/recordings?fast=1")
        self.assertEqual(st_fast, 200)
        self.assertTrue(json.loads(raw_fast.decode())["success"])

        html_sys = render_page("system")
        self.assertNotIn("dongleIpInput", html_tv)
        self.assertIn("dongleIpInput", html_sys)
        self.assertIn("sysDongleConnBadge", html_sys)
        self.assertIn("tv-more-menu", html_tv)
        self.assertIn("playerMetricsBox", html_tv)

        html_tuner = render_page("tuner")
        self.assertIn("tunerGaugeSnr", html_tuner)
        self.assertIn("tunerGaugeLock", html_tuner)

    def test_idle_stream_autostop_and_stats_reset(self) -> None:
        from wisi_s2d.core.models import ServiceEntry
        from wisi_s2d.web.stream_engine import StreamEngine

        class DummyMgr:
            tcp_sock = None
            recording_active = False
            hls_mgr = None
            services: list[ServiceEntry] = []
            dongle_proxy = None

            class ch_mgr:
                @staticmethod
                def ensure_epg_for_service_async(_svc: ServiceEntry) -> None:
                    pass

            class scheduler:
                @staticmethod
                def write_chunk(_chunk: bytes) -> None:
                    pass

            def stop_recording(self) -> None:
                pass

        eng = StreamEngine(DummyMgr())  # type: ignore[arg-type]
        eng.idle_auto_stop_sec = 0.05
        eng.active_service = ServiceEntry(pat_index=0, prog_idx=219, service_id=28676, name="Comedy Central")
        eng.stream_stats.update({"is_streaming": True, "bytes": 123456, "elapsed": 999.0, "kbps": 196.0})
        eng._last_client_seen_at = time.monotonic() - 1.0
        eng._last_idle_chk_at = 0.0

        eng._check_idle_timeout()
        self.assertTrue(eng.stream_stop_event.is_set())
        time.sleep(0.1)
        self.assertFalse(eng.stream_stats["is_streaming"])
        self.assertEqual(eng.stream_stats["bytes"], 0)
        self.assertEqual(eng.stream_stats["elapsed"], 0.0)
        self.assertEqual(eng.stream_stats["kbps"], 0.0)

    def test_iptv_m3u_xmltv_logos_xtream_and_hdhomerun(self) -> None:
        import gzip
        from wisi_s2d.web import scheduler
        from wisi_s2d.web.iptv_compat import _vod_stream_id
        from wisi_s2d.web.pages import render_page

        orig_channels = list(manager.channels)
        orig_favs = set(manager.ch_mgr.favorites)
        orig_epg = dict(manager.ch_mgr.epg_data)
        orig_pw = os.environ.get("WISI_UI_PASSWORD")
        try:
            ch_hd = Channel(101, 28106, 1, 11362, "H", 22000, 1, 'Das Erste "HD"', True, "TV")
            ch_sd = Channel(102, 28006, 1, 11362, "H", 22000, 2, "ZDF SD", True, "TV")
            ch_pay = Channel(103, 28007, 1, 11362, "H", 22000, 3, "Sky Cinema HD", False, "TV")
            ch_rad = Channel(104, 28008, 1, 11362, "H", 22000, 4, "Bayern 3", True, "RADIO")
            manager.channels = [ch_hd, ch_sd, ch_pay, ch_rad]
            manager.ch_mgr.favorites = {101}
            future_start = time.time() + 3600
            ev_date = time.strftime("%Y-%m-%d", time.localtime(future_start))
            ev_time = time.strftime("%H:%M", time.localtime(future_start))
            manager.ch_mgr.epg_data = {
                28106: [
                    {"event_id": 1, "title": "Tagesschau", "date": ev_date, "time": ev_time, "duration": "00:15"},
                    {"event_id": 1, "title": "Tagesschau", "date": ev_date, "time": ev_time, "duration": "00:15"},
                ],
            }

            # M3U full attributes & escaping
            st, hdrs, raw = _http_call("GET", "/playlist.m3u")
            self.assertEqual(st, 200)
            txt = raw.decode("utf-8")
            self.assertIn('x-tvg-url="http://127.0.0.1:8888/xmltv.xml"', txt)
            self.assertIn('url-tvg="http://127.0.0.1:8888/xmltv.xml"', txt)
            self.assertIn('tvg-logo="http://127.0.0.1:8888/api/logo/101.png"', txt)
            self.assertIn('radio="true"', txt)
            self.assertIn("Das Erste 'HD'", txt)
            self.assertNotIn('tvg-name="Das Erste "HD""', txt)
            self.assertIn("inline", hdrs.get("content-disposition", ""))

            # M3U filters
            txt_fta = _http_call("GET", "/playlist.m3u?fta=1&type=tv")[2].decode("utf-8")
            self.assertIn("ZDF SD", txt_fta)
            self.assertNotIn("Sky Cinema HD", txt_fta)
            self.assertNotIn("Bayern 3", txt_fta)

            txt_rad = _http_call("GET", "/playlist.m3u?type=radio")[2].decode("utf-8")
            self.assertIn("Bayern 3", txt_rad)
            self.assertNotIn("ZDF SD", txt_rad)

            txt_hd = _http_call("GET", "/playlist.m3u?hd=1")[2].decode("utf-8")
            self.assertIn("Das Erste", txt_hd)
            self.assertNotIn("ZDF SD", txt_hd)

            txt_fav = _http_call("GET", "/playlist.m3u?fav=1")[2].decode("utf-8")
            self.assertIn("Das Erste", txt_fav)
            self.assertNotIn("ZDF SD", txt_fav)

            st_m3u8, hdrs_m3u8, raw_m3u8 = _http_call("GET", "/playlist.m3u8?mode=hls&download=1")
            self.assertEqual(st_m3u8, 200)
            self.assertIn("mpegurl", hdrs_m3u8.get("content-type", ""))
            self.assertIn("attachment", hdrs_m3u8.get("content-disposition", ""))
            self.assertIn("/api/hls/101/index.m3u8", raw_m3u8.decode("utf-8"))

            txt_raw = _http_call("GET", "/playlist.m3u?mode=raw")[2].decode("utf-8")
            self.assertIn("/api/stream/101.ts?raw=1", txt_raw)

            # XMLTV aliases, gzip & logo icons + deduplication
            st_epg, _, raw_epg = _http_call("GET", "/epg.xml")
            self.assertEqual(st_epg, 200)
            epg_txt = raw_epg.decode("utf-8")
            self.assertIn('<icon src="http://127.0.0.1:8888/api/logo/101.png" />', epg_txt)
            self.assertEqual(epg_txt.count("Tagesschau"), 1)

            st_gz, hdrs_gz, raw_gz = _http_call("GET", "/xmltv.xml.gz")
            self.assertEqual(st_gz, 200)
            self.assertIn("application/gzip", hdrs_gz.get("content-type", ""))
            gz_txt = gzip.decompress(raw_gz).decode("utf-8")
            self.assertIn('<icon src="http://127.0.0.1:8888/api/logo/101.png" />', gz_txt)

            # PNG logo endpoint
            st_logo, hdrs_logo, raw_logo = _http_call("GET", "/api/logo/101.png")
            self.assertEqual(st_logo, 200)
            self.assertEqual(hdrs_logo.get("content-type"), "image/png")
            self.assertTrue(raw_logo.startswith(b"\x89PNG\r\n\x1a\n"))

            # HEAD stream must NOT invoke manager.start_stream
            with patch.object(manager, "start_stream") as start_mock:
                st_head, _, raw_head = _http_call("HEAD", "/api/stream/101.ts")
                self.assertEqual(st_head, 200)
                self.assertEqual(raw_head, b"")
                start_mock.assert_not_called()

            # Xtream Codes API
            st_p, _, raw_p = _http_call("GET", "/player_api.php?username=wisi&password=wisi")
            self.assertEqual(st_p, 200)
            self.assertEqual(json.loads(raw_p.decode())["user_info"]["auth"], 1)

            cats = json.loads(_http_call("GET", "/player_api.php?username=wisi&password=wisi&action=get_live_categories")[2].decode())
            self.assertTrue(any(c["category_name"] == "Favoriten" for c in cats))
            streams = json.loads(_http_call("GET", "/player_api.php?username=wisi&password=wisi&action=get_live_streams")[2].decode())
            self.assertEqual(len(streams), 4)
            epg_short = json.loads(_http_call("GET", "/player_api.php?username=wisi&password=wisi&action=get_short_epg&stream_id=101")[2].decode())
            self.assertEqual(len(epg_short["epg_listings"]), 1)

            self.assertEqual(_http_call("GET", "/get.php?username=wisi&password=wisi&output=ts")[0], 200)
            self.assertEqual(_http_call("GET", "/xmltv.php?username=wisi&password=wisi")[0], 200)

            with patch.object(manager, "start_stream") as start_mock:
                self.assertEqual(_http_call("HEAD", "/live/wisi/wisi/101.ts")[0], 200)
                start_mock.assert_not_called()

            with tempfile.TemporaryDirectory() as tmp:
                rec_dir = Path(tmp)
                rec_file = rec_dir / "Show_Test.ts"
                rec_file.write_bytes(b"\x47" * 188)
                with (
                    patch.object(scheduler, "RECORDINGS_DIR", rec_dir),
                    patch.object(manager.scheduler, "list_recordings", return_value=[{"filename": "Show_Test.ts", "rel_path": "Show_Test.ts", "is_mp4": False}]),
                    patch.object(manager.scheduler, "resolve_recording_path", return_value=rec_file),
                ):
                    vods = json.loads(_http_call("GET", "/player_api.php?username=wisi&password=wisi&action=get_vod_streams")[2].decode())
                    self.assertEqual(len(vods), 1)
                    vid = _vod_stream_id("Show_Test.ts")
                    st_vod, _, raw_vod = _http_call("GET", f"/movie/wisi/wisi/{vid}.ts")
                    self.assertEqual(st_vod, 200)
                    self.assertEqual(len(raw_vod), 188)

            # Xtream auth rejection when WISI_UI_PASSWORD is active
            os.environ["WISI_UI_PASSWORD"] = "iptvpass"
            bad_auth = json.loads(_http_call("GET", "/player_api.php?username=wisi&password=wrong")[2].decode())
            self.assertEqual(bad_auth["user_info"]["auth"], 0)
            self.assertEqual(_http_call("GET", "/get.php?username=wisi&password=wrong")[0], 401)
            self.assertEqual(_http_call("GET", "/xmltv.php?username=wisi&password=wrong")[0], 401)
            self.assertEqual(_http_call("HEAD", "/live/wisi/wrong/101.ts")[0], 401)
            self.assertEqual(_http_call("HEAD", "/movie/wisi/wrong/1.ts")[0], 401)
            self.assertEqual(_http_call("GET", "/api/logo/101.png")[0], 200)
            ok_auth = json.loads(_http_call("GET", "/player_api.php?username=wisi&password=iptvpass")[2].decode())
            self.assertEqual(ok_auth["user_info"]["auth"], 1)
            os.environ.pop("WISI_UI_PASSWORD", None)

            # HDHomeRun endpoints
            disc = json.loads(_http_call("GET", "/discover.json")[2].decode())
            self.assertEqual(disc["FriendlyName"], "WISI OR S2D")
            self.assertEqual(disc["LineupURL"], "http://127.0.0.1:8888/lineup.json")
            lstat = json.loads(_http_call("GET", "/lineup_status.json")[2].decode())
            self.assertEqual(lstat["Source"], "Satellite")
            lineup = json.loads(_http_call("GET", "/lineup.json")[2].decode())
            self.assertEqual(len(lineup), 2)
            lineup_all = json.loads(_http_call("GET", "/lineup.json?all=1")[2].decode())
            self.assertEqual(len(lineup_all), 4)

            # System UI IPTV Hub
            html_sys = render_page("system")
            self.assertIn("iptvM3uUrl", html_sys)
            self.assertIn("sys_iptv.js", html_sys)
        finally:
            manager.channels = orig_channels
            manager.ch_mgr.favorites = orig_favs
            manager.ch_mgr.epg_data = orig_epg
            if orig_pw is None:
                os.environ.pop("WISI_UI_PASSWORD", None)
            else:
                os.environ["WISI_UI_PASSWORD"] = orig_pw

    def test_remote_https_security_rate_limit_headers_external_san_and_resilience(self) -> None:
        from wisi_s2d.web import certs
        from wisi_s2d.web.app import sd_notify
        from wisi_s2d.web.auth import login_limiter
        from wisi_s2d.web.pages import render_page
        from wisi_s2d.web.settings_mgr import normalize_external_host
        from wisi_s2d.web.stream_engine import StreamEngine

        orig_pw = os.environ.get("WISI_UI_PASSWORD")
        orig_ext_env = os.environ.get("WISI_EXTERNAL_HOST")
        orig_notify = os.environ.get("NOTIFY_SOCKET")
        orig_ext_setting = manager.settings_mgr.settings.external_host
        try:
            login_limiter.reset()

            # 1) Security headers (HTTP & HTTPS HSTS)
            st_http, hdrs_http, _ = _http_call("GET", "/api/health")
            self.assertEqual(st_http, 200)
            self.assertEqual(hdrs_http.get("x-content-type-options"), "nosniff")
            self.assertEqual(hdrs_http.get("x-frame-options"), "SAMEORIGIN")
            self.assertEqual(hdrs_http.get("referrer-policy"), "same-origin")
            self.assertIn("camera=()", hdrs_http.get("permissions-policy", ""))
            self.assertNotIn("strict-transport-security", hdrs_http)

            st_https, hdrs_https, _ = _http_call("GET", "/api/health", scheme="https")
            self.assertEqual(st_https, 200)
            self.assertIn("max-age=", hdrs_https.get("strict-transport-security", ""))

            # 2) /api/health hides internals when auth enabled and caller unauthenticated
            os.environ["WISI_UI_PASSWORD"] = "StrongPass99!"
            st_h, _, raw_h = _http_call("GET", "/api/health")
            self.assertEqual(st_h, 200)
            self.assertEqual(json.loads(raw_h.decode()), {"ok": True})

            # 3) Login cookie Secure flag on HTTPS
            st_ok, hdrs_ok, _ = _http_call(
                "POST",
                "/api/auth/login",
                body=json.dumps({"password": "StrongPass99!"}).encode(),
                headers=[(b"content-type", b"application/json")],
                scheme="https",
            )
            self.assertEqual(st_ok, 200)
            self.assertIn("secure", hdrs_ok.get("set-cookie", "").lower())

            # 4) Login brute-force rate limiting (429 + Retry-After)
            login_limiter.reset()
            for _ in range(7):
                st_bad, _, _ = _http_call(
                    "POST",
                    "/api/auth/login",
                    body=json.dumps({"password": "wrong"}).encode(),
                    headers=[(b"content-type", b"application/json")],
                )
                self.assertEqual(st_bad, 401)
            st_lock, hdrs_lock, _ = _http_call(
                "POST",
                "/api/auth/login",
                body=json.dumps({"password": "wrong"}).encode(),
                headers=[(b"content-type", b"application/json")],
            )
            self.assertEqual(st_lock, 429)
            self.assertTrue(int(hdrs_lock.get("retry-after", "0")) > 0)

            # 5) Xtream Codes shares rate limiter (429 + Retry-After)
            st_xp, hdrs_xp, _ = _http_call("GET", "/player_api.php?username=wisi&password=wrong")
            self.assertEqual(st_xp, 429)
            self.assertTrue(int(hdrs_xp.get("retry-after", "0")) > 0)
            st_gm, hdrs_gm, _ = _http_call("GET", "/get.php?username=wisi&password=wrong")
            self.assertEqual(st_gm, 429)
            self.assertTrue(int(hdrs_gm.get("retry-after", "0")) > 0)
            login_limiter.reset()
            os.environ.pop("WISI_UI_PASSWORD", None)

            # 6) external_host normalization, redaction & TLS SAN cert regeneration
            self.assertEqual(
                normalize_external_host("HTTPS://Debian.Test.MyFRITZ.net:8443/path"),
                "debian.test.myfritz.net",
            )
            with tempfile.TemporaryDirectory() as tmp:
                cert_dir = Path(tmp)
                with (
                    patch.object(certs, "DEFAULT_CERT_DIR", cert_dir),
                    patch("wisi_s2d.web.api_admin.get_cert_info", lambda: certs.get_cert_info(cert_dir)),
                    patch(
                        "wisi_s2d.web.api_admin.ensure_server_cert",
                        lambda **kw: certs.ensure_server_cert(cert_dir=cert_dir, **kw),
                    ),
                    patch.object(manager.settings_mgr, "save"),
                ):
                    st_reg, _, raw_reg = _http_call(
                        "POST",
                        "/api/https/regenerate",
                        body=json.dumps({"external_host": "https://debian.test.myfritz.net:8443/"}).encode(),
                        headers=[(b"content-type", b"application/json")],
                    )
                    self.assertEqual(st_reg, 200)
                    reg_data = json.loads(raw_reg.decode())
                    self.assertEqual(reg_data["external_host"], "debian.test.myfritz.net")
                    self.assertIn("debian.test.myfritz.net", reg_data["dns_names"])
                    self.assertEqual(manager.settings_mgr.get_redacted()["external_host"], "***CONFIGURED***")

                    # Subsequent 0-arg get_cert_info() still reports SAN from leaf cert
                    info_again = certs.get_cert_info(cert_dir)
                    self.assertIn("debian.test.myfritz.net", info_again["dns_names"])

            # 7) QR accepts both url= and data=, rejects >512 chars
            self.assertEqual(_http_call("GET", "/api/qr?data=https://example.com/test.m3u")[0], 200)
            self.assertEqual(_http_call("GET", "/api/qr?url=https://example.com/test.m3u")[0], 200)
            self.assertEqual(_http_call("GET", f"/api/qr?url={'a' * 513}")[0], 400)

            # 8) StreamEngine._run_stream_worker wakes subscribers with EOF b"" on unexpected exit
            class DummyMgr:
                tcp_sock = object()
                lock = threading.RLock()

                class scheduler:
                    @staticmethod
                    def write_chunk(_c: bytes) -> None:
                        pass

            eng = StreamEngine(DummyMgr())  # type: ignore[arg-type]
            cli_q = eng.subscribe_client()
            svc = ServiceEntry(pat_index=0, prog_idx=101, service_id=101, name="Test")
            with patch("wisi_s2d.web.stream_engine.stream", side_effect=RuntimeError("boom")):
                eng._run_stream_worker(svc)
            self.assertEqual(cli_q.get_nowait(), b"")
            self.assertFalse(eng.stream_stats["is_streaming"])

            # 9) sd_notify sends UDP datagram to NOTIFY_SOCKET and no-ops when unset
            os.environ.pop("NOTIFY_SOCKET", None)
            self.assertFalse(sd_notify("WATCHDOG=1"))
            with tempfile.TemporaryDirectory() as tmp:
                sock_path = str(Path(tmp) / "notify.sock")
                with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as srv_sock:
                    srv_sock.bind(sock_path)
                    srv_sock.settimeout(2.0)
                    os.environ["NOTIFY_SOCKET"] = sock_path
                    self.assertTrue(sd_notify("WATCHDOG=1"))
                    self.assertEqual(srv_sock.recv(64), b"WATCHDOG=1")

            # 10) System UI security card & systemd hardening files
            html_sys = render_page("system")
            self.assertIn("secAuthBadge", html_sys)
            self.assertIn("sysExternalHost", html_sys)
            self.assertIn("sys_security.js", html_sys)

            for svc_rel in ("setup/lib/service.sh", "scripts/wisi-server.service"):
                txt_svc = (ROOT / svc_rel).read_text(encoding="utf-8")
                self.assertIn("StartLimitIntervalSec=0", txt_svc)
                self.assertIn("WatchdogSec=90", txt_svc)
        finally:
            login_limiter.reset()
            manager.settings_mgr.settings.external_host = orig_ext_setting
            if orig_pw is None:
                os.environ.pop("WISI_UI_PASSWORD", None)
            else:
                os.environ["WISI_UI_PASSWORD"] = orig_pw
            if orig_ext_env is None:
                os.environ.pop("WISI_EXTERNAL_HOST", None)
            else:
                os.environ["WISI_EXTERNAL_HOST"] = orig_ext_env
            if orig_notify is None:
                os.environ.pop("NOTIFY_SOCKET", None)
            else:
                os.environ["NOTIFY_SOCKET"] = orig_notify


if __name__ == "__main__":
    unittest.main()
