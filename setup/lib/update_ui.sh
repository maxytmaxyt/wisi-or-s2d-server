#!/usr/bin/env bash
# ==============================================================================
# setup/lib/update_ui.sh – Farbige Ausgabe, Banner & Fortschrittsanzeige
# ==============================================================================

_init_colors() {
    if [ -t 1 ] && [ "${NO_COLOR:-0}" -eq 0 ] && command -v tput >/dev/null 2>&1; then
        C_RESET="$(tput sgr0 2>/dev/null || true)"
        C_BOLD="$(tput bold 2>/dev/null || true)"
        C_DIM="$(tput dim 2>/dev/null || true)"
        C_CYAN="$(tput setaf 6 2>/dev/null || true)"
        C_GREEN="$(tput setaf 2 2>/dev/null || true)"
        C_YELLOW="$(tput setaf 3 2>/dev/null || true)"
        C_RED="$(tput setaf 1 2>/dev/null || true)"
    else
        C_RESET=""; C_BOLD=""; C_DIM=""; C_CYAN=""; C_GREEN=""; C_YELLOW=""; C_RED=""
    fi
}

u_banner() {
    printf '\n%s%s╭──────────────────────────────────────────────────────────────╮%s\n' "$C_BOLD" "$C_CYAN" "$C_RESET"
    printf '%s%s│   WISI OR S2D – Intelligentes Safe-Update & Health-Check     │%s\n' "$C_BOLD" "$C_CYAN" "$C_RESET"
    printf '%s%s╰──────────────────────────────────────────────────────────────╯%s\n' "$C_BOLD" "$C_CYAN" "$C_RESET"
}

u_step() { printf '\n%s%s▶ [%s]%s %s%s%s\n' "$C_BOLD" "$C_CYAN" "$1" "$C_RESET" "$C_BOLD" "$2" "$C_RESET"; }
u_info() { printf '  %s•%s %s\n' "$C_CYAN" "$C_RESET" "$*"; }
u_ok()   { printf '  %s✓%s %s\n' "$C_GREEN" "$C_RESET" "$*"; }
u_warn() { printf '  %s!%s %s\n' "$C_YELLOW" "$C_RESET" "$*" >&2; }
u_err()  { printf '  %s✗%s %s\n' "$C_RED" "$C_RESET" "$*" >&2; }

u_summary_box() {
    local old_sha="$1" new_sha="$2" home_ip="$3" signal_txt="$4" proxy_txt="$5"
    printf '\n%s%s╭──────────────────────────────────────────────────────────────╮%s\n' "$C_BOLD" "$C_GREEN" "$C_RESET"
    printf '%s%s│  ✓ Update erfolgreich abgeschlossen & verifiziert!           │%s\n' "$C_BOLD" "$C_GREEN" "$C_RESET"
    printf '%s%s╰──────────────────────────────────────────────────────────────╯%s\n' "$C_BOLD" "$C_GREEN" "$C_RESET"
    printf '  Version:      %s → %s\n' "${old_sha:0:7}" "${new_sha:0:7}"
    printf '  Web-UI:       http://%s:8888  (/, /epg, /tuner, /recordings, /system)\n' "$home_ip"
    printf '  App-Proxy:    %s\n' "$proxy_txt"
    printf '  Dongle/Lock:  %s\n' "$signal_txt"
    printf '  Logs:         journalctl -u %s -f\n\n' "${SERVICE_NAME:-wisi-server}"
}
