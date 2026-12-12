"""
telemetry.py – Prometheus-Metriken (/metrics) für Monitoring & Alerts
======================================================================
Exportiert Dongle-, Signal-, Stream-, Aufnahme-, Proxy-, SAT>IP- und
System-/Festplatten-Kennzahlen im Prometheus Text Exposition Format.
"""
from __future__ import annotations

from pathlib import Path
import shutil
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .streamer import DongleManager


def _read_linux_temp_celsius() -> float | None:
    thermal = Path("/sys/class/thermal/thermal_zone0/temp")
    if not thermal.is_file():
        return None
    try:
        raw = float(thermal.read_text(encoding="utf-8").strip())
        return raw / 1000.0 if raw > 200 else raw
    except (OSError, ValueError):
        return None


def render_prometheus_metrics(manager: DongleManager) -> str:
    """Erstellt den Text-Payload für GET /metrics (text/plain; version=0.0.4)."""
    active_dir = manager.scheduler.get_active_recordings_dir()
    active_dir.mkdir(parents=True, exist_ok=True)
    disk = shutil.disk_usage(active_dir)
    stats = manager.stream_stats
    proxy = manager.get_dongle_proxy_status()
    satip_fn = getattr(manager, "get_satip_status", None)
    satip = satip_fn() if callable(satip_fn) else {"running": False, "active_sessions": 0, "rtp_packets": 0}
    scheduled_count = sum(1 for t in manager.scheduler.timers if t.status in ("scheduled", "recording"))

    lines = [
        "# HELP wisi_dongle_connected 1 if connected to physical WISI dongle over TCP.",
        "# TYPE wisi_dongle_connected gauge",
        f"wisi_dongle_connected {1 if manager.is_connected() else 0}",
        "# HELP wisi_signal_locked 1 if tuner has DVB-S2 lock.",
        "# TYPE wisi_signal_locked gauge",
        f"wisi_signal_locked {1 if manager.signal_locked else 0}",
        "# HELP wisi_signal_strength_percent Tuner signal strength (0-100).",
        "# TYPE wisi_signal_strength_percent gauge",
        f"wisi_signal_strength_percent {manager.signal_strength}",
        "# HELP wisi_signal_quality_percent Tuner signal quality/SNR (0-100).",
        "# TYPE wisi_signal_quality_percent gauge",
        f"wisi_signal_quality_percent {manager.signal_quality}",
        "# HELP wisi_stream_active 1 if Web/HTTP streaming engine is running.",
        "# TYPE wisi_stream_active gauge",
        f"wisi_stream_active {1 if stats.get('is_streaming') else 0}",
        "# HELP wisi_stream_kbps Current HTTP stream bitrate in KiB/s.",
        "# TYPE wisi_stream_kbps gauge",
        f"wisi_stream_kbps {float(stats.get('kbps') or 0.0):.2f}",
        "# HELP wisi_stream_bytes_total Streamed bytes in current session.",
        "# TYPE wisi_stream_bytes_total counter",
        f"wisi_stream_bytes_total {int(stats.get('bytes') or 0)}",
        "# HELP wisi_recording_active 1 if recording to disk is active.",
        "# TYPE wisi_recording_active gauge",
        f"wisi_recording_active {1 if manager.recording_active else 0}",
        "# HELP wisi_recording_bytes Bytes written in active recording.",
        "# TYPE wisi_recording_bytes gauge",
        f"wisi_recording_bytes {manager.recording_bytes}",
        "# HELP wisi_proxy_running 1 if virtual dongle proxy is active.",
        "# TYPE wisi_proxy_running gauge",
        f"wisi_proxy_running {1 if proxy.get('running') else 0}",
        "# HELP wisi_proxy_client_connected 1 if an app client is connected via proxy.",
        "# TYPE wisi_proxy_client_connected gauge",
        f"wisi_proxy_client_connected {1 if proxy.get('client_connected') else 0}",
        "# HELP wisi_proxy_udp_bytes_total Total bytes relayed by virtual dongle proxy.",
        "# TYPE wisi_proxy_udp_bytes_total counter",
        f"wisi_proxy_udp_bytes_total {int(proxy.get('udp_bytes') or 0)}",
        "# HELP wisi_satip_running 1 if SAT>IP RTSP server is active.",
        "# TYPE wisi_satip_running gauge",
        f"wisi_satip_running {1 if satip.get('running') else 0}",
        "# HELP wisi_satip_sessions Active SAT>IP RTSP client sessions.",
        "# TYPE wisi_satip_sessions gauge",
        f"wisi_satip_sessions {int(satip.get('active_sessions') or 0)}",
        "# HELP wisi_satip_rtp_packets_total Total RTP MPEG-TS packets sent by SAT>IP.",
        "# TYPE wisi_satip_rtp_packets_total counter",
        f"wisi_satip_rtp_packets_total {int(satip.get('rtp_packets') or 0)}",
        "# HELP wisi_channels_total Loaded channel count.",
        "# TYPE wisi_channels_total gauge",
        f"wisi_channels_total {len(manager.channels)}",
        "# HELP wisi_timers_scheduled Scheduled or active timers count.",
        "# TYPE wisi_timers_scheduled gauge",
        f"wisi_timers_scheduled {scheduled_count}",
        "# HELP wisi_disk_free_bytes Free bytes on recordings filesystem.",
        "# TYPE wisi_disk_free_bytes gauge",
        f"wisi_disk_free_bytes {disk.free}",
        "# HELP wisi_disk_total_bytes Total bytes on recordings filesystem.",
        "# TYPE wisi_disk_total_bytes gauge",
        f"wisi_disk_total_bytes {disk.total}",
    ]
    temp_c = _read_linux_temp_celsius()
    if temp_c is not None:
        lines.extend([
            "# HELP wisi_system_temp_celsius Linux thermal zone temperature in Celsius.",
            "# TYPE wisi_system_temp_celsius gauge",
            f"wisi_system_temp_celsius {temp_c:.2f}",
        ])
    return "\n".join(lines) + "\n"
