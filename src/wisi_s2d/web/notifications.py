"""
notifications.py – Webhooks (ntfy.sh, Telegram, Home Assistant) & MQTT 3.1.1 Bridge
=================================================================================
Versendet Ereignisse (Aufnahmestart/-ende, Timer-Konflikte, Verbindungsstatus)
ohne zusätzliche Drittanbieter-Abhängigkeiten per HTTP-Webhook, Telegram-Bot-API
und nativem TCP-MQTT-v3.1.1-Publisher (inkl. optionalem Home-Assistant-Discovery).
"""
from __future__ import annotations

import json
import logging
import socket
import struct
import threading
import time
from typing import TYPE_CHECKING, Any
import urllib.parse
import urllib.request

if TYPE_CHECKING:
    from .streamer import DongleManager

log = logging.getLogger("wisi.notifications")


def _encode_remaining_length(length: int) -> bytes:
    """Kodiert die Variable-Byte-Länge gemäß MQTT 3.1.1 Spezifikation."""
    out = bytearray()
    val = max(0, length)
    while True:
        encoded = val % 128
        val //= 128
        if val > 0:
            encoded |= 0x80
        out.append(encoded)
        if val <= 0:
            break
    return bytes(out)


def _encode_mqtt_str(text: str) -> bytes:
    raw = text.encode("utf-8")
    return struct.pack(">H", len(raw)) + raw


def build_mqtt_connect_packet(
    client_id: str = "wisi-s2d",
    username: str = "",
    password: str = "",
    keepalive_sec: int = 30,
) -> bytes:
    """Erstellt ein MQTT 3.1.1 CONNECT-Paket."""
    var_hdr = bytearray(b"\x00\x04MQTT\x04")
    flags = 0x02  # CleanSession
    if username:
        flags |= 0x80
        if password:
            flags |= 0x40
    var_hdr.append(flags)
    var_hdr.extend(struct.pack(">H", keepalive_sec))

    payload = bytearray(_encode_mqtt_str(client_id))
    if username:
        payload.extend(_encode_mqtt_str(username))
        if password:
            payload.extend(_encode_mqtt_str(password))

    body = bytes(var_hdr + payload)
    return b"\x10" + _encode_remaining_length(len(body)) + body


def build_mqtt_publish_packet(topic: str, message: bytes, retain: bool = True) -> bytes:
    """Erstellt ein MQTT 3.1.1 PUBLISH-Paket (QoS 0)."""
    fixed_hdr = 0x30 | (0x01 if retain else 0x00)
    body = _encode_mqtt_str(topic) + message
    return bytes([fixed_hdr]) + _encode_remaining_length(len(body)) + body


def publish_mqtt_messages(
    host: str,
    port: int,
    messages: list[tuple[str, str | bytes, bool]],
    *,
    username: str = "",
    password: str = "",
    client_id: str = "wisi-s2d-server",
    timeout: float = 3.0,
) -> tuple[bool, str]:
    """Verbindet kurzzeitig zum MQTT-Broker (v3.1.1) und publiziert alle Topics."""
    if not host:
        return False, "Kein MQTT-Broker konfiguriert"
    try:
        with socket.create_connection((host, port), timeout=timeout) as sock:
            sock.settimeout(timeout)
            sock.sendall(build_mqtt_connect_packet(client_id=client_id, username=username, password=password))
            connack = sock.recv(4)
            if len(connack) < 4 or connack[0] != 0x20 or connack[3] != 0x00:
                code = connack[3] if len(connack) >= 4 else -1
                return False, f"MQTT CONNACK abgelehnt (Code {code})"
            for topic, payload, retain in messages:
                raw = payload.encode("utf-8") if isinstance(payload, str) else payload
                sock.sendall(build_mqtt_publish_packet(topic, raw, retain=retain))
            sock.sendall(b"\xE0\x00")  # DISCONNECT
        return True, f"{len(messages)} MQTT-Nachricht(en) gesendet"
    except OSError as exc:
        return False, f"MQTT-Fehler ({host}:{port}): {exc}"


def send_webhook(url: str, event_type: str, title: str, message: str, data: dict[str, Any] | None = None) -> tuple[bool, str]:
    """Sendet an ntfy.sh (als Text + Header) oder als JSON an Home Assistant / generische Webhooks."""
    clean_url = url.strip()
    if not clean_url:
        return False, "Keine Webhook-URL konfiguriert"
    parsed = urllib.parse.urlparse(clean_url)
    if parsed.scheme not in ("http", "https"):
        return False, "Ungültiges URL-Schema"

    if "ntfy" in parsed.netloc.lower():
        req = urllib.request.Request(
            clean_url,
            data=message.encode("utf-8"),
            method="POST",
            headers={
                "Title": title.encode("ascii", errors="ignore").decode("ascii") or "WISI OR S2D",
                "Tags": "tv",
                "Content-Type": "text/plain; charset=utf-8",
            },
        )
    else:
        body = json.dumps(
            {"event": event_type, "title": title, "message": message, "timestamp": time.time(), "data": data or {}},
            ensure_ascii=False,
        ).encode("utf-8")
        req = urllib.request.Request(
            clean_url,
            data=body,
            method="POST",
            headers={"Content-Type": "application/json; charset=utf-8"},
        )
    try:
        with urllib.request.urlopen(req, timeout=4.0) as resp:
            return 200 <= resp.status < 300, f"HTTP {resp.status}"
    except Exception as exc:
        return False, f"Webhook-Fehler: {exc}"


def send_telegram(bot_token: str, chat_id: str, title: str, message: str) -> tuple[bool, str]:
    """Sendet eine Nachricht via Telegram Bot API sendMessage."""
    if not bot_token or not chat_id:
        return False, "Telegram Bot-Token oder Chat-ID fehlt"
    url = f"https://api.telegram.org/bot{bot_token.strip()}/sendMessage"
    payload = urllib.parse.urlencode({"chat_id": chat_id.strip(), "text": f"{title}\n{message}"}).encode("utf-8")
    req = urllib.request.Request(url, data=payload, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=4.0) as resp:
            return 200 <= resp.status < 300, f"Telegram HTTP {resp.status}"
    except Exception as exc:
        return False, f"Telegram-Fehler: {exc}"


class NotificationManager:
    """Asynchrone Ereignis-Benachrichtigungen & MQTT/Home-Assistant-Statusbrücke."""

    def __init__(self, manager: DongleManager) -> None:
        self.manager = manager
        self._discovery_sent = False

    def _should_send(self, event_type: str) -> bool:
        cfg = self.manager.settings_mgr.settings
        if event_type in ("recording_started", "recording_finished"):
            return cfg.notify_on_recording
        if event_type == "timer_conflict":
            return cfg.notify_on_conflict
        if event_type in ("dongle_connected", "dongle_disconnected"):
            return cfg.notify_on_connection
        return True

    def dispatch_sync(
        self,
        event_type: str,
        title: str,
        message: str,
        data: dict[str, Any] | None = None,
        force: bool = False,
    ) -> dict[str, Any]:
        """Versendet eine Benachrichtigung synchron über alle aktivierten Kanäle."""
        if not force and not self._should_send(event_type):
            return {"skipped": True}
        cfg = self.manager.settings_mgr.settings
        results: dict[str, Any] = {}

        if cfg.notify_webhook_url:
            ok, msg = send_webhook(cfg.notify_webhook_url, event_type, title, message, data=data)
            results["webhook"] = {"ok": ok, "message": msg}
            if not ok:
                log.debug("Webhook %s fehlgeschlagen: %s", event_type, msg)

        if cfg.notify_telegram_bot_token and cfg.notify_telegram_chat_id:
            ok, msg = send_telegram(cfg.notify_telegram_bot_token, cfg.notify_telegram_chat_id, title, message)
            results["telegram"] = {"ok": ok, "message": msg}
            if not ok:
                log.debug("Telegram %s fehlgeschlagen: %s", event_type, msg)

        if cfg.mqtt_broker_host:
            prefix = cfg.mqtt_topic_prefix or "wisi_s2d"
            state_payload = json.dumps(
                {
                    "connected": self.manager.is_connected(),
                    "recording": self.manager.recording_active,
                    "streaming": bool(self.manager.stream_stats.get("is_streaming")),
                    "channel": self.manager.stream_stats.get("channel_name", ""),
                    "signal_strength": self.manager.signal_strength,
                    "signal_quality": self.manager.signal_quality,
                    "last_event": event_type,
                },
                ensure_ascii=False,
            )
            event_payload = json.dumps(
                {"event": event_type, "title": title, "message": message, "ts": time.time()},
                ensure_ascii=False,
            )
            msgs: list[tuple[str, str | bytes, bool]] = [
                (f"{prefix}/state", state_payload, True),
                (f"{prefix}/event", event_payload, False),
            ]
            if cfg.mqtt_ha_discovery and not self._discovery_sent:
                msgs.extend(self._build_ha_discovery_messages(prefix))
                self._discovery_sent = True
            ok, msg = publish_mqtt_messages(
                cfg.mqtt_broker_host,
                cfg.mqtt_broker_port,
                msgs,
                username=cfg.mqtt_username,
                password=cfg.mqtt_password,
            )
            results["mqtt"] = {"ok": ok, "message": msg}
        return results

    @staticmethod
    def _build_ha_discovery_messages(prefix: str) -> list[tuple[str, str | bytes, bool]]:
        dev = {"identifiers": ["wisi_or_s2d"], "name": "WISI OR S2D", "manufacturer": "WISI"}
        rec_cfg = json.dumps({
            "name": "WISI Aufnahme aktiv",
            "unique_id": "wisi_s2d_recording",
            "state_topic": f"{prefix}/state",
            "value_template": "{{ 'ON' if value_json.recording else 'OFF' }}",
            "device": dev,
        })
        conn_cfg = json.dumps({
            "name": "WISI Dongle verbunden",
            "unique_id": "wisi_s2d_connected",
            "state_topic": f"{prefix}/state",
            "value_template": "{{ 'ON' if value_json.connected else 'OFF' }}",
            "device": dev,
        })
        return [
            ("homeassistant/binary_sensor/wisi_s2d_recording/config", rec_cfg, True),
            ("homeassistant/binary_sensor/wisi_s2d_connected/config", conn_cfg, True),
        ]

    def notify(
        self,
        event_type: str,
        title: str,
        message: str,
        data: dict[str, Any] | None = None,
    ) -> None:
        """Löst Benachrichtigung im Hintergrund aus (non-blocking)."""
        cfg = self.manager.settings_mgr.settings
        if not (cfg.notify_webhook_url or (cfg.notify_telegram_bot_token and cfg.notify_telegram_chat_id) or cfg.mqtt_broker_host):
            return
        if not self._should_send(event_type):
            return
        threading.Thread(
            target=self.dispatch_sync,
            args=(event_type, title, message, data),
            name=f"wisi-notify-{event_type}",
            daemon=True,
        ).start()
