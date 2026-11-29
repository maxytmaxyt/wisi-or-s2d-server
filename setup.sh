#!/usr/bin/env bash
# ==============================================================================
# setup.sh – Vollautomatisches Setup für WISI OR S2D auf Dell Mini-PC / Linux
#            (Debian 12/13, Ubuntu, Raspberry Pi OS)
#
# Direktstart per Einzeiler:
#   curl -fsSL https://raw.githubusercontent.com/maxytmaxyt/wisi-or-s2d-server/main/setup.sh | bash
#
# Richtet ein:
#   1. Repo-Klon/Update (falls per curl | bash außerhalb des Repos gestartet)
#   2. Systempakete (Python, venv, FFmpeg, Intel VA-API, NetworkManager, dnsmasq-base)
#   3. Isolierte Python-Umgebung (.venv) + wisi-s2d-client
#   4. Dual-Netzwerk (Standard für 2x LAN-Kabel, optional WLAN-Fallback):
#        - USB-zu-LAN-Adapter (oder WLAN): Heimnetz, Internet & Web-Oberfläche (DHCP-Client)
#        - Mainboard-LAN: Direktverbindung zum WISI-Dongle mit DHCP-Server (10.42.0.1/24)
#   5. Firewall-Freigabe (falls ufw/firewalld aktiv) + 24/7 systemd-Dienst (--auto-connect)
# ==============================================================================
set -euo pipefail

REPO_URL="https://github.com/maxytmaxyt/wisi-or-s2d-server.git"
REPO_DIR="${HOME}/wisi-or-s2d-server"
WIFI_SSID=""
WIFI_PASS=""
DONGLE_IF=""
HOME_IF=""
WIFI_IF=""
SKIP_NETWORK=0
AUTO_YES=0

while [[ $# -gt 0 ]]; do
    case "$1" in
        --wifi-ssid)  WIFI_SSID="${2:-}"; shift 2 ;;
        --wifi-pass)  WIFI_PASS="${2:-}"; shift 2 ;;
        --dongle-if|--lan-if) DONGLE_IF="${2:-}"; shift 2 ;;
        --home-if)    HOME_IF="${2:-}"; shift 2 ;;
        --wifi-if)    WIFI_IF="${2:-}"; shift 2 ;;
        --repo-dir)   REPO_DIR="${2:-}"; shift 2 ;;
        --no-network) SKIP_NETWORK=1; shift ;;
        -y|--yes)     AUTO_YES=1; shift ;;
        -h|--help)
            echo "Verwendung: curl -fsSL https://raw.githubusercontent.com/maxytmaxyt/wisi-or-s2d-server/main/setup.sh | bash"
            echo "       oder: ./setup.sh [Optionen]"
            echo ""
            echo "Optionen (bei curl-Pipe mit 'bash -s -- <Optionen>'):"
            echo "  --dongle-if IFACE  Mainboard-LAN zum WISI-Dongle (z. B. enp1s0)"
            echo "  --home-if IFACE    USB-LAN-Adapter / Heimnetz für Internet & Web-UI (z. B. enx...)"
            echo "  --lan-if IFACE     Alias für --dongle-if"
            echo "  --wifi-ssid NAME   WLAN-Name (optional, falls kein Heimnetz-LAN)"
            echo "  --wifi-pass PASS   WLAN-Passwort (optional)"
            echo "  --wifi-if IFACE    WLAN-Schnittstelle (optional)"
            echo "  --repo-dir DIR     Zielordner für Klon (Standard: ~/wisi-or-s2d-server)"
            echo "  --no-network       Netzwerkkonfiguration überspringen"
            echo "  -y, --yes          Alle Standardwerte ohne Rückfrage bestätigen"
            exit 0
            ;;
        *)
            echo "Unbekannte Option: $1" >&2
            exit 1
            ;;
    esac
done

run_root() {
    if [ "$(id -u)" -eq 0 ]; then
        "$@"
    else
        sudo "$@"
    fi
}

ask_tty() {
    local prompt="$1"
    local varname="$2"
    local default_val="${3:-}"
    local silent="${4:-0}"
    local val=""

    if [ "$AUTO_YES" -eq 1 ]; then
        printf -v "$varname" '%s' "$default_val"
        return 0
    fi

    if [ -r /dev/tty ]; then
        if [ "$silent" -eq 1 ]; then
            read -r -s -p "$prompt" val < /dev/tty || true
            echo "" > /dev/tty || true
        else
            read -r -p "$prompt" val < /dev/tty || true
        fi
    fi

    if [ -z "$val" ] && [ -n "$default_val" ]; then
        val="$default_val"
    fi
    printf -v "$varname" '%s' "$val"
}

# Ermitteln, ob lokal im geklonten Repo gestartet oder per 'curl ... | bash' gepiped
SELF_SOURCE="${BASH_SOURCE[0]:-}"
SCRIPT_DIR=""
if [ -n "$SELF_SOURCE" ] && [ -f "$SELF_SOURCE" ]; then
    CANDIDATE_DIR="$(cd "$(dirname "$SELF_SOURCE")" && pwd)"
    if [ -f "$CANDIDATE_DIR/pyproject.toml" ]; then
        SCRIPT_DIR="$CANDIDATE_DIR"
    fi
fi

if [ -z "$SCRIPT_DIR" ] && [ -f "$PWD/pyproject.toml" ] && [ -d "$PWD/src/wisi_s2d" ]; then
    SCRIPT_DIR="$PWD"
fi

if [ -z "$SCRIPT_DIR" ]; then
    echo "=== [0/4] Lade Repository nach '$REPO_DIR' ==="
    if ! command -v git >/dev/null 2>&1; then
        run_root apt-get update
        run_root apt-get install -y --no-install-recommends git ca-certificates
    fi
    if [ -d "$REPO_DIR/.git" ]; then
        echo "Repository existiert bereits – aktualisiere auf aktuellen Stand..."
        git -C "$REPO_DIR" pull --ff-only || true
    else
        git clone "$REPO_URL" "$REPO_DIR"
    fi
    SCRIPT_DIR="$REPO_DIR"
fi

cd "$SCRIPT_DIR"
CURRENT_USER="$(whoami)"
VENV_DIR="$SCRIPT_DIR/.venv"

is_usb_net_iface() {
    local dev="$1"
    local sys_dev=""
    sys_dev="$(readlink -f "/sys/class/net/${dev}/device" 2>/dev/null || true)"
    [[ "$sys_dev" == */usb* ]]
}

describe_iface() {
    local dev="$1"
    local bus="Mainboard/PCI"
    if is_usb_net_iface "$dev"; then
        bus="USB-LAN-Adapter"
    fi
    local state="down"
    if [[ -r "/sys/class/net/${dev}/operstate" ]]; then
        state="$(cat "/sys/class/net/${dev}/operstate" 2>/dev/null || echo unknown)"
    fi
    local ip4="-"
    ip4="$(ip -4 -o addr show dev "$dev" 2>/dev/null | awk '{print $4; exit}' || true)"
    ip4="${ip4:-keine IP}"
    printf "%-18s | %-16s | Link: %-7s | IP: %s" "$dev" "$bus" "$state" "$ip4"
}

echo "===================================================================="
echo "  WISI OR S2D – Mini-PC 24/7 Setup & Dual-LAN Direktverbindung"
echo "===================================================================="
echo "Projektordner: $SCRIPT_DIR"
echo "Benutzer:      $CURRENT_USER"
echo ""

echo "=== [1/4] Installiere Systempakete & FFmpeg (inkl. Intel VA-API) ==="
run_root apt-get update
run_root apt-get install -y --no-install-recommends \
    python3 python3-pip python3-venv git ffmpeg \
    i965-va-driver network-manager dnsmasq-base iproute2
run_root apt-get clean

# GPU-Zugriff (/dev/dri/renderD128) für Hardware-Transkodierung freischalten
for grp in render video; do
    if getent group "$grp" >/dev/null 2>&1; then
        run_root usermod -aG "$grp" "$CURRENT_USER" || true
    fi
done

# Hinweis: Falls früher das volle 'dnsmasq'-Paket installiert wurde,
# blockiert es Port 67 für NetworkManager-Shared-DHCP:
if systemctl is-active --quiet dnsmasq 2>/dev/null; then
    echo "Deaktiviere globales dnsmasq-Paket, damit NetworkManager DHCP auf LAN verwalten kann..."
    run_root systemctl disable --now dnsmasq || true
fi

echo ""
echo "=== [2/4] Richte Python-Umgebung (.venv) ein ==="
if [ ! -d "$VENV_DIR" ]; then
    python3 -m venv "$VENV_DIR"
fi
"$VENV_DIR/bin/python" -m pip install --no-cache-dir --upgrade pip
"$VENV_DIR/bin/pip" install --no-cache-dir -e "$SCRIPT_DIR"

echo ""
if [ "$SKIP_NETWORK" -eq 0 ]; then
    echo "=== [3/4] Richte Netzwerk ein (USB-LAN Internet/Web-UI + Mainboard-LAN Dongle) ==="
    run_root systemctl enable --now NetworkManager

    # Falls Debian netinst Schnittstellen in /etc/network/interfaces fest verdrahtet hat,
    # übernimmt NetworkManager sie erst nach Bereinigung.
    if [ -f /etc/network/interfaces ] && grep -Eq '^\s*(iface|auto|allow-hotplug)\s+(eth|en|wl)' /etc/network/interfaces; then
        echo ""
        echo "Hinweis: /etc/network/interfaces enthält manuelle Schnittstellen (typisch bei Debian-Server-Installation)."
        echo "Damit NetworkManager LAN & DHCP sauber verwalten kann, sollten diese dort entfernt werden."
        MIGRATE_IF=""
        ask_tty "Backup anlegen (/etc/network/interfaces.bak) und an NetworkManager übergeben? [J/n] " MIGRATE_IF "J"
        if [[ ! "$MIGRATE_IF" =~ ^[Nn]$ ]]; then
            run_root cp /etc/network/interfaces /etc/network/interfaces.bak
            run_root tee /etc/network/interfaces > /dev/null << 'EOF'
# Verwaltet durch NetworkManager (Backup unter /etc/network/interfaces.bak)
source /etc/network/interfaces.d/*

auto lo
iface lo inet loopback
EOF
            if [ -f /etc/NetworkManager/NetworkManager.conf ]; then
                run_root sed -i 's/managed=false/managed=true/g' /etc/NetworkManager/NetworkManager.conf || true
            fi
            run_root systemctl restart NetworkManager
            sleep 2
        fi
    fi

    # Ethernet-Schnittstellen über NetworkManager einsammeln und nach Mainboard vs. USB sortieren
    mapfile -t ALL_ETH < <(nmcli -t -f DEVICE,TYPE device 2>/dev/null | awk -F: '$2=="ethernet"{print $1}' || true)
    ONBOARD_ETH=()
    USB_ETH=()
    for dev in "${ALL_ETH[@]}"; do
        if is_usb_net_iface "$dev"; then
            USB_ETH+=("$dev")
        else
            ONBOARD_ETH+=("$dev")
        fi
    done

    if [ -z "$WIFI_IF" ]; then
        WIFI_IF="$(nmcli -t -f DEVICE,TYPE device 2>/dev/null | awk -F: '$2=="wifi"{print $1; exit}' || true)"
    fi

    echo ""
    echo "Erkannte Ethernet-Schnittstellen (${#ALL_ETH[@]}):"
    for dev in "${ALL_ETH[@]}"; do
        echo "  - $(describe_iface "$dev")"
    done
    if [ -n "$WIFI_IF" ]; then
        echo "  - $WIFI_IF (WLAN)"
    fi

    # Standardvorschläge: Mainboard-LAN -> Dongle, USB-LAN -> Heimnetz/Internet/Web-UI
    if [ -z "$DONGLE_IF" ]; then
        if [ "${#ONBOARD_ETH[@]}" -ge 1 ]; then
            DONGLE_IF="${ONBOARD_ETH[0]}"
        elif [ "${#ALL_ETH[@]}" -ge 1 ]; then
            DONGLE_IF="${ALL_ETH[0]}"
        fi
    fi

    if [ -z "$HOME_IF" ]; then
        if [ "${#USB_ETH[@]}" -ge 1 ]; then
            HOME_IF="${USB_ETH[0]}"
        elif [ "${#ALL_ETH[@]}" -ge 2 ]; then
            for dev in "${ALL_ETH[@]}"; do
                if [ "$dev" != "$DONGLE_IF" ]; then
                    HOME_IF="$dev"
                    break
                fi
            done
        fi
    fi

    # --- 1) Heimnetz / Internet / Web-UI (USB-zu-LAN-Adapter) ---
    if [ -n "$HOME_IF" ]; then
        echo ""
        INPUT_HOME=""
        ask_tty "LAN-Schnittstelle für INTERNET & WEB-OBERFLÄCHE (USB-LAN-Adapter) [$HOME_IF]: " INPUT_HOME "$HOME_IF"
        if [ -n "$INPUT_HOME" ]; then
            HOME_IF="$INPUT_HOME"
        fi

        CUR_HOME_CON="$(nmcli -t -f DEVICE,STATE,CONNECTION device 2>/dev/null | awk -F: -v dev="$HOME_IF" '$1==dev && $2=="connected"{print $3; exit}' || true)"
        if [ -n "$CUR_HOME_CON" ]; then
            echo "Heimnetz-LAN '$HOME_IF' ist bereits verbunden ('$CUR_HOME_CON') – stelle DHCP-AutoConnect & Priorität sicher..."
            run_root nmcli connection modify "$CUR_HOME_CON" \
                ipv4.method auto \
                ipv4.never-default no \
                ipv4.route-metric 100 \
                connection.autoconnect yes \
                connection.autoconnect-priority 100 || true
        else
            echo "Konfiguriere '$HOME_IF' als Heimnetz-/Internet-Port (DHCP-Client)..."
            run_root nmcli connection delete wisi-home-lan 2>/dev/null || true
            run_root nmcli connection add type ethernet ifname "$HOME_IF" con-name wisi-home-lan \
                ipv4.method auto \
                ipv4.never-default no \
                ipv4.route-metric 100 \
                connection.autoconnect yes \
                connection.autoconnect-priority 100
            run_root nmcli connection up wisi-home-lan || echo "Hinweis: Netzwerkkabel am USB-LAN-Adapter ggf. noch nicht eingesteckt – startet automatisch beim Anstecken."
        fi
    fi

    # --- Optional: WLAN (nur falls gewünscht oder kein USB-LAN vorhanden) ---
    if [ -n "$WIFI_IF" ]; then
        CONFIGURE_WIFI=0
        if [ -z "$HOME_IF" ] || [ -n "$WIFI_SSID" ]; then
            CONFIGURE_WIFI=1
        fi
        CUR_WIFI="$(nmcli -t -f DEVICE,STATE,CONNECTION device 2>/dev/null | awk -F: -v dev="$WIFI_IF" '$1==dev && $2=="connected"{print $3; exit}' || true)"
        if [ "$CONFIGURE_WIFI" -eq 1 ] && [ -n "$CUR_WIFI" ] && [ -z "$WIFI_SSID" ]; then
            echo "WLAN ($WIFI_IF) ist bereits verbunden mit: $CUR_WIFI"
            CHANGE_WIFI=""
            ask_tty "WLAN neu einrichten oder ändern? [j/N] " CHANGE_WIFI "N"
            if [[ ! "$CHANGE_WIFI" =~ ^[JjYy]$ ]]; then
                CONFIGURE_WIFI=0
            fi
        fi

        if [ "$CONFIGURE_WIFI" -eq 1 ]; then
            if [ -z "$WIFI_SSID" ] && [ "$AUTO_YES" -eq 0 ]; then
                echo "Suche verfügbare WLAN-Netze auf $WIFI_IF..."
                nmcli device wifi rescan ifname "$WIFI_IF" 2>/dev/null || true
                sleep 2
                nmcli -f IN-USE,SSID,SIGNAL,SECURITY device wifi list ifname "$WIFI_IF" || true
                echo ""
                ask_tty "WLAN-Name (SSID, leer lassen zum Überspringen): " WIFI_SSID ""
            fi
            if [ -n "$WIFI_SSID" ]; then
                if [ -z "$WIFI_PASS" ]; then
                    ask_tty "WLAN-Passwort für '$WIFI_SSID': " WIFI_PASS "" 1
                fi
                echo "Verbinde $WIFI_IF mit '$WIFI_SSID'..."
                run_root nmcli device wifi connect "$WIFI_SSID" password "$WIFI_PASS" ifname "$WIFI_IF"
                run_root nmcli connection modify "$WIFI_SSID" connection.autoconnect yes 2>/dev/null || true
            fi
        fi
    elif [ -z "$HOME_IF" ]; then
        echo "Hinweis: Weder USB-LAN-Adapter noch WLAN für Heimnetz/Internet erkannt!"
    fi

    # --- 2) Mainboard-LAN Direktverbindung zum WISI-Dongle (DHCP-Server 10.42.0.1/24) ---
    CONFIGURE_LAN=1
    if [ -z "$HOME_IF" ] && [ -z "$WIFI_IF" ] && [ "${#ALL_ETH[@]}" -le 1 ] && [ -n "$DONGLE_IF" ]; then
        echo ""
        echo "ACHTUNG: Es wurde weder ein zweiter USB-LAN-Adapter noch WLAN erkannt!"
        echo "Wenn du '$DONGLE_IF' jetzt auf die Direktverbindung zum Dongle (10.42.0.1/24) umstellst,"
        echo "ist der Mini-PC danach nicht mehr über das Heimnetz erreichbar (SSH bricht ab)."
        FORCE_LAN=""
        ask_tty "Trotzdem '$DONGLE_IF' als direkten Dongle-Port einrichten? [j/N] " FORCE_LAN "N"
        if [[ ! "$FORCE_LAN" =~ ^[JjYy]$ ]]; then
            CONFIGURE_LAN=0
            echo "Dongle-LAN-Umstellung übersprungen. Stecke zuerst den USB-LAN-Adapter an und starte ./setup.sh erneut."
        fi
    fi

    if [ "$CONFIGURE_LAN" -eq 1 ] && [ -n "$DONGLE_IF" ]; then
        echo ""
        INPUT_DONGLE=""
        ask_tty "LAN-Schnittstelle für DIREKTVERBINDUNG ZUM DONGLE (Mainboard-LAN) [$DONGLE_IF]: " INPUT_DONGLE "$DONGLE_IF"
        if [ -n "$INPUT_DONGLE" ]; then
            DONGLE_IF="$INPUT_DONGLE"
        fi

        if [ -n "$HOME_IF" ] && [ "$DONGLE_IF" = "$HOME_IF" ]; then
            echo "FEHLER: Dongle-LAN und Heimnetz-LAN dürfen nicht dieselbe Schnittstelle ('$DONGLE_IF') sein!" >&2
            exit 1
        fi

        # Bestehende DHCP-Client-Profile auf dem Dongle-Port deaktivieren, damit nur wisi-dongle-lan greift
        while IFS=: read -r cname cdev; do
            if [ "$cdev" = "$DONGLE_IF" ] && [ "$cname" != "wisi-dongle-lan" ] && [ -n "$cname" ]; then
                echo "Deaktiviere AutoConnect auf altem Profil '$cname' für $DONGLE_IF..."
                run_root nmcli connection modify "$cname" connection.autoconnect no 2>/dev/null || true
            fi
        done < <(nmcli -t -f NAME,DEVICE connection show 2>/dev/null || true)

        echo "Konfiguriere '$DONGLE_IF' als direkten Dongle-Port (DHCP-Server 10.42.0.1/24, ohne Default-Gateway)..."
        run_root nmcli connection delete wisi-dongle-lan 2>/dev/null || true
        run_root nmcli connection add type ethernet ifname "$DONGLE_IF" con-name wisi-dongle-lan \
            ipv4.method shared \
            ipv4.addresses 10.42.0.1/24 \
            ipv4.never-default yes \
            ipv6.method ignore \
            connection.autoconnect yes \
            connection.autoconnect-priority 100
        run_root nmcli connection up wisi-dongle-lan || echo "Hinweis: Dongle-Kabel noch nicht gesteckt – Verbindung startet automatisch beim Einstecken."
    elif [ -z "$DONGLE_IF" ]; then
        echo "Warnung: Keine Ethernet-Schnittstelle für den Dongle gefunden! Bitte später manuell mit nmcli einrichten."
    fi
else
    echo "=== [3/4] Netzwerkkonfiguration übersprungen (--no-network) ==="
fi

echo ""
echo "=== [4/4] Richte Firewall-Freigabe & 24/7 systemd Hintergrund-Dienst ein ==="

# Falls eine Firewall (ufw oder firewalld) aktiv ist, Port 8888/tcp für das Heimnetz freigeben
if command -v ufw >/dev/null 2>&1 && run_root ufw status 2>/dev/null | grep -qi "Status: active"; then
    if [ -n "$HOME_IF" ]; then
        echo "Öffne Port 8888/tcp in UFW auf Heimnetz-Schnittstelle '$HOME_IF'..."
        run_root ufw allow in on "$HOME_IF" to any port 8888 proto tcp comment "WISI OR S2D Web UI" || true
    else
        echo "Öffne Port 8888/tcp in UFW..."
        run_root ufw allow 8888/tcp comment "WISI OR S2D Web UI" || true
    fi
fi
if command -v firewall-cmd >/dev/null 2>&1 && systemctl is-active --quiet firewalld 2>/dev/null; then
    echo "Öffne Port 8888/tcp in firewalld..."
    run_root firewall-cmd --permanent --add-port=8888/tcp || true
    run_root firewall-cmd --reload || true
fi

SERVICE_FILE="/etc/systemd/system/wisi-server.service"

run_root tee "$SERVICE_FILE" > /dev/null << EOF
[Unit]
Description=WISI OR S2D DVB-over-IP 24/7 Web Control Center
After=network-online.target NetworkManager.service
Wants=network-online.target

[Service]
Type=simple
User=$CURRENT_USER
WorkingDirectory=$SCRIPT_DIR
Environment=PYTHONUNBUFFERED=1
Environment=PYTHONPATH=$SCRIPT_DIR/src
ExecStart=$VENV_DIR/bin/python -m wisi_s2d.cli.ui --host 0.0.0.0 --port 8888 --no-browser --auto-connect
Restart=always
RestartSec=5
StandardOutput=journal
StandardError=journal

[Install]
WantedBy=multi-user.target
EOF

run_root systemctl daemon-reload
run_root systemctl enable wisi-server.service
run_root systemctl restart wisi-server.service

sleep 2
HOME_IP=""
if [ -n "$HOME_IF" ]; then
    HOME_IP="$(ip -4 -o addr show dev "$HOME_IF" 2>/dev/null | awk '{split($4,a,"/"); print a[1]; exit}' || true)"
fi
if [ -z "$HOME_IP" ]; then
    HOME_IP="$(hostname -I 2>/dev/null | tr ' ' '\n' | grep -v '^10\.42\.0\.' | grep -v '^127\.' | head -n1 || true)"
fi
if [ -z "$HOME_IP" ]; then
    HOME_IP="$(hostname -I 2>/dev/null | awk '{print $1}' || echo 'localhost')"
fi

echo ""
echo "===================================================================="
echo "  Fertig! Der WISI OR S2D 24/7 Server läuft im Hintergrund."
echo "===================================================================="
echo "  Web-Dashboard:      http://${HOME_IP}:8888  (Bind: 0.0.0.0:8888)"
echo "  M3U-Senderliste:    http://${HOME_IP}:8888/playlist.m3u"
echo "  Heimnetz / Internet:${HOME_IF:+ $HOME_IF (DHCP-Client)}${WIFI_IF:+ / WLAN $WIFI_IF}"
echo "  Dongle-LAN-Port:    ${DONGLE_IF:-LAN} -> 10.42.0.1/24 (DHCP-Server aktiv)"
echo ""
echo "  Dienst prüfen:      sudo systemctl status wisi-server"
echo "  Live-Logs:          sudo journalctl -u wisi-server -f"
echo "  Dongle-IP prüfen:   cat /var/lib/NetworkManager/dnsmasq-*.leases"
echo "===================================================================="
