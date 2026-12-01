#!/usr/bin/env bash
# ==============================================================================
# build_deb.sh – Baut ein installierbares Debian .deb-Paket in dist/
# Nutzung: bash scripts/build_deb.sh [VERSION]
# ==============================================================================
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VERSION="${1:-0.3.0}"
ARCH="all"
PKG_NAME="wisi-or-s2d-server"
STAGE="$ROOT_DIR/dist/${PKG_NAME}_${VERSION}_${ARCH}"
OUT_DEB="$ROOT_DIR/dist/${PKG_NAME}_${VERSION}_${ARCH}.deb"

if ! command -v dpkg-deb >/dev/null 2>&1; then
    echo "[ERR] dpkg-deb wird auf diesem System für den .deb-Bau benötigt." >&2
    exit 1
fi

rm -rf "$STAGE"
mkdir -p "$STAGE/DEBIAN" "$STAGE/opt/$PKG_NAME" "$STAGE/etc/systemd/system" "$STAGE/usr/local/bin"

cp -a "$ROOT_DIR/src" "$ROOT_DIR/setup" "$ROOT_DIR/scripts" "$ROOT_DIR/pyproject.toml" "$ROOT_DIR/README.md" "$STAGE/opt/$PKG_NAME/"

cat > "$STAGE/DEBIAN/control" <<EOF
Package: $PKG_NAME
Version: $VERSION
Section: video
Priority: optional
Architecture: $ARCH
Maintainer: maxytmaxyt <noreply@github.com>
Depends: python3 (>= 3.11), python3-venv, python3-cryptography, ffmpeg, avahi-daemon, curl
Description: WISI OR S2D DVB-over-IP Control Center & SAT>IP Server
 Web-UI, Safari HLS, lokales HTTPS, SAT>IP RTSP/RTP und App-Proxy.
EOF

cat > "$STAGE/etc/systemd/system/wisi-server.service" <<'EOF'
[Unit]
Description=WISI OR S2D DVB-over-IP 24/7 Web Control Center
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
WorkingDirectory=/opt/wisi-or-s2d-server
Environment=PYTHONUNBUFFERED=1
Environment=PYTHONPATH=/opt/wisi-or-s2d-server/src
ExecStart=/opt/wisi-or-s2d-server/.venv/bin/python -m wisi_s2d.cli.ui --host 0.0.0.0 --port 8888 --no-browser --auto-connect
AmbientCapabilities=CAP_NET_BIND_SERVICE
CapabilityBoundingSet=CAP_NET_BIND_SERVICE
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF

cat > "$STAGE/DEBIAN/postinst" <<'EOF'
#!/usr/bin/env bash
set -e
APP_DIR="/opt/wisi-or-s2d-server"
if [ ! -x "$APP_DIR/.venv/bin/python" ]; then
    python3 -m venv "$APP_DIR/.venv"
fi
"$APP_DIR/.venv/bin/pip" install --quiet --no-deps -e "$APP_DIR" || true
if command -v systemctl >/dev/null 2>&1 && [ -d /run/systemd/system ]; then
    systemctl daemon-reload || true
    systemctl enable --now avahi-daemon wisi-server.service || true
fi
EOF
chmod 0755 "$STAGE/DEBIAN/postinst"

cat > "$STAGE/DEBIAN/prerm" <<'EOF'
#!/usr/bin/env bash
set -e
if [ "$1" = "remove" ] && command -v systemctl >/dev/null 2>&1 && [ -d /run/systemd/system ]; then
    systemctl stop wisi-server.service || true
    systemctl disable wisi-server.service || true
fi
EOF
chmod 0755 "$STAGE/DEBIAN/prerm"

dpkg-deb --build "$STAGE" "$OUT_DEB"
rm -rf "$STAGE"
echo "Debian-Paket erstellt: $OUT_DEB"
