#!/usr/bin/env bash
# ==============================================================================
# setup/lib/update_checks.sh – Auto-Erkennung, Pre-Flight & Aufnahme-Schutz
# ==============================================================================

detect_repo_dir() {
    if [ -n "${REPO_DIR:-}" ] && [ -d "$REPO_DIR/.git" ]; then
        echo "$REPO_DIR"; return 0
    fi
    if [ -n "${SCRIPT_DIR:-}" ] && [ -d "$SCRIPT_DIR/.git" ]; then
        echo "$SCRIPT_DIR"; return 0
    fi
    if command -v systemctl >/dev/null 2>&1; then
        local wd
        wd="$(systemctl show "${SERVICE_NAME:-wisi-server}" -p WorkingDirectory --value 2>/dev/null || true)"
        if [ -n "$wd" ] && [ -d "$wd/.git" ]; then
            echo "$wd"; return 0
        fi
    fi
    local cand
    for cand in "/root/wisi-or-s2d-server" "${HOME:-/root}/wisi-or-s2d-server" "$PWD"; do
        if [ -d "$cand/.git" ] && [ -f "$cand/pyproject.toml" ]; then
            echo "$cand"; return 0
        fi
    done
    return 1
}

check_disk_space_mb() {
    local dir="$1" min_mb="${2:-100}" avail_mb
    avail_mb="$(df -Pm "$dir" 2>/dev/null | awk 'NR==2 {print $4}' || echo 0)"
    if [ "${avail_mb:-0}" -lt "$min_mb" ]; then
        u_err "Zu wenig freier Speicher in $dir (${avail_mb} MB < ${min_mb} MB)."
        return 1
    fi
    u_ok "Speicherplatz OK (${avail_mb} MB frei)"
}

check_active_streams_guard() {
    local py_bin="$1" force="${2:-0}" status_json=""
    command -v curl >/dev/null 2>&1 || return 0
    status_json="$(curl -fsS --max-time 2 http://127.0.0.1:8888/api/status 2>/dev/null || true)"
    [ -z "$status_json" ] && return 0

    local rec_active rec_path app_stream app_ch
    read -r rec_active rec_path app_stream app_ch < <("$py_bin" -c '
import json, sys
d = json.loads(sys.stdin.read())
r = d.get("recording") or {}
v = d.get("virtual_dongle") or {}
print(int(bool(r.get("active"))), r.get("path") or "-", int(bool(v.get("streaming"))), (v.get("active_channel") or "-").replace(" ", "_"))
' <<< "$status_json" 2>/dev/null || echo "0 - 0 -")

    if [ "$rec_active" -eq 1 ] && [ "$force" -eq 0 ]; then
        u_err "Aktive Aufnahme läuft gerade ($rec_path)! Update abgebrochen zum Schutz der Aufnahme."
        u_info "Warte bis die Aufnahme endet oder nutze --force zum Erzwingen."
        return 1
    fi
    if [ "$app_stream" -eq 1 ] && [ "$force" -eq 0 ]; then
        u_warn "App-Client streamt gerade ($app_ch) – wird bei Neustart kurz unterbrochen."
        if [ "${AUTO_YES:-0}" -eq 0 ] && [ -r /dev/tty ]; then
            local ans=""
            read -r -p "  Trotzdem fortfahren? [j/N] " ans < /dev/tty || true
            case "$ans" in [JjYy]*) ;; *) u_info "Update auf Wunsch abgebrochen."; return 1 ;; esac
        fi
    fi
    return 0
}

# shellcheck disable=SC2034
fetch_and_preview_updates() {
    local repo="$1" branch="$2"
    u_info "Prüfe GitHub ($branch) auf neue Versionen..."
    git -C "$repo" fetch --prune origin || { u_err "GitHub nicht erreichbar (git fetch fehlgeschlagen)."; return 1; }
    OLD_SHA="$(git -C "$repo" rev-parse HEAD)"
    NEW_SHA="$(git -C "$repo" rev-parse "origin/$branch")"

    if [ "$OLD_SHA" = "$NEW_SHA" ]; then
        u_ok "Bereits auf dem neuesten Stand (${OLD_SHA:0:7})."
        UPDATES_AVAILABLE=0
        return 0
    fi

    UPDATES_AVAILABLE=1
    local count
    count="$(git -C "$repo" rev-list --count "$OLD_SHA..$NEW_SHA")"
    u_ok "$count neue Commits verfügbar (${OLD_SHA:0:7} → ${NEW_SHA:0:7}):"
    git -C "$repo" log --oneline --no-decorate -n 8 "$OLD_SHA..$NEW_SHA" | sed 's/^/    • /'
    return 0
}

sync_repo_cleanly() {
    local repo="$1" branch="$2" ufile="" cur_branch=""
    while IFS= read -r ufile; do
        [ -n "$ufile" ] && rm -f "$repo/$ufile"
    done < <(
        LC_ALL=C comm -12 \
            <(git -C "$repo" ls-files --others --exclude-standard | LC_ALL=C sort -u) \
            <(git -C "$repo" ls-tree -r --name-only "origin/$branch" | LC_ALL=C sort -u)
    )
    if ! git -C "$repo" diff --quiet || ! git -C "$repo" diff --cached --quiet; then
        u_warn "Synchronisiere lokal überschriebene Dateien vor Git-Pull..."
        git -C "$repo" reset --hard HEAD >/dev/null
    fi
    cur_branch="$(git -C "$repo" symbolic-ref --short -q HEAD 2>/dev/null || true)"
    if [ "$cur_branch" != "$branch" ]; then
        git -C "$repo" checkout -B "$branch" >/dev/null 2>&1
    fi
    if ! git -C "$repo" merge --ff-only "origin/$branch" >/dev/null 2>&1; then
        u_warn "Fast-Forward nicht möglich – synchronisiere hart auf origin/$branch..."
        git -C "$repo" reset --hard "origin/$branch" >/dev/null
    fi
    rm -f "$repo/.wisi_build_info.json"
    chmod +x "$repo"/*.sh "$repo"/setup/*.sh "$repo"/setup/lib/*.sh "$repo"/scripts/*.sh 2>/dev/null || true
}
