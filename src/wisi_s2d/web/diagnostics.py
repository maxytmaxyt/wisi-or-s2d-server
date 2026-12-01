"""
diagnostics.py – Anonymisiertes 1-Klick-Diagnosepaket (GET /api/diagnostics.zip)
================================================================================
Packt Server-Status, redigierte Einstellungen, Zertifikats-Metadaten, Timer,
Auto-Timer-Regeln und bereinigte Logzeilen in ein herunterladbares ZIP-Archiv.
Private Schlüssel, Passwort-Hashes, Stream-Tokens und Webhook-/Telegram-Secrets
werden grundsätzlich entfernt oder geschwärzt.
"""
from __future__ import annotations

import io
import json
import platform
import re
import shutil
import time
from typing import TYPE_CHECKING, Any
import zipfile

from .certs import get_cert_info
from .log_buffer import ring_handler
from .scheduler import RECORDINGS_DIR
from .transcoder import find_ffmpeg, find_vaapi_device

if TYPE_CHECKING:
    from .streamer import DongleManager

_SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(bot)[0-9]{6,}:[A-Za-z0-9_-]{15,}"), r"\1***REDACTED***"),
    (re.compile(r"((?:token|password|passwd|secret|st)=)[^\s&\"']+", re.IGNORECASE), r"\1***REDACTED***"),
    (re.compile(r"(Bearer\s+)[A-Za-z0-9._-]+", re.IGNORECASE), r"\1***REDACTED***"),
)


def sanitize_log_line(line: str) -> str:
    """Maskiert Tokens/Passwörter in einer Logzeile vor dem Diagnose-Export."""
    out = line
    for pat, repl in _SECRET_PATTERNS:
        out = pat.sub(repl, out)
    return out


def build_diagnostics_zip(manager: DongleManager) -> bytes:
    """Erstellt das anonymisierte Diagnose-ZIP-Archiv im Arbeitsspeicher."""
    disk_target = RECORDINGS_DIR if RECORDINGS_DIR.exists() else RECORDINGS_DIR.parent
    try:
        usage = shutil.disk_usage(disk_target)
        disk_info = {"free_mb": round(usage.free / 1_048_576, 1), "total_mb": round(usage.total / 1_048_576, 1)}
    except OSError:
        disk_info = {"free_mb": 0.0, "total_mb": 0.0}

    try:
        cert_info = get_cert_info()
    except Exception:
        cert_info = {}

    status_summary: dict[str, Any] = {
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "connected": manager.is_connected(),
        "dongle_ip": manager.ip,
        "signal": {
            "locked": manager.signal_locked,
            "strength": manager.signal_strength,
            "quality": manager.signal_quality,
        },
        "streaming": dict(manager.stream_stats),
        "recording": {
            "active": manager.recording_active,
            "bytes": manager.recording_bytes,
        },
        "channels_count": len(manager.channels),
        "services_count": len(manager.services),
        "epg_services_count": len(manager.epg_data),
        "satip": manager.get_satip_status(),
        "virtual_dongle": manager.get_dongle_proxy_status(),
        "https": manager.get_https_status(),
        "power": manager.power.get_status(),
    }

    sys_env: dict[str, Any] = {
        "platform": platform.platform(),
        "machine": platform.machine(),
        "python_version": platform.python_version(),
        "ffmpeg_available": find_ffmpeg() is not None,
        "vaapi_available": find_vaapi_device() is not None,
        "timeshift_in_ram": manager.engine.timeshift_in_ram,
        "hls_in_ram": manager.hls_mgr.using_ram,
        "disk": disk_info,
        "tls_cert": {k: v for k, v in cert_info.items() if "key" not in str(k).lower()},
    }

    logs_text = "\n".join(sanitize_log_line(line) for line in ring_handler.get_lines(limit=300))

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("status.json", json.dumps(status_summary, indent=2, ensure_ascii=False))
        zf.writestr("system_env.json", json.dumps(sys_env, indent=2, ensure_ascii=False))
        zf.writestr("settings_redacted.json", json.dumps(manager.settings_mgr.get_redacted(), indent=2, ensure_ascii=False))
        zf.writestr("timers.json", json.dumps(manager.list_timers(), indent=2, ensure_ascii=False))
        zf.writestr("auto_timers.json", json.dumps(manager.auto_timers.list_rules(), indent=2, ensure_ascii=False))
        zf.writestr("logs.txt", logs_text or "(keine Logzeilen)")
    return buf.getvalue()
