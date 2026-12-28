"""
settings_mgr.py – Persistente Server-, Aufnahme- & Sicherheits-Einstellungen
==========================================================================
Speichert Benutzerkonfiguration (Post-Processing, Speicher-Quota, SAT>IP,
optionaler Passwortschutz) atomar in recordings/settings.json.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
import hashlib
import hmac
import json
import logging
import os
from pathlib import Path
import threading
from typing import Any

from .scheduler import RECORDINGS_DIR

log = logging.getLogger("wisi.settings")

SETTINGS_FILE = RECORDINGS_DIR / "settings.json"
DEFAULT_TUNER_PRIORITY = ["timer", "app_proxy", "satip", "web_ui"]
VALID_TUNER_SOURCES = ("timer", "app_proxy", "satip", "web_ui")


def normalize_tuner_priority(raw: Any) -> list[str]:
    """Normalisiert eine Tuner-Prioritätsliste (Timer bleibt optional, gültige Reihenfolge)."""
    items: list[str] = []
    if isinstance(raw, str):
        raw = [part.strip() for part in raw.split(",") if part.strip()]
    if isinstance(raw, list):
        for entry in raw:
            val = str(entry).strip().lower()
            if val in VALID_TUNER_SOURCES and val not in items:
                items.append(val)
    for src in DEFAULT_TUNER_PRIORITY:
        if src not in items:
            items.append(src)
    return items


def hash_password(password: str, salt_hex: str | None = None) -> str:
    """Erstellt einen gesalzenen PBKDF2-HMAC-SHA256 Passwort-Hash."""
    salt = bytes.fromhex(salt_hex) if salt_hex else os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 120_000)
    return f"pbkdf2_sha256${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Prüft ein Klartextpasswort zeitkonstant gegen den gespeicherten Hash."""
    parts = stored_hash.split("$")
    if len(parts) != 3 or parts[0] != "pbkdf2_sha256":
        return False
    expected = hash_password(password, parts[1])
    return hmac.compare_digest(expected, stored_hash)


def normalize_external_host(raw: Any) -> str:
    """Bereinigt externe Hostnamen (z. B. https://debian.xxxx.myfritz.net:8443/ -> debian.xxxx.myfritz.net)."""
    if raw is None:
        return ""
    tokens: list[str] = []
    items = [str(raw)] if not isinstance(raw, list) else [str(x) for x in raw]
    for entry in items:
        for part in entry.replace(";", ",").replace("\n", ",").split(","):
            for tok in part.split():
                v = tok.strip().lower()
                if not v:
                    continue
                if "://" in v:
                    v = v.split("://", 1)[1]
                v = v.split("/", 1)[0].split("?", 1)[0].split("#", 1)[0].strip()
                if v.startswith("[") and "]" in v:
                    v = v[1 : v.index("]")]
                elif v.count(":") == 1:
                    host_part, port_part = v.rsplit(":", 1)
                    if port_part.isdigit():
                        v = host_part
                v = v.rstrip(".")
                if v and v not in tokens:
                    tokens.append(v)
    return ", ".join(tokens)


@dataclass
class ServerSettings:
    """Persistente Laufzeit-, Prioritäts-, NAS-, Benachrichtigungs- und Sicherheitskonfiguration."""

    auto_remux_mp4: bool = False
    write_nfo: bool = True
    write_thumbnail: bool = False
    quota_auto_cleanup: bool = False
    min_free_gb: float = 1.0
    satip_enabled: bool = True
    ui_password_hash: str = ""
    api_token: str = ""
    external_host: str = ""
    nas_export_dir: str = ""
    recording_dir: str = ""
    nas_auto_export: bool = False
    tuner_priority: list[str] = field(default_factory=lambda: list(DEFAULT_TUNER_PRIORITY))
    notify_webhook_url: str = ""
    notify_telegram_bot_token: str = ""
    notify_telegram_chat_id: str = ""
    notify_on_recording: bool = True
    notify_on_conflict: bool = True
    notify_on_connection: bool = False
    mqtt_broker_host: str = ""
    mqtt_broker_port: int = 1883
    mqtt_username: str = ""
    mqtt_password: str = ""
    mqtt_topic_prefix: str = "wisi_s2d"
    mqtt_ha_discovery: bool = False
    power_wake_margin_sec: int = 120
    power_protect_recording: bool = True
    power_sleep_after_timer: bool = False

    def to_public_dict(self) -> dict[str, Any]:
        auth_active = bool(self.ui_password_hash or os.environ.get("WISI_UI_PASSWORD"))
        return {
            "auto_remux_mp4": self.auto_remux_mp4,
            "write_nfo": self.write_nfo,
            "write_thumbnail": self.write_thumbnail,
            "quota_auto_cleanup": self.quota_auto_cleanup,
            "min_free_gb": self.min_free_gb,
            "satip_enabled": self.satip_enabled,
            "auth_enabled": auth_active,
            "api_token": self.api_token if auth_active else "",
            "external_host": self.external_host,
            "nas_export_dir": self.nas_export_dir,
            "recording_dir": self.recording_dir,
            "nas_auto_export": self.nas_auto_export,
            "tuner_priority": list(self.tuner_priority),
            "notify_webhook_url": self.notify_webhook_url,
            "notify_telegram_configured": bool(self.notify_telegram_bot_token and self.notify_telegram_chat_id),
            "notify_telegram_chat_id": self.notify_telegram_chat_id,
            "notify_on_recording": self.notify_on_recording,
            "notify_on_conflict": self.notify_on_conflict,
            "notify_on_connection": self.notify_on_connection,
            "mqtt_broker_host": self.mqtt_broker_host,
            "mqtt_broker_port": self.mqtt_broker_port,
            "mqtt_username": self.mqtt_username,
            "mqtt_password_configured": bool(self.mqtt_password),
            "mqtt_topic_prefix": self.mqtt_topic_prefix,
            "mqtt_ha_discovery": self.mqtt_ha_discovery,
            "power_wake_margin_sec": self.power_wake_margin_sec,
            "power_protect_recording": self.power_protect_recording,
            "power_sleep_after_timer": self.power_sleep_after_timer,
        }

    def to_redacted_dict(self) -> dict[str, Any]:
        """Liefert eine anonymisierte Konfigurationskopie für Diagnosepakete."""
        data = self.to_public_dict()
        data["api_token"] = "***REDACTED***" if data.get("api_token") else ""
        if data.get("external_host"):
            data["external_host"] = "***CONFIGURED***"
        if data.get("notify_webhook_url"):
            data["notify_webhook_url"] = "***CONFIGURED***"
        if data.get("notify_telegram_chat_id"):
            data["notify_telegram_chat_id"] = "***REDACTED***"
        return data


class SettingsManager:
    """Thread-sicherer Verwalter für ServerSettings."""

    def __init__(self, settings_path: Path | None = None) -> None:
        self.path = settings_path or SETTINGS_FILE
        self._lock = threading.Lock()
        self.settings = ServerSettings()
        self.load()

    def load(self) -> ServerSettings:
        if not self.path.is_file():
            return self.settings
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                with self._lock:
                    self.settings = ServerSettings(
                        auto_remux_mp4=bool(raw.get("auto_remux_mp4", False)),
                        write_nfo=bool(raw.get("write_nfo", True)),
                        write_thumbnail=bool(raw.get("write_thumbnail", False)),
                        quota_auto_cleanup=bool(raw.get("quota_auto_cleanup", False)),
                        min_free_gb=max(0.3, float(raw.get("min_free_gb", 1.0))),
                        satip_enabled=bool(raw.get("satip_enabled", True)),
                        ui_password_hash=str(raw.get("ui_password_hash", "")),
                        api_token=str(raw.get("api_token", "")),
                        external_host=normalize_external_host(raw.get("external_host", "")),
                        nas_export_dir=str(raw.get("nas_export_dir", "")),
                        recording_dir=str(raw.get("recording_dir", "")),
                        nas_auto_export=bool(raw.get("nas_auto_export", False)),
                        tuner_priority=normalize_tuner_priority(raw.get("tuner_priority")),
                        notify_webhook_url=str(raw.get("notify_webhook_url", "")),
                        notify_telegram_bot_token=str(raw.get("notify_telegram_bot_token", "")),
                        notify_telegram_chat_id=str(raw.get("notify_telegram_chat_id", "")),
                        notify_on_recording=bool(raw.get("notify_on_recording", True)),
                        notify_on_conflict=bool(raw.get("notify_on_conflict", True)),
                        notify_on_connection=bool(raw.get("notify_on_connection", False)),
                        mqtt_broker_host=str(raw.get("mqtt_broker_host", "")),
                        mqtt_broker_port=max(1, min(65535, int(raw.get("mqtt_broker_port", 1883)))),
                        mqtt_username=str(raw.get("mqtt_username", "")),
                        mqtt_password=str(raw.get("mqtt_password", "")),
                        mqtt_topic_prefix=str(raw.get("mqtt_topic_prefix", "wisi_s2d")).strip("/") or "wisi_s2d",
                        mqtt_ha_discovery=bool(raw.get("mqtt_ha_discovery", False)),
                        power_wake_margin_sec=max(30, min(900, int(raw.get("power_wake_margin_sec", 120)))),
                        power_protect_recording=bool(raw.get("power_protect_recording", True)),
                        power_sleep_after_timer=bool(raw.get("power_sleep_after_timer", False)),
                    )
        except Exception as exc:
            log.warning("Konnte settings.json nicht laden: %s", exc)
        return self.settings

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._lock:
            payload = json.dumps(asdict(self.settings), indent=2, ensure_ascii=False) + "\n"
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(payload, encoding="utf-8")
        tmp.replace(self.path)

    def update(self, patch: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            if "auto_remux_mp4" in patch:
                self.settings.auto_remux_mp4 = bool(patch["auto_remux_mp4"])
            if "write_nfo" in patch:
                self.settings.write_nfo = bool(patch["write_nfo"])
            if "write_thumbnail" in patch:
                self.settings.write_thumbnail = bool(patch["write_thumbnail"])
            if "quota_auto_cleanup" in patch:
                self.settings.quota_auto_cleanup = bool(patch["quota_auto_cleanup"])
            if "min_free_gb" in patch:
                self.settings.min_free_gb = max(0.3, float(patch["min_free_gb"]))
            if "satip_enabled" in patch:
                self.settings.satip_enabled = bool(patch["satip_enabled"])
            if "external_host" in patch:
                self.settings.external_host = normalize_external_host(patch["external_host"])
            if "nas_export_dir" in patch:
                self.settings.nas_export_dir = str(patch["nas_export_dir"] or "").strip()
            if "recording_dir" in patch:
                self.settings.recording_dir = str(patch["recording_dir"] or "").strip()
            if "nas_auto_export" in patch:
                self.settings.nas_auto_export = bool(patch["nas_auto_export"])
            if "tuner_priority" in patch:
                self.settings.tuner_priority = normalize_tuner_priority(patch["tuner_priority"])
            if "notify_webhook_url" in patch:
                self.settings.notify_webhook_url = str(patch["notify_webhook_url"] or "").strip()
            if "notify_telegram_bot_token" in patch:
                tok = str(patch["notify_telegram_bot_token"] or "").strip()
                if tok or patch.get("clear_telegram_token"):
                    self.settings.notify_telegram_bot_token = tok
            if "notify_telegram_chat_id" in patch:
                self.settings.notify_telegram_chat_id = str(patch["notify_telegram_chat_id"] or "").strip()
            if "notify_on_recording" in patch:
                self.settings.notify_on_recording = bool(patch["notify_on_recording"])
            if "notify_on_conflict" in patch:
                self.settings.notify_on_conflict = bool(patch["notify_on_conflict"])
            if "notify_on_connection" in patch:
                self.settings.notify_on_connection = bool(patch["notify_on_connection"])
            if "mqtt_broker_host" in patch:
                self.settings.mqtt_broker_host = str(patch["mqtt_broker_host"] or "").strip()
            if "mqtt_broker_port" in patch:
                self.settings.mqtt_broker_port = max(1, min(65535, int(patch["mqtt_broker_port"] or 1883)))
            if "mqtt_username" in patch:
                self.settings.mqtt_username = str(patch["mqtt_username"] or "").strip()
            if "mqtt_password" in patch:
                mpw = str(patch["mqtt_password"] or "")
                if mpw or patch.get("clear_mqtt_password"):
                    self.settings.mqtt_password = mpw
            if "mqtt_topic_prefix" in patch:
                self.settings.mqtt_topic_prefix = (
                    str(patch["mqtt_topic_prefix"] or "wisi_s2d").strip().strip("/") or "wisi_s2d"
                )
            if "mqtt_ha_discovery" in patch:
                self.settings.mqtt_ha_discovery = bool(patch["mqtt_ha_discovery"])
            if "power_wake_margin_sec" in patch:
                self.settings.power_wake_margin_sec = max(30, min(900, int(patch["power_wake_margin_sec"] or 120)))
            if "power_protect_recording" in patch:
                self.settings.power_protect_recording = bool(patch["power_protect_recording"])
            if "power_sleep_after_timer" in patch:
                self.settings.power_sleep_after_timer = bool(patch["power_sleep_after_timer"])
            if "new_password" in patch:
                pw = str(patch["new_password"] or "").strip()
                if pw:
                    self.settings.ui_password_hash = hash_password(pw)
                    if not self.settings.api_token:
                        self.settings.api_token = os.urandom(16).hex()
                elif patch.get("disable_auth"):
                    self.settings.ui_password_hash = ""
                    self.settings.api_token = ""
        self.save()
        return self.get_public()

    def get_public(self) -> dict[str, Any]:
        with self._lock:
            return self.settings.to_public_dict()

    def get_redacted(self) -> dict[str, Any]:
        with self._lock:
            return self.settings.to_redacted_dict()
