#!/usr/bin/env bash
# ==============================================================================
# setup/main.sh – Zentralskript & One-Line-Bootstrap für WISI OR S2D Server
#
# Einzeiler (lädt per curl, klont automatisch das Repo, erkennt das OS
# und richtet Systempakete, Python .venv, Netzwerk & systemd-Dienst ein):
#   curl -fsSL https://raw.githubusercontent.com/maxytmaxyt/wisi-s2d-client/main/setup/main.sh | bash
# ==============================================================================
set -euo pipefail

DEFAULT_REPO_URL="https://github.com/maxytmaxyt/wisi-s2d-client.git"
DEFAULT_BRANCH="main"

REPO_URL="$DEFAULT_REPO_URL"
REPO_BRANCH="$DEFAULT_BRANCH"
INSTALL_DIR=""
WIFI_SSID=""
WIFI_PASS=""
LAN_IF=""
WIFI_IF=""
SKIP_NETWORK=0
SKIP_SERVICE=0
NON_INTERACTIVE=0
BOOTSTRAPPED=0

ORIG_ARGS=("$@")

_usage() {
    cat << 'EOF'
Verwendung: setup/main.sh [Optionen]
  --dir PFAD           Zielordner beim Klonen (Standard: ~/wisi-s2d-client)
  --repo URL           Git-Repository-URL
  --branch NAME        Git-Branch (Standard: main)
  --wifi-ssid NAME     WLAN-Name (optional, sonst interaktiv)
  --wifi-pass PASS     WLAN-Passwort (optional, sonst interaktiv)
  --lan-if IFACE       Ethernet-Schnittstelle für Dongle (z. B. enp1s0)
  --wifi-if IFACE      WLAN-Schnittstelle (z. B. wlp2s0)
  --no-network         Netzwerkkonfiguration überspringen
  --no-service         systemd-Dienst nicht einrichten
  --non-interactive    Keine interaktiven Rückfragen (Standardwerte verwenden)
  -h, --help           Diese Hilfe anzeigen
EOF
}

while [ $# -gt 0 ]; do
    case "$1" in
        --dir)             INSTALL_DIR="${2:-}"; shift 2 ;;
        --repo)            REPO_URL="${2:-}"; shift 2 ;;
        --branch)          REPO_BRANCH="${2:-}"; shift 2 ;;
        --wifi-ssid)       WIFI_SSID="${2:-}"; shift 2 ;;
        --wifi-pass)       WIFI_PASS="${2:-}"; shift 2 ;;
        --lan-if)          LAN_IF="${2:-}"; shift 2 ;;
        --wifi-if)         WIFI_IF="${2:-}"; shift 2 ;;
        --no-network)      SKIP_NETWORK=1; shift ;;
        --no-service)      SKIP_SERVICE=1; shift ;;
        --non-interactive) NON_INTERACTIVE=1; shift ;;
        --bootstrapped)    BOOTSTRAPPED=1; shift ;;
        -h|--help)
            _usage
            exit 0
            ;;
        *)
            echo "Unbekannte Option: $1" >&2
            _usage >&2
            exit 1
            ;;
    esac
done

# Prüfen, ob wir bereits aus einem geklonten Repo-Ordner (setup/main.sh) heraus laufen
_SCRIPT_PATH="${BASH_SOURCE[0]:-}"
_SCRIPT_DIR=""
if [ -n "$_SCRIPT_PATH" ] && [ -f "$_SCRIPT_PATH" ]; then
    _SCRIPT_DIR="$(cd "$(dirname "$_SCRIPT_PATH")" && pwd)"
fi

if [ -z "$_SCRIPT_DIR" ] || [ ! -f "$_SCRIPT_DIR/lib/common.sh" ] || [ ! -f "$_SCRIPT_DIR/../pyproject.toml" ]; then
    # Remote-Bootstrap-Modus (z. B. curl ... | bash): zuerst git prüfen, Repo klonen, dann lokal starten
    if [ "$BOOTSTRAPPED" -eq 1 ]; then
        echo "[ERR] Bootstrap fehlgeschlagen: setup/lib/common.sh im Zielordner nicht gefunden." >&2
        exit 1
    fi

    _run_priv() {
        if [ "$(id -u)" -eq 0 ]; then
            "$@"
        elif command -v sudo >/dev/null 2>&1; then
            sudo "$@"
        else
            echo "[ERR] Bitte als root oder mit sudo ausführen: $*" >&2
            exit 1
        fi
    }

    _target_user="${SUDO_USER:-$(whoami)}"
    if [ "$_target_user" = "root" ] && [ -n "${SUDO_USER:-}" ]; then
        _target_user="$SUDO_USER"
    fi
    _target_home="$HOME"
    if command -v getent >/dev/null 2>&1; then
        _h="$(getent passwd "$_target_user" 2>/dev/null | cut -d: -f6 || true)"
        [ -n "$_h" ] && _target_home="$_h"
    fi

    if [ -z "$INSTALL_DIR" ]; then
        INSTALL_DIR="$_target_home/wisi-s2d-client"
    fi

    echo "===================================================================="
    echo "  WISI OR S2D – Remote-Bootstrap"
    echo "===================================================================="
    echo "  Repository: $REPO_URL ($REPO_BRANCH)"
    echo "  Zielordner: $INSTALL_DIR"
    echo ""

    if ! command -v git >/dev/null 2>&1; then
        echo "  [INFO] 'git' wird nachinstalliert..."
        if command -v apt-get >/dev/null 2>&1; then
            _run_priv apt-get update && _run_priv apt-get install -y --no-install-recommends git ca-certificates
        elif command -v dnf >/dev/null 2>&1; then
            _run_priv dnf install -y git ca-certificates
        elif command -v yum >/dev/null 2>&1; then
            _run_priv yum install -y git ca-certificates
        elif command -v pacman >/dev/null 2>&1; then
            _run_priv pacman -Sy --noconfirm --needed git ca-certificates
        elif command -v zypper >/dev/null 2>&1; then
            _run_priv zypper --non-interactive install git ca-certificates
        elif command -v apk >/dev/null 2>&1; then
            _run_priv apk add --no-cache git ca-certificates bash
        elif command -v brew >/dev/null 2>&1; then
            brew install git
        else
            echo "[ERR] 'git' fehlt und kein unterstützter Paketmanager gefunden." >&2
            exit 1
        fi
    fi

    if [ -d "$INSTALL_DIR/.git" ]; then
        echo "  [INFO] Vorhandenes Repository wird aktualisiert..."
        git -C "$INSTALL_DIR" fetch origin "$REPO_BRANCH" --depth 1 || true
        git -C "$INSTALL_DIR" pull --ff-only origin "$REPO_BRANCH" \
            || echo "  [WARN] git pull nicht möglich (lokale Änderungen?) – fahre mit vorhandenem Stand fort."
    elif [ -e "$INSTALL_DIR" ]; then
        echo "[ERR] Zielordner '$INSTALL_DIR' existiert bereits, ist aber kein Git-Repository. Bitte --dir PFAD angeben." >&2
        exit 1
    else
        echo "  [INFO] Klone Repository nach $INSTALL_DIR..."
        git clone --branch "$REPO_BRANCH" --depth 1 "$REPO_URL" "$INSTALL_DIR"
    fi

    if [ "$(id -u)" -eq 0 ] && [ "$_target_user" != "root" ]; then
        chown -R "$_target_user":"$_target_user" "$INSTALL_DIR" || true
    fi

    chmod +x "$INSTALL_DIR/setup/main.sh" "$INSTALL_DIR"/setup/lib/*.sh 2>/dev/null || true

    # Bei 'curl ... | bash' ist stdin die Pipe; für interaktive Prompts auf /dev/tty umleiten
    if [ ! -t 0 ] && [ -r /dev/tty ]; then
        exec bash "$INSTALL_DIR/setup/main.sh" --bootstrapped "${ORIG_ARGS[@]}" < /dev/tty
    else
        exec bash "$INSTALL_DIR/setup/main.sh" --bootstrapped "${ORIG_ARGS[@]}"
    fi
fi

# ------------------------------------------------------------------------------
# Lokaler Ausführungsmodus (im geklonten Repository)
# ------------------------------------------------------------------------------
REPO_DIR="$(cd "$_SCRIPT_DIR/.." && pwd)"
VENV_DIR="$REPO_DIR/.venv"

# shellcheck source=lib/common.sh
. "$_SCRIPT_DIR/lib/common.sh"
# shellcheck source=lib/os_detect.sh
. "$_SCRIPT_DIR/lib/os_detect.sh"
# shellcheck source=lib/packages.sh
. "$_SCRIPT_DIR/lib/packages.sh"
# shellcheck source=lib/python_env.sh
. "$_SCRIPT_DIR/lib/python_env.sh"
# shellcheck source=lib/network.sh
. "$_SCRIPT_DIR/lib/network.sh"
# shellcheck source=lib/service.sh
. "$_SCRIPT_DIR/lib/service.sh"
# shellcheck source=lib/power.sh
. "$_SCRIPT_DIR/lib/power.sh"

TARGET_USER="$(resolve_target_user)"
TARGET_HOME="$(resolve_user_home "$TARGET_USER")"

echo "===================================================================="
echo "  WISI OR S2D – Modulares Multi-OS 24/7 Setup"
echo "===================================================================="
echo "  Projektordner: $REPO_DIR"
echo "  Benutzer:      $TARGET_USER"
echo ""

detect_os
install_os_packages
install_python_app
setup_network
setup_power_management "$REPO_DIR" "$VENV_DIR/bin/python"
setup_systemd_service
