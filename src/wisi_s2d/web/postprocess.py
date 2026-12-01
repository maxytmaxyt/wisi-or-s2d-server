"""
postprocess.py – Automatische Aufnahme-Nachbearbeitung & Quota-Verwaltung
=========================================================================
Erzeugt optionale Kodi/Jellyfin/Plex-kompatible .nfo-Metadatendateien,
Thumbnails (.jpg) und MP4-Remuxes nach Aufnahmeende und prüft auf Wunsch
die Mindest-Speicherreserve im Aufnahmeverzeichnis.
"""
from __future__ import annotations

import logging
from pathlib import Path
import shutil
import subprocess
import time
from typing import TYPE_CHECKING, Any
from xml.sax.saxutils import escape

from .transcoder import find_ffmpeg

if TYPE_CHECKING:
    from .settings_mgr import SettingsManager

log = logging.getLogger("wisi.postprocess")


def remux_ts_to_mp4(rec_path: Path) -> Path | None:
    """Remuxt eine fertige .ts-Aufnahme verlustfrei per FFmpeg in .mp4."""
    exe = find_ffmpeg()
    if not exe or not rec_path.is_file():
        return None
    out_path = rec_path.with_suffix(".mp4")
    try:
        res = subprocess.run(
            [exe, "-y", "-hide_banner", "-loglevel", "error", "-i", str(rec_path), "-c", "copy", "-movflags", "+faststart", str(out_path)],
            capture_output=True,
            timeout=120,
            check=False,
        )
        if res.returncode == 0 and out_path.is_file() and out_path.stat().st_size > 0:
            return out_path
    except Exception as exc:
        log.debug("Auto-MP4-Remux fehlgeschlagen (%s): %s", rec_path.name, exc)
    return None


def write_nfo_sidecar(
    rec_path: Path,
    title: str = "",
    channel_name: str = "",
    start_time: float = 0.0,
    plot: str = "",
) -> Path:
    """Schreibt eine Kodi-/Jellyfin-kompatible .nfo-XML neben die Aufnahme."""
    nfo_path = rec_path.with_suffix(".nfo")
    safe_title = escape(title or rec_path.stem)
    safe_ch = escape(channel_name or "WISI OR S2D")
    safe_plot = escape(plot or f"DVB-S2 Aufnahme ({channel_name or 'WISI OR S2D'})")
    aired = time.strftime("%Y-%m-%d", time.localtime(start_time or time.time()))
    xml_text = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        "<movie>\n"
        f"  <title>{safe_title}</title>\n"
        f"  <studio>{safe_ch}</studio>\n"
        f"  <aired>{aired}</aired>\n"
        f"  <plot>{safe_plot}</plot>\n"
        "</movie>\n"
    )
    nfo_path.write_text(xml_text, encoding="utf-8")
    return nfo_path


def generate_thumbnail(rec_path: Path) -> Path | None:
    """Erstellt per FFmpeg ein Vorschau-JPEG (<stem>.jpg) zur Aufnahme."""
    exe = find_ffmpeg()
    if not exe or not rec_path.is_file():
        return None
    thumb_path = rec_path.with_suffix(".jpg")
    try:
        res = subprocess.run(
            [exe, "-y", "-hide_banner", "-loglevel", "error", "-ss", "5", "-i", str(rec_path), "-vframes", "1", "-q:v", "3", str(thumb_path)],
            capture_output=True,
            timeout=25,
            check=False,
        )
        if res.returncode == 0 and thumb_path.is_file() and thumb_path.stat().st_size > 0:
            return thumb_path
    except Exception as exc:
        log.debug("Thumbnail-Erstellung fehlgeschlagen (%s): %s", rec_path.name, exc)
    return None


def enforce_disk_quota(
    recordings_dir: Path,
    min_free_gb: float,
    active_path: Path | None = None,
) -> list[str]:
    """Löscht älteste abgeschlossene Aufnahmen, falls der freie Speicher unter min_free_gb fällt."""
    if not recordings_dir.is_dir():
        return []
    min_bytes = int(max(0.3, min_free_gb) * (1024**3))
    deleted: list[str] = []
    if shutil.disk_usage(recordings_dir).free >= min_bytes:
        return []

    candidates = [
        p
        for p in list(recordings_dir.glob("*.ts")) + list(recordings_dir.glob("*.mp4"))
        if not p.name.startswith("_timeshift")
        and (active_path is None or p.resolve() != active_path.resolve())
    ]
    candidates.sort(key=lambda p: p.stat().st_mtime)
    for victim in candidates:
        if shutil.disk_usage(recordings_dir).free >= min_bytes:
            break
        try:
            victim.unlink()
            deleted.append(victim.name)
            for sidecar_ext in (".nfo", ".jpg"):
                sc = victim.with_suffix(sidecar_ext)
                if sc.is_file():
                    sc.unlink()
            log.info("Speicher-Quota: älteste Aufnahme gelöscht (%s)", victim.name)
        except OSError as exc:
            log.warning("Quota-Löschung fehlgeschlagen (%s): %s", victim.name, exc)
    return deleted


def export_recording_to_nas(rec_path: Path, nas_dir: str | Path) -> tuple[bool, str]:
    """Kopiert eine Aufnahme samt .nfo/.jpg atomar in ein Ziel-/NAS-Verzeichnis (SMB/NFS-Mount)."""
    clean_dir = str(nas_dir).strip()
    if not clean_dir:
        return False, "Kein NAS-Exportziel konfiguriert"
    if not rec_path.is_file():
        return False, f"Aufnahme nicht gefunden: {rec_path.name}"
    dest_root = Path(clean_dir)
    try:
        dest_root.mkdir(parents=True, exist_ok=True)
        copied: list[str] = []
        for candidate in (rec_path, rec_path.with_suffix(".nfo"), rec_path.with_suffix(".jpg")):
            if not candidate.is_file():
                continue
            target = dest_root / candidate.name
            tmp_target = dest_root / f".{candidate.name}.tmp"
            shutil.copy2(candidate, tmp_target)
            tmp_target.replace(target)
            copied.append(candidate.name)
        return True, f"Auf NAS exportiert ({', '.join(copied)}) → {dest_root}"
    except OSError as exc:
        return False, f"NAS-Export fehlgeschlagen: {exc}"


def trim_recording(
    rec_path: Path,
    start_sec: float = 0.0,
    end_sec: float | None = None,
    replace: bool = False,
) -> tuple[bool, str, Path | None]:
    """Schneidet eine Aufnahme verlustfrei per FFmpeg (-c copy) am Anfang/Ende zu."""
    if not rec_path.is_file():
        return False, f"Datei nicht gefunden: {rec_path.name}", None
    exe = find_ffmpeg()
    if not exe:
        return False, "FFmpeg nicht verfügbar", None
    start_val = max(0.0, float(start_sec))
    if end_sec is not None and float(end_sec) <= start_val:
        return False, "Endzeit muss größer als Startzeit sein", None

    suffix = rec_path.suffix or ".ts"
    tmp_out = rec_path.with_name(f"{rec_path.stem}_trim_tmp{suffix}")
    final_out = rec_path if replace else rec_path.with_name(f"{rec_path.stem}_cut{suffix}")

    cmd = [exe, "-y", "-hide_banner", "-loglevel", "error", "-ss", f"{start_val:.3f}"]
    if end_sec is not None:
        cmd.extend(["-to", f"{float(end_sec):.3f}"])
    cmd.extend(["-i", str(rec_path), "-c", "copy", str(tmp_out)])

    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=180, check=False)
        if res.returncode != 0 or not tmp_out.is_file() or tmp_out.stat().st_size == 0:
            if tmp_out.exists():
                tmp_out.unlink()
            err = (res.stderr or "").strip() or f"Exit-Code {res.returncode}"
            return False, f"Schnitt fehlgeschlagen: {err}", None
        tmp_out.replace(final_out)
        if final_out.with_suffix(".jpg").is_file() or rec_path.with_suffix(".jpg").is_file():
            generate_thumbnail(final_out)
        return True, f"Verlustfrei geschnitten: {final_out.name}", final_out
    except Exception as exc:
        if tmp_out.exists():
            try:
                tmp_out.unlink()
            except OSError:
                pass
        return False, f"Schnitt-Fehler: {exc}", None


def run_postprocessing(
    rec_path: Path,
    settings_mgr: SettingsManager,
    title: str = "",
    channel_name: str = "",
    start_time: float = 0.0,
    plot: str = "",
    active_path: Path | None = None,
) -> dict[str, Any]:
    """Führt konfigurierte Nachbearbeitungsschritte nach Aufnahmeende aus."""
    cfg = settings_mgr.settings
    result: dict[str, Any] = {
        "file": rec_path.name,
        "nfo": None,
        "thumbnail": None,
        "mp4": None,
        "nas_export": None,
        "quota_deleted": [],
    }
    if not rec_path.is_file() or rec_path.stat().st_size == 0:
        return result

    target_media = rec_path
    if cfg.auto_remux_mp4 and rec_path.suffix.lower() == ".ts":
        mp4_path = remux_ts_to_mp4(rec_path)
        if mp4_path is not None:
            target_media = mp4_path
            result["mp4"] = mp4_path.name

    if cfg.write_nfo:
        nfo = write_nfo_sidecar(target_media, title=title, channel_name=channel_name, start_time=start_time, plot=plot)
        result["nfo"] = nfo.name

    if cfg.write_thumbnail:
        thumb = generate_thumbnail(target_media)
        if thumb is not None:
            result["thumbnail"] = thumb.name

    if cfg.nas_auto_export and cfg.nas_export_dir:
        ok_nas, msg_nas = export_recording_to_nas(target_media, cfg.nas_export_dir)
        result["nas_export"] = msg_nas if ok_nas else None

    if cfg.quota_auto_cleanup:
        result["quota_deleted"] = enforce_disk_quota(rec_path.parent, cfg.min_free_gb, active_path=active_path)

    return result
