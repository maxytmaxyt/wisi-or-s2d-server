#!/usr/bin/env bash
# ==============================================================================
# setup/lib/os_detect.sh – Betriebssystem-, Architektur- & Hardware-Erkennung
# ==============================================================================

OS_KERNEL=""
OS_ARCH=""
OS_ID="unknown"
OS_ID_LIKE=""
OS_VERSION=""
OS_PRETTY="Unknown"
OS_FAMILY="unknown"
IS_RASPBERRY_PI=0
HAS_INTEL_DRI=0
HAS_SYSTEMD=0

detect_os() {
    OS_KERNEL="$(uname -s 2>/dev/null || echo unknown)"
    OS_ARCH="$(uname -m 2>/dev/null || echo unknown)"

    if [ "$OS_KERNEL" = "Darwin" ]; then
        OS_FAMILY="macos"
        OS_ID="macos"
        OS_VERSION="$(sw_vers -productVersion 2>/dev/null || echo unknown)"
        OS_PRETTY="macOS ${OS_VERSION}"
    elif [ -f /etc/os-release ]; then
        # shellcheck disable=SC1091
        . /etc/os-release
        OS_ID="${ID:-unknown}"
        OS_ID_LIKE="${ID_LIKE:-}"
        OS_VERSION="${VERSION_ID:-}"
        OS_PRETTY="${PRETTY_NAME:-${NAME:-$OS_ID}}"

        case " $OS_ID $OS_ID_LIKE " in
            *" debian "*|*" ubuntu "*|*" raspbian "*)
                OS_FAMILY="debian"
                ;;
            *" fedora "*|*" rhel "*|*" centos "*|*" rocky "*|*" almalinux "*)
                OS_FAMILY="fedora"
                ;;
            *" arch "*|*" manjaro "*|*" endeavouros "*)
                OS_FAMILY="arch"
                ;;
            *" alpine "*)
                OS_FAMILY="alpine"
                ;;
            *" suse "*|*" opensuse "*)
                OS_FAMILY="suse"
                ;;
            *)
                if has_cmd apt-get; then
                    OS_FAMILY="debian"
                elif has_cmd dnf || has_cmd yum; then
                    OS_FAMILY="fedora"
                elif has_cmd pacman; then
                    OS_FAMILY="arch"
                elif has_cmd apk; then
                    OS_FAMILY="alpine"
                elif has_cmd zypper; then
                    OS_FAMILY="suse"
                else
                    OS_FAMILY="unknown"
                fi
                ;;
        esac
    fi

    if [ -r /proc/device-tree/model ]; then
        local model
        model="$(tr -d '\0' < /proc/device-tree/model 2>/dev/null || true)"
        if printf '%s' "$model" | grep -qi "raspberry pi"; then
            IS_RASPBERRY_PI=1
        fi
    fi

    if [ -e /dev/dri/renderD128 ]; then
        HAS_INTEL_DRI=1
    fi

    if [ -d /run/systemd/system ]; then
        # shellcheck disable=SC2034
        HAS_SYSTEMD=1
    fi

    log_info "System:      $OS_PRETTY ($OS_KERNEL / $OS_ARCH)"
    log_info "OS-Familie:  $OS_FAMILY (ID=$OS_ID)"
    if [ "$IS_RASPBERRY_PI" -eq 1 ]; then
        log_info "Hardware:    Raspberry Pi erkannt"
    elif [ "$HAS_INTEL_DRI" -eq 1 ]; then
        log_info "Hardware:    DRI-Render-Device (/dev/dri/renderD128) vorhanden"
    fi
}
