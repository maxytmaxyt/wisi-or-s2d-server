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
) -> tuple[int, dict[str, str], bytes]:
    path, _, qs = target.partition("?")
    sent = False

    async def receive() -> dict[str, object]:
        nonlocal sent
        if sent:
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
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("ascii"),
        "query_string": qs.encode("ascii"),
        "headers": headers or [],
        "client": ("127.0.0.1", 12345),
        "server": ("127.0.0.1", 8888),
    }
    await app(scope, receive, send)
    return status, resp_headers, b"".join(chunks)


def _http_call(
    method: str,
    target: str,
    body: bytes = b"",
    headers: list[tuple[bytes, bytes]] | None = None,
) -> tuple[int, dict[str, str], bytes]:
    return asyncio.run(_asgi_request(method, target, body=body, headers=headers))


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
        xml_desc = b'<evt des="Ausfuehrliche Beschreibung & Demo" />\x00'
        r1 = b"\xf6\x35" + struct.pack(">I", len(xml_desc)) + _usbs()
        r2 = xml_desc + _usbs()
        fake = _FakeTcpSocket([r1, r2])
        text = epg_cli.fetch_event_description(fake, threading.Lock(), 0x40B7008F, 123)
        self.assertIn("Ausfuehrliche Beschreibung", text)
        self.assertEqual(len(fake.sent), 2)
        self.assertEqual(fake.sent[0][15:21], b"\xf6APIX\x35")
        self.assertEqual(fake.sent[1][15:21], b"\xf6APIX\x36")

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

        st_home, _, raw_home = _http_call("GET", "/")
        self.assertEqual(st_home, 200)
        home_html = raw_home.decode()
        self.assertIn("apple-mobile-web-app-capable", home_html)
        self.assertIn("apple-touch-icon", home_html)
        self.assertIn("pwa_install.js", home_html)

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


if __name__ == "__main__":
    unittest.main()
