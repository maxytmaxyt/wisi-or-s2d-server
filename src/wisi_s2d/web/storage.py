"""
storage.py – Aufnahme-Speicherorte, USB-Stick-Vorbereitung, Verschieben & Vollständigkeitsprüfung
====================================================================================================
Verwaltet:
- Dynamische Aufnahmeziele (Intern `recordings/` vs. USB-Stick `/mnt/wisi-usb/recordings`)
- Sichere Mountpoint-Erkennung (damit bei abgezogenem USB-Stick nicht die System-eMMC vollgeschrieben wird)
- Unterordner-Verwaltung (1 Ebene: z. B. Filme, Serien, Dokus) & atomares Verschieben inkl. .nfo/.jpg
- USB-Laufwerks-Erkennung via `lsblk -J`, sichere Einrichtung (`ext4` + `/etc/fstab` mit `nofail`)
- FFmpeg/TS-Sync-Vollständigkeits- und Laufzeitprüfung für gespeicherte Aufnahmen
"""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path
import re
import shutil
import subprocess
import threading
from typing import Any, Callable

from .transcoder import find_ffmpeg

log = logging.getLogger("wisi_s2d.web.storage")

DEFAULT_USB_MOUNT = Path("/mnt/wisi-usb")
ALLOWED_MEDIA_EXTS = {".ts", ".mp4"}
PRESET_FOLDERS = ("Filme", "Serien", "Dokus")

_PROTECTED_MOUNTS = {"/", "/boot", "/boot/efi", "/var", "/home", "/usr", "/etc", "[SWAP]"}
_FOLDER_SAFE_RE = re.compile(r"[^A-Za-z0-9ÄÖÜäöüß _-]+")
_DUR_RE = re.compile(r"Duration:\s*(\d+):(\d{2}):(\d{2}(?:\.\d+)?)")
_BITRATE_RE = re.compile(r"bitrate:\s*(\d+)\s*kb/s")
_VIDEO_RE = re.compile(r"Video:\s*([a-zA-Z0-9_]+)(?:[^\n]*?,\s*(\d{3,4}x\d{3,4}))?")
_AUDIO_RE = re.compile(r"Audio:\s*([a-zA-Z0-9_]+)")

_PROBE_LOCK = threading.Lock()
_PROBE_CACHE: dict[tuple[str, int, int], dict[str, Any]] = {}
_PROBE_INFLIGHT: set[tuple[str, int, int]] = set()


def sanitize_folder_name(raw: str) -> str:
    """Bereinigt einen einzelnen Unterordner-Namen (keine Pfade/Traversal)."""
    cleaned = str(raw or "").strip().strip("/\\")
    if not cleaned or cleaned in (".", "..") or cleaned.startswith("."):
        return ""
    if "/" in cleaned or "\\" in cleaned or ".." in cleaned:
        return ""
    cleaned = _FOLDER_SAFE_RE.sub("_", cleaned).strip(" .")
    return cleaned[:48]


def split_rel_path(raw: str) -> tuple[str, str]:
    """Zerlegt ``rel_path`` (``Ordner/datei.ts`` oder ``datei.ts``) sicher in (folder, filename)."""
    text = str(raw or "").replace("\\", "/").strip().strip("/")
    if not text:
        return "", ""
    parts = [p for p in text.split("/") if p]
    if any(p in (".", "..") or p.startswith(".") for p in parts):
        return "", ""
    if len(parts) == 1:
        return "", os.path.basename(parts[0])
    if len(parts) == 2:
        folder = sanitize_folder_name(parts[0])
        fname = os.path.basename(parts[1])
        return folder, fname
    return "", os.path.basename(parts[-1])


def is_mount_ready(target_dir: Path) -> bool:
    """Prüft, ob ein konfigurierter Pfad nutzbar ist (ohne Rootfs unter /mnt/... vollzuschreiben)."""
    try:
        resolved_parts = target_dir.parts
    except Exception:
        return False

    if os.name != "nt" and len(resolved_parts) >= 3 and resolved_parts[0] == "/" and resolved_parts[1] in ("mnt", "media"):
        depth = 3 if resolved_parts[1] == "mnt" else min(4, len(resolved_parts))
        mount_cand = Path(*resolved_parts[:depth])
        return os.path.ismount(str(mount_cand))
    return target_dir.is_dir() or target_dir.parent.is_dir()


def _dir_writable(path: Path) -> bool:
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / ".wisi_write_probe"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
        return True
    except OSError:
        return False


def get_active_recordings_dir(internal_dir: Path, settings_mgr: Any = None) -> Path:
    """Liefert den aktiven Speicherordner (USB-Stick falls konfiguriert & eingehängt, sonst intern)."""
    if settings_mgr is None:
        return internal_dir
    raw = str(getattr(getattr(settings_mgr, "settings", None), "recording_dir", "") or "").strip()
    if not raw:
        return internal_dir
    cand = Path(raw)
    try:
        if cand.resolve() == internal_dir.resolve():
            return internal_dir
    except OSError:
        pass
    if is_mount_ready(cand) and _dir_writable(cand):
        return cand
    log.warning("Konfigurierter Aufnahme-Speicher %s nicht verfügbar – falle auf intern zurück.", cand)
    return internal_dir


def get_storage_roots(internal_dir: Path, settings_mgr: Any = None) -> dict[str, Path]:
    """Gibt alle bekannten Speicherwurzeln (``internal`` und optional ``usb``) zurück."""
    roots: dict[str, Path] = {"internal": internal_dir}
    raw = str(getattr(getattr(settings_mgr, "settings", None), "recording_dir", "") or "").strip() if settings_mgr else ""
    usb_cand: Path | None = Path(raw) if raw else None
    if usb_cand is None:
        default_rec = DEFAULT_USB_MOUNT / "recordings"
        if is_mount_ready(default_rec) and default_rec.is_dir():
            usb_cand = default_rec
    if usb_cand is not None:
        try:
            same = usb_cand.resolve() == internal_dir.resolve()
        except OSError:
            same = False
        if not same and is_mount_ready(usb_cand) and (usb_cand.is_dir() or usb_cand.parent.is_dir()):
            roots["usb"] = usb_cand
    return roots


def list_folders_in_root(root_dir: Path) -> list[str]:
    """Listet 1-Ebenen-Unterordner im Aufnahmeverzeichnis (ohne System-/Cache-Ordner)."""
    if not root_dir.is_dir():
        return []
    skip = {"certs", "__pycache__", "lost+found"}
    folders: list[str] = []
    try:
        for entry in sorted(root_dir.iterdir(), key=lambda p: p.name.lower()):
            if entry.is_dir() and not entry.name.startswith(".") and entry.name not in skip:
                clean = sanitize_folder_name(entry.name)
                if clean:
                    folders.append(clean)
    except OSError:
        pass
    return folders


def create_recording_folder(root_dir: Path, folder_name: str) -> tuple[bool, str, str]:
    """Erstellt einen Unterordner im angegebenen Aufnahme-Speicher."""
    clean = sanitize_folder_name(folder_name)
    if not clean:
        return False, "Ungültiger Ordnername (max. 48 Zeichen, keine Sonderpfade)", ""
    target = root_dir / clean
    try:
        target.mkdir(parents=True, exist_ok=True)
        return True, f"Ordner bereit: {clean}", clean
    except OSError as exc:
        return False, f"Ordner konnte nicht erstellt werden: {exc}", ""


def resolve_recording_target(
    internal_dir: Path,
    settings_mgr: Any,
    identifier: str,
    location: str = "",
    folder: str = "",
) -> Path | None:
    """Löst ``identifier`` (Dateiname oder ``Ordner/Datei.ts``) sicher über Intern & USB auf."""
    parsed_folder, basename = split_rel_path(identifier)
    if not basename:
        return None
    eff_folder = sanitize_folder_name(folder) if folder else parsed_folder

    roots = get_storage_roots(internal_dir, settings_mgr)
    if location in ("internal", "usb"):
        root = roots.get(location)
        if root is None:
            return None
        search_roots = [root]
    else:
        search_roots = [roots[k] for k in ("usb", "internal") if k in roots]

    for root in search_roots:
        root_resolved = root.resolve()
        candidates: list[Path] = []
        if eff_folder:
            candidates.append(root / eff_folder / basename)
        else:
            candidates.append(root / basename)
            for sub in list_folders_in_root(root):
                candidates.append(root / sub / basename)
        for cand in candidates:
            try:
                resolved = cand.resolve()
                if resolved.is_relative_to(root_resolved) and cand.is_file():
                    return cand
            except OSError:
                continue
    return None


def _check_ts_sync(path: Path) -> tuple[bool, bool]:
    """Prüft Anfang & Ende einer .ts-Datei auf gültigen MPEG-TS 0x47 (188-Byte) Sync."""
    try:
        size = path.stat().st_size
        if size < 376:
            return False, False
        with open(path, "rb") as fh:
            head = fh.read(min(2048, size))
            head_ok = any(
                head[i] == 0x47 and head[i + 188] == 0x47
                for i in range(max(0, len(head) - 189))
            )
            tail_offset = max(0, size - min(2048, size))
            fh.seek(tail_offset)
            tail = fh.read(2048)
            tail_ok = any(
                tail[i] == 0x47 and tail[i + 188] == 0x47
                for i in range(max(0, len(tail) - 189))
            )
            return head_ok, tail_ok
    except OSError:
        return False, False


def _format_hms(total_sec: float) -> str:
    sec = max(0, int(round(total_sec)))
    h = sec // 3600
    m = (sec % 3600) // 60
    s = sec % 60
    return f"{h:02d}:{m:02d}:{s:02d}"


def _spawn_bg_probe(path: Path, key: tuple[str, int, int]) -> None:
    with _PROBE_LOCK:
        if key in _PROBE_INFLIGHT:
            return
        _PROBE_INFLIGHT.add(key)

    def _run() -> None:
        try:
            probe_recording_metadata(path, expected_minutes=0, run_ffmpeg=True, non_blocking=False)
        finally:
            with _PROBE_LOCK:
                _PROBE_INFLIGHT.discard(key)

    threading.Thread(target=_run, daemon=True, name="wisi-rec-probe").start()


def probe_recording_metadata(
    path: Path,
    expected_minutes: int = 0,
    run_ffmpeg: bool = True,
    non_blocking: bool = False,
) -> dict[str, Any]:
    """Prüft Laufzeit, Codecs, Auflösung & TS-Sync-Vollständigkeit (mit Cache)."""
    try:
        st = path.stat()
    except OSError:
        return {
            "duration_sec": 0.0,
            "duration_str": "",
            "video_codec": "",
            "audio_codec": "",
            "resolution": "",
            "bitrate_kbps": 0,
            "ts_sync_ok": False,
            "completeness": "incomplete",
            "completeness_label": "Datei nicht lesbar",
        }

    key = (str(path.resolve()), st.st_size, st.st_mtime_ns)
    with _PROBE_LOCK:
        cached = _PROBE_CACHE.get(key)
    if cached is not None:
        return _apply_expected_minutes(dict(cached), st.st_size, expected_minutes)

    is_ts = path.suffix.lower() == ".ts"
    head_ok, tail_ok = _check_ts_sync(path) if is_ts else (True, True)

    duration_sec = 0.0
    video_codec = ""
    audio_codec = ""
    resolution = ""
    bitrate_kbps = 0
    probing_async = False

    if non_blocking and run_ffmpeg and st.st_size >= 4096 and find_ffmpeg():
        _spawn_bg_probe(path, key)
        probing_async = True
        ffmpeg_bin = None
    else:
        ffmpeg_bin = find_ffmpeg() if (run_ffmpeg and st.st_size >= 4096) else None
    if ffmpeg_bin:
        try:
            proc = subprocess.run(
                [ffmpeg_bin, "-hide_banner", "-i", str(path)],
                stderr=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                text=True,
                errors="replace",
                timeout=3.5,
                check=False,
            )
            stderr = proc.stderr or ""
            dm = _DUR_RE.search(stderr)
            if dm:
                duration_sec = int(dm.group(1)) * 3600 + int(dm.group(2)) * 60 + float(dm.group(3))
            bm = _BITRATE_RE.search(stderr)
            if bm:
                bitrate_kbps = int(bm.group(1))
            vm = _VIDEO_RE.search(stderr)
            if vm:
                video_codec = vm.group(1).lower()
                resolution = vm.group(2) or ""
            am = _AUDIO_RE.search(stderr)
            if am:
                audio_codec = am.group(1).lower()
        except Exception:
            pass

    base: dict[str, Any] = {
        "duration_sec": round(duration_sec, 1),
        "duration_str": _format_hms(duration_sec) if duration_sec > 0 else "",
        "video_codec": video_codec,
        "audio_codec": audio_codec,
        "resolution": resolution,
        "bitrate_kbps": bitrate_kbps,
        "ts_sync_ok": head_ok and tail_ok,
        "ts_head_ok": head_ok,
        "ts_tail_ok": tail_ok,
        "probing": probing_async,
    }
    if run_ffmpeg and not probing_async:
        with _PROBE_LOCK:
            if len(_PROBE_CACHE) > 512:
                _PROBE_CACHE.clear()
            _PROBE_CACHE[key] = dict(base)

    return _apply_expected_minutes(base, st.st_size, expected_minutes)


def _apply_expected_minutes(meta: dict[str, Any], size_bytes: int, expected_minutes: int) -> dict[str, Any]:
    dur = float(meta.get("duration_sec") or 0.0)
    dur_str = str(meta.get("duration_str") or "")
    head_ok = bool(meta.get("ts_head_ok", True))

    if size_bytes < 4096:
        meta["completeness"] = "incomplete"
        meta["completeness_label"] = "Unvollständig (< 4 KB)"
    elif not head_ok:
        meta["completeness"] = "warning"
        meta["completeness_label"] = "TS-Sync fehlt"
    elif expected_minutes > 0 and dur > 0:
        expected_sec = expected_minutes * 60
        if dur >= expected_sec * 0.90:
            meta["completeness"] = "complete"
            meta["completeness_label"] = f"Vollständig ({dur_str})"
        else:
            pct = int(round((dur / max(1.0, expected_sec)) * 100))
            meta["completeness"] = "partial"
            meta["completeness_label"] = f"Teilweise ({pct}% · {dur_str})"
    elif dur > 5.0:
        meta["completeness"] = "complete"
        meta["completeness_label"] = f"{dur_str} · OK"
    else:
        meta["completeness"] = "ok"
        meta["completeness_label"] = "TS-Sync OK" if head_ok else "Bereit"
    return meta


def _copy_atomic_file(src: Path, dst: Path) -> None:
    """Kopiert eine Datei über temporären Namen + fsync + os.replace atomar."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(f".moving_{dst.name}.tmp")
    try:
        src_size = src.stat().st_size
        with open(src, "rb") as fin, open(tmp, "wb") as fout:
            while True:
                buf = fin.read(1_048_576)
                if not buf:
                    break
                fout.write(buf)
            fout.flush()
            os.fsync(fout.fileno())
        if tmp.stat().st_size != src_size:
            raise OSError("Größenabweichung nach Kopie")
        try:
            shutil.copystat(src, tmp)
        except OSError:
            pass
        os.replace(tmp, dst)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise


def move_recording_files(
    src_path: Path,
    dest_root: Path,
    dest_folder: str = "",
) -> tuple[bool, str, Path | None]:
    """Verschiebt Aufnahme samt .nfo & .jpg Sidecars atomar in anderes Ziel/Unterordner."""
    if not src_path.is_file():
        return False, "Quelldatei nicht gefunden", None

    clean_folder = sanitize_folder_name(dest_folder) if dest_folder else ""
    target_dir = (dest_root / clean_folder) if clean_folder else dest_root
    target_dir.mkdir(parents=True, exist_ok=True)
    dst_path = target_dir / src_path.name

    try:
        if src_path.resolve() == dst_path.resolve():
            return False, "Aufnahme liegt bereits in diesem Zielordner", src_path
    except OSError:
        pass
    if dst_path.exists():
        return False, f"Zieldatei existiert bereits: {dst_path.name}", None

    try:
        same_fs = os.stat(src_path).st_dev == os.stat(target_dir).st_dev
    except OSError:
        same_fs = False

    if not same_fs:
        src_size = src_path.stat().st_size
        try:
            free_bytes = shutil.disk_usage(target_dir).free
            if free_bytes < src_size + 10_485_760:
                need_mb = round((src_size + 10_485_760) / 1_048_576, 1)
                free_mb = round(free_bytes / 1_048_576, 1)
                return False, f"Zu wenig Platz im Ziel ({free_mb} MB frei, {need_mb} MB benötigt)", None
        except OSError:
            pass

    try:
        if same_fs:
            os.replace(src_path, dst_path)
        else:
            _copy_atomic_file(src_path, dst_path)
            src_path.unlink()

        for ext in (".nfo", ".jpg"):
            sidecar_src = src_path.with_suffix(ext)
            if sidecar_src.is_file():
                sidecar_dst = dst_path.with_suffix(ext)
                if same_fs:
                    os.replace(sidecar_src, sidecar_dst)
                else:
                    _copy_atomic_file(sidecar_src, sidecar_dst)
                    sidecar_src.unlink()
    except OSError as exc:
        return False, f"Verschieben fehlgeschlagen: {exc}", None

    with _PROBE_LOCK:
        stale = [k for k in _PROBE_CACHE if k[0] == str(src_path.resolve())]
        for k in stale:
            _PROBE_CACHE.pop(k, None)

    loc_label = f"{dest_root.name}/{clean_folder}" if clean_folder else str(dest_root)
    log.info("Aufnahme verschoben: %s -> %s", src_path.name, dst_path)
    return True, f"Verschoben nach {loc_label}: {dst_path.name}", dst_path


def _node_has_protected_mount(node: dict[str, Any]) -> bool:
    mp = str(node.get("mountpoint") or "").strip()
    if mp in _PROTECTED_MOUNTS or mp.startswith("/snap"):
        return True
    for child in node.get("children") or []:
        if _node_has_protected_mount(child):
            return True
    return False


def _disk_usage_safe(mountpoint: str, disk_usage_fn: Callable[[str], Any]) -> tuple[float, float]:
    if not mountpoint or mountpoint.startswith("["):
        return 0.0, 0.0
    try:
        u = disk_usage_fn(mountpoint)
        return round(u.free / 1_048_576, 1), round(u.total / 1_048_576, 1)
    except OSError:
        return 0.0, 0.0


def parse_lsblk_output(
    raw_json: str,
    disk_usage_fn: Callable[[str], Any] = shutil.disk_usage,
) -> list[dict[str, Any]]:
    """Parst `lsblk -J -b -p` JSON sicher und filtert System-/Boot-Laufwerke aus."""
    try:
        data = json.loads(raw_json or "{}")
    except json.JSONDecodeError:
        return []

    blockdevices = data.get("blockdevices") or []
    usb_disks: list[dict[str, Any]] = []

    for dev in blockdevices:
        dev_type = str(dev.get("type") or "").lower()
        if dev_type not in ("disk", "part"):
            continue
        if _node_has_protected_mount(dev):
            continue

        tran = str(dev.get("tran") or "").lower()
        rm = bool(dev.get("rm") in (True, 1, "1", "true"))
        hotplug = bool(dev.get("hotplug") in (True, 1, "1", "true"))
        children = list(dev.get("children") or [])
        mounted_wisi = any(str(c.get("mountpoint") or "").startswith("/mnt/wisi") for c in children)
        if str(dev.get("mountpoint") or "").startswith("/mnt/wisi"):
            mounted_wisi = True

        if tran != "usb" and not rm and not hotplug and not mounted_wisi:
            continue

        disk_path = str(dev.get("path") or f"/dev/{dev.get('name', '')}")
        size_bytes = int(dev.get("size") or 0)
        if size_bytes < 64_000_000:
            continue

        partitions: list[dict[str, Any]] = []
        raw_parts = children if children else ([dev] if dev.get("fstype") else [])
        for part in raw_parts:
            part_path = str(part.get("path") or f"/dev/{part.get('name', '')}")
            part_size = int(part.get("size") or 0)
            fstype = str(part.get("fstype") or "").lower()
            mp = str(part.get("mountpoint") or "").strip()
            free_mb, total_mb = _disk_usage_safe(mp, disk_usage_fn)
            partitions.append({
                "path": part_path,
                "name": str(part.get("name") or os.path.basename(part_path)),
                "size_bytes": part_size,
                "size_gb": round(part_size / 1_073_741_824, 2),
                "fstype": fstype,
                "label": str(part.get("label") or ""),
                "uuid": str(part.get("uuid") or ""),
                "mountpoint": mp,
                "is_mounted": bool(mp),
                "is_wisi_mount": mp == str(DEFAULT_USB_MOUNT),
                "ro": bool(part.get("ro") in (True, 1, "1", "true")),
                "free_mb": free_mb,
                "total_mb": total_mb,
                "fat32_warning": fstype in ("vfat", "msdos", "fat32"),
            })

        rec_target = partitions[0]["path"] if partitions else disk_path
        usb_disks.append({
            "path": disk_path,
            "name": str(dev.get("name") or os.path.basename(disk_path)),
            "model": f"{dev.get('vendor') or ''} {dev.get('model') or ''}".strip() or "USB-Speicher",
            "size_bytes": size_bytes,
            "size_gb": round(size_bytes / 1_073_741_824, 2),
            "tran": tran or ("usb" if rm or hotplug else ""),
            "partitions": partitions,
            "recommended_target": rec_target,
            "needs_partition": len(partitions) == 0,
        })

    return usb_disks


def list_usb_storage_devices(
    runner: Callable[..., Any] | None = None,
) -> tuple[bool, list[dict[str, Any]], str]:
    """Listet angeschlossene USB-Speichersticks (nur Linux lsblk)."""
    lsblk_bin = shutil.which("lsblk")
    if os.name == "nt" and runner is None:
        return False, [], "USB-Laufwerkserkennung steht nur unter Linux (Debian-Server) zur Verfügung."
    if not lsblk_bin and runner is None:
        return False, [], "lsblk nicht gefunden (util-linux erforderlich)."

    cmd = [
        lsblk_bin or "lsblk",
        "-J", "-b", "-p",
        "-o", "NAME,KNAME,PATH,TYPE,SIZE,FSTYPE,LABEL,UUID,MOUNTPOINT,TRAN,RM,HOTPLUG,MODEL,VENDOR,RO",
    ]
    run_fn = runner or subprocess.run
    try:
        proc = run_fn(cmd, capture_output=True, text=True, timeout=6.0, check=False)
        if getattr(proc, "returncode", 1) != 0:
            return False, [], f"lsblk Fehler: {getattr(proc, 'stderr', '') or 'unbekannt'}"
        devs = parse_lsblk_output(getattr(proc, "stdout", "") or "")
        return True, devs, ""
    except Exception as exc:
        return False, [], f"USB-Suche fehlgeschlagen: {exc}"


def update_fstab_content(fstab_text: str, uuid_val: str, dev_path: str, fstype: str, mount_point: Path) -> str:
    """Aktualisiert den persistenten `nofail` Mount-Eintrag für ``mount_point`` in /etc/fstab."""
    target = str(mount_point)
    marker = "# wisi-s2d-usb"
    kept: list[str] = []
    for line in fstab_text.splitlines():
        stripped = line.strip()
        if marker in line or (stripped and not stripped.startswith("#") and f" {target} " in f" {stripped} "):
            continue
        kept.append(line)

    spec = f"UUID={uuid_val}" if uuid_val else dev_path
    fs = fstype or "auto"
    opts = "defaults,nofail,x-systemd.device-timeout=5s"
    if fs in ("vfat", "exfat", "ntfs", "ntfs3"):
        opts += ",umask=000"
    kept.append(f"{spec}  {target}  {fs}  {opts}  0  2  {marker}")
    return "\n".join(kept).rstrip() + "\n"


def _find_usb_target(devices: list[dict[str, Any]], device_path: str) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    for disk in devices:
        for part in disk.get("partitions") or []:
            if part["path"] == device_path:
                return disk, part
        if disk["path"] == device_path:
            parts = disk.get("partitions") or []
            return disk, (parts[0] if len(parts) == 1 else None)
    return None, None


def prepare_usb_recording_drive(
    device_path: str,
    settings_mgr: Any,
    *,
    format_ext4: bool = False,
    confirm_format: bool = False,
    label: str = "WISI_REC",
    mount_point: Path = DEFAULT_USB_MOUNT,
    set_as_active: bool = True,
    persist_fstab: bool = True,
    runner: Callable[..., Any] | None = None,
    fstab_path: Path = Path("/etc/fstab"),
) -> tuple[bool, str, dict[str, Any]]:
    """Bereitet einen USB-Stick (optional mit ext4-Formatierung) als Aufnahme-Speicher vor."""
    clean_dev = str(device_path or "").strip()
    if not clean_dev.startswith("/dev/") or ".." in clean_dev or any(ch.isspace() for ch in clean_dev):
        return False, "Ungültiger Gerätepfad", {}

    ok_list, devices, list_err = list_usb_storage_devices(runner=runner)
    if not ok_list:
        return False, list_err or "USB-Geräte konnten nicht abgefragt werden", {}

    disk, part = _find_usb_target(devices, clean_dev)
    if disk is None:
        return False, f"Gerät {clean_dev} wurde nicht als sicheres USB-Laufwerk erkannt (Systemplatten sind geschützt).", {}

    if format_ext4 and not confirm_format:
        return False, "Formatierung erfordert explizite Bestätigung (Daten werden gelöscht).", {}

    run_fn = runner or subprocess.run
    clean_label = _FOLDER_SAFE_RE.sub("_", label).strip() or "WISI_REC"
    clean_label = clean_label[:16]

    target_part = part["path"] if part else disk["path"]
    target_fstype = str(part.get("fstype") or "") if part else ""

    if format_ext4:
        for p in (disk.get("partitions") or ([part] if part else [])):
            if p and p.get("mountpoint"):
                run_fn(["umount", p["path"]], capture_output=True, text=True, timeout=10.0, check=False)

        if part is None:
            parted_bin = shutil.which("parted") or "parted"
            p_res = run_fn(
                [parted_bin, "-s", disk["path"], "mklabel", "gpt", "mkpart", "primary", "ext4", "0%", "100%"],
                capture_output=True,
                text=True,
                timeout=15.0,
                check=False,
            )
            if getattr(p_res, "returncode", 1) != 0:
                return False, f"Partitionierung fehlgeschlagen: {getattr(p_res, 'stderr', '')}", {}
            run_fn(["udevadm", "settle"], capture_output=True, text=True, timeout=10.0, check=False)
            suffix = "p1" if any(disk["path"].endswith(str(d)) for d in range(10)) else "1"
            target_part = f"{disk['path']}{suffix}"

        mkfs_bin = shutil.which("mkfs.ext4") or "mkfs.ext4"
        fmt = run_fn(
            [mkfs_bin, "-F", "-L", clean_label, target_part],
            capture_output=True,
            text=True,
            timeout=90.0,
            check=False,
        )
        if getattr(fmt, "returncode", 1) != 0:
            return False, f"ext4-Formatierung fehlgeschlagen: {getattr(fmt, 'stderr', '')}", {}
        target_fstype = "ext4"
    elif part is None and not target_fstype:
        return False, "Stick hat keine Partition/Dateisystem – bitte zuerst als ext4 formatieren.", {}

    try:
        mount_point.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return False, f"Mountpoint {mount_point} konnte nicht angelegt werden: {exc}", {}

    cur_mp = str(part.get("mountpoint") or "") if (part and not format_ext4) else ""
    if cur_mp and cur_mp != str(mount_point):
        run_fn(["umount", target_part], capture_output=True, text=True, timeout=10.0, check=False)
        cur_mp = ""

    if not cur_mp:
        mnt = run_fn(["mount", target_part, str(mount_point)], capture_output=True, text=True, timeout=15.0, check=False)
        if getattr(mnt, "returncode", 1) != 0:
            return False, f"Einhängen fehlgeschlagen: {getattr(mnt, 'stderr', '') or getattr(mnt, 'stdout', '')}", {}

    rec_dir = mount_point / "recordings"
    if not _dir_writable(rec_dir):
        return False, f"Aufnahme-Verzeichnis {rec_dir} ist nicht beschreibbar (evtl. Read-Only).", {}

    uuid_val = str(part.get("uuid") or "") if (part and not format_ext4) else ""
    blkid_bin = shutil.which("blkid")
    if blkid_bin or runner is not None:
        blk = run_fn(
            [blkid_bin or "blkid", "-s", "UUID", "-o", "value", target_part],
            capture_output=True,
            text=True,
            timeout=5.0,
            check=False,
        )
        if getattr(blk, "returncode", 1) == 0 and (getattr(blk, "stdout", "") or "").strip():
            uuid_val = getattr(blk, "stdout", "").strip().splitlines()[0]

    if persist_fstab and fstab_path.parent.is_dir():
        try:
            old_txt = fstab_path.read_text(encoding="utf-8", errors="ignore") if fstab_path.is_file() else ""
            new_txt = update_fstab_content(old_txt, uuid_val, target_part, target_fstype, mount_point)
            fstab_path.write_text(new_txt, encoding="utf-8")
        except OSError as exc:
            log.warning("Konnte %s nicht aktualisieren: %s", fstab_path, exc)

    if set_as_active and settings_mgr is not None:
        settings_mgr.update({"recording_dir": str(rec_dir)})

    try:
        u = shutil.disk_usage(rec_dir)
        free_mb = round(u.free / 1_048_576, 1)
        total_mb = round(u.total / 1_048_576, 1)
    except OSError:
        free_mb, total_mb = 0.0, 0.0

    msg = f"USB-Stick bereit ({target_part} -> {rec_dir}, {free_mb:.0f} MB frei)."
    log.info(msg)
    return True, msg, {
        "device": target_part,
        "mountpoint": str(mount_point),
        "recording_dir": str(rec_dir),
        "fstype": target_fstype,
        "uuid": uuid_val,
        "free_mb": free_mb,
        "total_mb": total_mb,
    }


def _root_stats(root_dir: Path) -> dict[str, Any]:
    free_mb = 0.0
    total_mb = 0.0
    try:
        root_dir.mkdir(parents=True, exist_ok=True)
        u = shutil.disk_usage(root_dir)
        free_mb = round(u.free / 1_048_576, 1)
        total_mb = round(u.total / 1_048_576, 1)
    except OSError:
        pass
    return {
        "dir": str(root_dir),
        "free_mb": free_mb,
        "total_mb": total_mb,
        "folders": list_folders_in_root(root_dir),
    }


def get_storage_overview(internal_dir: Path, settings_mgr: Any) -> dict[str, Any]:
    """Liefert eine kompakte Übersicht über Intern, USB-Stick, NAS und Unterordner."""
    active_dir = get_active_recordings_dir(internal_dir, settings_mgr)
    roots = get_storage_roots(internal_dir, settings_mgr)
    usb_root = roots.get("usb")
    try:
        active_is_usb = usb_root is not None and active_dir.resolve() == usb_root.resolve()
    except OSError:
        active_is_usb = False

    internal_info = _root_stats(internal_dir)
    usb_info = _root_stats(usb_root) if usb_root is not None else None
    all_folders = sorted({*internal_info["folders"], *(usb_info["folders"] if usb_info else [])}, key=str.lower)
    nas_dir = str(getattr(getattr(settings_mgr, "settings", None), "nas_export_dir", "") or "").strip()

    return {
        "active_target": "usb" if active_is_usb else "internal",
        "active_dir": str(active_dir),
        "configured_recording_dir": str(getattr(getattr(settings_mgr, "settings", None), "recording_dir", "") or ""),
        "internal": internal_info,
        "usb": usb_info,
        "folders": all_folders,
        "preset_folders": list(PRESET_FOLDERS),
        "nas_dir": nas_dir,
    }

