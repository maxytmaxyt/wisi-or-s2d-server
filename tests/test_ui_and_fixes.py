from __future__ import annotations

import json
from pathlib import Path
import struct
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from wisi_s2d.core import channels as wisi_channels
from wisi_s2d.core.models import Channel, channel_to_service
from wisi_s2d.core.scan import (
    parse_dongle_info_phase1,
    parse_dongle_info_phase2,
    parse_dongle_info_phase3,
)
from wisi_s2d.web.app import app
from wisi_s2d.web.streamer import DongleManager


class ChannelParsingFixTests(unittest.TestCase):
    def test_hex_prog_idx_without_prefix(self) -> None:
        xml = b'<ch_List><ch prog_idx="40de0110" s_id="28800" ts_id="1" freq="12188" pol="H" sym="27500" lcn="4" s_name="RTL Austria" fta="1" type="TV" /></ch_List>'
        chs = wisi_channels.parse_chlist_xml(xml)
        self.assertEqual(len(chs), 1)
        ch = chs[0]
        self.assertEqual(ch.prog_idx, 0x40DE0110)
        self.assertEqual(ch.service_id, 28800)
        self.assertEqual(ch.name, "RTL Austria")
        self.assertTrue(ch.fta)
        self.assertFalse(ch.is_radio)
        self.assertFalse(ch.is_encrypted)

    def test_hex_prog_idx_with_prefix(self) -> None:
        xml = b'<ch_List><ch prog_idx="0x48C000A5" s_id="28400" ts_id="1093" freq="12266" pol="H" sym="27500" lcn="491" s_name="hr1" fta="1" type="RD" /></ch_List>'
        chs = wisi_channels.parse_chlist_xml(xml)
        self.assertEqual(len(chs), 1)
        ch = chs[0]
        self.assertEqual(ch.prog_idx, 0x48C000A5)
        self.assertTrue(ch.is_radio)
        self.assertFalse(ch.is_encrypted)

    def test_decimal_prog_idx(self) -> None:
        # 1083375616 = 0x40920000
        xml = b'<ch_List><ch prog_idx="1083375616" s_id="28721" ts_id="1051" freq="10744" pol="H" sym="22000" lcn="69" s_name="tagesschau24" fta="1" type="TV" /></ch_List>'
        chs = wisi_channels.parse_chlist_xml(xml)
        self.assertEqual(len(chs), 1)
        self.assertEqual(chs[0].prog_idx, 1083375616)
        self.assertEqual(chs[0].name, "tagesschau24")

    def test_html_entities_and_unclosed_tags(self) -> None:
        xml = b'<ch_List><ch prog_idx="40d600de" s_id="20002" ts_id="1" freq="12051" pol="V" sym="27500" lcn="5" s_name="ProSieben &amp; SAT.1" fta="1" type="TV"></ch></ch_List>'
        chs = wisi_channels.parse_chlist_xml(xml)
        self.assertEqual(len(chs), 1)
        self.assertEqual(chs[0].name, "ProSieben & SAT.1")

    def test_channel_to_service_preserves_channel(self) -> None:
        ch = Channel(
            prog_idx=0x40B7008F,
            service_id=11110,
            ts_id=1010,
            freq=11362,
            pol="H",
            sym=22000,
            lcn=1,
            name="ZDF HD",
            fta=True,
            ch_type="TV",
        )
        svc = channel_to_service(ch, 0)
        self.assertEqual(svc.prog_idx, 0x40B7008F)
        self.assertEqual(svc.service_id, 11110)
        self.assertIsNotNone(svc.channel)
        self.assertEqual(svc.channel.freq, 11362)
        self.assertEqual(svc.channel.pol, "H")


class DongleInfoParserTests(unittest.TestCase):
    def test_parse_dongle_info_phase1(self) -> None:
        payload = bytearray(64)
        payload[0] = 0xFA
        payload[1] = 0x00
        payload[2] = 26  # DVB-S2
        struct.pack_into(">H", payload, 3, 0x0102)
        struct.pack_into(">H", payload, 5, 0x0201)
        struct.pack_into(">H", payload, 7, 0x0304)
        payload[9] = 5
        payload[30] = 0x02
        payload[31] = 0x01
        payload[12:20] = b"\x01\x02\x03\x04\x05\x06\x07\x08"

        info = parse_dongle_info_phase1(bytes(payload))
        self.assertEqual(info["tuner_type"], 26)
        self.assertEqual(info["tuner_name"], "DVB-S2")
        self.assertEqual(info["customer_id"], 0x0102)
        self.assertEqual(info["hw_version"], 0x0201)
        self.assertEqual(info["sw_version"], 0x0304)
        self.assertEqual(info["loader_version"], 5)
        self.assertEqual(info["usb_proto_ver"], 2)
        self.assertTrue(info["has_phase2"])
        self.assertEqual(info["chip_id"], "0102030405060708")

    def test_parse_dongle_info_phase2(self) -> None:
        payload = bytearray(51)
        payload[0] = 0xFA
        payload[1] = 0x07
        model = b"TC711CXD"
        payload[3 : 3 + len(model)] = model
        struct.pack_into(">I", payload, 35, 14280)

        info = parse_dongle_info_phase2(bytes(payload))
        self.assertEqual(info["model_name"], "TC711CXD")
        self.assertEqual(info["svn_revision"], 14280)

    def test_parse_dongle_info_phase3(self) -> None:
        payload = bytearray(480)
        payload[0] = 0xFA
        payload[1] = 0x08
        payload[2:8] = bytes((0x00, 0x11, 0x22, 0x33, 0x44, 0x55))
        payload[8:12] = bytes((192, 168, 178, 32))
        payload[12:16] = bytes((192, 168, 178, 10))
        payload[19] = 1
        payload[21] = 1
        payload[24] = 1

        info = parse_dongle_info_phase3(bytes(payload))
        self.assertEqual(info["dongle_mac"], "00:11:22:33:44:55")
        self.assertEqual(info["dongle_ip"], "192.168.178.32")
        self.assertEqual(info["client_ip"], "192.168.178.10")
        self.assertEqual(info["clear_fta_stream"], 1)


class DongleManagerTests(unittest.TestCase):
    def test_manager_initialization_and_cached_epg(self) -> None:
        dm = DongleManager()
        self.assertFalse(dm.is_connected())
        self.assertGreater(len(dm.channels), 0)
        self.assertGreater(len(dm.epg_data), 0)
        info = dm.get_dongle_info()
        self.assertIsInstance(info, dict)
        self.assertEqual(info.get("model_name"), "WISI OR S2D")

    def test_generate_m3u(self) -> None:
        dm = DongleManager()
        m3u = dm.generate_m3u("http://127.0.0.1:8888")
        self.assertTrue(m3u.startswith("#EXTM3U"))
        self.assertIn("http://127.0.0.1:8888/api/stream/", m3u)
        self.assertIn("ZDF HD", m3u)

    def test_recordings_list(self) -> None:
        dm = DongleManager()
        recs = dm.list_recordings()
        self.assertIsInstance(recs, list)

    def test_timers_crud(self) -> None:
        dm = DongleManager()
        ok, msg, entry = dm.add_timer(
            prog_idx=0x40B7008F,
            title="Test Tagesschau",
            start_time=1800000000.0,
            duration_minutes=15,
        )
        self.assertTrue(ok)
        self.assertIsNotNone(entry)
        self.assertEqual(entry.title, "Test Tagesschau")
        self.assertEqual(entry.duration_minutes, 15)

        timers = dm.list_timers()
        found = any(t["id"] == entry.id for t in timers)
        self.assertTrue(found)

        ok_del, _ = dm.delete_timer(entry.id)
        self.assertTrue(ok_del)
        timers_after = dm.list_timers()
        self.assertFalse(any(t["id"] == entry.id for t in timers_after))

    def test_delete_recording(self) -> None:
        dm = DongleManager()
        from wisi_s2d.web.streamer import RECORDINGS_DIR
        RECORDINGS_DIR.mkdir(parents=True, exist_ok=True)
        test_file = RECORDINGS_DIR / "test_temp_recording.ts"
        test_file.write_bytes(b"\x47" * 188)
        self.assertTrue(test_file.is_file())

        ok, _ = dm.delete_recording("test_temp_recording.ts")
        self.assertTrue(ok)
        self.assertFalse(test_file.is_file())

    def test_stream_engine_subscribe_unsubscribe(self) -> None:
        dm = DongleManager()
        q = dm.engine.subscribe_client()
        self.assertIn(q, dm.engine.stream_clients)
        dm.engine.unsubscribe_client(q)
        self.assertNotIn(q, dm.engine.stream_clients)


class WebAppStructureTests(unittest.TestCase):
    def test_html_page_contains_ui_components(self) -> None:
        from wisi_s2d.web.pages import render_page
        from wisi_s2d.web.state import STATIC_DIR

        tv_html = render_page("tv")
        self.assertIn("WISI OR S2D", tv_html)
        self.assertIn("videoElement", tv_html)
        self.assertIn("mpegts.min.js", tv_html)
        self.assertIn("gaugeAgc", tv_html)
        self.assertIn("gaugeSnr", tv_html)
        self.assertIn("page-tv", tv_html)
        self.assertIn("channelsTableBody", tv_html)
        self.assertIn('href="/epg"', tv_html)
        self.assertIn('href="/tuner"', tv_html)
        self.assertIn('href="/recordings"', tv_html)
        self.assertIn('href="/system"', tv_html)

        epg_html = render_page("epg")
        self.assertIn("page-epg", epg_html)
        self.assertIn("epgGrid", epg_html)

        tuner_html = render_page("tuner")
        self.assertIn("page-tuner", tuner_html)
        self.assertIn("scanBox", tuner_html)
        self.assertIn("tuner-hero-meters", tuner_html)

        rec_html = render_page("recordings")
        self.assertIn("page-recordings", rec_html)
        self.assertIn("timerChannelSelect", rec_html)
        self.assertIn("timersList", rec_html)
        self.assertIn("autoTimerQuery", rec_html)
        self.assertIn("autoTimersList", rec_html)
        self.assertIn("recTrimModal", rec_html)

        sys_html = render_page("system")
        self.assertIn("page-system", sys_html)
        self.assertIn("infoTable", sys_html)
        self.assertIn("serverLogsOutput", sys_html)

        self.assertIn("motion.css", tv_html)
        self.assertIn("ui_ux.js", tv_html)
        self.assertIn("data-epg-filter", epg_html)

        # Jede eigene HTML/CSS/JS-Datei bleibt modular (~<= 120 Zeilen)
        for p in STATIC_DIR.rglob("*"):
            if p.is_file() and p.name != "mpegts.min.js":
                line_count = len(p.read_text(encoding="utf-8").splitlines())
                self.assertLessEqual(line_count, 120, f"{p.name} hat {line_count} Zeilen")

    def test_app_routes_registered(self) -> None:
        paths = [route.path for route in app.routes if hasattr(route, "path")]
        self.assertIn("/", paths)
        self.assertIn("/epg", paths)
        self.assertIn("/tuner", paths)
        self.assertIn("/recordings", paths)
        self.assertIn("/system", paths)
        self.assertIn("/playlist.m3u", paths)
        self.assertIn("/api/status", paths)
        self.assertIn("/api/channels", paths)
        self.assertIn("/api/stream/{prog_idx}", paths)
        self.assertIn("/api/recordings", paths)
        self.assertIn("/api/timers", paths)
        self.assertIn("/api/tuner/tune", paths)
        self.assertIn("/api/tuner/scan/start", paths)


class BugfixRegressionTests(unittest.TestCase):
    def test_ts_sync_wraparound_and_duplicate_seq_zero(self) -> None:
        from wisi_s2d.core.ts_sync import align_ts_packets
        from wisi_s2d.protocol import protocol

        ts_block = (b"\x47" + bytes(187)) * 256
        assert len(ts_block) == protocol.UDP_REQUEST_LEN

        def make_udp_pkt(seq: int) -> bytes:
            extra = bytearray(64)
            extra[0:8] = b"EXTRACSW"
            extra[12] = seq
            return ts_block + bytes(extra) + (b"USBS" + bytes(9))

        chunk1, seq1, retry1 = align_ts_packets(make_udp_pkt(255), 254)
        self.assertFalse(retry1)
        self.assertEqual(seq1, 255)
        self.assertEqual(len(chunk1), protocol.UDP_REQUEST_LEN)

        # Normal wraparound 255 -> 0
        chunk2, seq2, retry2 = align_ts_packets(make_udp_pkt(0), seq1)
        self.assertFalse(retry2)
        self.assertEqual(seq2, 0)

        # Duplicate seq=0 must be rejected when EXTRACSW sequence counter is active
        chunk_dup, seq_dup, retry_dup = align_ts_packets(make_udp_pkt(0), seq2)
        self.assertTrue(retry_dup)
        self.assertEqual(seq_dup, 0)
        self.assertEqual(chunk_dup, b"")

        # Backward out-of-order seq=255 after seq=1 must be rejected
        chunk_old, seq_old, retry_old = align_ts_packets(make_udp_pkt(255), 1)
        self.assertTrue(retry_old)
        self.assertEqual(seq_old, 1)
        self.assertEqual(chunk_old, b"")

    def test_ts_sync_real_dongle_zero_seq_without_extracsw(self) -> None:
        from wisi_s2d.core.ts_sync import align_ts_packets
        from wisi_s2d.protocol import protocol

        ts_a = (b"\x47\x17\xde\x90" + b"\x01" * 184) * 256
        ts_b = (b"\x47\x17\xde\x91" + b"\x02" * 184) * 256
        usbs = b"USBS" + bytes(9)

        # Block 0 auf echter Hardware: Metadaten in extra[0..10], extra[12]=0, kein EXTRACSW
        extra0 = bytearray(64)
        extra0[:4] = bytes([0x01, 0x00, 0x64, 0x3F])
        pkt0 = ts_a + bytes(extra0) + usbs

        # Block 1 auf echter Hardware: 64 Nullbytes + USBS
        pkt1 = ts_b + bytes(64) + usbs
        pkt1_dup = ts_b + bytes(64) + usbs

        chunk0, seq0, retry0 = align_ts_packets(pkt0, -1, None)
        self.assertFalse(retry0)
        self.assertEqual(seq0, 0)
        self.assertEqual(len(chunk0), protocol.UDP_REQUEST_LEN)

        chunk1, seq1, retry1 = align_ts_packets(pkt1, seq0, ts_a)
        self.assertFalse(retry1)
        self.assertEqual(seq1, 0)
        self.assertEqual(chunk1, ts_b)

        # Echtes Duplikat (gleicher TS-Payload) muss erkannt werden
        chunk_dup, seq_dup, retry_dup = align_ts_packets(pkt1_dup, seq1, ts_b)
        self.assertTrue(retry_dup)
        self.assertEqual(chunk_dup, b"")

    def test_signal_monitor_percent_and_lock_interpretation(self) -> None:
        from unittest.mock import MagicMock, patch
        from wisi_s2d.web.streamer import DongleManager

        dm = DongleManager()
        dm.tcp_sock = MagicMock()

        def run_one_poll(raw_resp: bytes) -> None:
            def fake_send_recv(_sock, _cmd, _exp, _label):
                dm._signal_stop.set()
                return raw_resp

            dm._signal_stop.clear()
            with patch("wisi_s2d.protocol.protocol.send_recv", side_effect=fake_send_recv):
                dm._signal_monitor_loop()

        # Reale Antwort auf ZDF HD: r[2]=0x00, r[3]=0x64 (100%), r[4]=0x3c (60%)
        run_one_poll(bytes.fromhex("f60200643c0000003eee00000000000000"))
        self.assertEqual(dm.signal_strength, 100)
        self.assertEqual(dm.signal_quality, 60)
        self.assertTrue(dm.signal_locked)

        # Kein Signal / kein Lock: r[2]=0x00, r[4]=0x00
        run_one_poll(bytes.fromhex("f602002000000000000000000000000000"))
        self.assertEqual(dm.signal_strength, 32)
        self.assertEqual(dm.signal_quality, 0)
        self.assertFalse(dm.signal_locked)

    def test_epg_mjd_date_normalization(self) -> None:
        from wisi_s2d.cli.epg import normalize_epg_date

        self.assertEqual(normalize_epg_date("61358"), "2026-11-14")
        self.assertEqual(normalize_epg_date("2026-11-14"), "2026-11-14")
        self.assertEqual(normalize_epg_date("12/10/2026"), "12/10/2026")

    def test_connection_connect_resolves_protocol_import(self) -> None:
        from unittest.mock import MagicMock, patch
        from wisi_s2d.protocol import connection

        fake_sock = MagicMock()
        fake_sock.recv.side_effect = [
            b"\xF6\x16\x01\xAA\xBB\xCC\xDD\xEE" + bytes(4) + b"USBS" + bytes(9),
            b"\xF6\x17\x01\x00" + b"USBS" + bytes(9),
        ]
        with patch.object(connection.socket, "socket", return_value=fake_sock):
            sock = connection.connect("192.168.178.32")
        self.assertIs(sock, fake_sock)

    def test_find_ffmpeg_does_not_return_windows_exe_on_posix(self) -> None:
        import os
        from wisi_s2d.web.transcoder import find_ffmpeg

        if os.name != "nt":
            found = find_ffmpeg()
            if found is not None:
                self.assertFalse(found.lower().endswith(".exe"))

    def test_scheduler_excludes_timeshift_from_list_recordings(self) -> None:
        from wisi_s2d.web.scheduler import RECORDINGS_DIR
        dm = DongleManager()
        RECORDINGS_DIR.mkdir(parents=True, exist_ok=True)
        ts_buf = RECORDINGS_DIR / "_timeshift.ts"
        ts_buf.write_bytes(b"\x47" * 188)
        try:
            recs = dm.list_recordings()
            self.assertFalse(any(r["filename"] == "_timeshift.ts" for r in recs))
        finally:
            if ts_buf.exists():
                ts_buf.unlink()

    def test_web_api_endpoints_and_scan_params(self) -> None:
        import asyncio
        from unittest.mock import patch
        from starlette.requests import Request
        from wisi_s2d.web import api_record, api_stream, state
        from wisi_s2d.web.app import index as web_index

        def make_request(method: str = "GET", path: str = "/", body: bytes = b"") -> Request:
            scope = {
                "type": "http",
                "method": method,
                "path": path,
                "headers": [(b"content-type", b"application/json")],
                "query_string": b"",
            }

            async def receive() -> dict[str, object]:
                return {"type": "http.request", "body": body, "more_body": False}

            return Request(scope, receive)

        res_root = asyncio.run(web_index(make_request()))
        self.assertEqual(res_root.status_code, 200)
        self.assertIn("WISI OR S2D", res_root.body.decode("utf-8"))

        res_status = asyncio.run(api_stream.api_status(make_request(path="/api/status")))
        self.assertEqual(res_status.status_code, 200)
        status_json = json.loads(res_status.body.decode("utf-8"))
        self.assertIn("ffmpeg_available", status_json)
        self.assertIn("signal", status_json)

        with patch.object(state.manager, "start_scan", return_value=(True, "OK")) as mock_scan:
            res_scan = asyncio.run(
                api_record.api_tuner_scan_start(
                    make_request(
                        method="POST",
                        path="/api/tuner/scan/start",
                        body=json.dumps({"scan_type": 2, "search_range": 1, "network_scan": True}).encode(),
                    )
                )
            )
            self.assertEqual(res_scan.status_code, 200)
            mock_scan.assert_called_once_with(scan_type=2, network_scan=True, search_range=1)

        res_dec = asyncio.run(
            api_record.api_recordings_decrypt(
                make_request(
                    method="POST",
                    path="/api/recordings/decrypt",
                    body=json.dumps({"path": "/etc/passwd"}).encode(),
                )
            )
        )
        self.assertEqual(res_dec.status_code, 404)

    def test_discovery_dhcp_leases_and_auto_connect_flag(self) -> None:
        import tempfile
        from unittest.mock import patch
        from wisi_s2d.cli import discovery, ui

        with tempfile.TemporaryDirectory() as tmp:
            lease_file = Path(tmp) / "dnsmasq-enp1s0.leases"
            lease_file.write_text("1732700000 00:11:22:33:44:55 10.42.0.55 wisi-dongle *\n", encoding="utf-8")
            with patch.object(discovery, "Path", side_effect=lambda p: Path(tmp) if p == "/var/lib/NetworkManager" else Path(p)):
                ips = discovery._get_dhcp_lease_ips()
            self.assertIn("10.42.0.55", ips)

        with patch.object(ui, "run_ui") as mock_run_ui:
            rc = ui.main(["--no-browser", "--auto-connect", "--port", "8899"])
            self.assertEqual(rc, 0)
            mock_run_ui.assert_called_once_with(
                host="0.0.0.0",
                port=8899,
                dongle_ip="192.168.178.32",
                open_browser=False,
                auto_connect=True,
                dongle_proxy=True,
            )

    def test_transcoder_vaapi_and_cpu_fallback(self) -> None:
        from unittest.mock import patch
        from wisi_s2d.web import transcoder

        with (
            patch.object(transcoder, "find_vaapi_device", return_value="/dev/dri/renderD128"),
            patch.object(transcoder.subprocess, "Popen") as mock_popen,
        ):
            transcoder.start_ffmpeg_process("/usr/bin/ffmpeg")
            cmd = mock_popen.call_args[0][0]
            self.assertIn("h264_vaapi", cmd)
            self.assertIn("/dev/dri/renderD128", cmd)

        with (
            patch.object(transcoder, "find_vaapi_device", return_value=None),
            patch.object(transcoder.subprocess, "Popen") as mock_popen,
        ):
            transcoder.start_ffmpeg_process("/usr/bin/ffmpeg")
            cmd = mock_popen.call_args[0][0]
            self.assertIn("libx264", cmd)

    def test_app_lifespan_disconnects_manager_on_shutdown(self) -> None:
        import asyncio
        from unittest.mock import patch
        from wisi_s2d.web import state
        from wisi_s2d.web.app import app as starlette_app

        async def _run_lifespan() -> None:
            async with starlette_app.router.lifespan_context(starlette_app):
                pass

        with patch.object(state.manager, "disconnect") as mock_disconnect:
            asyncio.run(_run_lifespan())
            mock_disconnect.assert_called_once()

    def test_descramble_does_not_corrupt_unaligned_bytes(self) -> None:
        from wisi_s2d.core.decrypt import descramble_ts_block

        unaligned = b"\x00\x01\x02\xC0" + bytes(184)
        self.assertEqual(descramble_ts_block(unaligned), unaligned)

    def test_delete_recording_rejects_active_recording(self) -> None:
        from wisi_s2d.web.scheduler import RECORDINGS_DIR

        dm = DongleManager()
        RECORDINGS_DIR.mkdir(parents=True, exist_ok=True)
        active_file = RECORDINGS_DIR / "test_active_rec.ts"
        active_file.write_bytes(b"\x47" * 188)
        try:
            dm.scheduler.recording_active = True
            dm.scheduler.recording_path = active_file
            ok, msg = dm.delete_recording("test_active_rec.ts")
            self.assertFalse(ok)
            self.assertIn("Aktive Aufnahme", msg)
            self.assertTrue(active_file.is_file())
        finally:
            dm.scheduler.recording_active = False
            dm.scheduler.recording_path = None
            if active_file.exists():
                active_file.unlink()

    def test_api_timers_create_accepts_hex_prog_idx(self) -> None:
        import asyncio
        from starlette.requests import Request
        from wisi_s2d.web import api_record, state

        scope = {
            "type": "http",
            "method": "POST",
            "path": "/api/timers",
            "headers": [(b"content-type", b"application/json")],
            "query_string": b"",
        }
        payload = json.dumps({
            "prog_idx": "0x40B7008F",
            "title": "Hex Timer",
            "start_time": 1800000000.0,
            "duration_minutes": 10,
        }).encode()

        async def receive() -> dict[str, object]:
            return {"type": "http.request", "body": payload, "more_body": False}

        res = asyncio.run(api_record.api_timers_create(Request(scope, receive)))
        self.assertEqual(res.status_code, 200)
        body = json.loads(res.body.decode("utf-8"))
        self.assertTrue(body["success"])
        self.assertEqual(body["timer"]["prog_idx"], 0x40B7008F)
        state.manager.delete_timer(body["timer"]["id"])

    def test_ts_probe_detects_h264_mpeg2_and_radio_codecs(self) -> None:
        from wisi_s2d.core.ts_probe import probe_ts_codecs

        def _make_ts_pkt(pid: int, payload_unit: bytes) -> bytes:
            hdr = bytes([0x47, 0x40 | ((pid >> 8) & 0x1F), pid & 0xFF, 0x10])
            return (hdr + b"\x00" + payload_unit).ljust(188, b"\xFF")

        pat_sec = b"\x00\xB0\x0D\x00\x01\xC1\x00\x00" + struct.pack(">HH", 11110, 0xE100) + b"\x00\x00\x00\x00"
        pat_pkt = _make_ts_pkt(0x0000, pat_sec)

        def _make_pmt(streams: list[tuple[int, int, bytes]]) -> bytes:
            body = bytearray(b"\x00\x01\xC1\x00\x00\xE0\x10\xF0\x00")
            for stype, epid, desc in streams:
                body.extend(struct.pack(">BHH", stype, 0xE000 | epid, len(desc)))
                body.extend(desc)
            sec_len = len(body) + 4
            sec = b"\x02" + struct.pack(">H", 0xB000 | sec_len) + bytes(body) + b"\x00\x00\x00\x00"
            return _make_ts_pkt(0x0100, sec)

        info_h264 = probe_ts_codecs(pat_pkt + _make_pmt([(0x1B, 0x101, b""), (0x03, 0x102, b"")]), 11110)
        self.assertIsNotNone(info_h264)
        self.assertEqual((info_h264.video_codec, info_h264.audio_codec), ("h264", "mp2"))

        info_mpeg2_ac3 = probe_ts_codecs(pat_pkt + _make_pmt([(0x02, 0x101, b""), (0x06, 0x102, b"\x6A\x01\x00")]), 11110)
        self.assertIsNotNone(info_mpeg2_ac3)
        self.assertEqual((info_mpeg2_ac3.video_codec, info_mpeg2_ac3.audio_codec), ("mpeg2", "ac3"))

        info_radio = probe_ts_codecs(pat_pkt + _make_pmt([(0x0F, 0x102, b"")]), 11110)
        self.assertIsNotNone(info_radio)
        self.assertIsNone(info_radio.video_codec)
        self.assertEqual(info_radio.audio_codec, "aac")

    def test_smart_stream_generator_selects_optimal_pipeline(self) -> None:
        import asyncio
        import queue
        from unittest.mock import patch
        from wisi_s2d.web import transcoder

        def _make_ts_pkt(pid: int, payload_unit: bytes) -> bytes:
            hdr = bytes([0x47, 0x40 | ((pid >> 8) & 0x1F), pid & 0xFF, 0x10])
            return (hdr + b"\x00" + payload_unit).ljust(188, b"\xFF")

        pat = _make_ts_pkt(0x0000, b"\x00\xB0\x0D\x00\x01\xC1\x00\x00" + struct.pack(">HH", 1, 0xE100) + b"\x00\x00\x00\x00")
        pmt_h264_aac = _make_ts_pkt(
            0x0100,
            b"\x02\xB0\x17\x00\x01\xC1\x00\x00\xE0\x10\xF0\x00"
            + struct.pack(">BHHBHH", 0x1B, 0xE101, 0, 0x0F, 0xE102, 0)
            + b"\x00\x00\x00\x00",
        )
        pmt_h264_mp2 = _make_ts_pkt(
            0x0100,
            b"\x02\xB0\x17\x00\x01\xC1\x00\x00\xE0\x10\xF0\x00"
            + struct.pack(">BHHBHH", 0x1B, 0xE101, 0, 0x03, 0xE102, 0)
            + b"\x00\x00\x00\x00",
        )

        async def _never_disc() -> bool:
            return False

        # Fall 1: H.264 + AAC -> Direct Pass-Through ohne FFmpeg
        q1: queue.Queue[bytes] = queue.Queue()
        q1.put(pat + pmt_h264_aac)
        q1.put(b"")
        labels1: list[str] = []

        async def _collect_raw() -> list[bytes]:
            return [c async for c in transcoder.smart_stream_generator(
                q1, "/usr/bin/ffmpeg", _never_disc, service_id=1, on_pipeline=labels1.append
            )]

        with patch.object(transcoder, "start_ffmpeg_process") as mock_ff:
            out1 = asyncio.run(_collect_raw())
            mock_ff.assert_not_called()
            self.assertEqual(labels1, ["Direct (H.264+AAC)"])
            self.assertEqual(b"".join(out1), pat + pmt_h264_aac)

        # Fall 2: H.264 + MP2 -> Video Copy + Audio AAC
        q2: queue.Queue[bytes] = queue.Queue()
        q2.put(pat + pmt_h264_mp2)
        q2.put(b"")
        labels2: list[str] = []

        async def _fake_ff(_q, _ff, _disc, mode, initial_chunks):
            yield f"mode={mode};len={sum(len(c) for c in initial_chunks)}".encode()

        async def _collect_copy() -> list[bytes]:
            return [c async for c in transcoder.smart_stream_generator(
                q2, "/usr/bin/ffmpeg", _never_disc, service_id=1, on_pipeline=labels2.append
            )]

        with patch.object(transcoder, "_run_ffmpeg_stream", side_effect=_fake_ff):
            out2 = asyncio.run(_collect_copy())
            self.assertEqual(labels2, ["H.264 Copy + AAC"])
            self.assertIn(b"mode=copy_aac;", b"".join(out2))

    def test_timeshift_rotation_keeps_188b_alignment(self) -> None:
        import tempfile
        from unittest.mock import patch
        from wisi_s2d.web import stream_engine

        dm = DongleManager()
        with tempfile.TemporaryDirectory() as tmp:
            ts_path = Path(tmp) / "_timeshift.ts"
            pkts = (b"\x47\x17\xDE\x10" + b"\x55" * 184) * 20
            ts_path.write_bytes(pkts)
            dm.engine.timeshift_path = ts_path
            dm.engine.timeshift_file = open(ts_path, "ab")
            try:
                with patch.object(stream_engine, "TIMESHIFT_TRIM_KEEP_BYTES", 188 * 7):
                    dm.engine._rotate_timeshift_locked()
                dm.engine.timeshift_file.close()
                dm.engine.timeshift_file = None
                remaining = ts_path.read_bytes()
                self.assertEqual(len(remaining), 188 * 7)
                self.assertEqual(remaining[0], 0x47)
            finally:
                if dm.engine.timeshift_file:
                    dm.engine.timeshift_file.close()
                    dm.engine.timeshift_file = None

    def test_api_status_includes_system_disk_and_vaapi(self) -> None:
        import asyncio
        from starlette.requests import Request
        from wisi_s2d.web import api_stream

        scope = {"type": "http", "method": "GET", "path": "/api/status", "headers": [], "query_string": b""}

        async def receive() -> dict[str, object]:
            return {"type": "http.request", "body": b"", "more_body": False}

        res = asyncio.run(api_stream.api_status(Request(scope, receive)))
        data = json.loads(res.body.decode("utf-8"))
        self.assertIn("system", data)
        self.assertIn("disk_free_mb", data["system"])
        self.assertIn("vaapi_available", data["system"])

    def test_epg_sanitizes_unescaped_ampersand_and_computes_live_window(self) -> None:
        import struct as _st
        import threading
        from unittest.mock import patch
        from wisi_s2d.cli import epg as wisi_epg
        from wisi_s2d.core.models import ServiceEntry
        from wisi_s2d.protocol import protocol as wisi_proto

        svc = ServiceEntry(pat_index=0, prog_idx=0x40B7008F, service_id=11110, name="ZDF HD")
        xml_bad = (
            b"\xF6\x31<epg_Data><ch prog_idx=\"40b7008f\">"
            b"<evt id=\"1\" date=\"2026-11-29\" time=\"18:00\" dur=\"01:00\" des=\"Tom & Jerry\"/>"
            b"<evt id=\"2\" date=\"2026-11-29\" time=\"19:00\" dur=\"00:30\" des=\"heute\"/>"
            b"</ch></epg_Data>\x00"
        )
        with patch.object(wisi_proto, "send_recv", side_effect=[b"\xF6\x30" + _st.pack(">I", len(xml_bad)), xml_bad]):
            events = wisi_epg._fetch_epg_for_service(object(), threading.Lock(), svc)
        self.assertEqual(len(events), 2)
        self.assertEqual(events[0]["title"], "Tom & Jerry")

        from datetime import datetime, timezone
        dm = DongleManager()
        dm.epg_data[11110] = events
        now_ts = datetime(2026, 11, 29, 18, 30, 0, tzinfo=timezone.utc).timestamp()
        cur, nxt, pct, rem = dm.ch_mgr.get_current_and_next_epg(11110, now=now_ts)
        self.assertIsNotNone(cur)
        self.assertIsNotNone(nxt)
        self.assertEqual(cur["title"], "Tom & Jerry")
        self.assertEqual(nxt["title"], "heute")
        self.assertEqual(pct, 50)
        self.assertEqual(rem, 30)

        # Veraltete Events in der Vergangenheit dürfen nicht als aktuell angezeigt werden
        future_ts = datetime(2026, 12, 5, 12, 0, 0).timestamp()
        cur_old, nxt_old, _, _ = dm.ch_mgr.get_current_and_next_epg(11110, now=future_ts)
        self.assertIsNone(cur_old)
        self.assertIsNone(nxt_old)

    def test_timer_conflict_detection_and_stream_protection(self) -> None:
        import asyncio
        from starlette.requests import Request
        from wisi_s2d.core.models import ServiceEntry
        from wisi_s2d.web import api_stream, state

        dm = DongleManager()
        ok1, _, t1 = dm.add_timer(0x40B7008F, "Show A", start_time=1900000000.0, duration_minutes=60)
        self.assertTrue(ok1)
        self.assertIsNotNone(t1)
        try:
            ok_ov, msg_ov, t_ov = dm.add_timer(0x40D201D7, "Show B", start_time=1900001800.0, duration_minutes=30)
            self.assertFalse(ok_ov)
            self.assertIsNone(t_ov)
            self.assertIn("Zeitkonflikt", msg_ov)
        finally:
            if t1:
                dm.delete_timer(t1.id)

        # Aktive Timer-Aufnahme schützt Stream vor versehentlichem Stopp ohne force=1
        orig_timer = state.manager.scheduler.active_timer_id
        orig_rec = state.manager.scheduler.recording_active
        orig_svc = state.manager.engine.active_service
        try:
            state.manager.scheduler.active_timer_id = "tm123"
            state.manager.scheduler.recording_active = True
            state.manager.engine.active_service = ServiceEntry(pat_index=0, prog_idx=0x40B7008F, service_id=11110, name="ZDF HD")

            async def _recv() -> dict[str, object]:
                return {"type": "http.request", "body": b"", "more_body": False}

            req_stop = Request({"type": "http", "method": "POST", "path": "/api/stream/stop", "headers": [], "query_string": b""}, _recv)
            res_stop = asyncio.run(api_stream.api_stream_stop(req_stop))
            self.assertEqual(res_stop.status_code, 409)

            req_zap = Request({"type": "http", "method": "GET", "path": "/api/stream/123", "path_params": {"prog_idx": "123"}, "headers": [], "query_string": b""}, _recv)
            res_zap = asyncio.run(api_stream.api_stream_video(req_zap))
            self.assertEqual(res_zap.status_code, 409)
        finally:
            state.manager.scheduler.active_timer_id = orig_timer
            state.manager.scheduler.recording_active = orig_rec
            state.manager.engine.active_service = orig_svc

    def test_favorites_and_logs_endpoints(self) -> None:
        import asyncio
        from starlette.requests import Request
        from wisi_s2d.web import api_stream, log_buffer, state

        log_buffer.install_ring_handler()
        state.manager.ch_mgr.favorites.clear()

        async def _recv_empty() -> dict[str, object]:
            return {"type": "http.request", "body": b"", "more_body": False}

        payload = json.dumps({"prog_idx": 0x40B7008F}).encode()

        async def _recv_fav() -> dict[str, object]:
            return {"type": "http.request", "body": payload, "more_body": False}

        r1 = asyncio.run(api_stream.api_favorites_toggle(Request({"type": "http", "method": "POST", "path": "/api/favorites/toggle", "headers": [], "query_string": b""}, _recv_fav)))
        self.assertTrue(json.loads(r1.body.decode())["is_favorite"])
        r2 = asyncio.run(api_stream.api_favorites_list(Request({"type": "http", "method": "GET", "path": "/api/favorites", "headers": [], "query_string": b""}, _recv_empty)))
        self.assertIn(0x40B7008F, json.loads(r2.body.decode())["favorites"])
        # Toggle back to leave clean
        r3 = asyncio.run(api_stream.api_favorites_toggle(Request({"type": "http", "method": "POST", "path": "/api/favorites/toggle", "headers": [], "query_string": b""}, _recv_fav)))
        self.assertFalse(json.loads(r3.body.decode())["is_favorite"])

        r_logs = asyncio.run(api_stream.api_logs(Request({"type": "http", "method": "GET", "path": "/api/logs", "headers": [], "query_string": b"limit=10"}, _recv_empty)))
        self.assertEqual(r_logs.status_code, 200)
        self.assertIn("lines", json.loads(r_logs.body.decode()))

    def test_virtual_dongle_proxy_tcp_udp_and_recording_guard(self) -> None:
        import socket
        import struct
        import threading
        from unittest.mock import MagicMock
        from wisi_s2d.cli.discovery import build_request as build_disc_req, parse_response as parse_disc_resp
        from wisi_s2d.core.models import ServiceEntry
        from wisi_s2d.protocol import protocol
        from wisi_s2d.web.dongle_proxy import DongleProxyServer

        # 1. Fake upstream physical dongle on loopback
        fake_tcp_srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        fake_tcp_srv.bind(("127.0.0.1", 0))
        fake_tcp_srv.listen(2)
        fake_udp_srv = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        fake_udp_srv.bind(("127.0.0.1", 0))
        up_udp_port = fake_udp_srv.getsockname()[1]

        upstream_stop = threading.Event()
        received_opcodes: list[tuple[int, int]] = []
        raw_encrypted_block = b"\x47\x80\x11\x90" + b"\xAB" * 48124 + b"EXTRACSW" + b"\x00" * 56 + b"USBS" + protocol.MAGIC_TAG + b"\x00" * 5

        def _fake_dongle_tcp() -> None:
            conn, _ = fake_tcp_srv.accept()
            conn.settimeout(0.5)
            try:
                while not upstream_stop.is_set():
                    try:
                        hdr = conn.recv(31)
                    except TimeoutError:
                        continue
                    if len(hdr) < 31:
                        break
                    dlen = struct.unpack_from(">I", hdr, 8)[0]
                    flags = hdr[12]
                    pref, op = hdr[15], hdr[20]
                    received_opcodes.append((pref, op))
                    if (flags & 0x80) == 0 and dlen > 0:
                        conn.recv(dlen)
                    usbs = b"USBS" + hdr[4:8] + b"\x00\x00\x00\x00\x00"
                    if pref == 0xF6 and op == 0x16:
                        body = bytes([0xF6, 0x16, 0x01]) + b"\x00" * (dlen - 3)
                    elif pref == 0xFA and op == 0x08:
                        body = bytearray(dlen)
                        body[0:2] = b"\xFA\x08"
                        body[8:12] = socket.inet_aton("10.42.0.189")
                        body[12:16] = socket.inet_aton("10.42.0.1")
                        body = bytes(body)
                    elif pref == 0xF6 and op == 0x03:
                        body = b"\xF6\x03\x01\x01"
                    else:
                        body = bytes([pref, op]).ljust(dlen, b"\x00")[:dlen] if (flags & 0x80) else b""
                    conn.sendall(body + usbs)
            finally:
                conn.close()

        def _fake_dongle_udp() -> None:
            fake_udp_srv.settimeout(0.2)
            while not upstream_stop.is_set():
                try:
                    pkt, addr = fake_udp_srv.recvfrom(4096)
                except TimeoutError:
                    continue
                except OSError:
                    break
                if len(pkt) >= 31 and pkt[15] == 0xF9:
                    if pkt[20] == 0x02:
                        fake_udp_srv.sendto(b"USBS" + pkt[4:8] + b"\x00" * 5, addr)
                    elif pkt[20] == 0x01:
                        fake_udp_srv.sendto(raw_encrypted_block, addr)

        t_tcp = threading.Thread(target=_fake_dongle_tcp, daemon=True)
        t_udp = threading.Thread(target=_fake_dongle_udp, daemon=True)
        t_tcp.start()
        t_udp.start()

        dm = DongleManager("127.0.0.1")
        up_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        up_sock.connect(("127.0.0.1", fake_tcp_srv.getsockname()[1]))
        dm.tcp_sock = up_sock
        dm.stop_stream = MagicMock()  # type: ignore[method-assign]

        proxy = DongleProxyServer(dm, bind_host="127.0.0.1", tcp_port=0, udp_port=0, upstream_udp_port=up_udp_port)
        self.assertTrue(proxy.start())
        try:
            # A) PortScan zero-byte connect & immediate close must not break anything
            scan_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            scan_sock.connect(("127.0.0.1", proxy.tcp_port))
            scan_sock.close()

            # B) App TCP session: 0xF6/0x16, 0xFA/0x08 IP rewrite, blocked 0xF6/0x40, 0xF6/0x03 tune
            app_tcp = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            app_tcp.connect(("127.0.0.1", proxy.tcp_port))

            r16 = protocol.send_recv(app_tcp, protocol.cmd_16(), 12, "proxy-16")
            self.assertEqual(r16[:3], b"\xF6\x16\x01")

            r_fa8 = protocol.send_recv(app_tcp, protocol.cmd_dongle_info_phase3(), 480, "proxy-fa08")
            self.assertEqual(socket.inet_ntoa(r_fa8[8:12]), "127.0.0.1")

            # Blocked factory reset must NOT hit fake dongle
            r_reset = protocol.send_recv(app_tcp, protocol.build_usbc(2, 0x80, 0xF6, 0x40), 2, "proxy-reset")
            self.assertEqual(r_reset, b"\xF6\x40")
            self.assertNotIn((0xF6, 0x40), received_opcodes)

            # Tune stops active Web-UI stream
            fake_thread = MagicMock()
            fake_thread.is_alive.return_value = True
            dm.engine.stream_thread = fake_thread
            r_tune = protocol.send_recv(app_tcp, protocol.cmd_prepare(0x40B7008F), 4, "proxy-tune")
            self.assertEqual(r_tune, b"\xF6\x03\x01\x01")
            dm.stop_stream.assert_called_once()

            # Active recording on channel A rejects tune to channel B without touching dongle
            dm.scheduler.recording_active = True
            dm.engine.active_service = ServiceEntry(pat_index=0, prog_idx=0x40B7008F, service_id=11110, name="ZDF HD")
            before_cnt = len(received_opcodes)
            r_tune_blocked = protocol.send_recv(app_tcp, protocol.cmd_prepare(0x40DE0110), 4, "proxy-rec-guard")
            self.assertEqual(r_tune_blocked, b"\xF6\x03\x00\x00")
            self.assertEqual(len(received_opcodes), before_cnt)
            dm.scheduler.recording_active = False
            dm.engine.stream_thread = None

            # 0xF6/0x17(1) disconnect must not reach upstream dongle or close dm.tcp_sock
            r_disc = protocol.send_recv(app_tcp, protocol.cmd_17_confirm(), 4, "proxy-disc")
            self.assertEqual(r_disc, b"\xF6\x17\x00\x00")
            self.assertIsNotNone(dm.tcp_sock)
            app_tcp.close()

            # C) App UDP relay: 0xF9/0x02 + 0xF9/0x01 delivers exact untouched raw encrypted bytes
            app_udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            app_udp.settimeout(2.0)
            app_udp.sendto(protocol.cmd_udp_init(), ("127.0.0.1", proxy.udp_port))
            ack, _ = app_udp.recvfrom(4096)
            self.assertEqual(ack[:4], b"USBS")

            app_udp.sendto(protocol.cmd_udp_ts_block(first=True), ("127.0.0.1", proxy.udp_port))
            block_rx, _ = app_udp.recvfrom(65535)
            self.assertEqual(block_rx, raw_encrypted_block)
            app_udp.close()

            st = proxy.get_status()
            self.assertTrue(st["running"])
            self.assertEqual(st["udp_blocks"], 1)

            # D) TV2S UDP discovery responder
            disc_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            disc_sock.settimeout(2.0)
            disc_sock.sendto(build_disc_req(42), ("127.0.0.1", proxy.tcp_port))
            dresp, _ = disc_sock.recvfrom(4096)
            parsed = parse_disc_resp(dresp)
            self.assertIsNotNone(parsed)
            assert parsed is not None
            self.assertEqual(parsed["status"], "OK")
            self.assertEqual(parsed["control_port"], proxy.tcp_port)
            self.assertEqual(parsed["stream_port"], proxy.udp_port)
            disc_sock.close()
        finally:
            proxy.stop()
            upstream_stop.set()
            up_sock.close()
            fake_tcp_srv.close()
            fake_udp_srv.close()

    def test_status_includes_virtual_dongle_and_discovery_skips_local_ips(self) -> None:
        import asyncio
        from unittest.mock import patch
        from starlette.requests import Request
        from wisi_s2d.cli import discovery
        from wisi_s2d.web import api_stream

        async def _recv_empty() -> dict[str, object]:
            return {"type": "http.request", "body": b"", "more_body": False}

        res = asyncio.run(api_stream.api_status(Request({"type": "http", "method": "GET", "path": "/api/status", "headers": [], "query_string": b""}, _recv_empty)))
        body = json.loads(res.body.decode())
        self.assertIn("virtual_dongle", body)
        self.assertIn("tcp_port", body["virtual_dongle"])

        probed: list[str] = []
        with (
            patch.object(discovery, "_get_local_ipv4_addresses", return_value=["192.168.178.191", "10.42.0.1"]),
            patch.object(discovery, "_get_dhcp_lease_ips", return_value=["10.42.0.189"]),
            patch.object(discovery, "probe_dongle_tcp", side_effect=lambda ip, timeout=0.3: (probed.append(ip), None)[1]),
        ):
            discovery.discover_dongles(current_ip="192.168.178.191")
        self.assertNotIn("192.168.178.191", probed)
        self.assertNotIn("10.42.0.1", probed)
        self.assertIn("10.42.0.189", probed)

    def test_update_scripts_lf_endings_and_modular_size(self) -> None:
        root = Path(__file__).resolve().parents[1]
        scripts = [
            root / "update.sh",
            root / "setup" / "lib" / "update_ui.sh",
            root / "setup" / "lib" / "update_checks.sh",
            root / "setup" / "lib" / "update_health.sh",
        ]
        for script_path in scripts:
            raw = script_path.read_bytes()
            self.assertNotIn(b"\r\n", raw, f"{script_path.name} darf kein CRLF enthalten")
            text = raw.decode("utf-8")
            self.assertLessEqual(len(text.splitlines()), 125, f"{script_path.name} zu lang")
        checks_text = (root / "setup" / "lib" / "update_checks.sh").read_text(encoding="utf-8")
        self.assertIn("LC_ALL=C comm -12", checks_text)
        self.assertIn('merge --ff-only "origin/$branch"', checks_text)

    def test_sync_repo_cleanly_locale_and_ff_merge(self) -> None:
        import os
        import subprocess
        import tempfile

        root = Path(__file__).resolve().parents[1]
        checks_script = root / "setup" / "lib" / "update_checks.sh"
        ui_script = root / "setup" / "lib" / "update_ui.sh"

        with tempfile.TemporaryDirectory() as tmp:
            tmp_p = Path(tmp)
            bare = tmp_p / "origin.git"
            work_up = tmp_p / "upstream"
            local_repo = tmp_p / "local"

            def _git(cmd: list[str], cwd: Path) -> None:
                subprocess.run(["git", *cmd], cwd=cwd, check=True, capture_output=True, text=True)

            _git(["init", "--bare", str(bare)], tmp_p)
            _git(["clone", str(bare), str(work_up)], tmp_p)
            _git(["config", "user.email", "test@example.com"], work_up)
            _git(["config", "user.name", "Test"], work_up)
            _git(["checkout", "-b", "main"], work_up)
            (work_up / "alpha.txt").write_text("v1\n", encoding="utf-8")
            (work_up / "README.md").write_text("v1\n", encoding="utf-8")
            _git(["add", "."], work_up)
            _git(["commit", "-m", "initial"], work_up)
            _git(["push", "-u", "origin", "main"], work_up)
            _git(["symbolic-ref", "HEAD", "refs/heads/main"], bare)

            _git(["clone", str(bare), str(local_repo)], tmp_p)
            _git(["config", "user.email", "test@example.com"], local_repo)
            _git(["config", "user.name", "Test"], local_repo)

            # Upstream bekommt neuen Commit mit gemischter Groß-/Kleinschreibung
            (work_up / "Alpha_New.txt").write_text("new\n", encoding="utf-8")
            (work_up / "z_file.txt").write_text("z\n", encoding="utf-8")
            (work_up / "alpha.txt").write_text("v2\n", encoding="utf-8")
            _git(["add", "."], work_up)
            _git(["commit", "-m", "update"], work_up)
            _git(["push", "origin", "main"], work_up)
            expected_sha = subprocess.check_output(
                ["git", "-C", str(work_up), "rev-parse", "HEAD"], text=True
            ).strip()

            # Lokal: kollidierende untracked Datei + gestagete Änderung + fetch
            (local_repo / "Alpha_New.txt").write_text("stale\n", encoding="utf-8")
            (local_repo / "README.md").write_text("dirty\n", encoding="utf-8")
            _git(["add", "README.md"], local_repo)
            _git(["fetch", "--prune", "origin"], local_repo)

            env = os.environ.copy()
            env["LC_ALL"] = "C.UTF-8"
            proc = subprocess.run(
                [
                    "bash", "-euo", "pipefail", "-c",
                    f'source "{ui_script}"; source "{checks_script}"; _init_colors; sync_repo_cleanly "{local_repo}" "main"',
                ],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, msg=f"stdout={proc.stdout}\nstderr={proc.stderr}")
            self.assertNotIn("nicht sortiert", proc.stderr)
            self.assertNotIn("not in sorted order", proc.stderr)
            head_sha = subprocess.check_output(
                ["git", "-C", str(local_repo), "rev-parse", "HEAD"], text=True
            ).strip()
            self.assertEqual(head_sha, expected_sha)
            self.assertEqual((local_repo / "Alpha_New.txt").read_text(encoding="utf-8"), "new\n")
            self.assertEqual((local_repo / "README.md").read_text(encoding="utf-8"), "v1\n")
            self.assertEqual((local_repo / "alpha.txt").read_text(encoding="utf-8"), "v2\n")


    def test_ios_direct_protocol_and_local_decrypt_project(self) -> None:
        root = Path(__file__).resolve().parents[1]
        ios_dir = root / "ios" / "WisiTV"
        expected_files = [
            ios_dir / "project.yml",
            ios_dir / "WisiTV" / "Protocol" / "WisiProtocol.swift",
            ios_dir / "WisiTV" / "Protocol" / "WisiTSDecryptor.swift",
            ios_dir / "WisiTV" / "Protocol" / "WisiDirectClient.swift",
            ios_dir / "WisiTV" / "Services" / "LocalTSStreamServer.swift",
            ios_dir / "WisiTV" / "Views" / "VLCPlayerView.swift",
            root / ".github" / "workflows" / "build-ios.yml",
        ]
        for p in expected_files:
            self.assertTrue(p.is_file(), f"Fehlende iOS-Datei: {p}")

        project_yml = (ios_dir / "project.yml").read_text(encoding="utf-8")
        self.assertIn("MobileVLCKit", project_yml)
        decrypt_swift = (ios_dir / "WisiTV" / "Protocol" / "WisiTSDecryptor.swift").read_text(encoding="utf-8")
        self.assertIn("import CommonCrypto", decrypt_swift)
        self.assertIn("kCCOptionECBMode", decrypt_swift)
        self.assertIn("1234567880ABCDEF1234567880ABCDEF", decrypt_swift)
        proto_swift = (ios_dir / "WisiTV" / "Protocol" / "WisiProtocol.swift").read_text(encoding="utf-8")
        self.assertIn("0xA0, 0xCB, 0x03, 0x37", proto_swift)
        self.assertIn("cmdUdpTsBlock", proto_swift)


if __name__ == "__main__":
    unittest.main()
