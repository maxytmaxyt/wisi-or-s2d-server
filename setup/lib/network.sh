#!/usr/bin/env bash
# ==============================================================================
# setup/lib/network.sh – Netzwerk-Setup (WLAN Heimnetz + LAN Direkt zum Dongle)
# ==============================================================================

_migrate_debian_ifupdown() {
    if [ -f /etc/network/interfaces ] && grep -Eq '^\s*(iface|auto|allow-hotplug)\s+(eth|en|wl)' /etc/network/interfaces; then
        echo ""
        log_warn "/etc/network/interfaces enthält manuelle Schnittstellen (typisch bei Debian-Server-Installation)."
        log_info "Damit NetworkManager WLAN & LAN-DHCP verwalten kann, sollten diese dort entfernt werden."

        if prompt_confirm "Backup anlegen (/etc/network/interfaces.bak) und an NetworkManager übergeben? [J/n] " "y"; then
            run_sudo cp /etc/network/interfaces /etc/network/interfaces.bak
            run_sudo tee /etc/network/interfaces > /dev/null << 'EOF'
# Verwaltet durch NetworkManager (Backup unter /etc/network/interfaces.bak)
source /etc/network/interfaces.d/*

auto lo
iface lo inet loopback
EOF
            if [ -f /etc/NetworkManager/NetworkManager.conf ]; then
                run_sudo sed -i 's/managed=false/managed=true/g' /etc/NetworkManager/NetworkManager.conf || true
            fi
            if [ "$HAS_SYSTEMD" -eq 1 ]; then
                run_sudo systemctl restart NetworkManager
                sleep 2
            fi
        fi
    fi
}

setup_network() {
    if [ "${SKIP_NETWORK:-0}" -eq 1 ]; then
        log_step "[3/4] Netzwerkkonfiguration übersprungen (--no-network)"
        return 0
    fi

    if [ "$OS_KERNEL" != "Linux" ] || ! has_cmd nmcli; then
        log_step "[3/4] Netzwerkkonfiguration übersprungen (kein Linux/NetworkManager verfügbar)"
        return 0
    fi

    log_step "[3/4] Richte Netzwerk ein (WLAN Heimnetz + LAN Direkt zum Dongle)"

    if [ "$HAS_SYSTEMD" -eq 1 ]; then
        run_sudo systemctl enable --now NetworkManager
    fi

    _migrate_debian_ifupdown

    # --- WLAN zum Heimnetz/Router ---
    if [ -z "$WIFI_IF" ]; then
        WIFI_IF="$(nmcli -t -f DEVICE,TYPE device 2>/dev/null | awk -F: '$2=="wifi"{print $1; exit}' || true)"
    fi

    if [ -n "$WIFI_IF" ]; then
        local cur_wifi=""
        cur_wifi="$(nmcli -t -f DEVICE,STATE,CONNECTION device 2>/dev/null | awk -F: -v dev="$WIFI_IF" '$1==dev && $2=="connected"{print $3; exit}' || true)"
        local configure_wifi=1

        if [ -n "$cur_wifi" ] && [ -z "$WIFI_SSID" ]; then
            log_info "WLAN ($WIFI_IF) ist bereits verbunden mit: $cur_wifi"
            if ! prompt_confirm "WLAN neu einrichten oder ändern? [j/N] " "n"; then
                configure_wifi=0
            fi
        fi

        if [ "$configure_wifi" -eq 1 ]; then
            if [ -z "$WIFI_SSID" ] && [ "${NON_INTERACTIVE:-0}" -eq 0 ]; then
                log_info "Suche verfügbare WLAN-Netze auf $WIFI_IF..."
                nmcli device wifi rescan ifname "$WIFI_IF" 2>/dev/null || true
                sleep 2
                nmcli -f IN-USE,SSID,SIGNAL,SECURITY device wifi list ifname "$WIFI_IF" || true
                echo ""
                prompt_input WIFI_SSID "WLAN-Name (SSID, leer lassen zum Überspringen): " ""
            fi

            if [ -n "$WIFI_SSID" ]; then
                if [ -z "$WIFI_PASS" ]; then
                    prompt_secret WIFI_PASS "WLAN-Passwort für '$WIFI_SSID': "
                fi
                log_info "Verbinde $WIFI_IF mit '$WIFI_SSID'..."
                run_sudo nmcli device wifi connect "$WIFI_SSID" password "$WIFI_PASS" ifname "$WIFI_IF"
                run_sudo nmcli connection modify "$WIFI_SSID" connection.autoconnect yes 2>/dev/null || true
            fi
        fi
    else
        log_info "Keine WLAN-Schnittstelle gefunden (bei reinem LAN-Mini-PC ggf. USB-WLAN-Stick oder Switch/zweiten LAN-Adapter nutzen)."
    fi

    # --- LAN Direktverbindung zum WISI Dongle (DHCP-Server im 10.42.0.0/24 Subnetz) ---
    local eth_count
    eth_count="$(nmcli -t -f DEVICE,TYPE device 2>/dev/null | awk -F: '$2=="ethernet"{c++} END{print c+0}')"
    if [ -z "$LAN_IF" ]; then
        if [ "$eth_count" -ge 2 ]; then
            LAN_IF="$(nmcli -t -f DEVICE,TYPE device 2>/dev/null | awk -F: '$2=="ethernet"{print $1}' | tail -n1 || true)"
        else
            LAN_IF="$(nmcli -t -f DEVICE,TYPE device 2>/dev/null | awk -F: '$2=="ethernet"{print $1; exit}' || true)"
        fi
    fi

    local configure_lan=1
    if [ -z "$WIFI_IF" ] && [ "$eth_count" -le 1 ] && [ -n "$LAN_IF" ]; then
        echo ""
        log_warn "Es ist weder WLAN noch ein zweiter LAN-Adapter erkannt worden!"
        log_warn "Wenn '$LAN_IF' auf die Direktverbindung zum Dongle (10.42.0.1/24) umgestellt wird,"
        log_warn "ist der Mini-PC danach nicht mehr über das Heimnetz erreichbar (SSH bricht ab)."
        if ! prompt_confirm "Trotzdem '$LAN_IF' als direkten Dongle-Port einrichten? [j/N] " "n"; then
            configure_lan=0
            log_info "LAN-Umstellung übersprungen. Nutze alternativ einen Switch im Heimnetz oder starte mit --lan-if / USB-WLAN erneut."
        fi
    fi

    if [ "$configure_lan" -eq 1 ] && [ -n "$LAN_IF" ]; then
        echo ""
        prompt_input LAN_IF "LAN-Schnittstelle für Direktverbindung zum WISI-Dongle [$LAN_IF]: " "$LAN_IF"
        log_info "Konfiguriere $LAN_IF als direkten Dongle-Port (DHCP-Server 10.42.0.1/24)..."
        run_sudo nmcli connection delete wisi-dongle-lan 2>/dev/null || true
        run_sudo nmcli connection add type ethernet ifname "$LAN_IF" con-name wisi-dongle-lan \
            ipv4.method shared \
            ipv4.addresses 10.42.0.1/24 \
            ipv6.method ignore \
            connection.autoconnect yes \
            connection.autoconnect-priority 100
        run_sudo nmcli connection up wisi-dongle-lan || log_warn "Kabel noch nicht gesteckt – Verbindung startet automatisch beim Einstecken."
    elif [ -z "$LAN_IF" ]; then
        log_warn "Keine Ethernet-Schnittstelle gefunden! Bitte später manuell mit nmcli einrichten."
    fi
}
