"""
api_record.py – REST-Endpunkte für Aufnahmen, Timer-Planer und Tuner-Suchlauf
"""
from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
import os
from pathlib import Path
import subprocess
import time

from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, Response, StreamingResponse

from ..core.decrypt import decrypt_ts_file
from ..core.scan import SCAN_AUTO, SCAN_MANUAL, SCAN_NETWORK
from . import scheduler as _sched
from .postprocess import export_recording_to_nas, generate_thumbnail, trim_recording
from .state import manager
from .storage import (
    DEFAULT_USB_MOUNT,
    create_recording_folder,
    get_active_recordings_dir,
    get_storage_overview,
    get_storage_roots,
    is_mount_ready,
    list_usb_storage_devices,
    move_recording_files,
    prepare_usb_recording_drive,
)
from .streamer import RECORDINGS_DIR
from .transcoder import _lower_process_priority, find_ffmpeg, find_vaapi_device


def _resolve_rec_path(
    request: Request,
    filename_arg: str = "",
    body: dict[str, object] | None = None,
) -> Path | None:
    loc = str(request.query_params.get("loc") or (body.get("location") if body else "") or "").strip()
    folder = str(request.query_params.get("folder") or (body.get("folder") if body else "") or "").strip()
    ident = str(
        (body.get("rel_path") if body else "")
        or (body.get("filename") if body else "")
        or request.query_params.get("path")
        or filename_arg
        or ""
    ).strip()
    resolved = manager.scheduler.resolve_recording_path(ident, location=loc, folder=folder)
    if resolved is not None and resolved.is_file():
        return resolved
    safe_name = os.path.basename(ident)
    if safe_name:
        fallback = Path(RECORDINGS_DIR) / safe_name
        if fallback.is_file():
            return fallback
    return None


async def api_record_start(request: Request) -> JSONResponse:
    """Startet Aufnahme des aktuellen oder angegebenen Kanals."""
    try:
        body = await request.json()
    except Exception:
        body = {}
    prog_idx = body.get("prog_idx")
    filename = body.get("filename")
    ok, msg = await asyncio.to_thread(manager.start_recording, prog_idx, filename)
    return JSONResponse({"success": ok, "message": msg}, status_code=200 if ok else 400)


async def api_record_stop(request: Request) -> JSONResponse:
    """Stoppt die laufende Aufnahme."""
    ok, msg = await asyncio.to_thread(manager.stop_recording)
    return JSONResponse({"success": ok, "message": msg})


async def api_timeshift_save(request: Request) -> JSONResponse:
    """Sichert den aktuellen Timeshift-Puffer als eigenständige Aufnahme."""
    ok, msg = await asyncio.to_thread(manager.engine.save_timeshift_as_recording)
    return JSONResponse({"success": ok, "message": msg})


async def api_recordings_list(request: Request) -> JSONResponse:
    """Listet alle vorhandenen Aufnahmen auf."""
    probe = request.query_params.get("probe", "1") != "0"
    fast = request.query_params.get("fast", "0") == "1"
    recs = await asyncio.to_thread(manager.scheduler.list_recordings, probe, fast)
    storage_info = await asyncio.to_thread(get_storage_overview, _sched.RECORDINGS_DIR, manager.settings_mgr)
    return JSONResponse({
        "success": True,
        "recordings": recs,
        "storage": storage_info,
        "recording_error": manager.scheduler.recording_error,
        "probing": any(bool(r.get("probing")) for r in recs),
    })


async def api_recording_file(request: Request) -> Response:
    """Lädt eine gespeicherte Aufnahme herunter oder streamt sie."""
    filename = str(request.path_params.get("filename", ""))
    path = _resolve_rec_path(request, filename)
    if path is None:
        return Response("Datei nicht gefunden", status_code=404)
    from pathlib import Path as _Path
    rec_p = _Path(path)
    media_type = "video/mp4" if rec_p.suffix.lower() == ".mp4" else "video/mp2t"
    return FileResponse(
        str(rec_p),
        media_type=media_type,
        filename=rec_p.name,
    )


async def api_recording_stream(request: Request) -> Response:
    """Streamt eine Aufnahme als HTML5-kompatibles Fragmented-MP4 (H.264+AAC)."""
    from pathlib import Path as _Path

    filename = str(request.path_params.get("filename", ""))
    raw_path = _resolve_rec_path(request, filename)
    if raw_path is None:
        return Response("Datei nicht gefunden", status_code=404)
    path = _Path(raw_path)

    if path.suffix.lower() == ".mp4":
        return FileResponse(str(path), media_type="video/mp4")

    ffmpeg_bin = find_ffmpeg()
    if not ffmpeg_bin:
        return FileResponse(str(path), media_type="video/mp2t")

    try:
        seek_sec = max(0.0, float(request.query_params.get("ss", "0") or 0.0))
    except ValueError:
        seek_sec = 0.0

    probe = await asyncio.to_thread(
        subprocess.run,
        [ffmpeg_bin, "-hide_banner", "-i", str(path)],
        stderr=subprocess.PIPE,
        text=True,
        timeout=5.0,
        check=False,
    )
    is_mpeg2 = "mpeg2video" in (probe.stderr or "").lower()

    vaapi_dev = await asyncio.to_thread(find_vaapi_device, ffmpeg_bin) if is_mpeg2 else None
    cmd = [
        ffmpeg_bin,
        "-hide_banner",
        "-loglevel", "error",
    ]
    if seek_sec > 0:
        cmd.extend(["-ss", f"{seek_sec:.2f}"])
    if is_mpeg2 and vaapi_dev:
        cmd.extend([
            "-threads", "2",
            "-vaapi_device", vaapi_dev,
            "-i", str(path),
            "-vf", "format=nv12,hwupload",
            "-c:v", "h264_vaapi",
            "-qp", "23",
        ])
    elif is_mpeg2:
        ff_threads = str(max(1, (os.cpu_count() or 2) - 1))
        cmd.extend([
            "-i", str(path),
            "-threads", ff_threads,
            "-c:v", "libx264", "-preset", "ultrafast", "-tune", "zerolatency", "-crf", "23",
        ])
    else:
        cmd.extend(["-i", str(path), "-c:v", "copy"])
    cmd.extend([
        "-c:a", "aac",
        "-b:a", "128k",
        "-f", "mp4",
        "-movflags", "frag_keyframe+empty_moov+default_base_moof",
        "pipe:1",
    ])

    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    proc = await asyncio.to_thread(
        subprocess.Popen,
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        creationflags=creationflags,
    )
    _lower_process_priority(proc, 5)

    async def stream_mp4() -> AsyncIterator[bytes]:
        stdout = proc.stdout
        try:
            while stdout is not None:
                try:
                    if await request.is_disconnected():
                        break
                except Exception:
                    pass
                chunk = await asyncio.to_thread(stdout.read, 32768)
                if not chunk:
                    break
                yield chunk
        finally:
            try:
                proc.terminate()
                proc.wait(timeout=1.0)
            except Exception:
                try:
                    proc.kill()
                    proc.wait(timeout=1.0)
                except Exception:
                    pass

    return StreamingResponse(
        stream_mp4(),
        media_type="video/mp4",
        headers={
            "Cache-Control": "no-cache",
            "Accept-Ranges": "none",
        },
    )


async def api_recordings_convert(request: Request) -> JSONResponse:
    """Wandelt eine .ts-Aufnahme in ein standardisiertes .mp4 um."""
    from pathlib import Path as _Path

    try:
        body = await request.json()
    except Exception:
        body = {}

    raw_path = _resolve_rec_path(request, str(body.get("filename", "")), body=body)
    if raw_path is None:
        return JSONResponse({"success": False, "message": "Datei nicht gefunden"}, status_code=404)
    path = _Path(raw_path)
    if path.suffix.lower() == ".mp4":
        return JSONResponse({"success": False, "message": "Datei liegt bereits im MP4-Format vor"}, status_code=400)

    ffmpeg_bin = find_ffmpeg()
    if not ffmpeg_bin:
        return JSONResponse({"success": False, "message": "FFmpeg nicht verfügbar"}, status_code=500)

    out_name = f"{path.stem}.mp4"
    out_path = path.parent / out_name

    def _convert() -> tuple[bool, str]:
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
        probe = subprocess.run(
            [ffmpeg_bin, "-hide_banner", "-i", str(path)],
            stderr=subprocess.PIPE,
            text=True,
            timeout=5.0,
            creationflags=creationflags,
            check=False,
        )
        is_mpeg2 = "mpeg2video" in (probe.stderr or "").lower()

        res = None
        if not is_mpeg2:
            cmd = [
                ffmpeg_bin,
                "-y",
                "-i", str(path),
                "-c:v", "copy",
                "-c:a", "aac",
                "-b:a", "128k",
                "-movflags", "+faststart",
                str(out_path),
            ]
            res = subprocess.run(cmd, stderr=subprocess.PIPE, text=True, creationflags=creationflags, check=False)

        if res is None or res.returncode != 0:
            vaapi_dev = find_vaapi_device(ffmpeg_bin)
            if vaapi_dev:
                cmd_reencode = [
                    ffmpeg_bin,
                    "-y",
                    "-vaapi_device", vaapi_dev,
                    "-i", str(path),
                    "-vf", "format=nv12,hwupload",
                    "-c:v", "h264_vaapi",
                    "-qp", "23",
                    "-c:a", "aac",
                    "-b:a", "128k",
                    "-movflags", "+faststart",
                    str(out_path),
                ]
            else:
                cmd_reencode = [
                    ffmpeg_bin,
                    "-y",
                    "-i", str(path),
                    "-c:v", "libx264",
                    "-preset", "fast",
                    "-crf", "22",
                    "-c:a", "aac",
                    "-b:a", "128k",
                    "-movflags", "+faststart",
                    str(out_path),
                ]
            res = subprocess.run(cmd_reencode, stderr=subprocess.PIPE, text=True, creationflags=creationflags, check=False)
        return (res.returncode == 0, out_name)

    ok, res_name = await asyncio.to_thread(_convert)
    if ok:
        return JSONResponse({
            "success": True,
            "message": f"Aufnahme erfolgreich als MP4 gespeichert: {res_name}",
            "filename": res_name,
        })
    return JSONResponse({"success": False, "message": "Konvertierung fehlgeschlagen"}, status_code=500)


async def api_recording_delete(request: Request) -> JSONResponse:
    """Löscht eine gespeicherte Aufnahme."""
    filename = str(request.path_params.get("filename", ""))
    loc = str(request.query_params.get("loc") or "").strip()
    folder = str(request.query_params.get("folder") or "").strip()
    ok, msg = await asyncio.to_thread(manager.scheduler.delete_recording, filename, loc, folder)
    if not ok:
        from pathlib import Path as _Path

        fallback = _Path(RECORDINGS_DIR) / os.path.basename(filename)
        if fallback.is_file():
            try:
                fallback.unlink()
                ok, msg = True, f"Aufnahme gelöscht: {fallback.name}"
            except OSError as exc:
                msg = f"Fehler beim Löschen: {exc}"
    return JSONResponse({"success": ok, "message": msg}, status_code=200 if ok else 404)


async def api_recording_thumb(request: Request) -> Response:
    """Liefert ein Vorschaubild (.jpg) zur Aufnahme oder erzeugt es bei Bedarf via FFmpeg."""
    from pathlib import Path as _Path

    filename = str(request.path_params.get("filename", ""))
    raw_path = _resolve_rec_path(request, filename)
    if raw_path is None:
        return Response("Aufnahme nicht gefunden", status_code=404)
    path = _Path(raw_path)
    thumb = path.with_suffix(".jpg")
    if not thumb.is_file():
        generated = await asyncio.to_thread(generate_thumbnail, path)
        if generated is None or not generated.is_file():
            return Response("Thumbnail nicht verfügbar", status_code=404)
        thumb = generated
    return FileResponse(str(thumb), media_type="image/jpeg", headers={"Cache-Control": "public, max-age=3600"})


async def api_recordings_trim(request: Request) -> JSONResponse:
    """Schneidet eine Aufnahme verlustfrei am Anfang/Ende per FFmpeg (-c copy)."""
    from pathlib import Path as _Path

    try:
        body = await request.json()
        filename = str(body.get("filename", "")).strip()
        start_sec = float(body.get("start_sec", 0.0))
        raw_end = body.get("end_sec")
        end_sec = float(raw_end) if raw_end not in (None, "", 0, "0") else None
        replace = bool(body.get("replace", False))
    except Exception as exc:
        return JSONResponse({"success": False, "message": f"Ungültige Parameter: {exc}"}, status_code=400)

    raw_path = _resolve_rec_path(request, filename, body=body)
    if raw_path is None:
        return JSONResponse({"success": False, "message": "Datei nicht gefunden"}, status_code=404)
    rec_path = _Path(raw_path)
    if manager.recording_active and manager.recording_path and manager.recording_path.resolve() == rec_path.resolve():
        return JSONResponse({"success": False, "message": "Aktive Aufnahme kann nicht geschnitten werden"}, status_code=409)

    ok, msg, out_path = await asyncio.to_thread(trim_recording, rec_path, start_sec, end_sec, replace)
    return JSONResponse(
        {"success": ok, "message": msg, "filename": out_path.name if out_path else ""},
        status_code=200 if ok else 400,
    )


async def api_recordings_export(request: Request) -> JSONResponse:
    """Exportiert eine Aufnahme (samt .nfo/.jpg) in das konfigurierte NAS-/SMB-/NFS-Verzeichnis."""
    from pathlib import Path as _Path

    try:
        body = await request.json()
        filename = str(body.get("filename", "")).strip()
        dest_dir = str(body.get("target_dir", "")).strip() or manager.settings_mgr.settings.nas_export_dir
    except Exception as exc:
        return JSONResponse({"success": False, "message": f"Ungültige Parameter: {exc}"}, status_code=400)

    raw_path = _resolve_rec_path(request, filename, body=body)
    if raw_path is None:
        return JSONResponse({"success": False, "message": "Datei nicht gefunden"}, status_code=404)
    rec_path = _Path(raw_path)
    ok, msg = await asyncio.to_thread(export_recording_to_nas, rec_path, dest_dir)
    return JSONResponse({"success": ok, "message": msg}, status_code=200 if ok else 400)


async def api_recordings_decrypt(request: Request) -> JSONResponse:
    """Entschlüsselt eine ausgewählte .ts-Datei (AES-128-ECB) im Aufnahme-Verzeichnis."""
    from pathlib import Path as _Path

    try:
        body = await request.json()
        input_file = body.get("filename") or body.get("path")
    except Exception:
        body = {}
        input_file = None

    if not input_file:
        return JSONResponse({"success": False, "message": "Keine Datei angegeben"}, status_code=400)

    raw_path = _resolve_rec_path(request, str(input_file), body=body)
    if raw_path is None:
        safe_name = os.path.basename(str(input_file))
        return JSONResponse({"success": False, "message": f"Datei nicht gefunden: {safe_name}"}, status_code=404)
    target_path = _Path(raw_path)
    if manager.recording_active and manager.recording_path and manager.recording_path.resolve() == target_path.resolve():
        return JSONResponse({"success": False, "message": "Aktive Aufnahme kann nicht entschlüsselt werden"}, status_code=409)

    t0 = time.perf_counter()
    try:
        out_path = await asyncio.to_thread(decrypt_ts_file, target_path)
        dt = time.perf_counter() - t0
        size_mb = out_path.stat().st_size / 1_048_576
        return JSONResponse({
            "success": True,
            "message": f"Erfolgreich entschlüsselt: {out_path.name} ({size_mb:.2f} MB in {dt:.2f}s = {size_mb / max(dt, 0.001):.1f} MB/s)",
            "path": str(out_path),
        })
    except Exception as e:
        return JSONResponse({"success": False, "message": f"Fehler bei Entschlüsselung: {e}"}, status_code=500)


async def api_timers_list(request: Request) -> JSONResponse:
    """Listet alle programmierten Timer auf."""
    timers = await asyncio.to_thread(manager.list_timers)
    return JSONResponse({"success": True, "timers": timers})


async def api_timers_create(request: Request) -> JSONResponse:
    """Erstellt einen neuen Aufnahme-Timer."""
    try:
        body = await request.json()
        prog_idx = int(str(body.get("prog_idx")), 0)
        title = str(body.get("title", "")).strip()
        start_time = float(body.get("start_time", 0))
        duration_minutes = int(body.get("duration_minutes", 60))
        repeat = str(body.get("repeat", "once")).strip().lower()
    except Exception as e:
        return JSONResponse({"success": False, "message": f"Ungültige Parameter: {e}"}, status_code=400)

    ok, msg, entry = await asyncio.to_thread(
        manager.add_timer,
        prog_idx=prog_idx,
        title=title,
        start_time=start_time,
        duration_minutes=duration_minutes,
        repeat=repeat,
    )
    alternatives: list[dict[str, object]] = []
    if not ok and "Zeitkonflikt" in msg:
        alternatives = await asyncio.to_thread(
            manager.scheduler.find_conflict_alternatives,
            prog_idx,
            title,
            duration_minutes,
            start_time,
        )
    return JSONResponse(
        {
            "success": ok,
            "message": msg,
            "timer": entry.to_dict() if entry else None,
            "conflict": bool(not ok and "Zeitkonflikt" in msg),
            "alternatives": alternatives,
        },
        status_code=409 if (not ok and "Zeitkonflikt" in msg) else 200,
    )


async def api_timers_delete(request: Request) -> JSONResponse:
    """Löscht einen Timer anhand seiner ID."""
    timer_id = request.path_params.get("timer_id", "")
    ok, msg = await asyncio.to_thread(manager.delete_timer, timer_id)
    return JSONResponse({"success": ok, "message": msg}, status_code=200 if ok else 404)


async def api_tuner_tune(request: Request) -> JSONResponse:
    """Stellt den Tuner auf einen Transponder ein."""
    try:
        body = await request.json()
        freq = int(body.get("freq", 11362))
        sr = int(body.get("sym", 22000))
        pol = str(body.get("pol", "H")).strip().upper()
        sat_lon = int(body.get("sat_lon", 192))
    except Exception as e:
        return JSONResponse({"success": False, "message": f"Ungültige Parameter: {e}"}, status_code=400)

    ok, msg = await asyncio.to_thread(manager.tune_transponder, freq, sr, pol, sat_lon)
    return JSONResponse({"success": ok, "message": msg})


async def api_tuner_scan_start(request: Request) -> JSONResponse:
    """Startet den DVB-S2 Sendersuchlauf."""
    try:
        body = await request.json()
        mode_val = int(body.get("scan_type", body.get("mode", SCAN_MANUAL)))
        filter_val = int(body.get("search_range", body.get("filter", 0)))
        network_scan = body.get("network_scan")
    except Exception:
        mode_val = SCAN_MANUAL
        filter_val = 0
        network_scan = None

    mode_map = {0: SCAN_MANUAL, 1: SCAN_AUTO, 2: SCAN_NETWORK}
    scan_mode = mode_map.get(mode_val, SCAN_MANUAL)
    is_net = bool(network_scan) if network_scan is not None else (scan_mode == SCAN_NETWORK)
    ok, msg = await asyncio.to_thread(
        manager.start_scan,
        scan_type=scan_mode,
        network_scan=is_net,
        search_range=filter_val,
    )
    return JSONResponse({"success": ok, "message": msg})


async def api_tuner_scan_stop(request: Request) -> JSONResponse:
    """Bricht den laufenden Sendersuchlauf ab."""
    ok, msg = await asyncio.to_thread(manager.stop_scan)
    return JSONResponse({"success": ok, "message": msg})


async def api_storage_status(request: Request) -> JSONResponse:
    """Liefert Speicherorte (Intern/USB), Ordner & angeschlossene USB-Sticks."""
    overview = await asyncio.to_thread(get_storage_overview, _sched.RECORDINGS_DIR, manager.settings_mgr)
    usb_ok, usb_devs, usb_err = await asyncio.to_thread(list_usb_storage_devices)
    return JSONResponse({
        "success": True,
        "storage": overview,
        "usb_supported": usb_ok,
        "usb_devices": usb_devs,
        "usb_error": usb_err,
    })


async def api_storage_target(request: Request) -> JSONResponse:
    """Schaltet den aktiven Aufnahme-Speicher zwischen Intern und USB-Stick um."""
    from pathlib import Path as _Path

    try:
        body = await request.json()
    except Exception:
        body = {}
    target = str(body.get("target") or "").strip().lower()
    custom_dir = str(body.get("recording_dir") or "").strip()

    if target == "internal":
        manager.settings_mgr.update({"recording_dir": ""})
        overview = await asyncio.to_thread(get_storage_overview, _sched.RECORDINGS_DIR, manager.settings_mgr)
        return JSONResponse({"success": True, "message": "Aufnahme-Ziel: Interner Speicher", "storage": overview})

    roots = get_storage_roots(_sched.RECORDINGS_DIR, manager.settings_mgr)
    dest = _Path(custom_dir) if custom_dir else roots.get("usb", DEFAULT_USB_MOUNT / "recordings")
    if not is_mount_ready(dest):
        return JSONResponse({"success": False, "message": f"USB-Speicher {dest} ist nicht eingehängt"}, status_code=400)
    try:
        dest.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return JSONResponse({"success": False, "message": f"Zielordner nicht beschreibbar: {exc}"}, status_code=400)

    manager.settings_mgr.update({"recording_dir": str(dest)})
    overview = await asyncio.to_thread(get_storage_overview, _sched.RECORDINGS_DIR, manager.settings_mgr)
    return JSONResponse({"success": True, "message": f"Aufnahme-Ziel: USB-Stick ({dest})", "storage": overview})


async def api_storage_usb_prepare(request: Request) -> JSONResponse:
    """Richtet einen USB-Stick (Einhängen, optional ext4 + fstab) als Aufnahme-Stick ein."""
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"success": False, "message": "Ungültiger JSON-Body"}, status_code=400)

    device = str(body.get("device") or "").strip()
    format_ext4 = bool(body.get("format_ext4", False))
    confirm_format = bool(body.get("confirm_format", False))
    label = str(body.get("label") or "WISI_REC").strip() or "WISI_REC"
    set_active = bool(body.get("set_active", True))
    persist_fstab = bool(body.get("persist_fstab", True))

    ok, msg, details = await asyncio.to_thread(
        prepare_usb_recording_drive,
        device,
        manager.settings_mgr,
        format_ext4=format_ext4,
        confirm_format=confirm_format,
        label=label,
        set_as_active=set_active,
        persist_fstab=persist_fstab,
    )
    overview = await asyncio.to_thread(get_storage_overview, _sched.RECORDINGS_DIR, manager.settings_mgr)
    usb_ok, usb_devs, usb_err = await asyncio.to_thread(list_usb_storage_devices)
    return JSONResponse(
        {
            "success": ok,
            "message": msg,
            "details": details,
            "storage": overview,
            "usb_supported": usb_ok,
            "usb_devices": usb_devs,
            "usb_error": usb_err,
        },
        status_code=200 if ok else 400,
    )


async def api_recordings_move(request: Request) -> JSONResponse:
    """Verschiebt eine Aufnahme (inkl. .nfo/.jpg) zwischen Intern, USB-Stick und Unterordnern."""
    from pathlib import Path as _Path

    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"success": False, "message": "Ungültiger JSON-Body"}, status_code=400)

    src_loc = str(body.get("src_location") or "").strip()
    src_folder = str(body.get("src_folder") or "").strip()
    ident = str(body.get("rel_path") or body.get("filename") or "").strip()
    dest_loc = str(body.get("dest_location") or "").strip().lower()
    dest_folder = str(body.get("dest_folder") or "").strip()

    raw_src = manager.scheduler.resolve_recording_path(ident, location=src_loc, folder=src_folder)
    if raw_src is None:
        raw_src = _resolve_rec_path(request, ident, body=body)
    if raw_src is None:
        return JSONResponse({"success": False, "message": "Quellaufnahme nicht gefunden"}, status_code=404)
    src_path = _Path(raw_src)

    if manager.recording_active and manager.recording_path and manager.recording_path.resolve() == src_path.resolve():
        return JSONResponse({"success": False, "message": "Aktive Aufnahme kann nicht verschoben werden"}, status_code=409)

    if dest_loc == "nas":
        nas_dir = manager.settings_mgr.settings.nas_export_dir
        ok, msg = await asyncio.to_thread(export_recording_to_nas, src_path, nas_dir)
        overview = await asyncio.to_thread(get_storage_overview, _sched.RECORDINGS_DIR, manager.settings_mgr)
        return JSONResponse({"success": ok, "message": msg, "storage": overview}, status_code=200 if ok else 400)

    roots = get_storage_roots(_sched.RECORDINGS_DIR, manager.settings_mgr)
    if not dest_loc:
        dest_loc = "usb" if roots.get("usb") and src_path.resolve().is_relative_to(roots["usb"].resolve()) else "internal"
    dest_root = roots.get(dest_loc)
    if dest_root is None:
        return JSONResponse({"success": False, "message": f"Speicherziel '{dest_loc}' ist nicht verfügbar"}, status_code=400)

    ok, msg, new_path = await asyncio.to_thread(move_recording_files, src_path, dest_root, dest_folder)
    overview = await asyncio.to_thread(get_storage_overview, _sched.RECORDINGS_DIR, manager.settings_mgr)
    return JSONResponse(
        {
            "success": ok,
            "message": msg,
            "new_path": str(new_path) if new_path else "",
            "storage": overview,
        },
        status_code=200 if ok else 400,
    )


async def api_recordings_folder_create(request: Request) -> JSONResponse:
    """Legt einen neuen Unterordner im aktiven oder gewählten Aufnahmespeicher an."""
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"success": False, "message": "Ungültiger JSON-Body"}, status_code=400)

    folder_name = str(body.get("folder") or "").strip()
    loc = str(body.get("location") or "active").strip().lower()
    roots = get_storage_roots(_sched.RECORDINGS_DIR, manager.settings_mgr)
    if loc in ("internal", "usb") and loc in roots:
        target_root = roots[loc]
    else:
        target_root = get_active_recordings_dir(_sched.RECORDINGS_DIR, manager.settings_mgr)

    ok, msg, clean = await asyncio.to_thread(create_recording_folder, target_root, folder_name)
    overview = await asyncio.to_thread(get_storage_overview, _sched.RECORDINGS_DIR, manager.settings_mgr)
    return JSONResponse(
        {"success": ok, "message": msg, "folder": clean, "storage": overview},
        status_code=200 if ok else 400,
    )
