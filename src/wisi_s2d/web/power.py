"""
power.py – Energie sparen (Suspend-to-RAM), RTC-Timer-Wake & Wake-on-LAN
========================================================================
Steuert:
  1. Hardware-Aus-Knopf -> Suspend (via /etc/systemd/logind.conf.d/99-wisi-power.conf)
  2. Automatisches Aufwachen vor geplanten Timer-Aufnahmen (/sys/class/rtc/rtc0/wakealarm)
  3. Aufnahmeschutz gegen versehentliches Einschlafen (systemd-inhibit)
  4. Wake-on-LAN (MagicPacket + Unicast-Attempt via ethtool / NetworkManager)
  5. Dongle-Reconnect nach dem Aufwachen aus Suspend (/api/power/resumed & Zeit-Sprung-Erkennung)
"""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
from typing import TYPE_CHECKING, Any
import uuid

if TYPE_CHECKING:
    from .streamer import DongleManager

log = logging.getLogger("wisi.power")

RTC_WAKEALARM_PATH = Path("/sys/class/rtc/rtc0/wakealarm")
LOGIND_DROPIN_PATH = Path("/etc/systemd/logind.conf.d/99-wisi-power.conf")
SLEEP_HOOK_PATH = Path("/usr/lib/systemd/system-sleep/wisi-power")
WOL_SERVICE_PATH = Path("/etc/systemd/system/wisi-wol.service")


def get_next_timer_wake_epoch(
    timers: list[dict[str, Any]],
    now: float | None = None,
    margin_sec: int = 120,
) -> tuple[int | None, dict[str, Any] | None]:
    """Ermittelt den nächsten Weckzeitpunkt (Unix-Timestamp) für geplante Timer."""
    cur = time.time() if now is None else float(now)
    safe_margin = max(30, min(900, int(margin_sec)))
    upcoming: list[tuple[int, dict[str, Any]]] = []
    for item in timers:
        if str(item.get("status", "")) != "scheduled":
            continue
        try:
            start_ts = float(item.get("start_time", 0))
        except (TypeError, ValueError):
            continue
        if start_ts <= cur:
            continue
        wake_epoch = max(int(cur) + 15, int(start_ts) - safe_margin)
        upcoming.append((wake_epoch, item))
    if not upcoming:
        return None, None
    upcoming.sort(key=lambda pair: pair[0])
    return upcoming[0]


def write_rtc_wakealarm(
    wake_epoch: int | None,
    wakealarm_path: Path | None = None,
) -> tuple[bool, str]:
    """Schreibt einen Unix-Timestamp nach /sys/class/rtc/rtc0/wakealarm (oder löscht mit 0)."""
    target_path = wakealarm_path or RTC_WAKEALARM_PATH
    if not target_path.exists():
        return False, f"RTC-Interface nicht vorhanden ({target_path})"
    try:
        # Bestehenden Alarm gemäß Kernel-Doku zunächst mit '0' löschen
        target_path.write_text("0\n", encoding="ascii")
        if wake_epoch is not None and wake_epoch > 0:
            target_path.write_text(f"{int(wake_epoch)}\n", encoding="ascii")
            return True, f"RTC-Wakealarm gesetzt: {time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(wake_epoch))}"
        return True, "RTC-Wakealarm gelöscht (kein geplanter Timer)"
    except PermissionError as exc:
        return False, f"Keine Schreibrechte für {target_path}: {exc}"
    except OSError as exc:
        return False, f"RTC-Wakealarm Fehler: {exc}"


def build_wol_magic_packet(mac_addr: str) -> bytes:
    """Erstellt ein 102-Byte Wake-on-LAN MagicPacket (6× 0xFF + 16× MAC)."""
    clean_hex = re.sub(r"[^0-9a-fA-F]", "", mac_addr)
    if len(clean_hex) != 12:
        raise ValueError(f"Ungültige MAC-Adresse: {mac_addr}")
    mac_bytes = bytes.fromhex(clean_hex)
    return (b"\xff" * 6) + (mac_bytes * 16)


def send_wol_magic_packet(mac_addr: str, broadcast_ip: str = "255.255.255.255", port: int = 9) -> tuple[bool, str]:
    """Sendet ein UDP Broadcast Wake-on-LAN MagicPacket."""
    try:
        pkt = build_wol_magic_packet(mac_addr)
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            sock.sendto(pkt, (broadcast_ip, port))
        return True, f"MagicPacket an {mac_addr} gesendet"
    except Exception as exc:
        return False, f"WoL-Versand fehlgeschlagen: {exc}"


def get_lan_power_info() -> dict[str, Any]:
    """Liest primäre LAN-MAC-Adresse, Wakeup-Fähigkeit und systemd-Power-Status aus."""
    iface = ""
    mac = ""
    power_wakeup = ""
    wol_mode = ""

    net_dir = Path("/sys/class/net")
    if os.name != "nt" and net_dir.is_dir():
        candidates = sorted(p for p in net_dir.iterdir() if p.name != "lo" and not p.name.startswith(("wl", "docker", "veth", "br-")))
        if not candidates:
            candidates = sorted(p for p in net_dir.iterdir() if p.name != "lo")
        for dev in candidates:
            addr_file = dev / "address"
            if not addr_file.is_file():
                continue
            raw_mac = addr_file.read_text(encoding="ascii", errors="ignore").strip()
            if not raw_mac or raw_mac == "00:00:00:00:00:00":
                continue
            iface = dev.name
            mac = raw_mac.lower()
            wk_file = dev / "device" / "power" / "wakeup"
            if wk_file.is_file():
                power_wakeup = wk_file.read_text(encoding="ascii", errors="ignore").strip()
            break

    if not mac:
        node = uuid.getnode()
        mac = ":".join(f"{(node >> shift) & 0xFF:02x}" for shift in range(40, -1, -8))

    ethtool_bin = shutil.which("ethtool")
    if iface and ethtool_bin:
        try:
            res = subprocess.run([ethtool_bin, iface], capture_output=True, text=True, timeout=2.0, check=False)
            for line in (res.stdout or "").splitlines():
                if "Wake-on:" in line and "Supports Wake-on:" not in line:
                    wol_mode = line.split(":", 1)[1].strip()
                    break
        except Exception:
            pass

    return {
        "lan_iface": iface or "eth0",
        "mac_address": mac,
        "power_wakeup": power_wakeup or "unknown",
        "wol_mode": wol_mode or ("enabled" if power_wakeup == "enabled" else "unknown"),
        "rtc_supported": os.name != "nt" and RTC_WAKEALARM_PATH.exists(),
        "logind_configured": os.name != "nt" and LOGIND_DROPIN_PATH.is_file(),
        "sleep_hook_installed": os.name != "nt" and SLEEP_HOOK_PATH.is_file(),
        "wol_service_installed": os.name != "nt" and WOL_SERVICE_PATH.is_file(),
    }


class PowerManager:
    """Koordiniert Suspend-Schutz bei Aufnahmen, RTC-Wakealarms & Resume-Reconnect."""

    def __init__(self, manager: DongleManager) -> None:
        self.manager = manager
        self._lock = threading.Lock()
        self._inhibitor_proc: subprocess.Popen[bytes] | None = None
        self._last_rtc_msg: str = ""
        self._last_wall: float = time.time()
        self._last_mono: float = time.monotonic()

    def sync_rtc_alarm(self, timers: list[dict[str, Any]] | None = None) -> tuple[bool, str]:
        """Schreibt den frühesten anstehenden Timer-Weckruf ins Hardware-RTC."""
        cfg = self.manager.settings_mgr.settings
        timer_list = timers if timers is not None else self.manager.list_timers()
        wake_epoch, _ = get_next_timer_wake_epoch(timer_list, margin_sec=cfg.power_wake_margin_sec)
        ok, msg = write_rtc_wakealarm(wake_epoch)
        self._last_rtc_msg = msg
        return ok, msg

    def acquire_sleep_inhibitor(self) -> None:
        """Verhindert während aktiver Aufnahme den Power-Key-/Idle-Ruhezustand über systemd-inhibit."""
        if os.name == "nt" or not self.manager.settings_mgr.settings.power_protect_recording:
            return
        inh = shutil.which("systemd-inhibit")
        if not inh:
            return
        with self._lock:
            if self._inhibitor_proc is not None and self._inhibitor_proc.poll() is None:
                return
            try:
                self._inhibitor_proc = subprocess.Popen(
                    [
                        inh,
                        "--what=sleep:handle-power-key",
                        "--who=WISI OR S2D",
                        "--why=Aktive TV-Aufnahme läuft",
                        "--mode=block",
                        "sleep",
                        "infinity",
                    ],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            except OSError as exc:
                log.debug("systemd-inhibit Start fehlgeschlagen: %s", exc)

    def release_sleep_inhibitor(self) -> None:
        """Gibt die Suspend-Sperre nach Aufnahmeende wieder frei."""
        with self._lock:
            proc = self._inhibitor_proc
            self._inhibitor_proc = None
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=1.5)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass

    def check_wall_clock_resume(self) -> bool:
        """Erkennt Aufwachen aus Suspend-to-RAM anhand eines Systemzeit-Sprungs (> 15s)."""
        now_wall = time.time()
        now_mono = time.monotonic()
        d_wall = now_wall - self._last_wall
        d_mono = now_mono - self._last_mono
        self._last_wall = now_wall
        self._last_mono = now_mono
        if abs(d_wall - d_mono) > 15.0 or d_mono > 30.0:
            self.handle_resume()
            return True
        return False

    def handle_resume(self) -> dict[str, Any]:
        """Stellt Dongle-Verbindung & RTC-Weckalarm nach dem Aufwachen sofort wieder her."""
        log.info("System aus Energie-sparen erwacht – prüfe Dongle-Verbindung & Timer.")
        self.sync_rtc_alarm()
        if self.manager.tcp_sock is not None:
            self.manager._keepalive_dead.set()
        elif not self.manager._manual_disconnect:
            self.manager._trigger_auto_reconnect()
        return {"resumed": True, "rtc_message": self._last_rtc_msg}

    def trigger_suspend(self, force: bool = False) -> tuple[bool, str]:
        """Synchronisiert RTC-Wakealarm und versetzt den Linux-Host in Energie sparen."""
        if self.manager.recording_active and not force:
            return False, "Aktive Aufnahme läuft – Ruhezustand blockiert (mit force=1 überschreiben)."
        if os.name == "nt":
            return False, "Ruhezustand-Steuerung nur auf Linux/systemd-Hosts verfügbar."
        sys_ctl = shutil.which("systemctl")
        if not sys_ctl:
            return False, "systemctl nicht verfügbar."

        self.sync_rtc_alarm()
        self.release_sleep_inhibitor()

        def _do_suspend() -> None:
            try:
                subprocess.run([sys_ctl, "suspend"], check=False, timeout=10.0)
            except Exception as exc:
                log.warning("systemctl suspend fehlgeschlagen: %s", exc)

        threading.Timer(0.6, _do_suspend).start()
        return True, f"Wechsle in Energie sparen ({self._last_rtc_msg or 'RTC bereit'})."

    def install_system_files(self) -> tuple[bool, str]:
        """Installiert logind-Power-Key, Sleep-Hook & WoL über setup/lib/power.sh."""
        if os.name == "nt":
            return False, "Systemd-Power-Setup ist nur für Linux (Debian) verfügbar."
        script = Path(__file__).resolve().parents[3] / "setup" / "lib" / "power.sh"
        if not script.is_file():
            return False, f"Skript nicht gefunden: {script}"
        repo_dir = str(script.parents[2])
        cmd = ["bash", str(script), repo_dir, sys.executable]
        geteuid = getattr(os, "geteuid", None)
        if callable(geteuid) and geteuid() != 0 and shutil.which("sudo"):
            cmd = ["sudo", "-n", *cmd]
        try:
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=20.0, check=False)
            if res.returncode == 0:
                return True, "Systemdateien für Aus-Knopf, RTC-Wake & WoL eingerichtet."
            err = (res.stderr or res.stdout or "").strip()
            return False, f"Setup fehlgeschlagen (Exit {res.returncode}): {err or 'sudo-Rechte erforderlich'}"
        except Exception as exc:
            return False, f"Setup-Fehler: {exc}"

    def get_status(self) -> dict[str, Any]:
        cfg = self.manager.settings_mgr.settings
        timers = self.manager.list_timers()
        wake_epoch, wake_item = get_next_timer_wake_epoch(timers, margin_sec=cfg.power_wake_margin_sec)
        info = get_lan_power_info()
        return {
            **info,
            "power_wake_margin_sec": cfg.power_wake_margin_sec,
            "power_protect_recording": cfg.power_protect_recording,
            "power_sleep_after_timer": cfg.power_sleep_after_timer,
            "inhibitor_active": self._inhibitor_proc is not None and self._inhibitor_proc.poll() is None,
            "next_wake_epoch": wake_epoch,
            "next_wake_str": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(wake_epoch)) if wake_epoch else "",
            "next_wake_title": str(wake_item.get("title", "")) if wake_item else "",
            "last_rtc_message": self._last_rtc_msg,
        }


def _cli_sync_rtc(timers_path: Path, margin_sec: int = 120) -> int:
    timers: list[dict[str, Any]] = []
    if timers_path.is_file():
        try:
            raw = json.loads(timers_path.read_text(encoding="utf-8"))
            if isinstance(raw, list):
                timers = [t for t in raw if isinstance(t, dict)]
        except Exception:
            pass
    settings_path = timers_path.parent / "settings.json"
    if settings_path.is_file():
        try:
            sdata = json.loads(settings_path.read_text(encoding="utf-8"))
            if isinstance(sdata, dict) and "power_wake_margin_sec" in sdata:
                margin_sec = max(30, min(900, int(sdata["power_wake_margin_sec"])))
        except Exception:
            pass
    wake_epoch, _ = get_next_timer_wake_epoch(timers, margin_sec=margin_sec)
    ok, msg = write_rtc_wakealarm(wake_epoch)
    print(msg)
    return 0 if ok else 1


if __name__ == "__main__":
    if len(sys.argv) >= 2 and sys.argv[1] == "--sync-rtc":
        target = Path(sys.argv[2]) if len(sys.argv) >= 3 else Path("recordings/timers.json")
        raise SystemExit(_cli_sync_rtc(target))
