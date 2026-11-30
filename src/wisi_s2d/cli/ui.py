"""Startet die Web-Benutzeroberfläche des WISI OR S2D Clients."""
from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Sequence
from pathlib import Path

_src = str(Path(__file__).resolve().parents[2])
_pkg = str(Path(__file__).resolve().parent)
sys.path = [p for p in sys.path if Path(p).resolve() != Path(_pkg).resolve()]
if _src not in sys.path:
    sys.path.insert(0, _src)
if not __package__:
    __package__ = "wisi_s2d.cli"

from ..protocol import protocol
from ..web.app import run_ui


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ip", default=protocol.DEFAULT_IP, help="Standard-IP des Dongles")
    parser.add_argument("--host", default="0.0.0.0", help="Webserver Bind-Host (Standard: 0.0.0.0 für Heimnetzwerk)")
    parser.add_argument("--port", type=int, default=8888, help="Webserver Port (Standard: 8888)")
    parser.add_argument("--no-browser", action="store_true", help="Browser nicht automatisch öffnen")
    parser.add_argument(
        "--auto-connect",
        action="store_true",
        help="Beim Start automatisch nach dem Dongle suchen und verbinden",
    )
    parser.add_argument(
        "--no-dongle-proxy",
        action="store_true",
        help="Virtuellen Dongle-Proxy (TCP 8802 / UDP 8800 für TV2Smart/WISI App) deaktivieren",
    )
    parser.add_argument(
        "--no-satip",
        action="store_true",
        help="SAT>IP-Server (SSDP + RTSP/RTP) beim Start deaktivieren",
    )
    parser.add_argument(
        "--https-port",
        type=int,
        default=8443,
        help="Lokaler HTTPS-Port neben HTTP (Standard: 8443)",
    )
    parser.add_argument(
        "--no-https",
        action="store_true",
        help="Parallelen lokalen HTTPS-Server deaktivieren",
    )
    parser.add_argument(
        "--password",
        default=None,
        help="Optionales UI-Passwort für Zugriff außerhalb des geschützten LANs",
    )
    args = parser.parse_args(argv)

    if args.password:
        os.environ["WISI_UI_PASSWORD"] = str(args.password)

    try:
        if args.no_satip or args.no_https or args.https_port != 8443:
            run_ui(
                host=args.host,
                port=args.port,
                dongle_ip=args.ip,
                open_browser=not args.no_browser,
                auto_connect=args.auto_connect,
                dongle_proxy=not args.no_dongle_proxy,
                satip=not args.no_satip,
                https_port=args.https_port,
                https_enabled=not args.no_https,
            )
        else:
            run_ui(
                host=args.host,
                port=args.port,
                dongle_ip=args.ip,
                open_browser=not args.no_browser,
                auto_connect=args.auto_connect,
                dongle_proxy=not args.no_dongle_proxy,
            )
        return 0
    except (KeyboardInterrupt, SystemExit):
        return 0
    except Exception as exc:
        print(f"Fehler beim Starten der Benutzeroberfläche: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
