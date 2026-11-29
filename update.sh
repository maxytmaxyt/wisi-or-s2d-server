#!/usr/bin/env bash
# update.sh – Sicheres, intelligentes Self-Update für WISI OR S2D Server
set -euo pipefail

SERVICE_NAME="wisi-server"
BRANCH="main"
DRY_RUN=0
FORCE=0
DO_ROLLBACK=0
AUTO_YES=0
NO_COLOR="${NO_COLOR:-0}"
REPO_DIR=""

while [[ $# -gt 0 ]]; do
    case "$1" in
        --check|--dry-run) DRY_RUN=1; shift ;;
        --force|-f)        FORCE=1; shift ;;
        --rollback)        DO_ROLLBACK=1; shift ;;
        --yes|-y)          AUTO_YES=1; shift ;;
        --no-color)        NO_COLOR=1; shift ;;
        --repo-dir)        REPO_DIR="${2:-}"; shift 2 ;;
        -h|--help)
            echo "Verwendung: ./update.sh [--check | --force | --rollback | -y | --repo-dir PFAD]"
            exit 0 ;;
        *) echo "Unbekannte Option: $1" >&2; exit 1 ;;
    esac
done

SCRIPT_DIR=""
[ -n "${BASH_SOURCE[0]:-}" ] && [ -f "${BASH_SOURCE[0]}" ] && SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [ -z "$SCRIPT_DIR" ] || [ ! -d "$SCRIPT_DIR/setup/lib" ]; then
    for _c in "$REPO_DIR" "/root/wisi-or-s2d-server" "${HOME:-/root}/wisi-or-s2d-server" "$PWD"; do
        [ -n "$_c" ] && [ -d "$_c/.git" ] && { SCRIPT_DIR="$_c"; break; }
    done
fi
if [ -n "$SCRIPT_DIR" ] && [ ! -f "$SCRIPT_DIR/setup/lib/update_ui.sh" ] && [ -d "$SCRIPT_DIR/.git" ]; then
    git -C "$SCRIPT_DIR" fetch --quiet origin "$BRANCH" || true
    git -C "$SCRIPT_DIR" checkout "origin/$BRANCH" -- setup/lib/update_ui.sh setup/lib/update_checks.sh setup/lib/update_health.sh 2>/dev/null || true
fi

source "$SCRIPT_DIR/setup/lib/update_ui.sh"
source "$SCRIPT_DIR/setup/lib/update_checks.sh"
source "$SCRIPT_DIR/setup/lib/update_health.sh"

_init_colors
u_banner

if command -v flock >/dev/null 2>&1; then
    exec 9>"/tmp/wisi-update.lock"
    flock -n 9 || { u_err "Ein anderes Update läuft bereits (/tmp/wisi-update.lock)."; exit 1; }
fi

REPO_DIR="$(detect_repo_dir)" || { u_err "Git-Repository nicht gefunden (--repo-dir angeben)."; exit 1; }
PY_BIN="$REPO_DIR/.venv/bin/python"
[ -x "$PY_BIN" ] || PY_BIN="$(command -v python3)"
HAS_SYSTEMD=0
command -v systemctl >/dev/null 2>&1 && systemctl list-unit-files "${SERVICE_NAME}.service" >/dev/null 2>&1 && HAS_SYSTEMD=1

BACKUP_DIR="$(mktemp -d /tmp/wisi-update-backup.XXXXXX)"
STASHED_DIRTY=0
OLD_SHA="$(git -C "$REPO_DIR" rev-parse HEAD)"
NEW_SHA="$OLD_SHA"
UPDATES_AVAILABLE=0
UPDATE_COMMITTED=0

cleanup() { rm -rf "$BACKUP_DIR"; }
on_error() {
    local rc=$?
    [ "$UPDATE_COMMITTED" -eq 1 ] && [ "$OLD_SHA" != "$NEW_SHA" ] && rollback_to_commit "$REPO_DIR" "$OLD_SHA" "$BACKUP_DIR"
    cleanup; exit "$rc"
}
trap cleanup EXIT
trap on_error ERR

if [ "$DO_ROLLBACK" -eq 1 ]; then
    u_step "1/2" "Manueller Rollback auf vorherigen Commit"
    PREV_SHA="$(git -C "$REPO_DIR" rev-parse HEAD@{1} 2>/dev/null || true)"
    [ -n "$PREV_SHA" ] || { u_err "Kein vorheriger Commit im Reflog gefunden."; exit 1; }
    rollback_to_commit "$REPO_DIR" "$PREV_SHA" "$BACKUP_DIR"
    verify_live_health "$PY_BIN" 25 || true
    exit 0
fi

u_step "1/5" "Vorabprüfungen & Schutz aktiver Aufnahmen ($REPO_DIR)"
check_disk_space_mb "$REPO_DIR" 100
check_active_streams_guard "$PY_BIN" "$FORCE"
fetch_and_preview_updates "$REPO_DIR" "$BRANCH"

[ "$DRY_RUN" -eq 1 ] && { u_info "Dry-Run (--check) beendet."; exit 0; }
if [ "$UPDATES_AVAILABLE" -eq 0 ] && [ "$FORCE" -eq 0 ]; then
    u_step "2/5" "Verifiziere laufenden Dienst"
    verify_live_health "$PY_BIN" 10
    exit 0
fi
if [ "$AUTO_YES" -eq 0 ] && [ "$FORCE" -eq 0 ] && [ -r /dev/tty ]; then
    read -r -p "  Update jetzt einspielen & testen? [J/n] " ans < /dev/tty || true
    case "$ans" in ""|[JjYy]*) ;; *) u_info "Update abgebrochen."; exit 0 ;; esac
fi

u_step "2/5" "Sichere Zustand & spiele Code ein"
backup_runtime_state "$REPO_DIR" "$BACKUP_DIR"
if ! git -C "$REPO_DIR" diff --quiet || ! git -C "$REPO_DIR" diff --cached --quiet; then
    u_warn "Lokale Änderungen an getrackten Dateien – sichere per git stash"
    git -C "$REPO_DIR" stash push -m "wisi-update-$(date +%s)" >/dev/null
    STASHED_DIRTY=1
fi
UPDATE_COMMITTED=1
git -C "$REPO_DIR" pull --ff-only origin "$BRANCH" >/dev/null
restore_runtime_state "$REPO_DIR" "$BACKUP_DIR"
sync_dependencies_if_needed "$REPO_DIR" "$PY_BIN" "$OLD_SHA" "$NEW_SHA"

u_step "3/5" "Test-Gate vor Neustart"
run_pre_restart_tests "$REPO_DIR" "$PY_BIN"

u_step "4/5" "Starte $SERVICE_NAME kontrolliert neu"
if [ "$HAS_SYSTEMD" -eq 1 ]; then
    [ "$(id -u)" -eq 0 ] && systemctl restart "$SERVICE_NAME" || sudo systemctl restart "$SERVICE_NAME"
    u_ok "$SERVICE_NAME neu gestartet"
fi

u_step "5/5" "Live Health-Check & Verifikation"
verify_live_health "$PY_BIN" 25
UPDATE_COMMITTED=0
HOME_IP="$(hostname -I 2>/dev/null | tr ' ' '\n' | grep -vE '^(10\.42\.0\.|127\.)' | head -n1 || echo "localhost")"
u_summary_box "$OLD_SHA" "$NEW_SHA" "${HOME_IP:-localhost}" "$HEALTH_SIGNAL_TXT" "$HEALTH_PROXY_TXT"
