"""
app.py – Starlette Web Application für das WISI OR S2D Control Center
====================================================================
Modularer Aufbau (< 300 Zeilen):
  - api_stream.py: Streaming, Kanäle, EPG, Status, Diagnose
  - api_record.py: Aufnahmen, Timer-Planer, Tuner & Suchlauf
  - state.py:      Gemeinsame Manager-Instanz und Pfade
  - static/index.html: Web-Benutzeroberfläche (HTML5, CSS3, JS)
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import socket
import threading
import time
from types import FrameType
import webbrowser

from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.cors import CORSMiddleware
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from .api_admin import (
    api_aasa,
    api_auth_login,
    api_auth_logout,
    api_auth_status,
    api_auth_stream_token,
    api_auto_timers_create,
    api_auto_timers_delete,
    api_auto_timers_list,
    api_auto_timers_scan,
    api_bouquets,
    api_ca_crt,
    api_channel_lcn,
    api_clip_manifest_webmanifest,
    api_clip_page,
    api_diagnostics_zip,
    api_epg_detail,
    api_health,
    api_hls_live_playlist,
    api_hls_live_segment,
    api_hls_recording_playlist,
    api_hls_recording_segment,
    api_https_regenerate,
    api_https_status,
    api_login_page,
    api_manifest_webmanifest,
    api_metrics,
    api_mobileconfig,
    api_notifications_test,
    api_png_icon,
    api_power_install_system,
    api_power_resumed,
    api_power_status,
    api_power_suspend,
    api_proxy_disconnect_client,
    api_proxy_toggle,
    api_qr_svg,
    api_satip_desc_xml,
    api_satip_status,
    api_service_worker_js,
    api_settings_get,
    api_settings_update,
    api_update_check,
    api_update_run,
    api_update_status,
    api_update_upload_zip,
)
from .api_record import (
    api_record_start,
    api_record_stop,
    api_recording_delete,
    api_recording_file,
    api_recording_stream,
    api_recording_thumb,
    api_recordings_convert,
    api_recordings_decrypt,
    api_recordings_export,
    api_recordings_folder_create,
    api_recordings_list,
    api_recordings_move,
    api_recordings_trim,
    api_storage_status,
    api_storage_target,
    api_storage_usb_prepare,
    api_timers_create,
    api_timers_delete,
    api_timers_list,
    api_timeshift_save,
    api_tuner_scan_start,
    api_tuner_scan_stop,
    api_tuner_tune,
)
from .api_stream import (
    api_channel_logo,
    api_channels,
    api_channels_refresh,
    api_connect,
    api_disconnect,
    api_discover,
    api_epg,
    api_epg_refresh,
    api_favorites_list,
    api_favorites_toggle,
    api_info,
    api_logs,
    api_pcap_analyze,
    api_playlist_m3u,
    api_probe,
    api_status,
    api_stream_stop,
    api_stream_video,
    api_xmltv,
)
from .auth import OptionalAuthMiddleware
from .iptv_compat import (
    api_hdhr_discover,
    api_hdhr_lineup,
    api_hdhr_lineup_status,
    api_xtream_get_m3u,
    api_xtream_live_stream,
    api_xtream_player,
    api_xtream_vod_stream,
    api_xtream_xmltv,
)
from .log_buffer import install_ring_handler
from .pages import page_epg, page_recordings, page_system, page_tuner, page_tv, render_page
from .state import STATIC_DIR, manager

install_ring_handler()
log = logging.getLogger("wisi.ui.app")

# Gerenderte Startseite und Alias für Rückwärtskompatibilität
_HTML_PAGE = render_page("tv")
index = page_tv


# ---------------------------------------------------------------------------
# Starlette Routing
# ---------------------------------------------------------------------------
class _CachedStaticFiles(StaticFiles):
    async def get_response(self, path: str, scope):  # type: ignore[override]
        resp = await super().get_response(path, scope)
        if resp.status_code == 200:
            resp.headers["Cache-Control"] = "public, max-age=86400"
        return resp


routes = [
    Route("/", endpoint=page_tv, methods=["GET"]),
    Route("/tv", endpoint=page_tv, methods=["GET"]),
    Route("/epg", endpoint=page_epg, methods=["GET"]),
    Route("/tuner", endpoint=page_tuner, methods=["GET"]),
    Route("/recordings", endpoint=page_recordings, methods=["GET"]),
    Route("/system", endpoint=page_system, methods=["GET"]),
    Route("/clip", endpoint=api_clip_page, methods=["GET"]),
    Route("/clip/{prog_idx}", endpoint=api_clip_page, methods=["GET"]),
    Route("/login", endpoint=api_login_page, methods=["GET"]),
    Route("/manifest.webmanifest", endpoint=api_manifest_webmanifest, methods=["GET"]),
    Route("/clip/manifest.webmanifest", endpoint=api_clip_manifest_webmanifest, methods=["GET"]),
    Route("/sw.js", endpoint=api_service_worker_js, methods=["GET"]),
    Route("/apple-touch-icon.png", endpoint=api_png_icon, methods=["GET"]),
    Route("/icon-{size}.png", endpoint=api_png_icon, methods=["GET"]),
    Route("/wisi-local-ca.crt", endpoint=api_ca_crt, methods=["GET"]),
    Route("/wisi-s2d.mobileconfig", endpoint=api_mobileconfig, methods=["GET"]),
    Route("/.well-known/apple-app-site-association", endpoint=api_aasa, methods=["GET"]),
    Route("/metrics", endpoint=api_metrics, methods=["GET"]),
    Route("/satip/desc.xml", endpoint=api_satip_desc_xml, methods=["GET"]),
    Route("/playlist.m3u", endpoint=api_playlist_m3u, methods=["GET", "HEAD"]),
    Route("/playlist.m3u8", endpoint=api_playlist_m3u, methods=["GET", "HEAD"]),
    Route("/xmltv.xml", endpoint=api_xmltv, methods=["GET", "HEAD"]),
    Route("/epg.xml", endpoint=api_xmltv, methods=["GET", "HEAD"]),
    Route("/xmltv.xml.gz", endpoint=api_xmltv, methods=["GET", "HEAD"]),
    Route("/player_api.php", endpoint=api_xtream_player, methods=["GET", "POST"]),
    Route("/get.php", endpoint=api_xtream_get_m3u, methods=["GET", "HEAD"]),
    Route("/xmltv.php", endpoint=api_xtream_xmltv, methods=["GET", "HEAD"]),
    Route("/live/{username}/{password}/{stream_spec}", endpoint=api_xtream_live_stream, methods=["GET", "HEAD"]),
    Route("/movie/{username}/{password}/{vod_spec}", endpoint=api_xtream_vod_stream, methods=["GET", "HEAD"]),
    Route("/discover.json", endpoint=api_hdhr_discover, methods=["GET", "HEAD"]),
    Route("/lineup_status.json", endpoint=api_hdhr_lineup_status, methods=["GET", "HEAD"]),
    Route("/lineup.json", endpoint=api_hdhr_lineup, methods=["GET", "HEAD"]),
    Route("/api/logo/{prog_spec}", endpoint=api_channel_logo, methods=["GET", "HEAD"]),
    Route("/api/status", endpoint=api_status, methods=["GET"]),
    Route("/api/connect", endpoint=api_connect, methods=["POST"]),
    Route("/api/disconnect", endpoint=api_disconnect, methods=["POST"]),
    Route("/api/discover", endpoint=api_discover, methods=["POST"]),
    Route("/api/info", endpoint=api_info, methods=["GET"]),
    Route("/api/channels", endpoint=api_channels, methods=["GET"]),
    Route("/api/channels/refresh", endpoint=api_channels_refresh, methods=["POST"]),
    Route("/api/epg", endpoint=api_epg, methods=["GET"]),
    Route("/api/epg/detail", endpoint=api_epg_detail, methods=["GET"]),
    Route("/api/epg/refresh", endpoint=api_epg_refresh, methods=["POST"]),
    Route("/api/bouquets", endpoint=api_bouquets, methods=["GET"]),
    Route("/api/channels/lcn", endpoint=api_channel_lcn, methods=["POST"]),
    Route("/api/auto-timers", endpoint=api_auto_timers_list, methods=["GET"]),
    Route("/api/auto-timers", endpoint=api_auto_timers_create, methods=["POST"]),
    Route("/api/auto-timers/scan", endpoint=api_auto_timers_scan, methods=["POST"]),
    Route("/api/auto-timers/{rule_id}", endpoint=api_auto_timers_delete, methods=["DELETE"]),
    Route("/api/settings", endpoint=api_settings_get, methods=["GET"]),
    Route("/api/settings", endpoint=api_settings_update, methods=["POST"]),
    Route("/api/proxy/toggle", endpoint=api_proxy_toggle, methods=["POST"]),
    Route("/api/proxy/disconnect-client", endpoint=api_proxy_disconnect_client, methods=["POST"]),
    Route("/api/satip/status", endpoint=api_satip_status, methods=["GET"]),
    Route("/api/https/status", endpoint=api_https_status, methods=["GET"]),
    Route("/api/https/regenerate", endpoint=api_https_regenerate, methods=["POST"]),
    Route("/api/update/check", endpoint=api_update_check, methods=["GET"]),
    Route("/api/update/run", endpoint=api_update_run, methods=["POST"]),
    Route("/api/update/status", endpoint=api_update_status, methods=["GET"]),
    Route("/api/update/upload-zip", endpoint=api_update_upload_zip, methods=["POST"]),
    Route("/api/diagnostics.zip", endpoint=api_diagnostics_zip, methods=["GET"]),
    Route("/api/notifications/test", endpoint=api_notifications_test, methods=["POST"]),
    Route("/api/power/status", endpoint=api_power_status, methods=["GET"]),
    Route("/api/power/suspend", endpoint=api_power_suspend, methods=["POST"]),
    Route("/api/power/resumed", endpoint=api_power_resumed, methods=["POST"]),
    Route("/api/power/install-system", endpoint=api_power_install_system, methods=["POST"]),
    Route("/api/health", endpoint=api_health, methods=["GET", "HEAD"]),
    Route("/api/auth/status", endpoint=api_auth_status, methods=["GET"]),
    Route("/api/auth/login", endpoint=api_auth_login, methods=["POST"]),
    Route("/api/auth/logout", endpoint=api_auth_logout, methods=["POST"]),
    Route("/api/auth/stream-token", endpoint=api_auth_stream_token, methods=["GET"]),
    Route("/api/qr", endpoint=api_qr_svg, methods=["GET"]),
    Route("/api/stream/stop", endpoint=api_stream_stop, methods=["POST"]),
    Route("/api/stream/{prog_idx}", endpoint=api_stream_video, methods=["GET", "HEAD"]),
    Route("/api/hls/{prog_idx}/index.m3u8", endpoint=api_hls_live_playlist, methods=["GET"]),
    Route("/api/hls/{prog_idx}/{segment}", endpoint=api_hls_live_segment, methods=["GET"]),
    Route("/api/record/start", endpoint=api_record_start, methods=["POST"]),
    Route("/api/record/stop", endpoint=api_record_stop, methods=["POST"]),
    Route("/api/timeshift/save", endpoint=api_timeshift_save, methods=["POST"]),
    Route("/api/recordings", endpoint=api_recordings_list, methods=["GET"]),
    Route("/api/recordings/hls/{filename}/index.m3u8", endpoint=api_hls_recording_playlist, methods=["GET"]),
    Route("/api/recordings/hls/{filename}/{segment}", endpoint=api_hls_recording_segment, methods=["GET"]),
    Route("/api/recordings/stream/{filename:path}", endpoint=api_recording_stream, methods=["GET"]),
    Route("/api/recordings/thumb/{filename}", endpoint=api_recording_thumb, methods=["GET"]),
    Route("/api/recordings/convert", endpoint=api_recordings_convert, methods=["POST"]),
    Route("/api/recordings/decrypt", endpoint=api_recordings_decrypt, methods=["POST"]),
    Route("/api/recordings/trim", endpoint=api_recordings_trim, methods=["POST"]),
    Route("/api/recordings/export", endpoint=api_recordings_export, methods=["POST"]),
    Route("/api/recordings/move", endpoint=api_recordings_move, methods=["POST"]),
    Route("/api/recordings/folder", endpoint=api_recordings_folder_create, methods=["POST"]),
    Route("/api/storage/status", endpoint=api_storage_status, methods=["GET"]),
    Route("/api/storage/target", endpoint=api_storage_target, methods=["POST"]),
    Route("/api/storage/usb/prepare", endpoint=api_storage_usb_prepare, methods=["POST"]),
    Route("/api/recordings/{filename}", endpoint=api_recording_file, methods=["GET"]),
    Route("/api/recordings/{filename}", endpoint=api_recording_delete, methods=["DELETE"]),
    Route("/api/timers", endpoint=api_timers_list, methods=["GET"]),
    Route("/api/timers", endpoint=api_timers_create, methods=["POST"]),
    Route("/api/timers/{timer_id}", endpoint=api_timers_delete, methods=["DELETE"]),
    Route("/api/tuner/tune", endpoint=api_tuner_tune, methods=["POST"]),
    Route("/api/tuner/scan/start", endpoint=api_tuner_scan_start, methods=["POST"]),
    Route("/api/tuner/scan/stop", endpoint=api_tuner_scan_stop, methods=["POST"]),
    Route("/api/probe", endpoint=api_probe, methods=["POST"]),
    Route("/api/pcap/analyze", endpoint=api_pcap_analyze, methods=["POST"]),
    Route("/api/favorites", endpoint=api_favorites_list, methods=["GET"]),
    Route("/api/favorites/toggle", endpoint=api_favorites_toggle, methods=["POST"]),
    Route("/api/logs", endpoint=api_logs, methods=["GET"]),
    Mount("/static", app=_CachedStaticFiles(directory=str(STATIC_DIR)), name="static"),
]

middleware = [
    Middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    ),
    Middleware(OptionalAuthMiddleware, settings_mgr=manager.settings_mgr),
]

_shutdown_event = threading.Event()


def sd_notify(state: str) -> bool:
    """Sendet systemd-Notifications (z. B. READY=1 / WATCHDOG=1) ohne Zusatzpaket."""
    addr = os.environ.get("NOTIFY_SOCKET", "")
    if not addr:
        return False
    target = ("\0" + addr[1:]) if addr.startswith("@") else addr
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sock:
            sock.connect(target)
            sock.sendall(state.encode("utf-8"))
        return True
    except OSError:
        return False


async def _systemd_watchdog_loop() -> None:
    if not os.environ.get("NOTIFY_SOCKET"):
        return
    sd_notify("READY=1")
    while not _shutdown_event.is_set():
        sd_notify("WATCHDOG=1")
        try:
            await asyncio.sleep(20.0)
        except asyncio.CancelledError:
            break


@contextlib.asynccontextmanager
async def lifespan(_app: Starlette):
    """Trennt beim Beenden des Servers sauber alle Streams und die Dongle-Verbindung."""
    _shutdown_event.clear()
    wd_task: asyncio.Task[None] | None = None
    if os.environ.get("NOTIFY_SOCKET"):
        wd_task = asyncio.create_task(_systemd_watchdog_loop())
    try:
        yield
    finally:
        _shutdown_event.set()
        sd_notify("STOPPING=1")
        if wd_task is not None:
            wd_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await wd_task
        log.info("Server wird beendet – trenne Dongle-Verbindung …")
        await asyncio.to_thread(manager.stop_satip)
        await asyncio.to_thread(manager.stop_dongle_proxy)
        await asyncio.to_thread(manager.hls_mgr.stop_all)
        await asyncio.to_thread(manager.disconnect)


app = Starlette(routes=routes, middleware=middleware, lifespan=lifespan)


def _auto_connect_worker() -> None:
    """Dauerhafte Auto-Connect-/Self-Healing-Schleife mit begrenztem Backoff."""
    from ..cli import discovery

    if _shutdown_event.wait(1.0):
        return
    backoff = 5.0
    while not _shutdown_event.is_set():
        if manager.is_connected() or manager._manual_disconnect:
            backoff = 5.0
            if _shutdown_event.wait(10.0):
                return
            continue
        connected = False
        if manager.ip:
            try:
                ok, msg = manager.connect(manager.ip)
                if ok:
                    log.info("Auto-Connect erfolgreich (%s): %s", manager.ip, msg)
                    connected = True
            except Exception as exc:
                log.debug("Auto-Connect Direktversuch fehlgeschlagen: %s", exc)
        if not connected and not _shutdown_event.is_set():
            try:
                devices = discovery.discover_dongles(current_ip=manager.ip)
                if devices and not _shutdown_event.is_set():
                    found_ip = str(devices[0]["ip"])
                    ok, msg = manager.connect(found_ip)
                    if ok:
                        log.info("Auto-Connect über Discovery erfolgreich (%s): %s", found_ip, msg)
                        connected = True
            except Exception as exc:
                log.debug("Auto-Connect Discovery fehlgeschlagen: %s", exc)
        if connected:
            backoff = 5.0
            wait_s = 10.0
        else:
            wait_s = backoff
            backoff = min(30.0, backoff + 5.0)
        if _shutdown_event.wait(wait_s):
            return


def run_ui(
    host: str = "0.0.0.0",
    port: int = 8888,
    dongle_ip: str | None = None,
    open_browser: bool = True,
    auto_connect: bool = False,
    dongle_proxy: bool = True,
    satip: bool = True,
    password: str | None = None,
    https_port: int = 8443,
    https_enabled: bool = True,
) -> None:
    """Startet den Webserver und öffnet optional die Benutzeroberfläche im Browser."""
    import uvicorn

    from .certs import ensure_server_cert, normalize_san_hosts

    if password:
        os.environ["WISI_UI_PASSWORD"] = password

    if dongle_ip:
        manager.ip = dongle_ip

    proxy_started = False
    if dongle_proxy:
        proxy_started = manager.start_dongle_proxy(bind_host=host)

    satip_started = False
    if satip and manager.settings_mgr.settings.satip_enabled:
        satip_started = manager.start_satip(bind_host=host, http_port=port)

    cert_bundle = None
    if https_enabled and https_port > 0:
        test_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            test_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            test_sock.bind((host, https_port))
            test_sock.close()
            ext_host = manager.settings_mgr.settings.external_host
            extra = normalize_san_hosts([host if host not in ("0.0.0.0", "") else "", ext_host])
            cert_bundle = ensure_server_cert(extra_hosts=extra or None)
            manager.https_enabled = True
            manager.https_port = https_port
        except Exception as exc:
            test_sock.close()
            log.warning("HTTPS-Listener (:%d) nicht gestartet: %s", https_port, exc)
            manager.https_enabled = False
            manager.https_port = 0

    display_host = "localhost" if host in ("0.0.0.0", "") else host
    url = f"http://{display_host}:{port}"
    print("\n" + "=" * 64)
    print("  WISI OR S2D – DVB-over-IP Web Control Center")
    print(f"  Lokale URL (HTTP): {url}")
    if cert_bundle is not None:
        mdns = f"{socket.gethostname().lower()}.local"
        print(f"  Lokales HTTPS:     https://{display_host}:{https_port} (https://{mdns}:{https_port})")
    print(f"  Netzwerk-Bind:     http://{host}:{port}")
    print(f"  Dongle Standard-IP: {manager.ip}")
    if proxy_started:
        print("  App-Dongle-Proxy:  Aktiv (TCP :8802 / UDP :8800)")
    if satip_started:
        satip_port = manager.get_satip_status().get("rtsp_port", 554)
        print(f"  SAT>IP-Server:     Aktiv (RTSP :{satip_port}, UPnP /satip/desc.xml)")
    print("=" * 64 + "\n")

    if auto_connect:
        manager.auto_reconnect = True
        threading.Thread(target=_auto_connect_worker, daemon=True).start()

    if open_browser:
        def _open():
            time.sleep(1.0)
            try:
                webbrowser.open(url)
            except Exception:
                pass
        threading.Thread(target=_open, daemon=True).start()

    https_lock = threading.Lock()
    active_https: dict[str, uvicorn.Server | None] = {"server": None}

    def _reload_https_listener() -> bool:
        with https_lock:
            srv = active_https["server"]
            if srv is None:
                return False
            srv.should_exit = True
            return True

    class _GracefulServer(uvicorn.Server):
        """Stoppt laufende Streams sofort bei SIGTERM/SIGINT, damit Uvicorn nicht hängt."""

        def handle_exit(self, sig: int, frame: FrameType | None) -> None:
            if not self.should_exit:
                _shutdown_event.set()
                with https_lock:
                    srv = active_https["server"]
                    if srv is not None:
                        srv.should_exit = True
                threading.Thread(target=manager.stop_stream, daemon=True).start()
            super().handle_exit(sig, frame)

    if cert_bundle is not None:
        manager._https_reload_cb = _reload_https_listener

        def _serve_https() -> None:
            while not _shutdown_event.is_set():
                try:
                    ext_host = manager.settings_mgr.settings.external_host
                    extra = normalize_san_hosts([host if host not in ("0.0.0.0", "") else "", ext_host])
                    bundle = ensure_server_cert(extra_hosts=extra or None)
                    ssl_cfg = uvicorn.Config(
                        app,
                        host=host,
                        port=https_port,
                        ssl_keyfile=str(bundle.server_key_path),
                        ssl_certfile=str(bundle.server_cert_path),
                        log_level="warning",
                        timeout_graceful_shutdown=3,
                    )
                    srv = uvicorn.Server(ssl_cfg)
                    with https_lock:
                        active_https["server"] = srv
                    manager.https_enabled = True
                    manager.https_port = https_port
                    srv.run()
                    if _shutdown_event.is_set():
                        break
                    log.info("HTTPS-Listener (:%d) lädt Zertifikat neu …", https_port)
                except (SystemExit, OSError, Exception) as exc:
                    if _shutdown_event.is_set():
                        break
                    log.warning("HTTPS-Listener (:%d) Fehler (%s) – Neustart in 3 s", https_port, exc)
                    manager.https_enabled = False
                    if _shutdown_event.wait(3.0):
                        break
            with https_lock:
                active_https["server"] = None

        threading.Thread(target=_serve_https, name="wisi-https", daemon=True).start()

    config = uvicorn.Config(
        app,
        host=host,
        port=port,
        log_level="info",
        timeout_graceful_shutdown=3,
    )
    _GracefulServer(config).run()


if __name__ == "__main__":
    run_ui()
