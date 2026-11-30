#!/usr/bin/env bash
# ==============================================================================
# offline_install.sh – Komplettes Offline-Setup & Update vom USB-Stick
# Installiert mitgeführte Debian-13-.deb-Pakete, lokale Python-3.13-Wheels,
# kopiert den sauberen Quellcode nach /root/wisi-or-s2d-server, prüft Tests
# und startet den 24/7 systemd-Dienst neu (0 Internetzugriff benötigt).
# ==============================================================================
set -euo pipefail

BUNDLE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_SRC="$BUNDLE_DIR/repo"
WHEELS_DIR="$BUNDLE_DIR/wheels"
DEBS_DIR="$BUNDLE_DIR/debs"
TARGET_DIR="${1:-}"

if [ -z "$TARGET_DIR" ]; then
    for cand in "/root/wisi-or-s2d-server" "$HOME/wisi-or-s2d-server" "$HOME/wisi-s2d-client"; do
        if [ -d "$cand" ]; then
            TARGET_DIR="$cand"
            break
        fi
    done
    [ -n "$TARGET_DIR" ] || TARGET_DIR="/root/wisi-or-s2d-server"
fi

if [ "$(id -u)" -ne 0 ]; then
    if command -v sudo >/dev/null 2>&1; then
        exec sudo bash "$0" "$TARGET_DIR"
    fi
    echo "[ERR] Bitte als root oder mit sudo ausführen." >&2
    exit 1
fi

[ -d "$REPO_SRC/src" ] || { echo "[ERR] $REPO_SRC/src nicht gefunden." >&2; exit 1; }

echo "=== [1/5] Prüfe & installiere fehlende Offline-.deb-Pakete ==="
if [ -d "$DEBS_DIR" ] && ls "$DEBS_DIR"/*.deb >/dev/null 2>&1; then
    REQUIRED_PKGS=(avahi-daemon ffmpeg vainfo i965-va-driver intel-media-va-driver python3-venv python3-pip git curl ca-certificates network-manager dnsmasq-base iproute2)
    ANY_MISSING=0
    for pkg in "${REQUIRED_PKGS[@]}"; do
        st="$(dpkg-query -W -f='${Status}' "$pkg" 2>/dev/null || true)"
        if [ "$st" != "install ok installed" ]; then
            ANY_MISSING=1
            echo "  Fehlendes Paket erkannt: $pkg"
        fi
    done
    if [ "$ANY_MISSING" -eq 1 ]; then
        INSTALL_LIST=()
        for deb in "$DEBS_DIR"/*.deb; do
            pname="$(dpkg-deb -f "$deb" Package 2>/dev/null || true)"
            pver="$(dpkg-deb -f "$deb" Version 2>/dev/null || true)"
            cur_st="$(dpkg-query -W -f='${Status}' "$pname" 2>/dev/null || true)"
            cur_ver="$(dpkg-query -W -f='${Version}' "$pname" 2>/dev/null || true)"
            if [ "$cur_st" != "install ok installed" ]; then
                INSTALL_LIST+=("$deb")
            elif [ -n "$cur_ver" ] && [ -n "$pver" ] && dpkg --compare-versions "$pver" gt "$cur_ver"; then
                INSTALL_LIST+=("$deb")
            fi
        done
        if [ "${#INSTALL_LIST[@]}" -gt 0 ]; then
            echo "  Installiere ${#INSTALL_LIST[@]} fehlende/neuere .deb-Pakete …"
            DEBIAN_FRONTEND=noninteractive dpkg -i --force-depends "${INSTALL_LIST[@]}" || true
            DEBIAN_FRONTEND=noninteractive dpkg --configure -a || true
            apt-get install -f -y --no-download >/dev/null 2>&1 || true
        fi
    else
        echo "  Alle benötigten Debian-Pakete sind bereits installiert."
    fi
fi

echo "=== [2/5] Synchronisiere Code sauber nach $TARGET_DIR ==="
mkdir -p "$TARGET_DIR"
# Alte Code-Ordner gezielt ersetzen, damit keine veralteten Dateien (z. B. altes player.js) übrig bleiben
rm -rf "$TARGET_DIR/src" "$TARGET_DIR/setup" "$TARGET_DIR/scripts" "$TARGET_DIR/tests" "$TARGET_DIR/research"
cp -a "$REPO_SRC/." "$TARGET_DIR/"
cd "$TARGET_DIR"
sed -i 's/\r$//' *.sh setup/*.sh setup/lib/*.sh scripts/*.sh 2>/dev/null || true
chmod +x update.sh setup.sh setup/main.sh setup/lib/*.sh scripts/*.sh 2>/dev/null || true

echo "=== [3/5] Richte Python .venv offline über Wheels ein ==="
if [ ! -x "$TARGET_DIR/.venv/bin/python" ]; then
    python3 -m venv "$TARGET_DIR/.venv"
fi
VENV_PY="$TARGET_DIR/.venv/bin/python"
if [ -d "$WHEELS_DIR" ] && ls "$WHEELS_DIR"/*.whl >/dev/null 2>&1; then
    "$VENV_PY" -m pip install --no-index --find-links="$WHEELS_DIR" --upgrade pip setuptools wheel >/dev/null
    "$VENV_PY" -m pip install --no-index --find-links="$WHEELS_DIR" --no-build-isolation --upgrade cryptography starlette uvicorn >/dev/null
    "$VENV_PY" -m pip install --no-index --find-links="$WHEELS_DIR" --no-build-isolation --no-deps -e "$TARGET_DIR" >/dev/null
    echo "  Offline-Wheels installiert."
fi

echo "=== [4/5] Führe Test-Suite aus ==="
"$VENV_PY" -m unittest discover -s tests -q
echo "  Alle Tests bestanden!"

echo "=== [5/5] Aktiviere Avahi (.local) & starte wisi-server ==="
if command -v systemctl >/dev/null 2>&1; then
    if systemctl list-unit-files | grep -q '^avahi-daemon\.service'; then
        systemctl enable --now avahi-daemon >/dev/null 2>&1 || true
    fi
    if [ ! -f /etc/systemd/system/wisi-server.service ]; then
        cat > /etc/systemd/system/wisi-server.service << EOF
[Unit]
Description=WISI OR S2D DVB-over-IP 24/7 Web Control Center
After=network-online.target NetworkManager.service
Wants=network-online.target

[Service]
Type=simple
User=root
WorkingDirectory=$TARGET_DIR
Environment=PYTHONUNBUFFERED=1
Environment=PYTHONPATH=$TARGET_DIR/src
ExecStart=$VENV_PY -m wisi_s2d.cli.ui --host 0.0.0.0 --port 8888 --no-browser --auto-connect
Restart=always
RestartSec=5
StandardOutput=journal
StandardError=journal

[Install]
WantedBy=multi-user.target
EOF
        systemctl daemon-reload
        systemctl enable wisi-server.service
    fi
    systemctl restart wisi-server.service
    sleep 2
    systemctl --no-pager -l status wisi-server | head -n 12 || true
fi

HOME_IP="$(hostname -I 2>/dev/null | tr ' ' '\n' | grep -vE '^(10\.42\.0\.|127\.)' | head -n1 || echo localhost)"
MDNS_HOST="$(hostname 2>/dev/null || echo wisi-tv).local"
echo ""
echo "===================================================================="
echo "  Offline-Installation erfolgreich abgeschlossen!"
echo "  HTTP Dashboard:  http://${HOME_IP}:8888"
echo "  HTTPS Dashboard: https://${MDNS_HOST}:8443 (https://${HOME_IP}:8443)"
echo "  iOS App + CA:    http://${HOME_IP}:8888/wisi-s2d.mobileconfig?https=1"
echo "===================================================================="
curl -fsS --max-time 3 http://127.0.0.1:8888/api/status | head -c 350 || true
echo ""
