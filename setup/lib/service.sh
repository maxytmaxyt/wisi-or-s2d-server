#!/usr/bin/env bash
# ==============================================================================
# setup/lib/service.sh – 24/7 systemd-Dienst einrichten & Zusammenfassung
# ==============================================================================

_detect_home_ip() {
    local ip=""
    if has_cmd hostname; then
        ip="$(hostname -I 2>/dev/null | tr ' ' '\n' | grep -v '^10\.42\.0\.' | grep -v '^127\.' | head -n1 || true)"
        if [ -z "$ip" ]; then
            ip="$(hostname -I 2>/dev/null | awk '{print $1}' || true)"
        fi
    fi
    echo "${ip:-localhost}"
}

setup_systemd_service() {
    if [ "${SKIP_SERVICE:-0}" -eq 1 ]; then
        log_step "[4/4] systemd-Dienst übersprungen (--no-service)"
        return 0
    fi

    if [ "$OS_KERNEL" != "Linux" ] || [ "$HAS_SYSTEMD" -ne 1 ]; then
        log_step "[4/4] systemd-Dienst übersprungen (kein systemd aktiv)"
        echo ""
        echo "  Starte den Server manuell mit:"
        echo "    $VENV_DIR/bin/wisi-ui --host 0.0.0.0 --port 8888 --no-browser --auto-connect"
        return 0
    fi

    log_step "[4/4] Richte 24/7 systemd Hintergrund-Dienst ein"
    local service_file="/etc/systemd/system/wisi-server.service"

    run_sudo tee "$service_file" > /dev/null << EOF
[Unit]
Description=WISI OR S2D DVB-over-IP 24/7 Web Control Center
After=network-online.target NetworkManager.service
Wants=network-online.target
StartLimitIntervalSec=0

[Service]
Type=simple
User=$TARGET_USER
WorkingDirectory=$REPO_DIR
Environment=PYTHONUNBUFFERED=1
Environment=PYTHONPATH=$REPO_DIR/src
ExecStart=$VENV_DIR/bin/python -m wisi_s2d.cli.ui --host 0.0.0.0 --port 8888 --no-browser --auto-connect
AmbientCapabilities=CAP_NET_BIND_SERVICE
CapabilityBoundingSet=CAP_NET_BIND_SERVICE
Restart=always
RestartSec=5
WatchdogSec=90
TimeoutStopSec=15
OOMScoreAdjust=-500
LimitNOFILE=4096
StandardOutput=journal
StandardError=journal

[Install]
WantedBy=multi-user.target
EOF

    run_sudo systemctl daemon-reload
    run_sudo systemctl enable wisi-server.service
    run_sudo systemctl restart wisi-server.service

    if [ "$HAS_SYSTEMD" -eq 1 ] && systemctl list-unit-files | grep -q '^avahi-daemon\.service'; then
        run_sudo systemctl enable --now avahi-daemon >/dev/null 2>&1 || true
    fi

    sleep 2
    local home_ip mdns_host
    home_ip="$(_detect_home_ip)"
    mdns_host="$(hostname 2>/dev/null || echo 'wisi-tv').local"

    echo ""
    echo "===================================================================="
    echo "  Fertig! Der WISI OR S2D 24/7 Server läuft im Hintergrund."
    echo "===================================================================="
    echo "  Installationspfad:  $REPO_DIR"
    echo "  Web-Dashboard HTTP: http://${home_ip}:8888"
    echo "  Web-Dashboard HTTPS:https://${mdns_host}:8443 (oder https://${home_ip}:8443)"
    echo "  Root-CA / iOS-App:  http://${home_ip}:8888/wisi-s2d.mobileconfig?https=1"
    echo "  M3U-Senderliste:    http://${home_ip}:8888/playlist.m3u"
    if [ "${SKIP_NETWORK:-0}" -eq 0 ]; then
        echo "  Dongle-LAN-Subnetz: 10.42.0.1/24 (DHCP-Server aktiv auf ${LAN_IF:-LAN})"
    fi
    echo ""
    echo "  Dienst prüfen:      sudo systemctl status wisi-server"
    echo "  Live-Logs:          sudo journalctl -u wisi-server -f"
    echo "  Dongle-IP prüfen:   cat /var/lib/NetworkManager/dnsmasq-*.leases"
    echo "===================================================================="
}
