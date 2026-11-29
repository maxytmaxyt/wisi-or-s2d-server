"""
playlist.py – M3U-Playlist-Generator für VLC, Kodi und IPTV-Clients
===================================================================
Generiert standardkonforme #EXTM3U Playlisten inklusive TVG-Tags
für TV- und Radiosender des WISI Dongles.
"""
from __future__ import annotations

from ..core.models import Channel, ServiceEntry


def generate_m3u_playlist(
    channels: list[Channel],
    services: list[ServiceEntry],
    base_url: str,
    favorites: set[int] | None = None,
    only_favorites: bool = False,
) -> str:
    """Erzeugt eine vollständige M3U8/M3U Playlist mit Streaming-URLs (optional ?fav=1)."""
    lines = ["#EXTM3U"]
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
        lines.append(f"{base_url.rstrip('/')}/api/stream/{ch.prog_idx}")
    return "\n".join(lines) + "\n"
