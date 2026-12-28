"""
api_admin.py – Erweiterte REST-Endpunkte für EPG-Details, Auto-Timer, SAT>IP,
               Settings, Proxy-Steuerung, Self-Update, Metriken & Auth.
"""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time

from starlette.requests import Request
from starlette.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response

from .auth import (
    COOKIE_NAME,
    _has_valid_api_token,
    check_credentials,
    get_client_ip,
    is_auth_enabled,
    login_limiter,
    render_login_page,
    sign_session_cookie,
    sign_stream_token,
    verify_session_cookie,
)
from .certs import (
    ensure_server_cert,
    get_ca_der_bytes,
    get_ca_pem_bytes,
    get_cert_info,
    normalize_san_hosts,
)
from .diagnostics import build_diagnostics_zip
from .pwa import (
    render_aasa_json,
    render_clip_page,
    render_manifest_json,
    render_mobileconfig,
    render_png_icon,
    render_service_worker_js,
)
from .qr import render_qr_svg
from .satip import build_satip_description_xml
from .scheduler import RECORDINGS_DIR
from .state import manager
from .telemetry import render_prometheus_metrics
from .zip_update import apply_offline_zip, schedule_service_restart

_REPO_ROOT = Path(__file__).resolve().parents[3]
_UPDATE_LOG_PATH = Path(tempfile.gettempdir()) / "wisi_update.log"


def _read_build_info() -> dict[str, str]:
    info_path = _REPO_ROOT / ".wisi_build_info.json"
    if not info_path.is_file():
        return {}
    try:
        raw = json.loads(info_path.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except Exception:
        return {}


def _read_update_log_tail(max_lines: int = 20) -> str:
    if not _UPDATE_LOG_PATH.is_file():
        return ""
    try:
        lines = _UPDATE_LOG_PATH.read_text(encoding="utf-8", errors="replace").splitlines()
        return "\n".join(lines[-max_lines:])
    except OSError:
        return ""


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
    build_info = _read_build_info()
    build_sha = str(build_info.get("sha") or "").strip()
    build_short = str(build_info.get("short") or "").strip()
    if not shutil.which("git") or not (_REPO_ROOT / ".git").exists():
        if build_short:
            return {"available": False, "behind": 0, "local": build_short, "remote": "", "message": f"Offline-Stand ({build_short})"}
        return {"available": False, "behind": 0, "local": "", "remote": "", "message": "Kein Git-Repository gefunden"}
    try:
        local = subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], cwd=_REPO_ROOT, text=True, timeout=5).strip()
        local_full = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=_REPO_ROOT, text=True, timeout=5).strip()
        subprocess.run(["git", "fetch", "--quiet", "origin"], cwd=_REPO_ROOT, capture_output=True, timeout=10, check=False)
        upstream = subprocess.check_output(["git", "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}"], cwd=_REPO_ROOT, text=True, timeout=5).strip()
        remote = subprocess.check_output(["git", "rev-parse", "--short", upstream], cwd=_REPO_ROOT, text=True, timeout=5).strip()
        remote_full = subprocess.check_output(["git", "rev-parse", upstream], cwd=_REPO_ROOT, text=True, timeout=5).strip()

        base_ref = "HEAD"
        display_local = local
        if build_sha and build_sha != local_full:
            if build_sha == remote_full:
                return {
                    "available": False,
                    "behind": 0,
                    "local": build_short or build_sha[:7],
                    "remote": remote,
                    "message": f"Aktuell ({build_short or build_sha[:7]})",
                }
            chk = subprocess.run(["git", "cat-file", "-e", f"{build_sha}^{{commit}}"], cwd=_REPO_ROOT, capture_output=True, timeout=4, check=False)
            if chk.returncode == 0:
                base_ref = build_sha
                display_local = build_short or build_sha[:7]

        behind_str = subprocess.check_output(["git", "rev-list", "--count", f"{base_ref}..{upstream}"], cwd=_REPO_ROOT, text=True, timeout=5).strip()
        behind = int(behind_str or "0")
        return {
            "available": behind > 0,
            "behind": behind,
            "local": display_local,
            "remote": remote,
            "message": f"{behind} neue Commits verfügbar ({display_local} → {remote})" if behind > 0 else f"Aktuell ({display_local})",
        }
    except Exception as exc:
        return {"available": False, "behind": 0, "local": build_short, "remote": "", "message": f"Update-Prüfung nicht möglich: {exc}"}


async def api_update_check(request: Request) -> JSONResponse:
    res = await asyncio.to_thread(_check_git_update_sync)
    log_tail = await asyncio.to_thread(_read_update_log_tail, 15)
    return JSONResponse({"success": True, **res, "log": log_tail})


async def api_update_status(request: Request) -> JSONResponse:
    res = await asyncio.to_thread(_check_git_update_sync)
    log_tail = await asyncio.to_thread(_read_update_log_tail, 25)
    running = False
    if os.name != "nt" and shutil.which("systemctl"):
        try:
            chk = subprocess.run(["systemctl", "is-active", "--quiet", "wisi-self-update.service"], timeout=2.0, check=False)
            running = chk.returncode == 0
        except Exception:
            running = False
    return JSONResponse({"success": True, "running": running, "log": log_tail, "update": res})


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

    try:
        _UPDATE_LOG_PATH.write_text("=== Starte Git Self-Update (update.sh) ===\n", encoding="utf-8")
    except OSError:
        pass

    systemd_run = shutil.which("systemd-run")
    geteuid = getattr(os, "geteuid", None)
    is_root = callable(geteuid) and geteuid() == 0
    if os.name != "nt" and systemd_run and is_root:
        subprocess.run(["systemctl", "reset-failed", "wisi-self-update.service"], capture_output=True, timeout=2.0, check=False)
        subprocess.Popen(
            [
                systemd_run,
                "--quiet",
                "--collect",
                "--unit=wisi-self-update",
                bash,
                "-c",
                'exec bash "$1" --yes --no-color > "$2" 2>&1',
                "_",
                str(update_sh),
                str(_UPDATE_LOG_PATH),
            ],
            cwd=_REPO_ROOT,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    else:
        log_fh = open(_UPDATE_LOG_PATH, "ab")  # noqa: SIM115
        try:
            subprocess.Popen(
                [bash, str(update_sh), "--yes", "--no-color"],
                cwd=_REPO_ROOT,
                stdout=log_fh,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
        finally:
            log_fh.close()
    return JSONResponse({"success": True, "message": "Self-Update (update.sh) im Hintergrund gestartet"})


async def api_update_upload_zip(request: Request) -> JSONResponse:
    """Nimmt ein Offline-Update-.zip per Stream entgegen, überschreibt Code-Dateien und startet neu."""
    import tempfile

    force = request.query_params.get("force", "0") in ("1", "true", "yes")
    if manager.recording_active and not force:
        return JSONResponse(
            {"success": False, "message": "Update blockiert: Aktive Aufnahme läuft (force=1 zum Erzwingen)."},
            status_code=409,
        )

    max_bytes = 512 * 1024 * 1024
    RECORDINGS_DIR.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None
    total_bytes = 0
    try:
        with tempfile.NamedTemporaryFile(
            prefix=".wisi_upload_",
            suffix=".zip",
            dir=str(RECORDINGS_DIR),
            delete=False,
        ) as fh:
            tmp_path = Path(fh.name)
            async for chunk in request.stream():
                if not chunk:
                    continue
                total_bytes += len(chunk)
                if total_bytes > max_bytes:
                    raise ValueError("ZIP-Datei ist größer als das 512-MB-Limit.")
                fh.write(chunk)

        if total_bytes == 0:
            raise ValueError("Leere Datei hochgeladen.")

        res = await asyncio.to_thread(apply_offline_zip, tmp_path, _REPO_ROOT)
    except ValueError as exc:
        return JSONResponse({"success": False, "message": str(exc)}, status_code=400)
    except Exception as exc:
        return JSONResponse({"success": False, "message": f"Offline-ZIP-Fehler: {exc}"}, status_code=500)
    finally:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)

    do_restart = request.query_params.get("restart", "1") not in ("0", "false", "no")
    restart_mode = schedule_service_restart(1.2) if do_restart else "disabled"
    dirs_txt = ", ".join(res.get("replaced_dirs") or [])
    return JSONResponse({
        "success": True,
        "restarting": do_restart,
        "restart_mode": restart_mode,
        "bytes": total_bytes,
        **res,
        "message": f"Offline-ZIP installiert ({dirs_txt}) – Server startet jetzt neu…",
    })


async def api_metrics(request: Request) -> Response:
    payload = await asyncio.to_thread(render_prometheus_metrics, manager)
    return Response(payload, media_type="text/plain; version=0.0.4; charset=utf-8")


async def api_login_page(request: Request) -> HTMLResponse:
    return HTMLResponse(render_login_page())


async def api_auth_status(request: Request) -> JSONResponse:
    return JSONResponse({"success": True, "auth_enabled": is_auth_enabled(manager.settings_mgr)})


async def api_health(request: Request) -> JSONResponse:
    """Minimaler Liveness-Endpunkt (keine internen Details ohne Anmeldung)."""
    if is_auth_enabled(manager.settings_mgr):
        cookie = request.cookies.get(COOKIE_NAME, "")
        if not (verify_session_cookie(cookie) or _has_valid_api_token(request, manager.settings_mgr)):
            return JSONResponse({"ok": True})
    return JSONResponse({
        "ok": True,
        "uptime_sec": round(max(0.0, time.time() - manager.started_at), 1),
        "https": manager.https_enabled,
        "connected": manager.is_connected(),
    })


async def api_auth_login(request: Request) -> Response:
    ctype = request.headers.get("content-type", "")
    is_json = "application/json" in ctype
    client_ip = get_client_ip(request)
    wait = login_limiter.retry_after(client_ip)
    if wait > 0:
        msg = f"Zu viele Fehlversuche. Bitte in {wait} Sekunden erneut versuchen."
        hdrs = {"Retry-After": str(wait)}
        if is_json:
            return JSONResponse({"success": False, "message": msg}, status_code=429, headers=hdrs)
        return HTMLResponse(render_login_page(msg), status_code=429, headers=hdrs)

    password = ""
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
        lock_wait = login_limiter.record_failure(client_ip)
        if lock_wait > 0:
            msg = f"Zu viele Fehlversuche. Bitte in {lock_wait} Sekunden erneut versuchen."
            hdrs = {"Retry-After": str(lock_wait)}
            if is_json:
                return JSONResponse({"success": False, "message": msg}, status_code=429, headers=hdrs)
            return HTMLResponse(render_login_page(msg), status_code=429, headers=hdrs)
        if is_json:
            return JSONResponse({"success": False, "message": "Falsches Passwort"}, status_code=401)
        return HTMLResponse(render_login_page("Falsches Passwort"), status_code=401)

    login_limiter.record_success(client_ip)
    cookie_val = sign_session_cookie()
    if is_json:
        resp: Response = JSONResponse({"success": True})
    else:
        resp = RedirectResponse(url="/", status_code=303)
    resp.set_cookie(
        COOKIE_NAME,
        cookie_val,
        httponly=True,
        samesite="lax",
        secure=(request.url.scheme == "https"),
        max_age=86400 * 7,
    )
    return resp


async def api_auth_logout(request: Request) -> Response:
    resp = JSONResponse({"success": True})
    resp.delete_cookie(COOKIE_NAME)
    return resp


async def api_auth_stream_token(request: Request) -> JSONResponse:
    """Stellt einen signierten Stream-/AirPlay-Token aus (leer falls Auth aus)."""
    tok = sign_stream_token() if is_auth_enabled(manager.settings_mgr) else ""
    return JSONResponse({"success": True, "token": tok})


async def api_qr_svg(request: Request) -> Response:
    """Erzeugt einen Offline-QR-Code als SVG für Sender-Handover (/clip/{prog_idx}) oder IPTV-Links."""
    qp = request.query_params
    target = (qp.get("url") or qp.get("data") or "").strip()
    if len(target) > 512:
        return Response("QR-Payload zu lang (max. 512 Zeichen)", status_code=400)
    if not target:
        base = str(request.base_url).rstrip("/")
        prog_idx = qp.get("prog_idx", "").strip()
        target = f"{base}/clip/{prog_idx}" if prog_idx else f"{base}/clip"
    svg = await asyncio.to_thread(render_qr_svg, target, 220)
    return Response(svg, media_type="image/svg+xml", headers={"Cache-Control": "no-cache"})


async def api_manifest_webmanifest(request: Request) -> Response:
    return Response(render_manifest_json("/"), media_type="application/manifest+json")


async def api_clip_manifest_webmanifest(request: Request) -> Response:
    return Response(
        render_manifest_json("/clip", short_name="WISI Clip", name="WISI OR S2D Mini-Player"),
        media_type="application/manifest+json",
    )


async def api_service_worker_js(request: Request) -> Response:
    return Response(
        render_service_worker_js(),
        media_type="application/javascript",
        headers={"Cache-Control": "no-cache", "Service-Worker-Allowed": "/"},
    )


async def api_png_icon(request: Request) -> Response:
    raw_size = request.path_params.get("size", "192")
    try:
        size = int(raw_size)
    except ValueError:
        size = 192
    if request.url.path == "/apple-touch-icon.png":
        size = 180
    return Response(
        render_png_icon(size),
        media_type="image/png",
        headers={"Cache-Control": "public, max-age=604800"},
    )


async def api_ca_crt(request: Request) -> Response:
    pem = await asyncio.to_thread(get_ca_pem_bytes)
    return Response(
        pem,
        media_type="application/x-x509-ca-cert",
        headers={"Content-Disposition": 'attachment; filename="wisi-local-ca.crt"'},
    )


async def api_https_status(request: Request) -> JSONResponse:
    info = await asyncio.to_thread(get_cert_info)
    return JSONResponse({
        "success": True,
        "https": manager.get_https_status(),
        "external_host": manager.settings_mgr.settings.external_host,
        "auth_enabled": is_auth_enabled(manager.settings_mgr),
        **info,
    })


async def api_https_regenerate(request: Request) -> JSONResponse:
    ctype = request.headers.get("content-type", "").lower()
    raw_body = await request.body()
    if raw_body and ("application/json" in ctype or raw_body.strip().startswith(b"{")):
        try:
            body = json.loads(raw_body.decode("utf-8"))
        except Exception:
            body = {}
        if isinstance(body, dict) and "external_host" in body:
            manager.settings_mgr.update({"external_host": body["external_host"]})
    ext_host = manager.settings_mgr.settings.external_host
    extra = normalize_san_hosts([request.url.hostname or "", ext_host])
    await asyncio.to_thread(ensure_server_cert, extra_hosts=extra or None, force=True)
    reloaded = await asyncio.to_thread(manager.reload_https)
    info = await asyncio.to_thread(get_cert_info)
    msg = "TLS-Zertifikat erneuert" + (" & live neu geladen" if reloaded else "")
    return JSONResponse({
        "success": True,
        "message": msg,
        "reloaded": reloaded,
        "external_host": ext_host,
        "https": manager.get_https_status(),
        **info,
    })


async def api_mobileconfig(request: Request) -> Response:
    is_clip = request.query_params.get("clip", "") in ("1", "true", "yes")
    use_https = request.query_params.get("https", "") in ("1", "true", "yes")
    target = "/clip" if is_clip else "/"
    label = "WISI S2D Clip" if is_clip else "WISI OR S2D"
    base_url = str(request.base_url)
    ca_der: bytes | None = None
    if use_https:
        host = request.url.hostname or "wisi-tv.local"
        https_port = manager.https_port or 8443
        base_url = f"https://{host}:{https_port}"
        ca_der = await asyncio.to_thread(get_ca_der_bytes)
    data = render_mobileconfig(base_url, target_path=target, label=label, ca_der_bytes=ca_der)
    fname = "wisi-s2d-clip.mobileconfig" if is_clip else "wisi-s2d.mobileconfig"
    return Response(
        data,
        media_type="application/x-apple-aspen-config",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


async def api_aasa(request: Request) -> Response:
    return Response(render_aasa_json(), media_type="application/json")


async def api_clip_page(request: Request) -> HTMLResponse:
    raw_idx = request.path_params.get("prog_idx")
    init_idx: int | None = None
    if raw_idx:
        try:
            init_idx = int(str(raw_idx), 0)
        except ValueError:
            init_idx = None
    chs = [{"prog_idx": c.prog_idx, "name": c.name} for c in manager.channels] or [
        {"prog_idx": s.prog_idx, "name": s.name} for s in manager.services
    ]
    return HTMLResponse(
        render_clip_page(chs, initial_prog_idx=init_idx, https_enabled=manager.https_enabled),
        headers={"Cache-Control": "no-cache, no-store, must-revalidate"},
    )


async def api_hls_live_playlist(request: Request) -> Response:
    try:
        prog_idx = int(str(request.path_params.get("prog_idx", "")), 0)
    except ValueError:
        return Response("Ungültiger prog_idx", status_code=400)
    if (
        manager.active_timer_id
        and manager.recording_active
        and manager.active_service
        and manager.active_service.prog_idx != prog_idx
    ):
        return Response("Geplante Timer-Aufnahme läuft auf einem anderen Kanal.", status_code=409)
    allowed, prio_msg = manager.can_preempt("web_ui", prog_idx)
    if not allowed and request.query_params.get("force", "0") != "1":
        return Response(prio_msg, status_code=409)

    fmt = request.query_params.get("fmt", "ts").strip().lower()
    try:
        audio_idx = int(request.query_params.get("audio", "0"))
    except ValueError:
        audio_idx = 0
    stream_tok = request.query_params.get("st", "").strip()
    if not stream_tok and is_auth_enabled(manager.settings_mgr):
        stream_tok = sign_stream_token()

    ok, m3u8_or_err = await asyncio.to_thread(
        manager.hls_mgr.get_live_playlist,
        prog_idx,
        segment_type=fmt,
        audio_idx=audio_idx,
        stream_token=stream_tok,
    )
    if not ok:
        return Response(m3u8_or_err, status_code=503)
    return Response(
        m3u8_or_err,
        media_type="application/vnd.apple.mpegurl",
        headers={"Cache-Control": "no-cache, no-store", "Access-Control-Allow-Origin": "*"},
    )


async def api_hls_live_segment(request: Request) -> Response:
    try:
        prog_idx = int(str(request.path_params.get("prog_idx", "")), 0)
    except ValueError:
        return Response("Ungültiger prog_idx", status_code=400)
    seg = str(request.path_params.get("segment", ""))
    seg_path = await asyncio.to_thread(manager.hls_mgr.get_live_segment, prog_idx, seg)
    if seg_path is None:
        return Response("Segment nicht gefunden", status_code=404)
    mime = "video/mp4" if seg_path.suffix in (".m4s", ".mp4") else "video/mp2t"
    return FileResponse(str(seg_path), media_type=mime, headers={"Cache-Control": "no-cache"})


async def api_hls_recording_playlist(request: Request) -> Response:
    from pathlib import Path as _Path

    raw_name = str(request.path_params.get("filename", ""))
    loc = str(request.query_params.get("loc") or "").strip()
    folder = str(request.query_params.get("folder") or "").strip()
    resolved = manager.scheduler.resolve_recording_path(raw_name, location=loc, folder=folder)
    rec_path = _Path(resolved) if resolved is not None else (RECORDINGS_DIR / os.path.basename(raw_name))
    if not rec_path.is_file():
        return Response("Datei nicht gefunden", status_code=404)
    stream_tok = request.query_params.get("st", "").strip()
    if not stream_tok and is_auth_enabled(manager.settings_mgr):
        stream_tok = sign_stream_token()
    ok, m3u8_or_err = await asyncio.to_thread(
        manager.hls_mgr.get_recording_hls_playlist, rec_path, stream_token=stream_tok
    )
    if not ok:
        return Response(m3u8_or_err, status_code=503)
    return Response(
        m3u8_or_err,
        media_type="application/vnd.apple.mpegurl",
        headers={"Cache-Control": "no-cache", "Access-Control-Allow-Origin": "*"},
    )


async def api_hls_recording_segment(request: Request) -> Response:
    from pathlib import Path as _Path

    raw_name = str(request.path_params.get("filename", ""))
    loc = str(request.query_params.get("loc") or "").strip()
    folder = str(request.query_params.get("folder") or "").strip()
    seg = str(request.path_params.get("segment", ""))
    resolved = manager.scheduler.resolve_recording_path(raw_name, location=loc, folder=folder)
    rec_path = _Path(resolved) if resolved is not None else (RECORDINGS_DIR / os.path.basename(raw_name))
    seg_path = await asyncio.to_thread(manager.hls_mgr.get_recording_hls_segment, rec_path, seg)
    if seg_path is None:
        return Response("Segment nicht gefunden", status_code=404)
    return FileResponse(str(seg_path), media_type="video/mp2t", headers={"Cache-Control": "no-cache"})


async def api_diagnostics_zip(request: Request) -> Response:
    """Erstellt ein anonymisiertes Diagnose-ZIP (Logs, Status, redigierte Settings, Timer)."""
    payload = await asyncio.to_thread(build_diagnostics_zip, manager)
    return Response(
        payload,
        media_type="application/zip",
        headers={
            "Content-Disposition": 'attachment; filename="wisi-s2d-diagnostics.zip"',
            "Cache-Control": "no-store",
        },
    )


async def api_notifications_test(request: Request) -> JSONResponse:
    """Versendet eine Test-Benachrichtigung über konfigurierte Webhooks/Telegram/MQTT."""
    results = await asyncio.to_thread(
        manager.notifier.dispatch_sync,
        "test_notification",
        "WISI OR S2D Test",
        "Testbenachrichtigung vom WISI OR S2D Control Center.",
        {"source": "web_ui"},
        True,
    )
    if not results:
        return JSONResponse(
            {"success": False, "message": "Kein Benachrichtigungskanal (Webhook/Telegram/MQTT) konfiguriert.", "results": {}},
            status_code=400,
        )
    all_ok = any(isinstance(v, dict) and v.get("ok") for v in results.values())
    return JSONResponse(
        {
            "success": all_ok,
            "message": "Test-Benachrichtigung gesendet." if all_ok else "Zustellung fehlgeschlagen – Details prüfen.",
            "results": results,
        },
        status_code=200 if all_ok else 502,
    )


async def api_power_status(request: Request) -> JSONResponse:
    """Liefert Status zu Power-Knopf, RTC-Timer-Wake, Sleep-Hook & Wake-on-LAN."""
    status = await asyncio.to_thread(manager.power.get_status)
    return JSONResponse({"success": True, "power": status})


async def api_power_suspend(request: Request) -> JSONResponse:
    """Setzt RTC-Wakealarm für den nächsten Timer und startet Energie sparen (systemctl suspend)."""
    force = request.query_params.get("force", "0") in ("1", "true", "yes")
    ok, msg = await asyncio.to_thread(manager.power.trigger_suspend, force=force)
    return JSONResponse(
        {"success": ok, "message": msg},
        status_code=200 if ok else (409 if manager.recording_active and not force else 400),
    )


async def api_power_resumed(request: Request) -> JSONResponse:
    """Interner Hook nach dem Aufwachen: Dongle-Reconnect & nächsten RTC-Alarm setzen."""
    res = await asyncio.to_thread(manager.power.handle_resume)
    return JSONResponse({"success": True, **res})


async def api_power_install_system(request: Request) -> JSONResponse:
    """Schreibt /etc/systemd/logind.conf.d/99-wisi-power.conf, Sleep-Hook & wisi-wol.service."""
    ok, msg = await asyncio.to_thread(manager.power.install_system_files)
    return JSONResponse(
        {"success": ok, "message": msg, "power": await asyncio.to_thread(manager.power.get_status)},
        status_code=200 if ok else 500,
    )
