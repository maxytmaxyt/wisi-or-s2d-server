"""
pages.py – Modulares HTML-Rendering für die Unterseiten der WISI Web-UI
=====================================================================
"""
from __future__ import annotations

from functools import partial
import hashlib
import time

from starlette.requests import Request
from starlette.responses import HTMLResponse

from .state import STATIC_DIR

def _compute_asset_version() -> str:
    h = hashlib.sha1()
    for p in sorted(STATIC_DIR.rglob("*")):
        if p.is_file():
            try:
                st = p.stat()
                h.update(f"{p.name}:{st.st_mtime_ns}:{st.st_size};".encode("utf-8"))
            except OSError:
                continue
    return h.hexdigest()[:10] or str(int(time.time()))


_ASSET_VERSION = _compute_asset_version()
_BASE_CSS = ("tokens.css", "motion.css", "header.css", "gauges.css", "buttons.css", "nav.css", "cards.css")
_BASE_JS = ("core.js", "ui_ux.js", "nav_fast.js", "connection.js", "status_panels.js", "status_poll.js", "pwa_install.js")

_PAGE_CONFIG: dict[str, dict[str, object]] = {
    "tv": {
        "title": "WISI OR S2D – Live TV",
        "css": (*_BASE_CSS, "player_video.css", "player.css", "timeshift.css", "channels.css"),
        "js": (*_BASE_JS, "player_helpers.js", "player_core.js", "player_actions.js", "player_handover.js", "player_record.js", "player_timeshift.js", "player_events.js", "channels_render.js", "channels_list.js"),
    },
    "epg": {
        "title": "WISI OR S2D – EPG",
        "css": (*_BASE_CSS, "epg.css", "epg_timeline.css", "channels.css"),
        "js": (*_BASE_JS, "epg.js", "epg_timeline.js", "epg_schedule.js", "epg_detail.js"),
    },
    "tuner": {
        "title": "WISI OR S2D – Tuner & Suchlauf",
        "css": (*_BASE_CSS, "forms.css"),
        "js": (*_BASE_JS, "tuner.js"),
    },
    "recordings": {
        "title": "WISI OR S2D – Aufnahmen & Timer",
        "css": (*_BASE_CSS, "forms.css", "system.css", "recordings.css", "rec_storage.css"),
        "js": (*_BASE_JS, "recordings.js", "recordings_media.js", "rec_storage.js", "rec_usb.js", "timers.js", "auto_timers.js"),
    },
    "system": {
        "title": "WISI OR S2D – Einstellungen & System",
        "css": (*_BASE_CSS, "forms.css", "system.css"),
        "js": (*_BASE_JS, "system.js", "system_admin.js", "sys_security.js", "sys_iptv.js", "sys_priority.js", "sys_power.js", "sys_zip_upload.js"),
    },
}


def _read_tpl(rel_path: str) -> str:
    path = STATIC_DIR / rel_path
    return path.read_text(encoding="utf-8") if path.is_file() else ""


def render_page(page_key: str) -> str:
    """Setzt Layout, Header, Navigation und die gewählte Unterseite zusammen."""
    cfg = _PAGE_CONFIG.get(page_key, _PAGE_CONFIG["tv"])
    v_param = f"?v={_ASSET_VERSION}"

    nav = _read_tpl("partials/nav.html")
    for key in ("tv", "epg", "tuner", "recordings", "system"):
        upper = key.upper()
        nav = nav.replace(f"{{{{ACTIVE_{upper}}}}}", "active" if key == page_key else "")
        nav = nav.replace(f"{{{{ARIA_{upper}}}}}", 'aria-current="page"' if key == page_key else "")

    content = _read_tpl(f"pages/{page_key}.html")
    if page_key == "tv":
        content = content.replace("{{TV_PLAYER}}", _read_tpl("partials/tv_player.html"))
        content = content.replace("{{TV_CHANNELS}}", _read_tpl("partials/tv_channels.html"))
    elif page_key == "recordings":
        content = content.replace("{{REC_EXTRA_PANELS}}", _read_tpl("partials/rec_auto_timers.html"))
        content = content.replace("{{REC_STORAGE_PANEL}}", _read_tpl("partials/rec_storage.html"))
    elif page_key == "system":
        content = content.replace("{{SYS_CONTROLS}}", _read_tpl("partials/sys_controls.html"))
        content = content.replace("{{SYS_SECURITY}}", _read_tpl("partials/sys_security.html"))
        content = content.replace("{{SYS_IPTV}}", _read_tpl("partials/sys_iptv.html"))
        content = content.replace("{{SYS_PRIORITY_NOTIFY}}", _read_tpl("partials/sys_priority_notify.html"))
        content = content.replace("{{SYS_POWER}}", _read_tpl("partials/sys_power.html"))

    css_files: tuple[str, ...] = cfg["css"]  # type: ignore[assignment]
    js_files: tuple[str, ...] = cfg["js"]  # type: ignore[assignment]
    styles_html = "\n  ".join(f'<link rel="stylesheet" href="/static/css/{name}{v_param}">' for name in css_files)
    scripts_html = "\n  ".join(f'<script defer src="/static/js/{name}{v_param}"></script>' for name in js_files)

    html = _read_tpl("partials/layout.html")
    html = html.replace("{{TITLE}}", str(cfg["title"]))
    html = html.replace("{{STYLES}}", styles_html)
    html = html.replace("{{HEADER}}", _read_tpl("partials/header.html"))
    html = html.replace("{{NAV}}", nav)
    html = html.replace("{{CONTENT}}", content)
    html = html.replace("{{SCRIPTS}}", scripts_html)
    return html


async def page_response(request: Request, page_key: str = "tv") -> HTMLResponse:
    """Liefert eine Unterseite mit schnellem Revalidate-Caching aus."""
    return HTMLResponse(
        render_page(page_key),
        headers={
            "Cache-Control": "no-cache",
            "Vary": "Accept-Encoding",
        },
    )


page_tv = partial(page_response, page_key="tv")
page_epg = partial(page_response, page_key="epg")
page_tuner = partial(page_response, page_key="tuner")
page_recordings = partial(page_response, page_key="recordings")
page_system = partial(page_response, page_key="system")
