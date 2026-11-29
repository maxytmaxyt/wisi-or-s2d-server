"""
settings_mgr.py – Persistente Server-, Aufnahme- & Sicherheits-Einstellungen
==========================================================================
Speichert Benutzerkonfiguration (Post-Processing, Speicher-Quota, SAT>IP,
optionaler Passwortschutz) atomar in recordings/settings.json.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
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


@dataclass
class ServerSettings:
    """Persistente Laufzeit- und Post-Processing-Konfiguration."""

    auto_remux_mp4: bool = False
    write_nfo: bool = True
    write_thumbnail: bool = False
    quota_auto_cleanup: bool = False
    min_free_gb: float = 1.0
    satip_enabled: bool = True
    ui_password_hash: str = ""
    api_token: str = ""

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "auto_remux_mp4": self.auto_remux_mp4,
            "write_nfo": self.write_nfo,
            "write_thumbnail": self.write_thumbnail,
            "quota_auto_cleanup": self.quota_auto_cleanup,
            "min_free_gb": self.min_free_gb,
            "satip_enabled": self.satip_enabled,
            "auth_enabled": bool(self.ui_password_hash or os.environ.get("WISI_UI_PASSWORD")),
            "api_token": self.api_token if (self.ui_password_hash or os.environ.get("WISI_UI_PASSWORD")) else "",
        }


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
