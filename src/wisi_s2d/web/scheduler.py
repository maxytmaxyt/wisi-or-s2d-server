"""
scheduler.py – Aufnahme- und Timer-Verwaltung für den WISI Web-Server
====================================================================
Verwaltet programmierte TV-Aufnahmen, den Hintergrund-Scheduler-Thread
sowie das Schreiben und Löschen von .ts-Aufnahmedateien.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
import logging
import os
from pathlib import Path
import re
import threading
import time
from typing import TYPE_CHECKING, Any
import uuid

if TYPE_CHECKING:
    from .streamer import DongleManager

log = logging.getLogger("wisi.ui.scheduler")

import errno

RECORDINGS_DIR = Path("recordings")
TIMERS_FILE = RECORDINGS_DIR / "timers.json"


@dataclass
class TimerEntry:
    """Repräsentiert eine programmierte TV-Aufnahme."""
    id: str
    prog_idx: int
    channel_name: str
    title: str
    start_time: float      # Unix-Timestamp
    duration_minutes: int
    status: str            # "scheduled", "recording", "completed", "failed", "cancelled", "expired"
    filename: str = ""
    repeat: str = "once"   # "once" | "daily" | "weekly"

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "prog_idx": self.prog_idx,
            "channel_name": self.channel_name,
            "title": self.title,
            "start_time": self.start_time,
            "start_str": time.strftime("%Y-%m-%d %H:%M", time.localtime(self.start_time)),
            "duration_minutes": self.duration_minutes,
            "status": self.status,
            "filename": self.filename,
            "repeat": self.repeat,
        }


class RecordingScheduler:
    """Verwaltet manuelle und zeitgesteuerte Aufnahmen."""

    def __init__(self, manager: DongleManager) -> None:
        self.manager = manager
        self._rec_lock = threading.RLock()
        self.recording_active: bool = False
        self.recording_path: Path | None = None
        self.recording_file: Any = None
        self.recording_start_time: float = 0.0
        self.recording_bytes: int = 0
        self.recording_error: str = ""
        self._write_error_logged: bool = False
        self.timers: list[TimerEntry] = []
        self.timers_lock = threading.RLock()
        self.active_timer_id: str | None = None
        self._scheduler_stop = threading.Event()
        self._scheduler_thread: threading.Thread | None = None

        self._load_timers()
        self._start_scheduler()

    def get_active_recordings_dir(self) -> Path:
        from .storage import get_active_recordings_dir

        return get_active_recordings_dir(RECORDINGS_DIR, getattr(self.manager, "settings_mgr", None))

    def resolve_recording_path(self, filename: str, location: str = "", folder: str = "") -> Path | None:
        from .storage import resolve_recording_target

        return resolve_recording_target(
            RECORDINGS_DIR,
            getattr(self.manager, "settings_mgr", None),
            filename,
            location=location,
            folder=folder,
        )

    def _load_timers(self) -> None:
        RECORDINGS_DIR.mkdir(parents=True, exist_ok=True)
        if not TIMERS_FILE.is_file():
            return
        try:
            data = json.loads(TIMERS_FILE.read_text(encoding="utf-8"))
            changed = False
            now = time.time()
            with self.timers_lock:
                self.timers = []
                for item in data:
                    try:
                        status = item.get("status", "scheduled")
                        start_t = float(item["start_time"])
                        dur_m = int(item["duration_minutes"])
                        if status == "recording":
                            status = "completed" if now >= start_t + dur_m * 60 else "failed"
                            changed = True
                        rep = str(item.get("repeat", "once"))
                        if rep not in ("once", "daily", "weekly"):
                            rep = "once"
                        self.timers.append(TimerEntry(
                            id=str(item["id"]),
                            prog_idx=int(item["prog_idx"]),
                            channel_name=str(item.get("channel_name", "")),
                            title=str(item.get("title", "Aufnahme")),
                            start_time=start_t,
                            duration_minutes=dur_m,
                            status=status,
                            filename=str(item.get("filename", "")),
                            repeat=rep,
                        ))
                    except (KeyError, TypeError, ValueError) as item_err:
                        log.warning("Überspringe ungültigen Timer-Eintrag: %s", item_err)
                        changed = True
            if changed:
                self._save_timers()
            if getattr(self.manager, "power", None):
                with self.timers_lock:
                    timer_dicts = [t.to_dict() for t in self.timers]
                self.manager.power.sync_rtc_alarm(timers=timer_dicts)
            log.info("%d Timer aus %s geladen.", len(self.timers), TIMERS_FILE)
        except Exception as e:
            log.warning("Konnte Timer nicht laden: %s", e)

    def _save_timers(self) -> None:
        RECORDINGS_DIR.mkdir(parents=True, exist_ok=True)
        try:
            with self.timers_lock:
                data = [t.to_dict() for t in self.timers]
            TIMERS_FILE.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        except Exception as e:
            log.error("Konnte Timer nicht speichern: %s", e)

    def _start_scheduler(self) -> None:
        if self._scheduler_thread and self._scheduler_thread.is_alive():
            return
        self._scheduler_stop.clear()
        self._scheduler_thread = threading.Thread(target=self._scheduler_worker, daemon=True)
        self._scheduler_thread.start()

    def _scheduler_worker(self) -> None:
        while not self._scheduler_stop.is_set():
            if getattr(self.manager, "power", None):
                self.manager.power.check_wall_clock_resume()
            now = time.time()
            with self.timers_lock:
                if self.active_timer_id:
                    active = next((t for t in self.timers if t.id == self.active_timer_id), None)
                    if active:
                        end_t = active.start_time + (active.duration_minutes * 60)
                        if now >= end_t:
                            log.info("Geplanter Timer beendet: %s", active.title)
                            self.stop_recording(run_postprocess=False)
                            active.status = "completed"
                            self.active_timer_id = None
                            self._schedule_next_repeat_locked(active)
                            self._save_timers()
                            self._spawn_postprocess(
                                RECORDINGS_DIR / active.filename if active.filename else None,
                                title=active.title,
                                channel_name=active.channel_name,
                                start_time=active.start_time,
                            )
                    else:
                        self.active_timer_id = None

                if not self.active_timer_id:
                    for timer in self.timers:
                        if timer.status != "scheduled":
                            continue
                        end_t = timer.start_time + (timer.duration_minutes * 60)
                        if timer.start_time <= now < end_t:
                            log.info("Starte geplanten Timer: %s (%s)", timer.title, timer.channel_name)
                            if not timer.filename:
                                safe_title = "".join(c if c.isalnum() or c in " -_" else "_" for c in timer.title)
                                safe_ch = "".join(c if c.isalnum() or c in " -_" else "_" for c in timer.channel_name)
                                timestamp = time.strftime("%Y%m%d_%H%M%S", time.localtime(timer.start_time))
                                timer.filename = f"{safe_ch}_{safe_title}_{timestamp}.ts"

                            ok, msg = self.start_recording(timer.prog_idx, filename=timer.filename)
                            if ok:
                                timer.status = "recording"
                                self.active_timer_id = timer.id
                                if getattr(self.manager, "notifier", None):
                                    self.manager.notifier.notify("recording_started", "Timer gestartet", f"{timer.title} ({timer.channel_name})")
                            else:
                                timer.status = "failed"
                                log.error("Timer-Start fehlgeschlagen: %s", msg)
                                if getattr(self.manager, "notifier", None):
                                    self.manager.notifier.notify("recording_finished", "Timer fehlgeschlagen", f"{timer.title}: {msg}")
                            self._save_timers()
                            break
                        elif now >= end_t:
                            timer.status = "expired"
                            self._save_timers()

            self._scheduler_stop.wait(2.0)

    def write_chunk(self, chunk: bytes) -> None:
        """Wird aus dem Streamer-Worker aufgerufen, wenn Aufnahme aktiv ist."""
        with self._rec_lock:
            if self.recording_active and self.recording_file:
                try:
                    self.recording_file.write(chunk)
                    self.recording_bytes += len(chunk)
                except OSError as rec_err:
                    err_txt = "Datenträger voll (ENOSPC)" if rec_err.errno == errno.ENOSPC else str(rec_err)
                    self.recording_error = err_txt
                    if not self._write_error_logged:
                        self._write_error_logged = True
                        log.error("Aufnahmefehler: %s", err_txt)

    def start_recording(self, prog_idx: int | None = None, filename: str | None = None) -> tuple[bool, str]:
        with self._rec_lock:
            if self.recording_active:
                return False, "Es läuft bereits eine Aufnahme"
            need_switch = bool(
                prog_idx and (not self.manager.active_service or self.manager.active_service.prog_idx != prog_idx)
            )

        if need_switch and prog_idx:
            if not self.manager.start_stream(prog_idx):
                return False, "Konnte Stream für Aufnahme nicht starten (Dongle nicht erreichbar)"
            time.sleep(0.5)

        with self._rec_lock:
            if self.recording_active:
                return False, "Es läuft bereits eine Aufnahme"

            if not self.manager.active_service:
                return False, "Kein aktiver Kanal zum Aufnehmen"

            target_dir = self.get_active_recordings_dir()
            target_dir.mkdir(parents=True, exist_ok=True)
            if not filename:
                safe_name = "".join(c if c.isalnum() or c in " -_" else "_" for c in self.manager.active_service.name)
                timestamp = time.strftime("%Y%m%d_%H%M%S")
                safe_filename = f"{safe_name}_{timestamp}.ts"
            else:
                safe_filename = os.path.basename(filename)
                if not safe_filename:
                    return False, "Ungültiger Dateiname"

            rec_path = target_dir / safe_filename
            try:
                self.recording_file = open(rec_path, "wb")  # noqa: SIM115
                self.recording_path = rec_path
                self.recording_active = True
                self.recording_start_time = time.time()
                self.recording_bytes = 0
                self.recording_error = ""
                self._write_error_logged = False
                if getattr(self.manager, "power", None):
                    self.manager.power.acquire_sleep_inhibitor()
                log.info("Aufnahme gestartet: %s", rec_path)
                return True, f"Aufnahme gestartet: {safe_filename}"
            except OSError as e:
                return False, f"Konnte Datei nicht öffnen: {e}"

    def _spawn_postprocess(
        self,
        rec_path: Path | None,
        title: str = "",
        channel_name: str = "",
        start_time: float = 0.0,
    ) -> None:
        settings_mgr = getattr(self.manager, "settings_mgr", None)
        if rec_path is None or settings_mgr is None or not rec_path.is_file():
            return

        def _worker() -> None:
            from .postprocess import run_postprocessing

            try:
                run_postprocessing(
                    rec_path,
                    settings_mgr,
                    title=title,
                    channel_name=channel_name,
                    start_time=start_time,
                    active_path=self.recording_path,
                )
            except Exception as exc:
                log.debug("Post-Processing Fehler: %s", exc)
            finally:
                if (
                    settings_mgr.settings.power_sleep_after_timer
                    and not self.recording_active
                    and getattr(self.manager, "power", None)
                    and not self.manager.get_active_tuner_consumer()[0]
                ):
                    self.manager.power.trigger_suspend()

        threading.Thread(target=_worker, name="wisi-postprocess", daemon=True).start()

    def _schedule_next_repeat_locked(self, completed: TimerEntry) -> None:
        if completed.repeat not in ("daily", "weekly"):
            return
        delta = 86400 if completed.repeat == "daily" else 7 * 86400
        next_start = completed.start_time + delta
        next_end = next_start + completed.duration_minutes * 60
        for existing in self.timers:
            if existing.status not in ("scheduled", "recording"):
                continue
            ex_end = existing.start_time + existing.duration_minutes * 60
            if next_start < ex_end and next_end > existing.start_time:
                return
        self.timers.append(TimerEntry(
            id=str(uuid.uuid4())[:8],
            prog_idx=completed.prog_idx,
            channel_name=completed.channel_name,
            title=completed.title,
            start_time=next_start,
            duration_minutes=completed.duration_minutes,
            status="scheduled",
            repeat=completed.repeat,
        ))

    def stop_recording(self, run_postprocess: bool = True) -> tuple[bool, str]:
        with self._rec_lock:
            if not self.recording_active:
                return False, "Keine Aufnahme aktiv"

            self.recording_active = False
            path = self.recording_path
            self.recording_path = None
            if self.recording_file:
                try:
                    self.recording_file.flush()
                    os.fsync(self.recording_file.fileno())
                except Exception:
                    pass
                try:
                    self.recording_file.close()
                except Exception:
                    pass
                self.recording_file = None

            dur = time.time() - self.recording_start_time
            mb = self.recording_bytes / 1_048_576
            err_note = self.recording_error
            if getattr(self.manager, "power", None):
                self.manager.power.release_sleep_inhibitor()
                self.manager.power.sync_rtc_alarm()
            msg = f"Aufnahme beendet: {path.name if path else ''} ({mb:.1f} MB in {dur:.0f} s)"
            if err_note:
                msg += f" [Warnung: {err_note}]"
                log.warning(msg)
            else:
                log.info(msg)
            if getattr(self.manager, "notifier", None):
                self.manager.notifier.notify("recording_finished", "Aufnahme abgeschlossen", msg)
            if run_postprocess and path is not None:
                svc_name = self.manager.active_service.name if self.manager.active_service else ""
                self._spawn_postprocess(
                    path,
                    title=path.stem,
                    channel_name=svc_name,
                    start_time=self.recording_start_time,
                )
            return True, msg

    def _expected_minutes_for(self, filename: str) -> int:
        stem = Path(filename).stem.lower()
        for t in reversed(self.timers):
            if t.filename and t.filename == filename:
                return int(t.duration_minutes or 0)
            clean_title = "".join(c if c.isalnum() or c in " -_" else "_" for c in (t.title or "")).strip().lower()
            if clean_title and len(clean_title) >= 3 and clean_title in stem:
                return int(t.duration_minutes or 0)
        return 0

    def list_recordings(self, probe: bool = True, non_blocking: bool = False) -> list[dict[str, Any]]:
        from .storage import get_storage_roots, list_folders_in_root, probe_recording_metadata

        RECORDINGS_DIR.mkdir(parents=True, exist_ok=True)
        roots = get_storage_roots(RECORDINGS_DIR, getattr(self.manager, "settings_mgr", None))
        active_rec = self.recording_path.resolve() if (self.recording_active and self.recording_path) else None
        files: list[dict[str, Any]] = []

        for loc_key, root_dir in roots.items():
            if not root_dir.is_dir():
                continue
            scan_dirs: list[tuple[str, Path]] = [("", root_dir)]
            for sub in list_folders_in_root(root_dir):
                scan_dirs.append((sub, root_dir / sub))

            for folder, folder_path in scan_dirs:
                all_recs = list(folder_path.glob("*.ts")) + list(folder_path.glob("*.mp4"))
                for p in all_recs:
                    if p.name.startswith("_timeshift") or p.name.startswith(".moving_"):
                        continue
                    try:
                        stat = p.stat()
                    except OSError:
                        continue
                    rel_path = f"{folder}/{p.name}" if folder else p.name
                    expected_min = self._expected_minutes_for(p.name)
                    meta = probe_recording_metadata(
                        p, expected_minutes=expected_min, run_ffmpeg=probe, non_blocking=non_blocking
                    )
                    is_active = bool(active_rec is not None and p.resolve() == active_rec)
                    files.append({
                        "filename": p.name,
                        "rel_path": rel_path,
                        "folder": folder,
                        "location": loc_key,
                        "location_label": "USB-Stick" if loc_key == "usb" else "Intern",
                        "is_mp4": p.suffix.lower() == ".mp4",
                        "size_mb": round(stat.st_size / 1_048_576, 2),
                        "created": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(stat.st_mtime)),
                        "path": str(p.resolve()),
                        "has_nfo": p.with_suffix(".nfo").is_file(),
                        "has_thumb": p.with_suffix(".jpg").is_file(),
                        "recording_active": is_active,
                        **meta,
                    })

        files.sort(key=lambda x: str(x["created"]), reverse=True)
        return files

    def delete_recording(self, filename: str, location: str = "", folder: str = "") -> tuple[bool, str]:
        path = self.resolve_recording_path(filename, location=location, folder=folder)
        if path is None or not path.is_file():
            safe_name = os.path.basename(filename)
            return False, f"Datei nicht gefunden: {safe_name}"
        with self._rec_lock:
            if self.recording_active and self.recording_path and self.recording_path.resolve() == path.resolve():
                return False, "Aktive Aufnahme kann nicht gelöscht werden"
        try:
            path.unlink()
            for sidecar_ext in (".nfo", ".jpg"):
                sidecar = path.with_suffix(sidecar_ext)
                sidecar.unlink(missing_ok=True)
            log.info("Aufnahme gelöscht: %s", path.name)
            return True, f"Aufnahme gelöscht: {path.name}"
        except OSError as e:
            return False, f"Fehler beim Löschen: {e}"

    def add_timer(
        self,
        prog_idx: int,
        title: str = "",
        start_time: float = 0.0,
        duration_minutes: int = 60,
        repeat: str = "once",
    ) -> tuple[bool, str, TimerEntry | None]:
        if start_time <= 0:
            start_time = time.time()
        if duration_minutes <= 0:
            duration_minutes = 60
        rep = repeat if repeat in ("once", "daily", "weekly") else "once"

        ch_name = "Unbekannt"
        for ch in self.manager.channels:
            if ch.prog_idx == prog_idx:
                ch_name = ch.name
                break
        if ch_name == "Unbekannt":
            for svc in self.manager.services:
                if svc.prog_idx == prog_idx:
                    ch_name = svc.name
                    break

        if not title:
            title = f"{ch_name} Sendung"

        with self.timers_lock:
            new_end = start_time + duration_minutes * 60
            for existing in self.timers:
                if existing.status not in ("scheduled", "recording"):
                    continue
                ex_end = existing.start_time + existing.duration_minutes * 60
                if start_time < ex_end and new_end > existing.start_time:
                    conflict_msg = (
                        f"Zeitkonflikt mit Timer '{existing.title}' ({existing.channel_name}, "
                        f"{existing.to_dict()['start_str']}) – nur 1 Tuner verfügbar."
                    )
                    if getattr(self.manager, "notifier", None):
                        self.manager.notifier.notify("timer_conflict", "Timer-Konflikt", conflict_msg)
                    return False, conflict_msg, None

        timer_id = str(uuid.uuid4())[:8]
        entry = TimerEntry(
            id=timer_id,
            prog_idx=prog_idx,
            channel_name=ch_name,
            title=title,
            start_time=start_time,
            duration_minutes=duration_minutes,
            status="scheduled",
            repeat=rep,
        )
        with self.timers_lock:
            self.timers.append(entry)
            self._save_timers()
        if getattr(self.manager, "power", None):
            self.manager.power.sync_rtc_alarm()

        log.info("Timer hinzugefügt: %s (%s, Start: %s, %d Min)", title, ch_name, entry.to_dict()["start_str"], duration_minutes)
        return True, f"Timer '{title}' auf {ch_name} erfolgreich programmiert.", entry

    def delete_timer(self, timer_id: str) -> tuple[bool, str]:
        with self.timers_lock:
            target = next((t for t in self.timers if t.id == timer_id), None)
            if not target:
                return False, f"Timer mit ID {timer_id} nicht gefunden"

            if self.active_timer_id == timer_id:
                self.stop_recording()
                self.active_timer_id = None

            self.timers.remove(target)
            self._save_timers()
        if getattr(self.manager, "power", None):
            self.manager.power.sync_rtc_alarm()
        return True, f"Timer '{target.title}' gelöscht."

    def list_timers(self) -> list[dict[str, Any]]:
        with self.timers_lock:
            res = [t.to_dict() for t in self.timers]
        res.sort(key=lambda x: x["start_time"])
        return res

    def find_conflict_alternatives(
        self,
        prog_idx: int,
        title: str,
        duration_minutes: int,
        min_start_ts: float | None = None,
        limit: int = 3,
    ) -> list[dict[str, Any]]:
        """Sucht konfliktfreie Ausweichtermine (z. B. Nachtwiederholungen) im EPG."""
        from .channels_mgr import _parse_event_window

        clean_title = re.sub(r"[^a-z0-9äöüß]+", " ", title.lower()).strip()
        if len(clean_title) < 3:
            return []
        earliest = max(time.time(), float(min_start_ts or time.time()))
        svc_by_sid = {s.service_id: s for s in self.manager.services}
        pref_svc = next((s for s in self.manager.services if s.prog_idx == prog_idx), None)
        pref_base = re.sub(r"(\+1|hd|sd|austria|ch)$", "", (pref_svc.name.lower() if pref_svc else "")).strip()

        candidates: list[tuple[int, float, dict[str, Any]]] = []
        with self.timers_lock:
            busy_windows = [
                (t.start_time, t.start_time + t.duration_minutes * 60)
                for t in self.timers
                if t.status in ("scheduled", "recording")
            ]

        for sid, events in list(self.manager.epg_data.items()):
            svc = svc_by_sid.get(sid)
            if svc is None:
                continue
            for ev in events:
                ev_title = str(ev.get("title", "")).strip()
                norm_ev = re.sub(r"[^a-z0-9äöüß]+", " ", ev_title.lower()).strip()
                if not norm_ev or (clean_title not in norm_ev and norm_ev not in clean_title):
                    continue
                win = _parse_event_window(ev)
                if win is None:
                    continue
                ev_start, ev_end = win
                if ev_start < earliest:
                    continue
                ev_dur_min = max(duration_minutes, max(5, int((ev_end - ev_start) // 60)))
                cand_end = ev_start + ev_dur_min * 60
                if any(ev_start < b_end and cand_end > b_start for b_start, b_end in busy_windows):
                    continue
                same_ch = 0 if svc.prog_idx == prog_idx else (1 if pref_base and pref_base in svc.name.lower() else 2)
                candidates.append((
                    same_ch,
                    ev_start,
                    {
                        "prog_idx": svc.prog_idx,
                        "channel_name": svc.name,
                        "title": ev_title,
                        "start_time": ev_start,
                        "start_str": time.strftime("%Y-%m-%d %H:%M", time.localtime(ev_start)),
                        "duration_minutes": ev_dur_min,
                    },
                ))

        candidates.sort(key=lambda item: (item[0], item[1]))
        return [item[2] for item in candidates[:max(1, limit)]]
