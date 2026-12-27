"""
auth.py – Optionaler UI-/API-Passwortschutz & Token-Middleware
===============================================================
Standardmäßig DEAKTIVIERT, sodass das lokale Heimnetz ohne Konfiguration
funktioniert. Wird aktiv, sobald WISI_UI_PASSWORD / --password gesetzt oder
ein Passwort in settings.json konfiguriert ist.
"""
from __future__ import annotations

import hashlib
import hmac
import html
import os
import time
from typing import TYPE_CHECKING

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, RedirectResponse, Response

from .settings_mgr import verify_password

if TYPE_CHECKING:
    from .settings_mgr import SettingsManager

COOKIE_NAME = "wisi_session"
_SESSION_SECRET = os.urandom(32)
_PUBLIC_PATHS = {
    "/login",
    "/api/auth/login",
    "/api/auth/status",
    "/manifest.webmanifest",
    "/clip/manifest.webmanifest",
    "/sw.js",
    "/icon-180.png",
    "/icon-192.png",
    "/icon-512.png",
    "/apple-touch-icon.png",
    "/wisi-local-ca.crt",
    "/wisi-s2d.mobileconfig",
    "/.well-known/apple-app-site-association",
    "/satip/desc.xml",
}


def is_auth_enabled(settings_mgr: SettingsManager) -> bool:
    return bool(os.environ.get("WISI_UI_PASSWORD") or settings_mgr.settings.ui_password_hash)


def check_credentials(password: str, settings_mgr: SettingsManager) -> bool:
    env_pw = os.environ.get("WISI_UI_PASSWORD", "")
    if env_pw and hmac.compare_digest(password, env_pw):
        return True
    stored = settings_mgr.settings.ui_password_hash
    return bool(stored and verify_password(password, stored))


def sign_session_cookie(ttl_sec: int = 86400 * 7) -> str:
    exp = str(int(time.time()) + ttl_sec)
    sig = hmac.new(_SESSION_SECRET, exp.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{exp}.{sig}"


def verify_session_cookie(token: str) -> bool:
    if not token or "." not in token:
        return False
    exp_str, sig = token.split(".", 1)
    try:
        if int(exp_str) < int(time.time()):
            return False
    except ValueError:
        return False
    expected = hmac.new(_SESSION_SECRET, exp_str.encode("ascii"), hashlib.sha256).hexdigest()
    return hmac.compare_digest(sig, expected)


def sign_stream_token(ttl_sec: int = 43200) -> str:
    """Erstellt einen signierten Kurzzeit-Token (?st=...) für HLS/AirPlay/VLC ohne Browser-Cookie."""
    exp = str(int(time.time()) + ttl_sec)
    payload = f"st.{exp}".encode("ascii")
    sig = hmac.new(_SESSION_SECRET, payload, hashlib.sha256).hexdigest()[:32]
    return f"{exp}.{sig}"


def verify_stream_token(token: str) -> bool:
    if not token or "." not in token:
        return False
    exp_str, sig = token.split(".", 1)
    try:
        if int(exp_str) < int(time.time()):
            return False
    except ValueError:
        return False
    payload = f"st.{exp_str}".encode("ascii")
    expected = hmac.new(_SESSION_SECRET, payload, hashlib.sha256).hexdigest()[:32]
    return hmac.compare_digest(sig, expected)


def _is_media_path(path: str) -> bool:
    return path.startswith(("/api/hls/", "/api/stream/", "/api/recordings/")) or path in (
        "/playlist.m3u",
        "/playlist.m3u8",
        "/xmltv.xml",
        "/epg.xml",
        "/xmltv.xml.gz",
        "/discover.json",
        "/lineup_status.json",
        "/lineup.json",
    )


def _has_valid_api_token(request: Request, settings_mgr: SettingsManager) -> bool:
    expected = os.environ.get("WISI_UI_TOKEN") or settings_mgr.settings.api_token
    if not expected:
        return False
    q_tok = request.query_params.get("token", "")
    if q_tok and hmac.compare_digest(q_tok, expected):
        return True
    auth_hdr = request.headers.get("authorization", "")
    if auth_hdr.lower().startswith("bearer "):
        return hmac.compare_digest(auth_hdr[7:].strip(), expected)
    return False


def render_login_page(error: str = "") -> str:
    err_html = f'<p class="err">{html.escape(error)}</p>' if error else ""
    return (
        "<!DOCTYPE html><html lang='de'><head><meta charset='UTF-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>WISI OR S2D – Anmeldung</title>"
        "<style>@keyframes reveal{from{opacity:0;transform:translateY(10px) scale(.98)}to{opacity:1;transform:none}}"
        "body{margin:0;background:#0e121b radial-gradient(ellipse 80% 360px at 50% -80px,rgba(25,172,235,.12),transparent 70%);"
        "color:#eaf0f8;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',system-ui,sans-serif;display:grid;place-items:center;min-height:100vh}"
        "form{background:linear-gradient(180deg,#181f2c,#141a26);border:1px solid rgba(160,185,220,.14);border-radius:16px;padding:28px;"
        "width:min(360px,90vw);display:flex;flex-direction:column;gap:13px;box-shadow:inset 0 1px 0 rgba(255,255,255,.06),0 18px 42px -12px rgba(0,0,0,.7);"
        "animation:reveal .24s cubic-bezier(.22,1,.36,1) both}"
        "h1{margin:0;font-size:18px;letter-spacing:-.02em}input,button{padding:10px 13px;border-radius:9px;font-size:14px;transition:all .15s ease}"
        "input{background:#1b2333;border:1px solid rgba(160,185,220,.16);color:#fff;outline:none}"
        "input:focus{border-color:#20b4f3;box-shadow:0 0 0 3px rgba(32,180,243,.16)}"
        "button{background:linear-gradient(180deg,#29baf7,#149be0);color:#09101a;font-weight:700;cursor:pointer;border:0}"
        "button:hover{filter:brightness(1.07)}button:active{transform:scale(.98)}"
        ".err{color:#fda4af;background:rgba(235,64,78,.14);border:1px solid rgba(235,64,78,.32);padding:8px 10px;border-radius:8px;margin:0;font-size:13px}</style></head><body>"
        "<form method='post' action='/api/auth/login'><h1>WISI OR S2D</h1>"
        "<p style='margin:0;color:#8f9eb3;font-size:13px'>DVB-S2 Control Center · Anmeldung erforderlich</p>"
        f"{err_html}<input type='password' name='password' placeholder='Server-Passwort eingeben…' autofocus required>"
        "<button type='submit'>Anmelden</button></form></body></html>"
    )


class OptionalAuthMiddleware(BaseHTTPMiddleware):
    """Lässt alle Anfragen durch, außer ein Passwort wurde konfiguriert."""

    def __init__(self, app, settings_mgr: SettingsManager) -> None:
        super().__init__(app)
        self.settings_mgr = settings_mgr

    async def dispatch(self, request: Request, call_next) -> Response:
        if not is_auth_enabled(self.settings_mgr):
            return await call_next(request)
        path = request.url.path
        if path in _PUBLIC_PATHS or path.startswith(("/static/", "/api/logo/")):
            return await call_next(request)
        if path in ("/player_api.php", "/get.php", "/xmltv.php") or path.startswith(("/live/", "/movie/")):
            return await call_next(request)
        if path == "/api/power/resumed" and request.client and request.client.host in ("127.0.0.1", "::1"):
            return await call_next(request)
        cookie = request.cookies.get(COOKIE_NAME, "")
        if verify_session_cookie(cookie) or _has_valid_api_token(request, self.settings_mgr):
            return await call_next(request)
        if _is_media_path(path) and verify_stream_token(request.query_params.get("st", "")):
            return await call_next(request)
        if path.startswith("/api/") or path == "/metrics":
            return JSONResponse({"success": False, "message": "Authentifizierung erforderlich"}, status_code=401)
        return RedirectResponse(url="/login", status_code=302)
