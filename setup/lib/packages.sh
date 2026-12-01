#!/usr/bin/env bash
# ==============================================================================
# setup/lib/packages.sh – OS-spezifische Paket- & Treiberinstallation
# ==============================================================================

_install_debian_packages() {
    run_sudo apt-get update

    local pkgs=(
        python3
        python3-pip
        python3-venv
        git
        ffmpeg
        network-manager
        dnsmasq-base
        iproute2
        curl
        ca-certificates
        avahi-daemon
        ethtool
    )

    # Intel VA-API Hardware-Transkodierung nur auf x86-Systemen installieren
    if [ "$OS_ARCH" = "x86_64" ] || [ "$OS_ARCH" = "i686" ]; then
        if apt-cache show i965-va-driver-shaders >/dev/null 2>&1; then
            pkgs+=(i965-va-driver-shaders)
        elif apt-cache show i965-va-driver >/dev/null 2>&1; then
            pkgs+=(i965-va-driver)
        fi
        if apt-cache show intel-media-va-driver >/dev/null 2>&1; then
            pkgs+=(intel-media-va-driver)
        fi
        if apt-cache show vainfo >/dev/null 2>&1; then
            pkgs+=(vainfo)
        fi
    fi

    run_sudo apt-get install -y --no-install-recommends "${pkgs[@]}"
    run_sudo apt-get clean
}

_install_fedora_packages() {
    local pkg_mgr="dnf"
    has_cmd dnf || pkg_mgr="yum"

    local pkgs=(
        python3
        python3-pip
        git
        NetworkManager
        dnsmasq
        iproute
        curl
        ca-certificates
        avahi-daemon
        ethtool
    )

    if "$pkg_mgr" info ffmpeg >/dev/null 2>&1; then
        pkgs+=(ffmpeg)
    elif "$pkg_mgr" info ffmpeg-free >/dev/null 2>&1; then
        pkgs+=(ffmpeg-free)
    else
        log_warn "Weder 'ffmpeg' noch 'ffmpeg-free' in den aktiven Repositories gefunden (Browser-Transkodierung ggf. manuell über RPM Fusion nachrüsten)."
    fi

    if [ "$OS_ARCH" = "x86_64" ]; then
        if "$pkg_mgr" info libva-intel-driver >/dev/null 2>&1; then
            pkgs+=(libva-intel-driver)
        fi
        if "$pkg_mgr" info intel-media-driver >/dev/null 2>&1; then
            pkgs+=(intel-media-driver)
        fi
    fi

    run_sudo "$pkg_mgr" install -y "${pkgs[@]}"
}

_install_arch_packages() {
    local pkgs=(
        python
        python-pip
        git
        ffmpeg
        networkmanager
        dnsmasq
        iproute2
        curl
        ca-certificates
        avahi-daemon
        ethtool
    )

    if [ "$OS_ARCH" = "x86_64" ]; then
        pkgs+=(libva-intel-driver intel-media-driver)
    fi

    run_sudo pacman -Sy --noconfirm --needed "${pkgs[@]}"
}

_install_suse_packages() {
    run_sudo zypper --non-interactive install \
        python3 python3-pip git ffmpeg NetworkManager dnsmasq iproute2 curl ca-certificates
}

_install_alpine_packages() {
    run_sudo apk add --no-cache \
        python3 py3-pip git ffmpeg iproute2 curl ca-certificates bash
    log_warn "Alpine Linux erkannt: NetworkManager/systemd-Automatik wird übersprungen."
}

_install_macos_packages() {
    if ! has_cmd brew; then
        die "Homebrew ('brew') wurde nicht gefunden. Bitte zuerst Homebrew installieren: https://brew.sh"
    fi
    brew install python@3 git ffmpeg
    log_info "macOS erkannt: Systemd und NetworkManager-LAN-Setup werden übersprungen."
}

install_os_packages() {
    log_step "[1/4] Installiere Systempakete für '$OS_FAMILY' ($OS_ARCH)"

    case "$OS_FAMILY" in
        debian) _install_debian_packages ;;
        fedora) _install_fedora_packages ;;
        arch)   _install_arch_packages ;;
        suse)   _install_suse_packages ;;
        alpine) _install_alpine_packages ;;
        macos)  _install_macos_packages ;;
        *)
            log_warn "Unbekanntes OS ('$OS_PRETTY') – prüfe vorhandene Werkzeuge..."
            has_cmd python3 || die "python3 fehlt und Paketmanager wurde nicht erkannt."
            has_cmd git || die "git fehlt und Paketmanager wurde nicht erkannt."
            has_cmd ffmpeg || log_warn "ffmpeg fehlt – Browser-Transkodierung und MP4-Export stehen nicht zur Verfügung."
            ;;
    esac

    # GPU-Zugriff (/dev/dri/renderD128) für Hardware-Transkodierung freischalten (Linux)
    if [ "$OS_KERNEL" = "Linux" ]; then
        local grp
        for grp in render video; do
            if getent group "$grp" >/dev/null 2>&1; then
                run_sudo usermod -aG "$grp" "$TARGET_USER" || true
            fi
        done

        # Falls früher das volle 'dnsmasq'-Paket installiert wurde,
        # blockiert es Port 67 für NetworkManager-Shared-DHCP:
        if [ "$HAS_SYSTEMD" -eq 1 ] && systemctl is-active --quiet dnsmasq 2>/dev/null; then
            log_info "Deaktiviere globales dnsmasq-Paket, damit NetworkManager DHCP auf LAN verwalten kann..."
            run_sudo systemctl disable --now dnsmasq || true
        fi
    fi

    log_ok "Systempakete eingerichtet."
}
