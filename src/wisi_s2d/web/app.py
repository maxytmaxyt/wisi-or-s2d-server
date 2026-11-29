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
import threading
import time
from types import FrameType
import webbrowser

from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.cors import CORSMiddleware
from starlette.requests import Request
from starlette.responses import HTMLResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from .api_record import (
    api_record_start,
    api_record_stop,
    api_recording_delete,
    api_recording_file,
    api_recording_stream,
    api_recordings_convert,
    api_recordings_decrypt,
    api_recordings_list,
    api_timers_create,
    api_timers_delete,
    api_timers_list,
    api_timeshift_save,
    api_tuner_scan_start,
    api_tuner_scan_stop,
    api_tuner_tune,
)
from .api_stream import (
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
)
from .log_buffer import install_ring_handler
from .state import INDEX_HTML_PATH, STATIC_DIR, manager

install_ring_handler()
log = logging.getLogger("wisi.ui.app")

# HTML-Vorlage laden
if INDEX_HTML_PATH.is_file():
    _HTML_PAGE = INDEX_HTML_PATH.read_text(encoding="utf-8")
else:
    _HTML_PAGE = "<h1>WISI Control Center</h1><p>index.html nicht gefunden.</p>"


async def index(request: Request) -> HTMLResponse:
    """Liefert die Benutzeroberfläche aus mit automatischem Cache-Busting."""
    raw = INDEX_HTML_PATH.read_text(encoding="utf-8") if INDEX_HTML_PATH.is_file() else _HTML_PAGE
    v_param = f"?v={int(time.time())}"
    raw = raw.replace(".js\"", f".js{v_param}\"").replace(".css\"", f".css{v_param}\"")
    return HTMLResponse(
        raw,
        headers={
            "Cache-Control": "no-cache, no-store, must-revalidate",
            "Pragma": "no-cache",
            "Expires": "0",
        },
    )


# ---------------------------------------------------------------------------
# Starlette Routing
# ---------------------------------------------------------------------------
routes = [
    Route("/", endpoint=index, methods=["GET"]),
    Route("/playlist.m3u", endpoint=api_playlist_m3u, methods=["GET"]),
    Route("/api/status", endpoint=api_status, methods=["GET"]),
    Route("/api/connect", endpoint=api_connect, methods=["POST"]),
    Route("/api/disconnect", endpoint=api_disconnect, methods=["POST"]),
    Route("/api/discover", endpoint=api_discover, methods=["POST"]),
    Route("/api/info", endpoint=api_info, methods=["GET"]),
    Route("/api/channels", endpoint=api_channels, methods=["GET"]),
    Route("/api/channels/refresh", endpoint=api_channels_refresh, methods=["POST"]),
    Route("/api/epg", endpoint=api_epg, methods=["GET"]),
    Route("/api/epg/refresh", endpoint=api_epg_refresh, methods=["POST"]),
    Route("/api/stream/stop", endpoint=api_stream_stop, methods=["POST"]),
    Route("/api/stream/{prog_idx}", endpoint=api_stream_video, methods=["GET"]),
    Route("/api/record/start", endpoint=api_record_start, methods=["POST"]),
    Route("/api/record/stop", endpoint=api_record_stop, methods=["POST"]),
    Route("/api/timeshift/save", endpoint=api_timeshift_save, methods=["POST"]),
    Route("/api/recordings", endpoint=api_recordings_list, methods=["GET"]),
    Route("/api/recordings/stream/{filename:path}", endpoint=api_recording_stream, methods=["GET"]),
    Route("/api/recordings/convert", endpoint=api_recordings_convert, methods=["POST"]),
    Route("/api/recordings/decrypt", endpoint=api_recordings_decrypt, methods=["POST"]),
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
    Mount("/static", app=StaticFiles(directory=str(STATIC_DIR)), name="static"),
]

middleware = [
    Middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )
]

_shutdown_event = threading.Event()


@contextlib.asynccontextmanager
async def lifespan(_app: Starlette):
    """Trennt beim Beenden des Servers sauber alle Streams und die Dongle-Verbindung."""
    _shutdown_event.clear()
    try:
        yield
    finally:
        _shutdown_event.set()
        log.info("Server wird beendet – trenne Dongle-Verbindung …")
        await asyncio.to_thread(manager.stop_dongle_proxy)
        await asyncio.to_thread(manager.disconnect)


app = Starlette(routes=routes, middleware=middleware, lifespan=lifespan)


def _auto_connect_worker() -> None:
    """Sucht beim Serverstart automatisch nach dem Dongle und verbindet sich."""
    from ..cli import discovery

    if _shutdown_event.wait(1.0):
        return
    for attempt in range(12):
        if _shutdown_event.is_set() or manager.is_connected():
            return
        try:
            devices = discovery.discover_dongles(current_ip=manager.ip)
            if devices and not _shutdown_event.is_set():
                found_ip = str(devices[0]["ip"])
                ok, msg = manager.connect(found_ip)
                if ok:
                    log.info("Auto-Connect erfolgreich (%s): %s", found_ip, msg)
                    return
        except Exception as exc:
            log.debug("Auto-Connect Versuch %d fehlgeschlagen: %s", attempt + 1, exc)
        if _shutdown_event.wait(5.0):
            return


def run_ui(
    host: str = "0.0.0.0",
    port: int = 8888,
    dongle_ip: str | None = None,
    open_browser: bool = True,
    auto_connect: bool = False,
    dongle_proxy: bool = True,
) -> None:
    """Startet den Webserver und öffnet optional die Benutzeroberfläche im Browser."""
    import uvicorn

    if dongle_ip:
        manager.ip = dongle_ip

    proxy_started = False
    if dongle_proxy:
        proxy_started = manager.start_dongle_proxy(bind_host=host)

    display_host = "localhost" if host in ("0.0.0.0", "") else host
    url = f"http://{display_host}:{port}"
    print("\n" + "=" * 64)
    print("  WISI OR S2D – DVB-over-IP Web Control Center")
    print(f"  Lokale URL:        {url}")
    print(f"  Netzwerk-Bind:     http://{host}:{port}")
    print(f"  Dongle Standard-IP: {manager.ip}")
    if proxy_started:
        print("  App-Dongle-Proxy:  Aktiv (TCP :8802 / UDP :8800)")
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

    class _GracefulServer(uvicorn.Server):
        """Stoppt laufende Streams sofort bei SIGTERM/SIGINT, damit Uvicorn nicht hängt."""

        def handle_exit(self, sig: int, frame: FrameType | None) -> None:
            if not self.should_exit:
                _shutdown_event.set()
                threading.Thread(target=manager.stop_stream, daemon=True).start()
            super().handle_exit(sig, frame)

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
