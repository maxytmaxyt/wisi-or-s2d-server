"""
hls.py – Native Apple HLS (.m3u8 + .ts / fMP4) Engine für Safari, iOS, iPadOS & AirPlay
=========================================================================================
Safari (insbesondere auf iPhone/iPad) unterstützt kein Live-MSE mit rohem MPEG-TS.
Dieses Modul erzeugt mit FFmpeg standardkonforme H.264/HEVC + AAC HLS-Segmente für
Live-Kanäle (`/api/hls/{prog_idx}/index.m3u8`) und `.ts`-Aufnahmen
(`/api/recordings/hls/{filename}/index.m3u8`), bevorzugt `/dev/shm` als RAM-Disk
gegen Flash-/eMMC-Verschleiß und bietet Timeshift-Puffer, fMP4 & Tonspurwahl.
"""
from __future__ import annotations

import hashlib
import logging
import os
from pathlib import Path
import queue
import re
import shutil
import subprocess
import tempfile
import threading
import time
from typing import TYPE_CHECKING

from ..core.ts_probe import probe_ts_codecs
from .transcoder import _lower_process_priority, find_ffmpeg, find_vaapi_device

if TYPE_CHECKING:
    from .streamer import DongleManager

log = logging.getLogger("wisi.hls")


def select_hls_root(subdir: str = "wisi_hls") -> tuple[Path, bool]:
    """Bevorzugt unter Linux /dev/shm (RAM-Disk) für Live-HLS gegen eMMC-Verschleiß."""
    if os.name != "nt":
        shm = Path("/dev/shm")
        if shm.is_dir() and os.access(shm, os.W_OK | os.X_OK):
            try:
                if shutil.disk_usage(shm).free >= 160 * 1024 * 1024:
                    return shm / subdir, True
            except OSError:
                pass
    return Path(tempfile.gettempdir()) / subdir, False


_HLS_ROOT, _HLS_USING_RAM = select_hls_root()


def _build_ffmpeg_live_hls_cmd(
    ffmpeg_bin: str,
    out_dir: Path,
    video_codec: str | None = None,
    is_radio: bool = False,
    segment_type: str = "ts",
    audio_idx: int = 0,
    list_size: int = 120,
) -> list[str]:
    fmt = "fmp4" if segment_type == "fmp4" else "ts"
    safe_audio = max(0, min(7, int(audio_idx)))
    cmd = [
        ffmpeg_bin,
        "-hide_banner",
        "-loglevel",
        "warning",
        "-fflags",
        "+genpts+discardcorrupt+nobuffer",
        "-probesize",
        "131072",
        "-analyzeduration",
        "400000",
        "-f",
        "mpegts",
        "-i",
        "pipe:0",
    ]
    if is_radio:
        cmd.extend(["-map", f"0:a:{safe_audio}?", "-vn", "-c:a", "aac", "-b:a", "128k", "-ac", "2"])
    elif video_codec == "h264" or (video_codec == "hevc" and fmt == "fmp4"):
        cmd.extend(["-map", "0:v:0?", "-map", f"0:a:{safe_audio}?", "-c:v", "copy"])
        if video_codec == "hevc":
            cmd.extend(["-tag:v", "hvc1"])
        cmd.extend(["-c:a", "aac", "-b:a", "128k", "-ac", "2"])
    else:
        vaapi_dev = find_vaapi_device(ffmpeg_bin)
        cmd.extend(["-map", "0:v:0?", "-map", f"0:a:{safe_audio}?"])
        if vaapi_dev:
            cmd.extend([
                "-vaapi_device",
                vaapi_dev,
                "-vf",
                "format=nv12,hwupload",
                "-c:v",
                "h264_vaapi",
                "-g",
                "50",
                "-qp",
                "23",
            ])
        else:
            cmd.extend([
                "-c:v",
                "libx264",
                "-preset",
                "ultrafast",
                "-tune",
                "zerolatency",
                "-profile:v",
                "main",
                "-level",
                "3.1",
                "-pix_fmt",
                "yuv420p",
                "-g",
                "50",
                "-keyint_min",
                "25",
                "-sc_threshold",
                "0",
                "-crf",
                "23",
            ])
        cmd.extend(["-c:a", "aac", "-b:a", "128k", "-ac", "2"])

    if fmt == "fmp4":
        cmd.extend([
            "-f",
            "hls",
            "-hls_time",
            "2",
            "-hls_list_size",
            str(max(6, list_size)),
            "-hls_segment_type",
            "fmp4",
            "-hls_fmp4_init_filename",
            "init.mp4",
            "-hls_flags",
            "delete_segments+append_list+omit_endlist+independent_segments",
            "-hls_segment_filename",
            str(out_dir / "seg_%05d.m4s"),
            str(out_dir / "index.m3u8"),
        ])
    else:
        cmd.extend([
            "-f",
            "hls",
            "-hls_time",
            "2",
            "-hls_list_size",
            str(max(6, list_size)),
            "-hls_flags",
            "delete_segments+append_list+omit_endlist+independent_segments",
            "-hls_segment_filename",
            str(out_dir / "seg_%05d.ts"),
            str(out_dir / "index.m3u8"),
        ])
    return cmd


def rewrite_playlist_tokens(m3u8_text: str, stream_token: str = "") -> str:
    """Fügt optional signierten Stream-Token (?st=...) für AirPlay-Client-Segmente an."""
    if not stream_token:
        return m3u8_text
    tok_q = f"st={stream_token}"
    m3u8_text = re.sub(
        r'URI="([^"]+)"',
        lambda m: f'URI="{m.group(1)}?{tok_q}"' if "?" not in m.group(1) else m.group(0),
        m3u8_text,
    )
    out_lines: list[str] = []
    for line in m3u8_text.splitlines():
        stripped = line.strip()
        if stripped and not stripped.startswith("#") and "?" not in stripped:
            out_lines.append(f"{stripped}?{tok_q}")
        else:
            out_lines.append(line)
    return "\n".join(out_lines) + ("\n" if m3u8_text.endswith("\n") else "")


class _LiveHlsSession:
    def __init__(
        self,
        manager: DongleManager,
        prog_idx: int,
        ffmpeg_bin: str,
        segment_type: str = "ts",
        audio_idx: int = 0,
        list_size: int = 120,
    ) -> None:
        self.manager = manager
        self.prog_idx = prog_idx
        self.ffmpeg_bin = ffmpeg_bin
        self.segment_type = "fmp4" if segment_type == "fmp4" else "ts"
        self.audio_idx = max(0, int(audio_idx))
        self.list_size = list_size
        self.out_dir = _HLS_ROOT / f"live_{prog_idx}_{os.getpid()}"
        self.playlist_path = self.out_dir / "index.m3u8"
        self.stop_event = threading.Event()
        self.last_access = time.monotonic()
        self.proc: subprocess.Popen[bytes] | None = None
        self.client_q: queue.Queue[bytes] | None = None
        self._initial_chunks: list[bytes] = []
        self._feeder_thread: threading.Thread | None = None

    def _probe_initial_codec(self, service_id: int) -> str | None:
        if self.client_q is None:
            return None
        probe_buf = bytearray()
        deadline = time.monotonic() + 2.5
        probe_deadline: float | None = None
        while len(probe_buf) < 196608 and not self.stop_event.is_set():
            now = time.monotonic()
            limit = probe_deadline if probe_deadline is not None else deadline
            if now >= limit:
                break
            try:
                chunk = self.client_q.get(timeout=0.08)
            except queue.Empty:
                continue
            if not chunk:
                break
            if probe_deadline is None:
                probe_deadline = time.monotonic() + 0.45
            self._initial_chunks.append(chunk)
            probe_buf.extend(chunk)
            info = probe_ts_codecs(bytes(probe_buf), service_id=service_id)
            if info is not None:
                self.manager.engine.codec_cache[self.prog_idx] = info
                return info.video_codec
        return None

    def start(self) -> bool:
        shutil.rmtree(self.out_dir, ignore_errors=True)
        self.out_dir.mkdir(parents=True, exist_ok=True)
        svc = self.manager.active_service
        cached = self.manager.engine.codec_cache.get(self.prog_idx)
        video_codec = cached.video_codec if cached else None
        is_radio = svc.is_radio if svc else False
        service_id = svc.service_id if svc else 0

        self.client_q = self.manager.subscribe_client()
        if video_codec is None and not is_radio:
            video_codec = self._probe_initial_codec(service_id)

        cmd = _build_ffmpeg_live_hls_cmd(
            self.ffmpeg_bin,
            self.out_dir,
            video_codec=video_codec,
            is_radio=is_radio,
            segment_type=self.segment_type,
            audio_idx=self.audio_idx,
            list_size=self.list_size,
        )
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
        try:
            self.proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=creationflags,
            )
            _lower_process_priority(self.proc, 5)
        except OSError as exc:
            log.warning("HLS FFmpeg Start fehlgeschlagen: %s", exc)
            self.stop()
            return False

        self._feeder_thread = threading.Thread(
            target=self._feed_loop, name=f"wisi-hls-{self.prog_idx}", daemon=True
        )
        self._feeder_thread.start()
        return True

    def _feed_loop(self) -> None:
        assert self.proc is not None and self.client_q is not None
        stdin = self.proc.stdin
        if stdin is None:
            return
        try:
            for pre in self._initial_chunks:
                if self.stop_event.is_set() or self.proc.poll() is not None:
                    break
                stdin.write(pre)
            self._initial_chunks.clear()
            stdin.flush()
            while not self.stop_event.is_set() and self.proc.poll() is None:
                try:
                    chunk = self.client_q.get(timeout=0.5)
                except queue.Empty:
                    continue
                if not chunk:
                    break
                stdin.write(chunk)
                stdin.flush()
        except OSError:
            pass
        finally:
            try:
                stdin.close()
            except OSError:
                pass

    def wait_ready(self, timeout: float = 8.0) -> bool:
        deadline = time.monotonic() + timeout
        ext = ".m4s" if self.segment_type == "fmp4" else ".ts"
        while time.monotonic() < deadline and not self.stop_event.is_set():
            if self.proc is not None and self.proc.poll() is not None:
                return False
            if self.playlist_path.is_file():
                try:
                    txt = self.playlist_path.read_text(encoding="utf-8", errors="ignore")
                    if ext in txt:
                        return True
                except OSError:
                    pass
            time.sleep(0.05)
        return self.playlist_path.is_file()

    def stop(self) -> None:
        self.stop_event.set()
        if self.client_q is not None:
            self.manager.unsubscribe_client(self.client_q)
            self.client_q = None
        if self.proc is not None:
            try:
                self.proc.terminate()
                self.proc.wait(timeout=1.5)
            except Exception:
                try:
                    self.proc.kill()
                except Exception:
                    pass
            self.proc = None
        if self._feeder_thread and threading.current_thread() is not self._feeder_thread:
            self._feeder_thread.join(timeout=1.0)
        shutil.rmtree(self.out_dir, ignore_errors=True)


class HlsManager:
    """Verwaltet Live-HLS- (RAM-Disk-bevorzugt) und Aufnahme-HLS-Sessions für Safari/iOS."""

    def __init__(self, manager: DongleManager, idle_timeout_sec: float = 25.0) -> None:
        self.manager = manager
        self.idle_timeout_sec = idle_timeout_sec
        self.using_ram = _HLS_USING_RAM
        self._lock = threading.Lock()
        self._live_session: _LiveHlsSession | None = None
        self._rec_procs: dict[str, tuple[Path, subprocess.Popen[bytes], float]] = {}
        self._reaper_stop = threading.Event()
        self._reaper = threading.Thread(target=self._reap_loop, name="wisi-hls-reaper", daemon=True)
        self._reaper.start()

    def _reap_loop(self) -> None:
        while not self._reaper_stop.wait(5.0):
            now = time.monotonic()
            with self._lock:
                if self._live_session and (now - self._live_session.last_access) > self.idle_timeout_sec:
                    sess = self._live_session
                    self._live_session = None
                else:
                    sess = None
                expired_recs = [
                    k for k, (_, _, ts) in self._rec_procs.items() if (now - ts) > 300.0
                ]
            if sess is not None:
                log.info("Beende inaktive Safari-HLS-Session (Kanal %s)", sess.prog_idx)
                sess.stop()
            for key in expired_recs:
                self._stop_rec_session(key)

    def _stop_rec_session(self, key: str) -> None:
        with self._lock:
            item = self._rec_procs.pop(key, None)
        if item is None:
            return
        out_dir, proc, _ = item
        try:
            proc.terminate()
            proc.wait(timeout=1.0)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
        shutil.rmtree(out_dir, ignore_errors=True)

    def get_live_playlist(
        self,
        prog_idx: int,
        segment_type: str = "ts",
        audio_idx: int = 0,
        stream_token: str = "",
    ) -> tuple[bool, str]:
        """Startet ggf. Live-Stream + FFmpeg-HLS-Segmenter und liefert den m3u8-Text."""
        ffmpeg_bin = find_ffmpeg()
        if not ffmpeg_bin:
            return False, "FFmpeg ist für Safari-HLS nicht installiert"

        if not (
            self.manager.active_service
            and self.manager.active_service.prog_idx == prog_idx
            and self.manager.stream_thread
            and self.manager.stream_thread.is_alive()
        ):
            if not self.manager.start_stream(prog_idx):
                return False, "Konnte Live-Stream nicht starten"

        fmt = "fmp4" if segment_type == "fmp4" else "ts"
        safe_audio = max(0, int(audio_idx))
        with self._lock:
            sess = self._live_session
            mismatch = (
                sess is not None
                and (
                    sess.prog_idx != prog_idx
                    or sess.segment_type != fmt
                    or sess.audio_idx != safe_audio
                )
            )
            old = sess if mismatch else None
            if old is not None:
                self._live_session = None
        if old is not None:
            old.stop()

        list_size = 150 if self.using_ram else 60
        with self._lock:
            if self._live_session is None or self._live_session.stop_event.is_set():
                new_sess = _LiveHlsSession(
                    self.manager,
                    prog_idx,
                    ffmpeg_bin,
                    segment_type=fmt,
                    audio_idx=safe_audio,
                    list_size=list_size,
                )
                if not new_sess.start():
                    return False, "HLS-Segmenter konnte nicht gestartet werden"
                self._live_session = new_sess
            active = self._live_session
            active.last_access = time.monotonic()

        if not active.wait_ready(timeout=8.0):
            return False, "HLS-Stream noch nicht bereit"
        try:
            txt = active.playlist_path.read_text(encoding="utf-8", errors="ignore")
            return True, rewrite_playlist_tokens(txt, stream_token=stream_token)
        except OSError as exc:
            return False, f"Playlist Lesefehler: {exc}"

    def get_live_segment(self, prog_idx: int, segment_name: str) -> Path | None:
        safe_seg = os.path.basename(segment_name)
        if not (safe_seg.endswith(".ts") or safe_seg.endswith(".m4s") or safe_seg == "init.mp4"):
            return None
        with self._lock:
            sess = self._live_session
            if sess is None or sess.prog_idx != prog_idx:
                return None
            sess.last_access = time.monotonic()
            seg_path = sess.out_dir / safe_seg
        return seg_path if seg_path.is_file() else None

    def get_recording_hls_playlist(self, rec_path: Path, stream_token: str = "") -> tuple[bool, str]:
        """Erzeugt on-the-fly HLS-Segmente für eine .ts-Aufnahme (Safari Seeking!)."""
        ffmpeg_bin = find_ffmpeg()
        if not ffmpeg_bin or not rec_path.is_file():
            return False, "FFmpeg oder Datei nicht verfügbar"

        key = hashlib.sha1(str(rec_path.resolve()).encode("utf-8")).hexdigest()[:12]
        out_dir = _HLS_ROOT / f"rec_{key}"
        m3u8 = out_dir / "index.m3u8"

        with self._lock:
            existing = self._rec_procs.get(key)
            if existing is not None:
                self._rec_procs[key] = (existing[0], existing[1], time.monotonic())
            else:
                shutil.rmtree(out_dir, ignore_errors=True)
                out_dir.mkdir(parents=True, exist_ok=True)
                probe = subprocess.run(
                    [ffmpeg_bin, "-hide_banner", "-i", str(rec_path)],
                    stderr=subprocess.PIPE,
                    text=True,
                    timeout=5.0,
                    check=False,
                )
                is_mpeg2 = "mpeg2video" in (probe.stderr or "").lower()
                cmd = [ffmpeg_bin, "-hide_banner", "-loglevel", "warning", "-i", str(rec_path)]
                if is_mpeg2:
                    vaapi_dev = find_vaapi_device(ffmpeg_bin)
                    if vaapi_dev:
                        cmd.extend(["-vaapi_device", vaapi_dev, "-vf", "format=nv12,hwupload", "-c:v", "h264_vaapi", "-g", "100", "-qp", "23"])
                    else:
                        cmd.extend(["-c:v", "libx264", "-preset", "ultrafast", "-profile:v", "main", "-pix_fmt", "yuv420p", "-g", "100", "-crf", "23"])
                else:
                    cmd.extend(["-c:v", "copy"])
                cmd.extend([
                    "-c:a",
                    "aac",
                    "-b:a",
                    "128k",
                    "-ac",
                    "2",
                    "-f",
                    "hls",
                    "-hls_time",
                    "4",
                    "-hls_list_size",
                    "0",
                    "-hls_playlist_type",
                    "event",
                    "-hls_segment_filename",
                    str(out_dir / "seg_%05d.ts"),
                    str(m3u8),
                ])
                creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
                proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=creationflags)
                _lower_process_priority(proc, 5)
                self._rec_procs[key] = (out_dir, proc, time.monotonic())

        deadline = time.monotonic() + 8.0
        while time.monotonic() < deadline:
            if m3u8.is_file():
                txt = m3u8.read_text(encoding="utf-8", errors="ignore")
                if ".ts" in txt:
                    return True, rewrite_playlist_tokens(txt, stream_token=stream_token)
            time.sleep(0.15)
        if m3u8.is_file():
            return True, rewrite_playlist_tokens(m3u8.read_text(encoding="utf-8", errors="ignore"), stream_token=stream_token)
        return False, "HLS noch nicht bereit"

    def get_recording_hls_segment(self, rec_path: Path, segment_name: str) -> Path | None:
        safe_seg = os.path.basename(segment_name)
        if not safe_seg.endswith(".ts"):
            return None
        key = hashlib.sha1(str(rec_path.resolve()).encode("utf-8")).hexdigest()[:12]
        out_dir = _HLS_ROOT / f"rec_{key}"
        seg_path = out_dir / safe_seg
        with self._lock:
            existing = self._rec_procs.get(key)
            if existing is not None:
                self._rec_procs[key] = (existing[0], existing[1], time.monotonic())
        return seg_path if seg_path.is_file() else None

    def stop_live(self) -> None:
        with self._lock:
            sess = self._live_session
            self._live_session = None
        if sess is not None:
            sess.stop()

    def stop_all(self) -> None:
        self._reaper_stop.set()
        self.stop_live()
        with self._lock:
            keys = list(self._rec_procs.keys())
        for k in keys:
            self._stop_rec_session(k)
