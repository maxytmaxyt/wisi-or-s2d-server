"""
playlist.py – M3U-Playlist- und XMLTV-EPG-Generator für VLC, Kodi & Apple TV
=============================================================================
Generiert standardkonforme #EXTM3U Playlisten (inkl. x-tvg-url auf /xmltv.xml
und Favoriten-Filter ?fav=1) sowie vollständige XMLTV-EPG-Dokumente.
"""
from __future__ import annotations

from datetime import datetime
import time
from typing import Any
from xml.sax.saxutils import escape

from ..core.models import Channel, ServiceEntry
from .channels_mgr import _parse_event_window


def generate_m3u_playlist(
    channels: list[Channel],
    services: list[ServiceEntry],
    base_url: str,
    favorites: set[int] | None = None,
    only_favorites: bool = False,
) -> str:
    """Erzeugt eine vollständige M3U8/M3U Playlist inkl. XMLTV-Header (optional ?fav=1)."""
    base = base_url.rstrip("/")
    lines = [f'#EXTM3U x-tvg-url="{base}/xmltv.xml"']
    fav_set = favorites or set()
    channels_to_export = channels or [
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
    for ch in sorted(channels_to_export, key=lambda c: (c.lcn if c.lcn > 0 else 999999, c.name.lower())):
        if only_favorites and ch.prog_idx not in fav_set:
            continue
        tvg_id = f"wisi.{ch.service_id}"
        group = "Favoriten" if (fav_set and ch.prog_idx in fav_set and not only_favorites) else ("Radio" if ch.is_radio else "Fernsehen")
        lines.append(
            f'#EXTINF:-1 tvg-id="{tvg_id}" tvg-name="{ch.name}" '
            f'tvg-chno="{ch.lcn}" group-title="{group}",{ch.name}'
        )
        lines.append(f"{base}/api/stream/{ch.prog_idx}")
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
) -> str:
    """Erzeugt ein standardkonformes XMLTV-EPG (<tv>) für VLC, Kodi, TiviMate & Apple TV."""
    fav_set = favorites or set()
    channels_list = channels or [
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
        out.append("  </channel>")

    now_cutoff = time.time() - 86400
    cache = desc_cache or {}
    for sid in seen_sids:
        events = epg_data.get(sid, [])
        prog_idx = prog_by_sid.get(sid, 0)
        cid = f"wisi.{sid}"
        for ev in events:
            win = _parse_event_window(ev)
            if win is None or win[1] < now_cutoff:
                continue
            title = str(ev.get("title", "")).strip() or "Sendung"
            ev_id = int(ev.get("event_id", 0) or 0)
            desc = str(ev.get("description") or cache.get((prog_idx, ev_id), "")).strip()
            out.append(
                f'  <programme start="{_fmt_xmltv_ts(win[0])}" stop="{_fmt_xmltv_ts(win[1])}" channel="{escape(cid)}">'
            )
            out.append(f'    <title lang="de">{escape(title)}</title>')
            if desc:
                out.append(f'    <desc lang="de">{escape(desc)}</desc>')
            out.append("  </programme>")

    out.append("</tv>")
    return "\n".join(out) + "\n"
