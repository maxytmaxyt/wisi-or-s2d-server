"""
playlist.py – M3U-/M3U8-Playlist- und XMLTV-EPG-Generator für IPTV-Apps
=======================================================================
Generiert standardkonforme #EXTM3U Playlisten (inkl. x-tvg-url/url-tvg,
tvg-logo, Gruppierung, Stream-Modi & Filter) sowie sortierte, deduplizierte
XMLTV-EPG-Dokumente für TiviMate, Kodi, VLC, IPTV Smarters, Plex & Jellyfin.
"""
from __future__ import annotations

from datetime import datetime
import time
from typing import Any
from xml.sax.saxutils import escape

from ..core.models import Channel, ServiceEntry
from .channels_mgr import _parse_event_window


def _m3u_attr(val: str) -> str:
    """Bereinigt #EXTINF-Attributwerte gegen Zeilenumbrüche und Anführungszeichen."""
    return str(val or "").replace("\r", " ").replace("\n", " ").replace('"', "'").strip()


def _fallback_channels(channels: list[Channel], services: list[ServiceEntry]) -> list[Channel]:
    if channels:
        return channels
    return [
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
        for s in services
    ]


def classify_channel_group(
    ch: Channel,
    favorites: set[int] | None = None,
    only_favorites: bool = False,
) -> str:
    """Ordnet einen Kanal einer konsistenten IPTV-Gruppe (group-title) zu."""
    if favorites and ch.prog_idx in favorites and not only_favorites:
        return "Favoriten"
    if ch.is_radio:
        return "Radio"
    if not ch.fta:
        return "Pay-TV"
    upper_name = ch.name.upper()
    if "HD" in upper_name or "UHD" in upper_name:
        return "TV HD"
    return "TV SD"


def generate_m3u_playlist(
    channels: list[Channel],
    services: list[ServiceEntry],
    base_url: str,
    favorites: set[int] | None = None,
    only_favorites: bool = False,
    *,
    only_fta: bool = False,
    channel_type: str = "all",
    only_hd: bool = False,
    stream_mode: str = "raw",
    auth_query: str = "",
) -> str:
    """Erzeugt eine vollständige M3U-/M3U8-Playlist für alle gängigen IPTV-Apps."""
    base = base_url.rstrip("/")
    clean_auth = auth_query.lstrip("?&").strip()
    epg_params: list[str] = []
    if only_favorites:
        epg_params.append("fav=1")
    if clean_auth:
        epg_params.append(clean_auth)
    epg_url = f"{base}/xmltv.xml" + (f"?{'&'.join(epg_params)}" if epg_params else "")
    lines = [f'#EXTM3U x-tvg-url="{epg_url}" url-tvg="{epg_url}" refresh="3600"']

    fav_set = favorites or set()
    mode = stream_mode.strip().lower()
    ch_type = channel_type.strip().lower()
    channels_to_export = _fallback_channels(channels, services)

    for ch in sorted(channels_to_export, key=lambda c: (c.lcn if c.lcn > 0 else 999999, c.name.lower())):
        if only_favorites and ch.prog_idx not in fav_set:
            continue
        if only_fta and not ch.fta:
            continue
        if ch_type == "tv" and ch.is_radio:
            continue
        if ch_type == "radio" and not ch.is_radio:
            continue
        if only_hd:
            up = ch.name.upper()
            if "HD" not in up and "UHD" not in up:
                continue

        tvg_id = f"wisi.{ch.service_id}"
        safe_name = _m3u_attr(ch.name)
        display_name = str(ch.name or "").replace("\r", " ").replace("\n", " ").strip()
        group = _m3u_attr(classify_channel_group(ch, favorites=fav_set, only_favorites=only_favorites))
        radio_attr = ' radio="true"' if ch.is_radio else ""
        logo_url = f"{base}/api/logo/{ch.prog_idx}.png"

        lines.append(
            f'#EXTINF:-1 tvg-id="{tvg_id}" tvg-name="{safe_name}" '
            f'tvg-chno="{ch.lcn}" tvg-logo="{logo_url}"{radio_attr} '
            f'group-title="{group}",{display_name}'
        )

        if mode == "hls":
            stream_url = f"{base}/api/hls/{ch.prog_idx}/index.m3u8" + (f"?{clean_auth}" if clean_auth else "")
        elif mode == "transcode":
            stream_url = f"{base}/api/stream/{ch.prog_idx}.ts?transcode=1" + (f"&{clean_auth}" if clean_auth else "")
        elif mode == "auto":
            stream_url = f"{base}/api/stream/{ch.prog_idx}.ts?transcode=auto" + (f"&{clean_auth}" if clean_auth else "")
        else:
            stream_url = f"{base}/api/stream/{ch.prog_idx}.ts?raw=1" + (f"&{clean_auth}" if clean_auth else "")
        lines.append(stream_url)

    return "\n".join(lines) + "\n"


def _fmt_xmltv_ts(unix_ts: float) -> str:
    local_dt = datetime.fromtimestamp(unix_ts).astimezone()
    tz_off = local_dt.strftime("%z") or "+0000"
    return local_dt.strftime("%Y%m%d%H%M%S ") + tz_off


def generate_xmltv(
    channels: list[Channel],
    services: list[ServiceEntry],
    epg_data: dict[int, list[dict[str, Any]]],
    favorites: set[int] | None = None,
    only_favorites: bool = False,
    desc_cache: dict[tuple[int, int], str] | None = None,
    base_url: str = "",
) -> str:
    """Erzeugt ein standardkonformes, sortiertes XMLTV-EPG (<tv>) für IPTV-Apps."""
    fav_set = favorites or set()
    base = base_url.rstrip("/")
    channels_list = _fallback_channels(channels, services)
    if only_favorites and fav_set:
        channels_list = [c for c in channels_list if c.prog_idx in fav_set]

    out = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<tv generator-info-name="wisi-s2d-client" generator-info-url="https://github.com/maxytmaxyt/wisi-or-s2d-server">',
    ]
    seen_sids: set[int] = set()
    prog_by_sid: dict[int, int] = {}
    for ch in sorted(channels_list, key=lambda c: (c.lcn if c.lcn > 0 else 999999, c.name.lower())):
        if ch.service_id <= 0 or ch.service_id in seen_sids:
            continue
        seen_sids.add(ch.service_id)
        prog_by_sid[ch.service_id] = ch.prog_idx
        cid = f"wisi.{ch.service_id}"
        out.append(f'  <channel id="{escape(cid)}">')
        out.append(f'    <display-name lang="de">{escape(ch.name)}</display-name>')
        if ch.lcn > 0:
            out.append(f"    <lcn>{ch.lcn}</lcn>")
        if base:
            out.append(f'    <icon src="{escape(base)}/api/logo/{ch.prog_idx}.png" />')
        out.append("  </channel>")

    now_cutoff = time.time() - 86400
    cache = desc_cache or {}
    for sid in seen_sids:
        events = epg_data.get(sid, [])
        prog_idx = prog_by_sid.get(sid, 0)
        cid = f"wisi.{sid}"
        parsed_rows: list[tuple[float, float, str, str]] = []
        seen_keys: set[tuple[int, str]] = set()
        for ev in events:
            win = _parse_event_window(ev)
            if win is None or win[1] < now_cutoff:
                continue
            title = str(ev.get("title", "")).strip() or "Sendung"
            dedup_key = (int(win[0]), title)
            if dedup_key in seen_keys:
                continue
            seen_keys.add(dedup_key)
            ev_id = int(ev.get("event_id", 0) or 0)
            desc = str(ev.get("description") or cache.get((prog_idx, ev_id), "")).strip()
            parsed_rows.append((win[0], win[1], title, desc))
        parsed_rows.sort(key=lambda r: (r[0], r[1]))
        for start_ts, stop_ts, title, desc in parsed_rows:
            out.append(
                f'  <programme start="{_fmt_xmltv_ts(start_ts)}" stop="{_fmt_xmltv_ts(stop_ts)}" channel="{escape(cid)}">'
            )
            out.append(f'    <title lang="de">{escape(title)}</title>')
            if desc:
                out.append(f'    <desc lang="de">{escape(desc)}</desc>')
            out.append("  </programme>")

    out.append("</tv>")
    return "\n".join(out) + "\n"
