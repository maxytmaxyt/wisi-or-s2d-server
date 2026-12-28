"""
iptv_compat.py – Xtream Codes API & HDHomeRun-Kompatibilität für IPTV-Apps
==========================================================================
Ermöglicht direkte Anmeldung und Nutzung mit:
  - Xtream Codes (TiviMate, IPTV Smarters, Televizo, UHF, iPlayTV, GSE)
    * /player_api.php (GET/POST)
    * /get.php (M3U-Export)
    * /xmltv.php (XMLTV-EPG)
    * /live/{username}/{password}/{stream_spec}
    * /movie/{username}/{password}/{vod_spec}
  - HDHomeRun (Plex, Jellyfin, Emby, Channels DVR)
    * /discover.json
    * /lineup_status.json
    * /lineup.json
"""
from __future__ import annotations

import asyncio
import base64
from datetime import datetime
import hashlib
import hmac
import os
from pathlib import Path
import time
from typing import Any
from urllib.parse import quote
import zlib

from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, Response

from ..core.models import Channel
from .api_admin import api_hls_live_playlist
from .api_stream import api_stream_video, api_xmltv
from .auth import (
    check_credentials,
    get_client_ip,
    is_auth_enabled,
    login_limiter,
    sign_stream_token,
    verify_stream_token,
)
from .channels_mgr import _parse_event_window
from .playlist import _fallback_channels, classify_channel_group, generate_m3u_playlist
from .scheduler import RECORDINGS_DIR
from .state import manager

_CAT_ID_BY_GROUP: dict[str, str] = {
    "Favoriten": "1",
    "TV HD": "2",
    "TV SD": "3",
    "Radio": "4",
    "Pay-TV": "5",
}
_GROUP_BY_CAT_ID: dict[str, str] = {v: k for k, v in _CAT_ID_BY_GROUP.items()}


def _b64(text: str) -> str:
    return base64.b64encode((text or "").encode("utf-8")).decode("ascii")


def _vod_stream_id(rel_path: str) -> int:
    sid = zlib.crc32(rel_path.encode("utf-8")) & 0x7FFFFFFF
    return sid if sid > 0 else 1


def _check_xtream_auth(password: str) -> bool:
    if not is_auth_enabled(manager.settings_mgr):
        return True
    if not password:
        return False
    if check_credentials(password, manager.settings_mgr):
        return True
    expected_tok = os.environ.get("WISI_UI_TOKEN") or manager.settings_mgr.settings.api_token
    if expected_tok and hmac.compare_digest(password, expected_tok):
        return True
    return verify_stream_token(password)


def _check_xtream_access(request: Request, password: str) -> tuple[bool, int]:
    if not is_auth_enabled(manager.settings_mgr):
        return True, 0
    ip = get_client_ip(request)
    wait = login_limiter.retry_after(ip)
    if wait > 0:
        return False, wait
    if _check_xtream_auth(password):
        login_limiter.record_success(ip)
        return True, 0
    return False, login_limiter.record_failure(ip)


async def _read_xtream_params(request: Request) -> dict[str, str]:
    params: dict[str, str] = {k: str(v) for k, v in request.query_params.items()}
    if request.method == "POST":
        ctype = request.headers.get("content-type", "").lower()
        if "application/x-www-form-urlencoded" in ctype or "multipart/form-data" in ctype:
            try:
                form = await request.form()
                for k, v in form.items():
                    if isinstance(v, str) and k not in params:
                        params[k] = v
            except Exception:
                pass
    return params


def _channel_list() -> list[Channel]:
    return sorted(
        _fallback_channels(manager.channels, manager.services),
        key=lambda c: (c.lcn if c.lcn > 0 else 999999, c.name.lower()),
    )


def _server_info(request: Request) -> dict[str, Any]:
    now_dt = datetime.now().astimezone()
    parsed = request.base_url
    scheme = parsed.scheme or "http"
    host = parsed.hostname or "127.0.0.1"
    port = str(parsed.port or (443 if scheme == "https" else 80))
    https_port = str(getattr(manager, "https_port", 8443))
    tz_name = str(now_dt.tzname() or "Europe/Berlin")
    return {
        "url": host,
        "port": port,
        "https_port": https_port,
        "server_protocol": scheme,
        "rtmp_port": "0",
        "timezone": tz_name,
        "timestamp_now": int(now_dt.timestamp()),
        "time_now": now_dt.strftime("%Y-%m-%d %H:%M:%S"),
    }


def _user_info(username: str, password: str) -> dict[str, Any]:
    return {
        "username": username or "wisi",
        "password": password or "wisi",
        "message": "WISI OR S2D Control Center",
        "auth": 1,
        "status": "Active",
        "exp_date": None,
        "is_trial": "0",
        "active_cons": "0",
        "created_at": "1704067200",
        "max_connections": "4",
        "allowed_output_formats": ["ts", "m3u8"],
    }


def _build_xtream_epg(stream_id: int, limit: int, include_now_playing: bool) -> dict[str, Any]:
    ch = next((c for c in _channel_list() if c.prog_idx == stream_id), None)
    if ch is None:
        return {"epg_listings": []}
    events = manager.epg_data.get(ch.service_id, [])
    with manager.ch_mgr._epg_lock:
        desc_cache = dict(manager.ch_mgr._epg_desc_cache)
    now_ts = time.time()
    listings: list[dict[str, Any]] = []
    parsed_items: list[tuple[float, float, dict[str, Any]]] = []
    for ev in events:
        win = _parse_event_window(ev)
        if win is None or win[1] < now_ts - 900:
            continue
        parsed_items.append((win[0], win[1], ev))
    parsed_items.sort(key=lambda it: (it[0], it[1]))
    seen: set[tuple[int, str]] = set()
    max_items = max(1, min(100, limit))
    for start_ts, stop_ts, ev in parsed_items:
        ev_id = int(ev.get("event_id", 0) or 0)
        title = str(ev.get("title", "")).strip() or "Sendung"
        dedup_key = (int(start_ts), title)
        if dedup_key in seen:
            continue
        seen.add(dedup_key)
        if len(listings) >= max_items:
            break
        desc = str(ev.get("description") or desc_cache.get((ch.prog_idx, ev_id), "")).strip()
        s_dt = datetime.fromtimestamp(start_ts).astimezone()
        e_dt = datetime.fromtimestamp(stop_ts).astimezone()
        row: dict[str, Any] = {
            "id": str(ev_id or int(start_ts)),
            "epg_id": f"wisi.{ch.service_id}",
            "title": _b64(title),
            "lang": "de",
            "start": s_dt.strftime("%Y-%m-%d %H:%M:%S"),
            "end": e_dt.strftime("%Y-%m-%d %H:%M:%S"),
            "description": _b64(desc),
            "channel_id": f"wisi.{ch.service_id}",
            "start_timestamp": str(int(start_ts)),
            "stop_timestamp": str(int(stop_ts)),
        }
        if include_now_playing:
            row["now_playing"] = 1 if (start_ts <= now_ts < stop_ts) else 0
            row["has_archive"] = 0
        listings.append(row)
    return {"epg_listings": listings}


def _collect_vod_entries(base_url: str) -> list[tuple[int, dict[str, Any], dict[str, Any]]]:
    base = base_url.rstrip("/")
    recs = manager.scheduler.list_recordings(probe=False, non_blocking=True)
    result: list[tuple[int, dict[str, Any], dict[str, Any]]] = []
    for idx, r in enumerate(recs, start=1):
        rel = str(r.get("rel_path") or r.get("filename") or "")
        fname = str(r.get("filename") or os.path.basename(rel))
        sid = _vod_stream_id(rel)
        ext = "mp4" if bool(r.get("is_mp4")) else "ts"
        loc = str(r.get("location") or "")
        folder = str(r.get("folder") or "")
        qs_parts: list[str] = []
        if loc:
            qs_parts.append(f"loc={quote(loc, safe='')}")
        if folder:
            qs_parts.append(f"folder={quote(folder, safe='')}")
        thumb_url = f"{base}/api/recordings/thumb/{quote(fname, safe='')}" + (f"?{'&'.join(qs_parts)}" if qs_parts else "")
        item = {
            "num": idx,
            "name": Path(fname).stem,
            "stream_type": "movie",
            "stream_id": sid,
            "stream_icon": thumb_url,
            "rating": "",
            "rating_5based": 0,
            "added": str(int(time.time())),
            "category_id": "1",
            "container_extension": ext,
            "custom_sid": "",
            "direct_source": "",
        }
        result.append((sid, r, item))
    return result


async def api_xtream_player(request: Request) -> JSONResponse:
    """Xtream Codes /player_api.php (Live-Kategorien, Sender, Kurz-EPG & VOD-Aufnahmen)."""
    params = await _read_xtream_params(request)
    username = params.get("username", "").strip()
    password = params.get("password", "").strip()
    allowed, wait = _check_xtream_access(request, password)
    if not allowed:
        if wait > 0:
            return JSONResponse(
                {"user_info": {"auth": 0}, "message": f"Zu viele Fehlversuche ({wait}s)"},
                status_code=429,
                headers={"Retry-After": str(wait)},
            )
        return JSONResponse({"user_info": {"auth": 0}})

    action = params.get("action", "").strip()
    base = str(request.base_url).rstrip("/")
    favs = manager.ch_mgr.favorites

    if not action:
        return JSONResponse({"user_info": _user_info(username, password), "server_info": _server_info(request)})

    if action == "get_live_categories":
        present: set[str] = set()
        for ch in _channel_list():
            present.add(classify_channel_group(ch, favorites=favs))
        cats = [
            {"category_id": cid, "category_name": name, "parent_id": 0}
            for name, cid in _CAT_ID_BY_GROUP.items()
            if name in present
        ]
        return JSONResponse(cats)

    if action == "get_live_streams":
        cat_filter = params.get("category_id", "").strip()
        target_group = _GROUP_BY_CAT_ID.get(cat_filter, "") if cat_filter else ""
        streams: list[dict[str, Any]] = []
        for idx, ch in enumerate(_channel_list(), start=1):
            group = classify_channel_group(ch, favorites=favs)
            if target_group and group != target_group:
                continue
            streams.append({
                "num": ch.lcn if ch.lcn > 0 else idx,
                "name": ch.name,
                "stream_type": "live",
                "stream_id": ch.prog_idx,
                "stream_icon": f"{base}/api/logo/{ch.prog_idx}.png",
                "epg_channel_id": f"wisi.{ch.service_id}",
                "added": "1704067200",
                "category_id": _CAT_ID_BY_GROUP.get(group, "3"),
                "custom_sid": str(ch.service_id),
                "tv_archive": 0,
                "direct_source": "",
                "tv_archive_duration": 0,
            })
        return JSONResponse(streams)

    if action in ("get_short_epg", "get_simple_data_table"):
        try:
            stream_id = int(params.get("stream_id", "0"), 0)
        except ValueError:
            stream_id = 0
        try:
            limit = int(params.get("limit", "10"))
        except ValueError:
            limit = 10
        return JSONResponse(_build_xtream_epg(stream_id, limit, include_now_playing=(action == "get_simple_data_table")))

    if action == "get_vod_categories":
        return JSONResponse([{"category_id": "1", "category_name": "Aufnahmen", "parent_id": 0}])

    if action == "get_vod_streams":
        entries = await asyncio.to_thread(_collect_vod_entries, base)
        return JSONResponse([it for _, _, it in entries])

    if action in ("get_series_categories", "get_series"):
        return JSONResponse([])

    return JSONResponse({"user_info": _user_info(username, password), "server_info": _server_info(request)})


async def api_xtream_get_m3u(request: Request) -> Response:
    """Xtream Codes /get.php M3U-Export."""
    qp = request.query_params
    password = qp.get("password", "").strip()
    allowed, wait = _check_xtream_access(request, password)
    if not allowed:
        if wait > 0:
            return Response("Too Many Requests", status_code=429, headers={"Retry-After": str(wait)})
        return Response("Unauthorized", status_code=401)
    output_fmt = qp.get("output", "ts").strip().lower()
    stream_mode = "hls" if output_fmt in ("hls", "m3u8") else "raw"
    only_fta = qp.get("fta", "").lower() in ("1", "true", "yes")
    only_fav = qp.get("fav", "").lower() in ("1", "true", "yes")
    auth_q = f"st={quote(sign_stream_token(), safe='')}" if is_auth_enabled(manager.settings_mgr) else ""
    m3u = generate_m3u_playlist(
        manager.channels,
        manager.services,
        str(request.base_url),
        favorites=manager.ch_mgr.favorites,
        only_favorites=only_fav,
        only_fta=only_fta,
        stream_mode=stream_mode,
        auth_query=auth_q,
    )
    return Response(
        b"" if request.method == "HEAD" else m3u.encode("utf-8"),
        media_type="audio/x-mpegurl; charset=utf-8",
        headers={"Content-Disposition": 'inline; filename="wisi_xtream.m3u"', "Access-Control-Allow-Origin": "*"},
    )


async def api_xtream_xmltv(request: Request) -> Response:
    """Xtream Codes /xmltv.php EPG-Export."""
    password = request.query_params.get("password", "").strip()
    allowed, wait = _check_xtream_access(request, password)
    if not allowed:
        if wait > 0:
            return Response("Too Many Requests", status_code=429, headers={"Retry-After": str(wait)})
        return Response("Unauthorized", status_code=401)
    return await api_xmltv(request)


async def api_xtream_live_stream(request: Request) -> Response:
    """Xtream Codes /live/{username}/{password}/{stream_spec} (.ts / .m3u8)."""
    password = str(request.path_params.get("password") or "").strip()
    allowed, wait = _check_xtream_access(request, password)
    if not allowed:
        if wait > 0:
            return Response("Too Many Requests", status_code=429, headers={"Retry-After": str(wait)})
        return Response("Unauthorized", status_code=401)
    spec = str(request.path_params.get("stream_spec") or "").strip()
    new_scope = dict(request.scope)
    if spec.lower().endswith(".m3u8"):
        prog_id = spec[:-5]
        new_scope["path_params"] = {**request.path_params, "prog_idx": prog_id}
        sub_req = Request(new_scope, receive=request.receive)
        return await api_hls_live_playlist(sub_req)
    prog_spec = spec if spec.lower().endswith(".ts") else f"{spec}.ts"
    new_scope["path_params"] = {**request.path_params, "prog_idx": prog_spec}
    sub_req = Request(new_scope, receive=request.receive)
    return await api_stream_video(sub_req)


async def api_xtream_vod_stream(request: Request) -> Response:
    """Xtream Codes /movie/{username}/{password}/{vod_spec} (Aufnahme-Wiedergabe)."""
    password = str(request.path_params.get("password") or "").strip()
    allowed, wait = _check_xtream_access(request, password)
    if not allowed:
        if wait > 0:
            return Response("Too Many Requests", status_code=429, headers={"Retry-After": str(wait)})
        return Response("Unauthorized", status_code=401)
    spec = str(request.path_params.get("vod_spec") or "").strip()
    id_str = spec.split(".", 1)[0]
    try:
        vod_id = int(id_str)
    except ValueError:
        return Response("Ungültige VOD-ID", status_code=400)

    entries = await asyncio.to_thread(_collect_vod_entries, str(request.base_url))
    match = next((rec for sid, rec, _ in entries if sid == vod_id), None)
    if match is None:
        return Response("Aufnahme nicht gefunden", status_code=404)

    resolved = manager.scheduler.resolve_recording_path(
        str(match.get("rel_path") or match.get("filename") or ""),
        location=str(match.get("location") or ""),
        folder=str(match.get("folder") or ""),
    )
    rec_path = Path(resolved) if resolved is not None else (RECORDINGS_DIR / os.path.basename(str(match.get("filename") or "")))
    if not rec_path.is_file():
        return Response("Datei nicht gefunden", status_code=404)
    media_type = "video/mp4" if rec_path.suffix.lower() == ".mp4" else "video/mp2t"
    if request.method == "HEAD":
        return Response(b"", status_code=200, media_type=media_type, headers={"Accept-Ranges": "bytes"})
    return FileResponse(str(rec_path), media_type=media_type, filename=rec_path.name)


def _hdhr_device_id() -> str:
    seed = str(manager.dongle_info.get("chip_id") or manager.dongle_info.get("serial_id") or "WISI-S2D")
    return hashlib.sha1(seed.encode("utf-8")).hexdigest()[:8].upper()


async def api_hdhr_discover(request: Request) -> JSONResponse:
    """HDHomeRun /discover.json für Plex, Jellyfin, Emby & Channels DVR."""
    base = str(request.base_url).rstrip("/")
    dev_id = _hdhr_device_id()
    return JSONResponse({
        "FriendlyName": "WISI OR S2D",
        "ModelNumber": "HDTC-2US",
        "FirmwareName": "wisi-or-s2d-server",
        "FirmwareVersion": "1.0",
        "DeviceID": dev_id,
        "DeviceAuth": dev_id,
        "BaseURL": base,
        "LineupURL": f"{base}/lineup.json",
        "TunerCount": 1,
    })


async def api_hdhr_lineup_status(request: Request) -> JSONResponse:
    """HDHomeRun /lineup_status.json."""
    return JSONResponse({
        "ScanInProgress": 1 if manager.scan_in_progress else 0,
        "ScanPossible": 1,
        "Source": "Satellite",
        "SourceList": ["Satellite"],
    })


async def api_hdhr_lineup(request: Request) -> JSONResponse:
    """HDHomeRun /lineup.json (standardmäßig freie TV-Sender; ?all=1 für alle)."""
    base = str(request.base_url).rstrip("/")
    include_all = request.query_params.get("all", "").lower() in ("1", "true", "yes")
    auth_q = f"&st={quote(sign_stream_token(), safe='')}" if is_auth_enabled(manager.settings_mgr) else ""
    favs = manager.ch_mgr.favorites
    lineup: list[dict[str, Any]] = []
    for idx, ch in enumerate(_channel_list(), start=1):
        if not include_all and (not ch.fta or ch.is_radio):
            continue
        up = ch.name.upper()
        lineup.append({
            "GuideNumber": str(ch.lcn if ch.lcn > 0 else idx),
            "GuideName": ch.name,
            "URL": f"{base}/api/stream/{ch.prog_idx}.ts?raw=1{auth_q}",
            "HD": 1 if ("HD" in up or "UHD" in up) else 0,
            "Favorite": 1 if ch.prog_idx in favs else 0,
        })
    return JSONResponse(lineup)
