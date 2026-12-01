#!/usr/bin/env bash
# ==============================================================================
# setup/lib/power.sh – Power-Knopf -> Energie sparen, RTC-Timer-Wake & WoL
# ==============================================================================

_wisi_power_priv() {
    if [ "$(id -u)" -eq 0 ]; then
        "$@"
    elif command -v sudo >/dev/null 2>&1; then
        sudo "$@"
    else
        "$@"
    fi
}

setup_power_management() {
    local repo_dir="${1:-${REPO_DIR:-/root/wisi-or-s2d-server}}"
    local venv_py="${2:-${VENV_DIR:-$repo_dir/.venv}/bin/python}"
    [ -x "$venv_py" ] || venv_py="$(command -v python3 || echo python3)"

    if [ "$(uname -s)" != "Linux" ] || ! command -v systemctl >/dev/null 2>&1 || [ ! -d /run/systemd/system ]; then
        return 0
    fi

    echo "  Richte Energie-sparen (Aus-Knopf, RTC-Wake & Wake-on-LAN) ein..."
    _wisi_power_priv mkdir -p /etc/systemd/logind.conf.d /usr/lib/systemd/system-sleep /etc/systemd/system

    # 1) Hardware-Aus-Knopf -> Suspend (kurz), Poweroff (lang), Sleep-Inhibitor achten
    _wisi_power_priv tee /etc/systemd/logind.conf.d/99-wisi-power.conf >/dev/null <<'EOF'
[Login]
HandlePowerKey=suspend
HandlePowerKeyLongPress=poweroff
HandleSuspendKey=suspend
PowerKeyIgnoreInhibited=no
IdleAction=ignore
EOF
    _wisi_power_priv systemctl reload systemd-logind.service >/dev/null 2>&1 \
        || _wisi_power_priv systemctl kill -s HUP systemd-logind.service >/dev/null 2>&1 || true

    # 2) Wake-on-LAN dauerhaft für kabelgebundene NICs + ACPI PME aktivieren
    if command -v nmcli >/dev/null 2>&1; then
        while IFS= read -r uuid; do
            [ -n "$uuid" ] || continue
            _wisi_power_priv nmcli connection modify "$uuid" 802-3-ethernet.wake-on-lan magic,unicast >/dev/null 2>&1 \
                || _wisi_power_priv nmcli connection modify "$uuid" 802-3-ethernet.wake-on-lan magic >/dev/null 2>&1 || true
        done < <(nmcli -t -f UUID,TYPE connection show 2>/dev/null | awk -F: '$2=="802-3-ethernet"{print $1}')
    fi

    _wisi_power_priv tee /etc/systemd/system/wisi-wol.service >/dev/null <<'EOF'
[Unit]
Description=WISI OR S2D Wake-on-LAN & PCIe Wakeup
After=network-pre.target NetworkManager.service
Wants=network.target

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/bin/sh -c 'for d in /sys/class/net/*; do i="${d##*/}"; [ "$i" = "lo" ] && continue; [ -w "$d/device/power/wakeup" ] && echo enabled > "$d/device/power/wakeup" 2>/dev/null || true; if command -v ethtool >/dev/null 2>&1; then ethtool -s "$i" wol ug 2>/dev/null || ethtool -s "$i" wol g 2>/dev/null || true; fi; done'

[Install]
WantedBy=multi-user.target
EOF

    # 3) Synchroner Sleep-Hook (kein Background '&', da systemd KillMode=control-group nutzt)
    _wisi_power_priv tee /usr/lib/systemd/system-sleep/wisi-power >/dev/null <<EOF
#!/bin/sh
case "\$1" in
  pre)
    "$venv_py" -m wisi_s2d.web.power --sync-rtc "$repo_dir/recordings/timers.json" >/dev/null 2>&1 || true
    ;;
  post)
    for d in /sys/class/net/*; do
      i="\${d##*/}"
      [ "\$i" = "lo" ] && continue
      [ -w "\$d/device/power/wakeup" ] && echo enabled > "\$d/device/power/wakeup" 2>/dev/null || true
      if command -v ethtool >/dev/null 2>&1; then
        ethtool -s "\$i" wol ug 2>/dev/null || ethtool -s "\$i" wol g 2>/dev/null || true
      fi
    done
    ;;
esac
exit 0
EOF
    _wisi_power_priv chmod 0755 /usr/lib/systemd/system-sleep/wisi-power

    # 4) Eigene Post-Suspend-Unit für zuverlässigen HTTP-Resume-Ping außerhalb des Sleep-Cgroups
    _wisi_power_priv tee /etc/systemd/system/wisi-resume.service >/dev/null <<'EOF'
[Unit]
Description=WISI OR S2D Post-Resume Dongle Reconnect
After=suspend.target hibernate.target hybrid-sleep.target suspend-then-hibernate.target network-online.target
Wants=network-online.target

[Service]
Type=oneshot
ExecStart=-/usr/bin/curl -fsS --max-time 4 --retry 3 --retry-delay 1 --retry-connrefused -X POST http://127.0.0.1:8888/api/power/resumed

[Install]
WantedBy=suspend.target hibernate.target hybrid-sleep.target suspend-then-hibernate.target
EOF
    _wisi_power_priv systemctl daemon-reload >/dev/null 2>&1 || true
    _wisi_power_priv systemctl enable --now wisi-wol.service >/dev/null 2>&1 || true
    _wisi_power_priv systemctl enable wisi-resume.service >/dev/null 2>&1 || true
}

if [ "${BASH_SOURCE[0]:-}" = "$0" ]; then
    set -euo pipefail
    setup_power_management "${1:-/root/wisi-or-s2d-server}" "${2:-}"
fi
