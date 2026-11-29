#!/usr/bin/env bash
# ==============================================================================
# setup/lib/common.sh – Gemeinsame Hilfsfunktionen für Logging, Prompts & Sudo
# ==============================================================================

log_info()  { printf '  [INFO] %s\n' "$*"; }
log_ok()    { printf '  [OK]   %s\n' "$*"; }
log_warn()  { printf '  [WARN] %s\n' "$*" >&2; }
log_error() { printf '  [ERR]  %s\n' "$*" >&2; }

log_step() {
    printf '\n=== %s ===\n' "$*"
}

die() {
    log_error "$*"
    exit 1
}

has_cmd() {
    command -v "$1" >/dev/null 2>&1
}

run_sudo() {
    if [ "$(id -u)" -eq 0 ]; then
        "$@"
    elif has_cmd sudo; then
        sudo "$@"
    else
        die "Administratorrechte erforderlich (bitte als root oder mit sudo ausführen): $*"
    fi
}

# Ermittelt den eigentlichen Benutzer (auch wenn das Skript per 'sudo' gestartet wurde)
resolve_target_user() {
    if [ -n "${TARGET_USER:-}" ]; then
        echo "$TARGET_USER"
    elif [ -n "${SUDO_USER:-}" ] && [ "$SUDO_USER" != "root" ]; then
        echo "$SUDO_USER"
    else
        whoami
    fi
}

resolve_user_home() {
    local user="$1"
    if has_cmd getent; then
        local home_dir
        home_dir="$(getent passwd "$user" 2>/dev/null | cut -d: -f6 || true)"
        if [ -n "$home_dir" ]; then
            echo "$home_dir"
            return
        fi
    fi
    if [ "$user" = "$(whoami)" ] && [ -n "${HOME:-}" ]; then
        echo "$HOME"
    else
        eval echo "~$user"
    fi
}

# Liest Eingaben sicher auch dann, wenn das Elternskript via 'curl ... | bash' gestartet wurde.
_read_tty() {
    local __var_name="$1"
    local __prompt="$2"
    local __secret="${3:-0}"
    local __val=""

    if [ -t 0 ]; then
        if [ "$__secret" -eq 1 ]; then
            read -r -s -p "$__prompt" __val
            echo ""
        else
            read -r -p "$__prompt" __val
        fi
    elif [ -r /dev/tty ]; then
        if [ "$__secret" -eq 1 ]; then
            read -r -s -p "$__prompt" __val < /dev/tty
            echo "" > /dev/tty
        else
            read -r -p "$__prompt" __val < /dev/tty
        fi
    else
        return 1
    fi

    printf -v "$__var_name" '%s' "$__val"
    return 0
}

prompt_input() {
    local var_name="$1"
    local prompt_text="$2"
    local default_val="${3:-}"
    local answer=""

    if [ "${NON_INTERACTIVE:-0}" -eq 1 ]; then
        printf -v "$var_name" '%s' "$default_val"
        return 0
    fi

    if _read_tty answer "$prompt_text" 0; then
        if [ -z "$answer" ] && [ -n "$default_val" ]; then
            answer="$default_val"
        fi
    else
        answer="$default_val"
    fi
    printf -v "$var_name" '%s' "$answer"
}

prompt_secret() {
    local var_name="$1"
    local prompt_text="$2"
    local answer=""

    if [ "${NON_INTERACTIVE:-0}" -eq 1 ]; then
        printf -v "$var_name" '%s' ""
        return 0
    fi

    _read_tty answer "$prompt_text" 1 || answer=""
    printf -v "$var_name" '%s' "$answer"
}

prompt_confirm() {
    local prompt_text="$1"
    local default_yn="${2:-y}"   # "y" oder "n"
    local answer=""

    if [ "${NON_INTERACTIVE:-0}" -eq 1 ]; then
        [ "$default_yn" = "y" ]
        return $?
    fi

    if ! _read_tty answer "$prompt_text" 0; then
        [ "$default_yn" = "y" ]
        return $?
    fi

    if [ -z "$answer" ]; then
        [ "$default_yn" = "y" ]
        return $?
    fi

    case "$answer" in
        [JjYy]*) return 0 ;;
        *)       return 1 ;;
    esac
}
