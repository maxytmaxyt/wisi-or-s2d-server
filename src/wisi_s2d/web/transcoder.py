"""
transcoder.py – Intelligente Echtzeit-Transkodierung für HTML5-Browser (MSE / mpegts.js)
========================================================================================
Analysiert per PAT/PMT-Probe die tatsächlichen Stream-Codecs und wählt automatisch die
schnellste Pipeline:
  - H.264 + AAC        → Direct Raw Pass-Through (0 % Transcode-CPU)
  - H.264 + MP2/AC3    → Video Stream-Copy + Audio AAC (-c:v copy -c:a aac)
  - MPEG-2 / HEVC      → Intel VA-API Hardware-Transcode (+ deinterlace_vaapi) oder x264
  - Radio (nur Audio)  → Audio-Only AAC Transcode
"""
from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
import logging
import os
from pathlib import Path
import queue
import shutil
import subprocess
import threading
import time

from ..core.ts_probe import TsStreamInfo, probe_ts_codecs

log = logging.getLogger("wisi.transcoder")


def find_ffmpeg() -> str | None:
    """Findet ein verfügbares FFmpeg-Binary."""
    if os.name == "nt":
        candidates = [
            Path("ffmpeg.exe"),
            Path(__file__).resolve().parents[3] / "ffmpeg.exe",
        ]
        for c in candidates:
            if c.is_file():
                return str(c.resolve())

        # Falls komprimiertes FFmpeg-Zip unter Windows vorhanden ist, automatisch entpacken
        zip_candidates = [
            Path("ffmpeg-exe.zip"),
            Path(__file__).resolve().parents[3] / "ffmpeg-exe.zip",
        ]
        for z in zip_candidates:
            if z.is_file():
                try:
                    import zipfile
                    target_dir = z.parent
                    with zipfile.ZipFile(z, "r") as zf:
                        zf.extractall(target_dir)
                    exe = target_dir / "ffmpeg.exe"
                    if exe.is_file():
                        return str(exe.resolve())
                except Exception as e:
                    log.warning("Konnte %s nicht entpacken: %s", z, e)

    system_ffmpeg = shutil.which("ffmpeg")
    if system_ffmpeg:
        return system_ffmpeg

    try:
        import imageio_ffmpeg  # type: ignore[import-not-found]
        exe = imageio_ffmpeg.get_ffmpeg_exe()
        if exe and Path(exe).is_file():
            return exe
    except Exception:
        pass

    return None


def is_ffmpeg_available() -> bool:
    return find_ffmpeg() is not None


_vaapi_checked = False
_vaapi_device: str | None = None
_vaapi_deint_supported = False


def find_vaapi_device(ffmpeg_path: str | None = None) -> str | None:
    """Prüft, ob eine Linux VA-API GPU (z. B. Intel Cherry Trail / Wyse 3040) für h264_vaapi nutzbar ist."""
    global _vaapi_checked, _vaapi_device, _vaapi_deint_supported
    if _vaapi_checked:
        return _vaapi_device
    _vaapi_checked = True

    if os.name == "nt":
        return None
    dri_dir = Path("/dev/dri")
    if not dri_dir.is_dir():
        return None

    exe = ffmpeg_path or find_ffmpeg()
    if not exe:
        return None

    for dev in sorted(dri_dir.glob("renderD*")):
        try:
            res = subprocess.run(
                [
                    exe,
                    "-hide_banner",
                    "-loglevel", "error",
                    "-vaapi_device", str(dev),
                    "-f", "lavfi",
                    "-i", "color=c=black:s=64x64:d=0.1",
                    "-vf", "format=nv12,hwupload",
                    "-c:v", "h264_vaapi",
                    "-f", "null",
                    "-",
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=3.0,
                check=False,
            )
            if res.returncode == 0:
                _vaapi_device = str(dev)
                deint_res = subprocess.run(
                    [
                        exe,
                        "-hide_banner",
                        "-loglevel", "error",
                        "-vaapi_device", str(dev),
                        "-f", "lavfi",
                        "-i", "color=c=black:s=64x64:d=0.1",
                        "-vf", "format=nv12,hwupload,deinterlace_vaapi=mode=default:auto=1",
                        "-c:v", "h264_vaapi",
                        "-f", "null",
                        "-",
                    ],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=3.0,
                    check=False,
                )
                _vaapi_deint_supported = deint_res.returncode == 0
                log.info(
                    "Hardware-Transkodierung aktiviert (VA-API: %s, Deinterlace: %s)",
                    dev,
                    _vaapi_deint_supported,
                )
                return _vaapi_device
        except Exception as exc:
            log.debug("VA-API-Test für %s fehlgeschlagen: %s", dev, exc)
    return None


def _lower_process_priority(proc: subprocess.Popen[bytes], niceness: int = 5) -> None:
    """Senkt die CPU-Priorität von FFmpeg auf POSIX, damit Live-UDP-Empfang stets Vorrang hat."""
    if os.name == "nt":
        return
    setpriority = getattr(os, "setpriority", None)
    prio_process = getattr(os, "PRIO_PROCESS", None)
    if setpriority is None or prio_process is None:
        return
    try:
        setpriority(prio_process, proc.pid, niceness)
    except OSError:
        pass


def start_ffmpeg_process(
    ffmpeg_path: str,
    mode: str = "transcode",
    audio_idx: int = 0,
) -> subprocess.Popen[bytes]:
    """Startet FFmpeg im passenden Modus (`copy_aac`, `audio_aac`, `transcode`)."""
    safe_audio = max(0, min(7, int(audio_idx)))
    audio_map = f"0:a:{safe_audio}?"
    base = [
        ffmpeg_path,
        "-hide_banner",
        "-loglevel", "error",
        "-fflags", "+nobuffer+flush_packets+discardcorrupt",
        "-probesize", "131072",
        "-analyzeduration", "400000",
    ]
    if mode == "copy_aac":
        cmd = [
            *base,
            "-i", "pipe:0",
            "-map", "0:v:0",
            "-map", audio_map,
            "-c:v", "copy",
            "-c:a", "aac",
            "-b:a", "128k",
            "-muxdelay", "0",
            "-muxpreload", "0",
            "-f", "mpegts",
            "pipe:1",
        ]
    elif mode == "audio_aac":
        cmd = [
            *base,
            "-i", "pipe:0",
            "-vn",
            "-map", audio_map,
            "-c:a", "aac",
            "-b:a", "128k",
            "-muxdelay", "0",
            "-muxpreload", "0",
            "-f", "mpegts",
            "pipe:1",
        ]
    else:
        vaapi_dev = find_vaapi_device(ffmpeg_path)
        if vaapi_dev:
            vf = (
                "format=nv12,hwupload,deinterlace_vaapi=mode=default:auto=1"
                if _vaapi_deint_supported
                else "format=nv12,hwupload"
            )
            cmd = [
                *base,
                "-threads", "2",
                "-vaapi_device", vaapi_dev,
                "-i", "pipe:0",
                "-map", "0:v:0?",
                "-map", audio_map,
                "-vf", vf,
                "-c:v", "h264_vaapi",
                "-g", "25",
                "-qp", "23",
                "-c:a", "aac",
                "-b:a", "128k",
                "-muxdelay", "0",
                "-muxpreload", "0",
                "-f", "mpegts",
                "pipe:1",
            ]
        else:
            cpu_count = os.cpu_count() or 2
            ff_threads = str(max(1, cpu_count - 1))
            cmd = [
                *base,
                "-i", "pipe:0",
                "-map", "0:v:0?",
                "-map", audio_map,
                "-threads", ff_threads,
                "-c:v", "libx264",
                "-preset", "ultrafast",
                "-tune", "zerolatency",
                "-g", "25",
                "-crf", "21",
                "-pix_fmt", "yuv420p",
                "-c:a", "aac",
                "-b:a", "128k",
                "-muxdelay", "0",
                "-muxpreload", "0",
                "-f", "mpegts",
                "pipe:1",
            ]

    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        bufsize=0,
        creationflags=creationflags,
    )
    _lower_process_priority(proc, 5)
    return proc


async def _run_ffmpeg_stream(
    client_q: queue.Queue[bytes],
    ffmpeg_path: str,
    is_disconnected_fn,
    mode: str,
    initial_chunks: list[bytes],
    audio_idx: int = 0,
) -> AsyncIterator[bytes]:
    """Speist initiale + laufende Chunks in FFmpeg und streamt die Ausgabe."""
    proc = start_ffmpeg_process(ffmpeg_path, mode=mode, audio_idx=audio_idx)
    stop_event = threading.Event()

    def _feeder() -> None:
        stdin = proc.stdin
        if stdin is None:
            return
        try:
            for chunk in initial_chunks:
                if stop_event.is_set() or not chunk:
                    return
                stdin.write(chunk)
            stdin.flush()

            while not stop_event.is_set():
                try:
                    chunk = client_q.get(timeout=0.4)
                    if not chunk:
                        break
                    stdin.write(chunk)
                    stdin.flush()
                except queue.Empty:
                    continue
                except (BrokenPipeError, OSError):
                    break
        except Exception as e:
            log.debug("Transcoder-Feeder beendet: %s", e)
        finally:
            try:
                stdin.close()
            except Exception:
                pass

    feed_thread = threading.Thread(target=_feeder, daemon=True)
    feed_thread.start()

    stdout = proc.stdout
    try:
        while stdout is not None:
            if await is_disconnected_fn():
                break
            chunk = await asyncio.to_thread(stdout.read, 32768)
            if not chunk:
                break
            yield chunk
    finally:
        stop_event.set()
        try:
            proc.kill()
            proc.wait(timeout=1.0)
        except Exception:
            pass
        feed_thread.join(timeout=0.5)


async def transcoded_stream_generator(
    client_q: queue.Queue[bytes],
    ffmpeg_path: str,
    is_disconnected_fn,
) -> AsyncIterator[bytes]:
    """Liest Roh-TS aus client_q, leitet durch FFmpeg und yieldet H.264-Pakete."""
    async for chunk in _run_ffmpeg_stream(
        client_q,
        ffmpeg_path,
        is_disconnected_fn,
        mode="transcode",
        initial_chunks=[],
    ):
        yield chunk


async def smart_stream_generator(
    client_q: queue.Queue[bytes],
    ffmpeg_path: str,
    is_disconnected_fn,
    service_id: int = 0,
    is_radio: bool = False,
    force_transcode: bool = False,
    audio_idx: int = 0,
    on_pipeline: Callable[[str], None] | None = None,
    cached_info: TsStreamInfo | None = None,
    on_detected: Callable[[TsStreamInfo], None] | None = None,
) -> AsyncIterator[bytes]:
    """
    Erkennt die Codecs der ersten TS-Pakete (oder nutzt `cached_info` für 0-ms-Zapping)
    und wählt die effizienteste Pipeline:
      - H.264 + AAC      -> Direct Pass-Through
      - H.264 + MP2/AC3  -> H.264 Copy + AAC Audio
      - Radio            -> Audio-Only AAC (oder Direct bei AAC)
      - MPEG-2 / HEVC    -> H.264 (VA-API / x264) + AAC
    """
    safe_audio = max(0, min(7, int(audio_idx)))
    if force_transcode:
        vaapi_dev = find_vaapi_device(ffmpeg_path)
        if on_pipeline:
            on_pipeline("VA-API GPU" if vaapi_dev else "CPU x264")
        ff_kwargs = {"audio_idx": safe_audio} if safe_audio > 0 else {}
        async for chunk in _run_ffmpeg_stream(
            client_q,
            ffmpeg_path,
            is_disconnected_fn,
            mode="transcode",
            initial_chunks=[],
            **ff_kwargs,
        ):
            yield chunk
        return

    initial_chunks: list[bytes] = []
    probe_buf = bytearray()
    detected: TsStreamInfo | None = cached_info

    if detected is None:
        first_chunk_deadline = time.monotonic() + 2.5
        probe_deadline: float | None = None

        while len(probe_buf) < 262144:
            now = time.monotonic()
            active_deadline = probe_deadline if probe_deadline is not None else first_chunk_deadline
            if now >= active_deadline:
                break
            if await is_disconnected_fn():
                return
            try:
                chunk = await asyncio.to_thread(client_q.get, timeout=0.08)
            except queue.Empty:
                continue
            if not chunk:
                return
            if probe_deadline is None:
                # Sobald der erste TS-Chunk eintrifft, max. 0.45s auf PAT/PMT warten
                probe_deadline = time.monotonic() + 0.45
            initial_chunks.append(chunk)
            probe_buf.extend(chunk)
            detected = probe_ts_codecs(bytes(probe_buf), service_id=service_id)
            if detected is not None:
                if on_detected:
                    on_detected(detected)
                break

    mode = "transcode"
    if is_radio or (detected and detected.video_codec is None and detected.audio_codec is not None):
        if detected and detected.audio_codec == "aac" and safe_audio == 0:
            mode = "raw"
            label = "Direct (AAC)"
        else:
            mode = "audio_aac"
            label = "Radio AAC"
    elif detected and detected.video_codec == "h264":
        if detected.audio_codec == "aac" and safe_audio == 0:
            mode = "raw"
            label = "Direct (H.264+AAC)"
        else:
            mode = "copy_aac"
            label = "H.264 Copy + AAC"
    else:
        vaapi_dev = find_vaapi_device(ffmpeg_path)
        label = "VA-API GPU" if vaapi_dev else "CPU x264"

    log.info("Smart-Stream Pipeline gewählt: %s (mode=%s, audio=%d, detected=%s)", label, mode, safe_audio, detected)
    if on_pipeline:
        on_pipeline(label)

    if mode == "raw":
        for chunk in initial_chunks:
            yield chunk
        while True:
            if await is_disconnected_fn():
                break
            try:
                chunk = await asyncio.to_thread(client_q.get, timeout=0.5)
                if not chunk:
                    break
                yield chunk
            except queue.Empty:
                continue
        return

    ff_kwargs = {"audio_idx": safe_audio} if safe_audio > 0 else {}
    async for chunk in _run_ffmpeg_stream(
        client_q,
        ffmpeg_path,
        is_disconnected_fn,
        mode=mode,
        initial_chunks=initial_chunks,
        **ff_kwargs,
    ):
        yield chunk
