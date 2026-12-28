"""
api_stream.py – REST-Endpunkte für Status, Sender, EPG, Streaming und Diagnose
"""
from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
import gzip
from pathlib import Path
import queue
import shutil
import time
from urllib.parse import quote

from starlette.requests import Request
from starlette.responses import JSONResponse, Response, StreamingResponse

from ..cli import discovery
from ..core.models import Channel
from ..protocol import protocol
from ..tools.pcap_parser import analyze as pcap_analyze
from .auth import is_auth_enabled, sign_stream_token
from .log_buffer import ring_handler
from .logos import render_channel_logo_png
from .playlist import generate_xmltv
from .scheduler import RECORDINGS_DIR
from .state import manager
from .transcoder import find_ffmpeg, find_vaapi_device, smart_stream_generator


async def api_status(request: Request) -> JSONResponse:
    """Liefert aktuellen Verbindungs-, Signal-, Speicher- und Streaming-Status."""
    active_rec_dir = manager.scheduler.get_active_recordings_dir()
    disk_path = active_rec_dir if active_rec_dir.exists() else (RECORDINGS_DIR if RECORDINGS_DIR.exists() else Path("."))
    try:
        usage = shutil.disk_usage(disk_path)
        disk_free_mb = round(usage.free / 1_048_576, 1)
        disk_total_mb = round(usage.total / 1_048_576, 1)
    except OSError:
        disk_free_mb = 0.0
        disk_total_mb = 0.0

    with manager.engine.stream_clients_lock:
        active_clients = len(manager.engine.stream_clients)

    streaming_payload = dict(manager.stream_stats)
    active_svc = manager.active_service
    if streaming_payload.get("is_streaming") and active_svc is not None:
        cur_ev, next_ev, progress_pct, remaining_min = manager.ch_mgr.get_current_and_next_epg(
            active_svc.service_id
        )
        streaming_payload["epg_now"] = {
            "prog_idx": active_svc.prog_idx,
            "current_show": cur_ev.get("title", "") if cur_ev else "",
            "current_time": f"{cur_ev.get('time', '')} ({cur_ev.get('duration', '')})" if cur_ev else "",
            "next_show": next_ev.get("title", "") if next_ev else "",
            "show_progress": progress_pct,
            "show_remaining_min": remaining_min,
        }
        cached_codec = manager.engine.codec_cache.get(active_svc.prog_idx)
        if cached_codec and cached_codec.audio_tracks:
            streaming_payload["audio_tracks"] = [
                {
                    "index": t.index,
                    "pid": t.pid,
                    "codec": t.codec,
                    "lang": t.language,
                    "label": t.display_label,
                }
                for t in cached_codec.audio_tracks
            ]

    return JSONResponse({
        "connected": manager.is_connected(),
        "ip": manager.ip,
        "ffmpeg_available": find_ffmpeg() is not None,
        "system": {
            "disk_free_mb": disk_free_mb,
            "disk_total_mb": disk_total_mb,
            "vaapi_available": find_vaapi_device() is not None,
            "active_clients": active_clients,
            "timeshift_mb": round(manager.engine._timeshift_bytes / 1_048_576, 1),
            "timeshift_in_ram": manager.engine.timeshift_in_ram,
            "hls_in_ram": manager.hls_mgr.using_ram,
        },
        "signal": {
            "locked": manager.signal_locked,
            "strength": manager.signal_strength,
            "quality": manager.signal_quality,
        },
        "streaming": streaming_payload,
        "recording": {
            "active": manager.recording_active,
            "path": str(manager.recording_path.name) if manager.recording_path else "",
            "bytes": manager.recording_bytes,
            "seconds": round(time.time() - manager.recording_start_time, 1) if manager.recording_active else 0,
            "timer_id": manager.active_timer_id,
        },
        "scan": dict(manager.scan_status),
        "satip": manager.get_satip_status(),
        "channels_count": len(manager.channels),
        "epg_count": len(manager.ch_mgr.get_clean_epg_events()),
        "favorites_count": len(manager.ch_mgr.favorites),
        "virtual_dongle": manager.get_dongle_proxy_status(),
    })


async def api_connect(request: Request) -> JSONResponse:
    """Verbindet mit dem Dongle unter der angegebenen IP."""
    try:
        body = await request.json()
        ip = body.get("ip", manager.ip)
    except Exception:
        ip = manager.ip

    ok, msg = await asyncio.to_thread(manager.connect, ip)
    return JSONResponse({"success": ok, "message": msg, "ip": manager.ip})


async def api_disconnect(request: Request) -> JSONResponse:
    """Trennt die Verbindung zum Dongle."""
    await asyncio.to_thread(manager.disconnect)
    return JSONResponse({"success": True, "message": "Verbindung getrennt"})


async def api_discover(request: Request) -> JSONResponse:
    """Sucht den WISI Dongle im Netzwerk über bestätigte APIX TCP-Prüfung."""
    results = await asyncio.to_thread(discovery.discover_dongles, manager.ip)
    return JSONResponse({"success": True, "devices": results})


async def api_info(request: Request) -> JSONResponse:
    """Liefert Hardware-, Firmware- und Session-Informationen."""
    info = await asyncio.to_thread(manager.get_dongle_info)
    return JSONResponse({
        "success": True,
        "info": info,
        "virtual_dongle": manager.get_dongle_proxy_status(),
    })


async def api_channels(request: Request) -> JSONResponse:
    """Gibt die Liste der Sender zurück (angereichert mit EPG-Daten)."""
    if not manager.channels and manager.tcp_sock:
        await asyncio.to_thread(manager.refresh_channels)
    ch_list = []
    channels_source = manager.channels
    if not channels_source and manager.services:
        channels_source = [
            Channel(
                prog_idx=s.prog_idx,
                service_id=s.service_id,
                ts_id=1,
                freq=11362,
                pol="H",
                sym=22000,
                lcn=s.pat_index,
                name=s.name,
                fta=not s.is_encrypted,
                ch_type="RD" if s.is_radio else "TV",
            )
            for s in manager.services
        ]

    now_ts = time.time()
    for ch in sorted(channels_source, key=lambda c: (c.lcn if c.lcn > 0 else 999999, c.name.lower())):
        cur_event, next_event, progress_pct, remaining_min = manager.ch_mgr.get_current_and_next_epg(
            ch.service_id, now=now_ts
        )
        ch_list.append({
            "prog_idx": ch.prog_idx,
            "prog_idx_hex": f"0x{ch.prog_idx:08X}",
            "service_id": ch.service_id,
            "ts_id": ch.ts_id,
            "freq": ch.freq,
            "pol": ch.pol,
            "sym": ch.sym,
            "lcn": ch.lcn,
            "name": ch.name,
            "fta": ch.fta,
            "is_radio": ch.is_radio,
            "is_encrypted": ch.is_encrypted,
            "ch_type": ch.ch_type,
            "is_favorite": manager.ch_mgr.is_favorite(ch.prog_idx),
            "current_show": cur_event.get("title", "") if cur_event else "",
            "current_time": f"{cur_event.get('time', '')} ({cur_event.get('duration', '')})" if cur_event else "",
            "next_show": next_event.get("title", "") if next_event else "",
            "show_progress": progress_pct,
            "show_remaining_min": remaining_min,
        })
    return JSONResponse({"success": True, "count": len(ch_list), "channels": ch_list})


async def api_channels_refresh(request: Request) -> JSONResponse:
    """Lädt die Kanalliste frisch vom Dongle über TCP 0xF6/0x20+0x21."""
    channels = await asyncio.to_thread(manager.refresh_channels)
    return JSONResponse({"success": True, "count": len(channels), "message": f"{len(channels)} Kanäle geladen"})


async def api_epg(request: Request) -> JSONResponse:
    """Liefert chronologisch sortierte, aktuelle EPG-Einträge gruppiert nach Service-ID."""
    include_past = request.query_params.get("include_past", "0").lower() in ("1", "true", "yes")
    epg = manager.ch_mgr.get_clean_epg_events(include_past=include_past)
    return JSONResponse({"success": True, "epg": epg})


async def api_epg_refresh(request: Request) -> JSONResponse:
    """Fragt EPG-Daten vom Dongle ab (optional gefiltert nach prog_idxs oder query)."""
    try:
        body = await request.json()
        limit = body.get("limit")
        raw_idxs = body.get("prog_idxs")
        prog_idxs = [int(x) for x in raw_idxs] if isinstance(raw_idxs, list) and raw_idxs else None
        query = str(body.get("query") or "").strip() or None
    except Exception:
        limit, prog_idxs, query = None, None, None
    await asyncio.to_thread(manager.ch_mgr.refresh_epg, limit, prog_idxs=prog_idxs, query=query)
    clean_epg = manager.ch_mgr.get_clean_epg_events()
    return JSONResponse({
        "success": True,
        "count": len(clean_epg),
        "message": f"EPG für {len(clean_epg)} aktive Sender geladen",
    })


async def api_stream_video(request: Request) -> Response:
    """HTTP Live MPEG-TS Stream: Entschlüsselt TS-Pakete in Echtzeit und streamt sie an den Browser/VLC/IPTV."""
    prog_idx_raw = str(request.path_params.get("prog_idx") or "").strip()
    is_ts_path = prog_idx_raw.lower().endswith(".ts")
    prog_idx_str = prog_idx_raw[:-3] if is_ts_path else prog_idx_raw
    try:
        prog_idx = int(prog_idx_str, 0)
    except (ValueError, TypeError):
        return Response("Ungültiger prog_idx", status_code=400)

    stream_headers = {
        "Cache-Control": "no-cache, no-store, must-revalidate",
        "Pragma": "no-cache",
        "Expires": "0",
        "Access-Control-Allow-Origin": "*",
        "Content-Disposition": f'inline; filename="channel_{prog_idx}.ts"',
        "X-Content-Type-Options": "nosniff",
    }
    if request.method == "HEAD":
        return Response(b"", status_code=200, media_type="video/mp2t", headers=stream_headers)

    force_param = request.query_params.get("force", "0")
    if force_param != "1":
        if (
            manager.active_timer_id
            and manager.recording_active
            and manager.active_service
            and manager.active_service.prog_idx != prog_idx
        ):
            return Response(
                f"Geplante Timer-Aufnahme läuft auf {manager.active_service.name}. "
                "Timer/Aufnahme zuerst stoppen oder mit force=1 überschreiben.",
                status_code=409,
            )
        allowed, prio_msg = manager.can_preempt("web_ui", prog_idx)
        if not allowed:
            return Response(f"{prio_msg} Mit ?force=1 überschreiben.", status_code=409)

    if not (manager.active_service and manager.active_service.prog_idx == prog_idx and manager.stream_thread and manager.stream_thread.is_alive()):
        ok = await asyncio.to_thread(manager.start_stream, prog_idx)
        if not ok:
            return Response("Konnte Stream nicht starten (Dongle nicht erreichbar)", status_code=502)

    client_q = manager.subscribe_client()

    ffmpeg_bin = find_ffmpeg()
    has_raw = "raw" in request.query_params
    has_transcode = "transcode" in request.query_params
    if is_ts_path and not has_raw and not has_transcode:
        raw_param = "1"
        transcode_param = "0"
    else:
        raw_param = request.query_params.get("raw", "0")
        transcode_param = request.query_params.get("transcode", "auto")
    try:
        audio_idx = max(0, min(7, int(request.query_params.get("audio", "0"))))
    except (ValueError, TypeError):
        audio_idx = 0
    svc = manager.active_service
    service_id = svc.service_id if svc else 0
    is_radio = svc.is_radio if svc else False

    use_smart = bool(
        ffmpeg_bin and raw_param != "1" and (transcode_param in ("auto", "1") or audio_idx > 0)
    )

    if use_smart and ffmpeg_bin:
        def _set_pipeline(label: str) -> None:
            manager.engine.stream_stats["pipeline"] = label

        def _cache_detected(info) -> None:
            manager.engine.codec_cache[prog_idx] = info

        async def trans_gen() -> AsyncIterator[bytes]:
            try:
                async for chunk in smart_stream_generator(
                    client_q,
                    ffmpeg_bin,
                    request.is_disconnected,
                    service_id=service_id,
                    is_radio=is_radio,
                    force_transcode=(transcode_param == "1"),
                    audio_idx=audio_idx,
                    on_pipeline=_set_pipeline,
                    cached_info=manager.engine.codec_cache.get(prog_idx),
                    on_detected=_cache_detected,
                ):
                    yield chunk
            finally:
                manager.unsubscribe_client(client_q)
        output_gen = trans_gen()
    else:
        manager.engine.stream_stats["pipeline"] = "Direct (Raw TS)"

        async def stream_generator() -> AsyncIterator[bytes]:
            dead_since: float | None = None
            try:
                while True:
                    if await request.is_disconnected():
                        break
                    try:
                        chunk = await asyncio.to_thread(client_q.get, timeout=0.5)
                        if not chunk:
                            break
                        dead_since = None
                        yield chunk
                    except queue.Empty:
                        if manager.stream_thread and manager.stream_thread.is_alive():
                            dead_since = None
                        else:
                            now_m = time.monotonic()
                            if dead_since is None:
                                dead_since = now_m
                            elif (now_m - dead_since) > 5.0:
                                break
                        continue
            finally:
                manager.unsubscribe_client(client_q)
        output_gen = stream_generator()

    return StreamingResponse(
        output_gen,
        media_type="video/mp2t",
        headers=stream_headers,
    )


async def api_stream_stop(request: Request) -> JSONResponse:
    """Beendet den aktiven Stream und sendet 0xF8/0x07 an den Dongle."""
    force_param = request.query_params.get("force", "0")
    if manager.active_timer_id and manager.recording_active and force_param != "1":
        return JSONResponse(
            {
                "success": False,
                "timer_active": True,
                "message": "Geplante Timer-Aufnahme läuft – Stream wird geschützt. Aufnahme/Timer bei Bedarf direkt stoppen.",
            },
            status_code=409,
        )
    await asyncio.to_thread(manager.stop_stream)
    return JSONResponse({"success": True, "message": "Stream gestoppt"})


async def api_favorites_list(request: Request) -> JSONResponse:
    """Gibt die gespeicherten Favoriten-prog_idx zurück."""
    return JSONResponse({"success": True, "favorites": manager.ch_mgr.list_favorites()})


async def api_favorites_toggle(request: Request) -> JSONResponse:
    """Schaltet einen Sender in den Favoriten um."""
    try:
        body = await request.json()
        prog_idx = int(str(body.get("prog_idx")), 0)
    except Exception:
        return JSONResponse({"success": False, "message": "Ungültiger prog_idx"}, status_code=400)
    is_fav = await asyncio.to_thread(manager.ch_mgr.toggle_favorite, prog_idx)
    return JSONResponse({"success": True, "prog_idx": prog_idx, "is_favorite": is_fav})


async def api_logs(request: Request) -> JSONResponse:
    """Liefert die letzten Server-Logzeilen für die Diagnose im System-Tab."""
    try:
        limit = int(request.query_params.get("limit", "100"))
    except ValueError:
        limit = 100
    return JSONResponse({"success": True, "lines": ring_handler.get_lines(limit=limit)})


def _extract_auth_query(request: Request) -> str:
    st_tok = request.query_params.get("st", "").strip()
    if st_tok:
        return f"st={quote(st_tok, safe='')}"
    api_tok = request.query_params.get("token", "").strip()
    if api_tok:
        return f"token={quote(api_tok, safe='')}"
    if is_auth_enabled(manager.settings_mgr):
        return f"st={quote(sign_stream_token(), safe='')}"
    return ""


async def api_playlist_m3u(request: Request) -> Response:
    """Generiert eine vollständige M3U-/M3U8-Playlist inkl. Filtern, Modi & Logos."""
    base_url = str(request.base_url)
    qp = request.query_params
    only_fav = qp.get("fav", "").lower() in ("1", "true", "yes")
    only_fta = qp.get("fta", "").lower() in ("1", "true", "yes")
    only_hd = qp.get("hd", "").lower() in ("1", "true", "yes")
    ch_type = qp.get("type", "all").strip().lower()
    if ch_type not in ("all", "tv", "radio"):
        ch_type = "all"
    stream_mode = qp.get("mode", "raw").strip().lower()
    if stream_mode not in ("raw", "hls", "auto", "transcode"):
        stream_mode = "raw"
    download = qp.get("download", "").lower() in ("1", "true", "yes")
    is_m3u8 = request.url.path.lower().endswith(".m3u8")

    auth_query = _extract_auth_query(request)
    m3u_text = manager.generate_m3u(
        base_url,
        only_favorites=only_fav,
        only_fta=only_fta,
        channel_type=ch_type,
        only_hd=only_hd,
        stream_mode=stream_mode,
        auth_query=auth_query,
    )
    ext = "m3u8" if is_m3u8 else "m3u"
    filename = f"wisi_favorites.{ext}" if only_fav else (f"wisi_fta.{ext}" if only_fta else f"wisi_channels.{ext}")
    disp = "attachment" if download else "inline"
    mime = "application/vnd.apple.mpegurl; charset=utf-8" if is_m3u8 else "audio/x-mpegurl; charset=utf-8"
    return Response(
        b"" if request.method == "HEAD" else m3u_text.encode("utf-8"),
        media_type=mime,
        headers={
            "Content-Disposition": f'{disp}; filename="{filename}"',
            "Cache-Control": "no-cache",
            "Access-Control-Allow-Origin": "*",
        },
    )


async def api_xmltv(request: Request) -> Response:
    """Generiert standardkonformes XMLTV-EPG (/xmltv.xml, /epg.xml, /xmltv.xml.gz)."""
    only_fav = request.query_params.get("fav", "").lower() in ("1", "true", "yes")
    base_url = str(request.base_url)
    with manager.ch_mgr._epg_lock:
        desc_copy = dict(manager.ch_mgr._epg_desc_cache)
    xml_text = await asyncio.to_thread(
        generate_xmltv,
        manager.channels,
        manager.services,
        manager.epg_data,
        favorites=manager.ch_mgr.favorites,
        only_favorites=only_fav,
        desc_cache=desc_copy,
        base_url=base_url,
    )
    if request.url.path.lower().endswith(".gz"):
        payload = b"" if request.method == "HEAD" else gzip.compress(xml_text.encode("utf-8"), compresslevel=6)
        return Response(
            payload,
            media_type="application/gzip",
            headers={
                "Content-Disposition": 'inline; filename="wisi_epg.xml.gz"',
                "Cache-Control": "public, max-age=300",
                "Access-Control-Allow-Origin": "*",
            },
        )
    return Response(
        b"" if request.method == "HEAD" else xml_text.encode("utf-8"),
        media_type="application/xml; charset=utf-8",
        headers={
            "Content-Disposition": 'inline; filename="wisi_epg.xml"',
            "Cache-Control": "public, max-age=300",
            "Access-Control-Allow-Origin": "*",
        },
    )


async def api_channel_logo(request: Request) -> Response:
    """Liefert ein generiertes PNG-Senderlogo für M3U/XMLTV/Xtream Codes."""
    raw_spec = str(request.path_params.get("prog_spec") or "").strip()
    if raw_spec.lower().endswith(".png"):
        raw_spec = raw_spec[:-4]
    try:
        prog_idx = int(raw_spec, 0)
    except (ValueError, TypeError):
        return Response("Ungültige Logo-ID", status_code=400)

    ch = next((c for c in manager.channels if c.prog_idx == prog_idx), None)
    if ch is not None:
        name, is_radio = ch.name, ch.is_radio
    else:
        svc = next((s for s in manager.services if s.prog_idx == prog_idx), None)
        name = svc.name if svc is not None else f"CH {prog_idx % 1000}"
        is_radio = svc.is_radio if svc is not None else False

    up = name.upper()
    is_hd = (not is_radio) and ("HD" in up or "UHD" in up)
    png_bytes = b"" if request.method == "HEAD" else render_channel_logo_png(name, is_radio=is_radio, is_hd=is_hd, size=128)
    return Response(
        png_bytes,
        media_type="image/png",
        headers={
            "Cache-Control": "public, max-age=86400",
            "Access-Control-Allow-Origin": "*",
        },
    )


async def api_probe(request: Request) -> JSONResponse:
    """Sendet einen APIX-Opcode an den Dongle zur Diagnose."""
    try:
        body = await request.json()
        opcode = int(str(body.get("opcode", "0")), 0)
    except Exception:
        return JSONResponse({"success": False, "message": "Ungültiger Opcode"}, status_code=400)
    if not (0x04 <= opcode <= 0x1F):
        return JSONResponse({"success": False, "message": "Opcode 0x04-0x1F"}, status_code=400)

    def _do_probe():
        sock = manager.tcp_sock or protocol.connect(manager.ip)
        if not sock:
            raise ConnectionError("Verbindung fehlgeschlagen")
        try:
            with manager.lock:
                resp = protocol.send_recv(sock, protocol.cmd_probe(opcode), 4, f"probe 0x{opcode:02X}")
            return resp.hex(" ")
        finally:
            if not manager.tcp_sock:
                protocol.disconnect(sock)

    try:
        hex_res = await asyncio.to_thread(_do_probe)
        return JSONResponse({"success": True, "opcode": f"0x{opcode:02X}", "response": hex_res or "(keine Daten)"})
    except Exception as e:
        return JSONResponse({"success": False, "message": str(e)}, status_code=500)


async def api_pcap_analyze(request: Request) -> JSONResponse:
    """Analysiert eine PCAP-Datei auf APIX-Befehle."""
    try:
        body = await request.json()
        p = Path(body.get("path", ""))
        if not p.is_file():
            return JSONResponse({"success": False, "message": "PCAP nicht gefunden"}, status_code=404)
        res = await asyncio.to_thread(pcap_analyze, p)
        return JSONResponse({"success": True, "result": res})
    except Exception as e:
        return JSONResponse({"success": False, "message": f"Analyse-Fehler: {e}"}, status_code=500)
