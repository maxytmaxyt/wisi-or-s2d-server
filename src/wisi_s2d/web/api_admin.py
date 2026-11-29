"""
api_admin.py – Erweiterte REST-Endpunkte für EPG-Details, Auto-Timer, SAT>IP,
               Settings, Proxy-Steuerung, Self-Update, Metriken & Auth.
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
import shutil
import subprocess

from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

from .auth import COOKIE_NAME, check_credentials, is_auth_enabled, render_login_page, sign_session_cookie
from .satip import build_satip_description_xml
from .state import manager
from .telemetry import render_prometheus_metrics

_REPO_ROOT = Path(__file__).resolve().parents[3]


async def api_epg_detail(request: Request) -> JSONResponse:
    """Lädt erweiterte EPG-Sendungsbeschreibung via 0xF6/0x35+0x36."""
    try:
        prog_idx = int(request.query_params.get("prog_idx", "0"), 0)
        event_id = int(request.query_params.get("event_id", "0"), 0)
    except ValueError:
        return JSONResponse({"success": False, "message": "Ungültige Parameter"}, status_code=400)
    desc = await asyncio.to_thread(manager.ch_mgr.get_event_description, prog_idx, event_id)
    return JSONResponse({
        "success": True,
        "prog_idx": prog_idx,
        "event_id": event_id,
        "description": desc,
    })


async def api_bouquets(request: Request) -> JSONResponse:
    """Liefert Bouquet-/Favoritengruppen vom Dongle (0xF6/0x22+0x23)."""
    refresh = request.query_params.get("refresh", "0") in ("1", "true")
    if refresh:
        items = await asyncio.to_thread(manager.ch_mgr.refresh_bouquets)
    else:
        items = manager.ch_mgr.bouquets
    return JSONResponse({"success": True, "bouquets": items})


async def api_channel_lcn(request: Request) -> JSONResponse:
    """Aktualisiert die LCN-Nummer eines Senders auf dem Dongle (0xF6/0x37)."""
    try:
        body = await request.json()
        prog_idx = int(str(body.get("prog_idx")), 0)
        lcn_num = int(str(body.get("lcn")), 0)
    except Exception:
        return JSONResponse({"success": False, "message": "Ungültige Parameter"}, status_code=400)
    ok, msg = await asyncio.to_thread(manager.ch_mgr.set_lcn, prog_idx, lcn_num)
    return JSONResponse({"success": ok, "message": msg}, status_code=200 if ok else 400)


async def api_auto_timers_list(request: Request) -> JSONResponse:
    rules = await asyncio.to_thread(manager.auto_timers.list_rules)
    return JSONResponse({"success": True, "rules": rules})


async def api_auto_timers_create(request: Request) -> JSONResponse:
    try:
        body = await request.json()
        query = str(body.get("query", "")).strip()
        raw_idx = body.get("prog_idx")
        prog_idx = int(str(raw_idx), 0) if raw_idx not in (None, "", "all") else None
        use_regex = bool(body.get("use_regex", False))
        pad_before = int(body.get("pad_before_min", 3))
        pad_after = int(body.get("pad_after_min", 5))
    except Exception as exc:
        return JSONResponse({"success": False, "message": f"Ungültige Parameter: {exc}"}, status_code=400)

    ok, msg, rule = await asyncio.to_thread(
        manager.auto_timers.add_rule,
        query=query,
        prog_idx=prog_idx,
        use_regex=use_regex,
        pad_before_min=pad_before,
        pad_after_min=pad_after,
    )
    created = await asyncio.to_thread(manager.auto_timers.scan_epg_and_schedule) if ok else []
    return JSONResponse(
        {"success": ok, "message": msg, "rule": rule.to_dict() if rule else None, "created_timers": created},
        status_code=200 if ok else 400,
    )


async def api_auto_timers_delete(request: Request) -> JSONResponse:
    rule_id = request.path_params.get("rule_id", "")
    ok, msg = await asyncio.to_thread(manager.auto_timers.delete_rule, rule_id)
    return JSONResponse({"success": ok, "message": msg}, status_code=200 if ok else 404)


async def api_auto_timers_scan(request: Request) -> JSONResponse:
    created = await asyncio.to_thread(manager.auto_timers.scan_epg_and_schedule)
    return JSONResponse({"success": True, "created_count": len(created), "created_timers": created})


async def api_settings_get(request: Request) -> JSONResponse:
    return JSONResponse({"success": True, "settings": manager.settings_mgr.get_public()})


async def api_settings_update(request: Request) -> JSONResponse:
    try:
        patch = await request.json()
        if not isinstance(patch, dict):
            raise ValueError("JSON-Objekt erwartet")
    except Exception as exc:
        return JSONResponse({"success": False, "message": f"Ungültiges JSON: {exc}"}, status_code=400)
    updated = await asyncio.to_thread(manager.settings_mgr.update, patch)
    return JSONResponse({"success": True, "settings": updated})


async def api_proxy_toggle(request: Request) -> JSONResponse:
    try:
        body = await request.json()
        enable = bool(body.get("enabled", True))
    except Exception:
        enable = not bool(manager.get_dongle_proxy_status().get("running"))
    if enable:
        ok = await asyncio.to_thread(manager.start_dongle_proxy)
        msg = "Virtueller Dongle-Proxy gestartet" if ok else "Proxy konnte nicht gestartet werden"
    else:
        await asyncio.to_thread(manager.stop_dongle_proxy)
        ok, msg = True, "Virtueller Dongle-Proxy gestoppt"
    return JSONResponse({"success": ok, "message": msg, "dongle_proxy": manager.get_dongle_proxy_status()})


async def api_proxy_disconnect_client(request: Request) -> JSONResponse:
    count = await asyncio.to_thread(manager.disconnect_dongle_proxy_clients)
    return JSONResponse({
        "success": True,
        "disconnected": count,
        "message": f"{count} App-Client(s) getrennt",
        "dongle_proxy": manager.get_dongle_proxy_status(),
    })


async def api_satip_status(request: Request) -> JSONResponse:
    return JSONResponse({"success": True, "satip": manager.get_satip_status()})


async def api_satip_desc_xml(request: Request) -> Response:
    host = request.url.hostname or "127.0.0.1"
    port = request.url.port or 8888
    xml = build_satip_description_xml(host=host, http_port=port)
    return Response(xml, media_type="application/xml")


def _check_git_update_sync() -> dict[str, object]:
    if not shutil.which("git") or not (_REPO_ROOT / ".git").exists():
        return {"available": False, "behind": 0, "local": "", "remote": "", "message": "Kein Git-Repository gefunden"}
    try:
        local = subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], cwd=_REPO_ROOT, text=True, timeout=5).strip()
        subprocess.run(["git", "fetch", "--quiet", "origin"], cwd=_REPO_ROOT, capture_output=True, timeout=10, check=False)
        upstream = subprocess.check_output(["git", "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}"], cwd=_REPO_ROOT, text=True, timeout=5).strip()
        remote = subprocess.check_output(["git", "rev-parse", "--short", upstream], cwd=_REPO_ROOT, text=True, timeout=5).strip()
        behind_str = subprocess.check_output(["git", "rev-list", "--count", f"HEAD..{upstream}"], cwd=_REPO_ROOT, text=True, timeout=5).strip()
        behind = int(behind_str or "0")
        return {
            "available": behind > 0,
            "behind": behind,
            "local": local,
            "remote": remote,
            "message": f"{behind} neue Commits verfügbar ({local} → {remote})" if behind > 0 else f"Aktuell ({local})",
        }
    except Exception as exc:
        return {"available": False, "behind": 0, "local": "", "remote": "", "message": f"Update-Prüfung nicht möglich: {exc}"}


async def api_update_check(request: Request) -> JSONResponse:
    res = await asyncio.to_thread(_check_git_update_sync)
    return JSONResponse({"success": True, **res})


async def api_update_run(request: Request) -> JSONResponse:
    if manager.recording_active:
        return JSONResponse(
            {"success": False, "message": "Update blockiert: Aktive Aufnahme läuft!"},
            status_code=409,
        )
    update_sh = _REPO_ROOT / "update.sh"
    if not update_sh.is_file():
        return JSONResponse({"success": False, "message": "update.sh nicht gefunden"}, status_code=404)
    bash = shutil.which("bash")
    if not bash:
        return JSONResponse({"success": False, "message": "bash ist auf diesem System nicht verfügbar"}, status_code=400)
    subprocess.Popen(
        [bash, str(update_sh), "--yes"],
        cwd=_REPO_ROOT,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    return JSONResponse({"success": True, "message": "Self-Update (update.sh) im Hintergrund gestartet"})


async def api_metrics(request: Request) -> Response:
    payload = await asyncio.to_thread(render_prometheus_metrics, manager)
    return Response(payload, media_type="text/plain; version=0.0.4; charset=utf-8")


async def api_login_page(request: Request) -> HTMLResponse:
    return HTMLResponse(render_login_page())


async def api_auth_status(request: Request) -> JSONResponse:
    return JSONResponse({"success": True, "auth_enabled": is_auth_enabled(manager.settings_mgr)})


async def api_auth_login(request: Request) -> Response:
    ctype = request.headers.get("content-type", "")
    password = ""
    is_json = "application/json" in ctype
    if is_json:
        try:
            body = await request.json()
            password = str(body.get("password", ""))
        except Exception:
            password = ""
    else:
        form = await request.form()
        password = str(form.get("password", ""))

    if not check_credentials(password, manager.settings_mgr):
        if is_json:
            return JSONResponse({"success": False, "message": "Falsches Passwort"}, status_code=401)
        return HTMLResponse(render_login_page("Falsches Passwort"), status_code=401)

    cookie_val = sign_session_cookie()
    if is_json:
        resp: Response = JSONResponse({"success": True})
    else:
        resp = RedirectResponse(url="/", status_code=303)
    resp.set_cookie(COOKIE_NAME, cookie_val, httponly=True, samesite="lax", max_age=86400 * 7)
    return resp


async def api_auth_logout(request: Request) -> Response:
    resp = JSONResponse({"success": True})
    resp.delete_cookie(COOKIE_NAME)
    return resp


async def api_manifest_webmanifest(request: Request) -> Response:
    manifest = {
        "name": "WISI OR S2D Control Center",
        "short_name": "WISI S2D",
        "start_url": "/",
        "display": "standalone",
        "background_color": "#0a0e17",
        "theme_color": "#111827",
        "icons": [
            {"src": "/static/icon.svg", "sizes": "any", "type": "image/svg+xml"},
        ],
    }
    return Response(json.dumps(manifest, indent=2), media_type="application/manifest+json")
