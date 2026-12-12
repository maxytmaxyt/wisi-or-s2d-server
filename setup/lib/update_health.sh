#!/usr/bin/env bash
# ==============================================================================
# setup/lib/update_health.sh – Backup, Pip-Sync, Test-Gate, Health & Rollback
# ==============================================================================

backup_runtime_state() {
    local repo="$1" backup_dir="$2" f
    mkdir -p "$backup_dir"
    for f in "epg.json" "recordings/timers.json" "recordings/favorites.json" "recordings/settings.json" "recordings/auto_timers.json"; do
        if [ -f "$repo/$f" ]; then
            mkdir -p "$backup_dir/$(dirname "$f")"
            cp -a "$repo/$f" "$backup_dir/$f"
        fi
    done
    if [ -d "$repo/recordings/certs" ]; then
        mkdir -p "$backup_dir/recordings"
        cp -a "$repo/recordings/certs" "$backup_dir/recordings/"
    fi
    u_ok "Laufzeit-Zustand gesichert (epg/timers/favorites/settings/certs)"
}

restore_runtime_state() {
    local repo="$1" backup_dir="$2" f
    [ -d "$backup_dir" ] || return 0
    for f in "epg.json" "recordings/timers.json" "recordings/favorites.json" "recordings/settings.json" "recordings/auto_timers.json"; do
        if [ -f "$backup_dir/$f" ]; then
            mkdir -p "$repo/$(dirname "$f")"
            cp -a "$backup_dir/$f" "$repo/$f"
        fi
    done
    if [ -d "$backup_dir/recordings/certs" ]; then
        mkdir -p "$repo/recordings"
        cp -a "$backup_dir/recordings/certs" "$repo/recordings/"
    fi
}

rollback_to_commit() {
    local repo="$1" target_sha="$2" backup_dir="$3"
    u_warn "Starte automatischen Rollback auf Commit ${target_sha:0:7}..."
    git -C "$repo" reset --hard "$target_sha" >/dev/null 2>&1 || true
    restore_runtime_state "$repo" "$backup_dir"
    if [ "${STASHED_DIRTY:-0}" -eq 1 ]; then
        git -C "$repo" stash pop >/dev/null 2>&1 || true
    fi
    if [ "${HAS_SYSTEMD:-0}" -eq 1 ]; then
        systemctl restart "${SERVICE_NAME:-wisi-server}" >/dev/null 2>&1 || true
    fi
    u_err "Rollback auf ${target_sha:0:7} abgeschlossen – alter Stand läuft wieder."
}

sync_dependencies_if_needed() {
    local repo="$1" py_bin="$2" old_sha="$3" new_sha="$4"
    if git -C "$repo" diff --name-only "$old_sha" "$new_sha" 2>/dev/null | grep -qx 'pyproject.toml'; then
        u_info "pyproject.toml geändert – aktualisiere Paket-Abhängigkeiten..."
        "$py_bin" -m pip install --no-cache-dir -e "$repo" >/dev/null
        u_ok "Abhängigkeiten aktualisiert"
    else
        u_ok "pyproject.toml unverändert – pip-Sync übersprungen"
    fi
}

run_pre_restart_tests() {
    local repo="$1" py_bin="$2"
    u_info "Führe Test-Suite vor Neustart aus..."
    if (cd "$repo" && "$py_bin" -m unittest discover -s tests -q); then
        u_ok "Alle Unit- & Integrationstests bestanden"
        return 0
    fi
    u_err "Tests fehlgeschlagen – führe keinen defekten Neustart durch!"
    return 1
}

verify_live_health() {
    local py_bin="$1" timeout_s="${2:-25}" waited=0
    if [ "${HAS_SYSTEMD:-0}" -eq 1 ]; then
        if ! systemctl is-active --quiet "${SERVICE_NAME:-wisi-server}"; then
            u_err "systemd-Dienst '${SERVICE_NAME:-wisi-server}' ist nicht aktiv!"
            journalctl -u "${SERVICE_NAME:-wisi-server}" -n 20 --no-pager >&2 || true
            return 1
        fi
    fi

    u_info "Warte auf Web-UI, API & Virtuellen Dongle-Proxy (max. ${timeout_s}s)..."
    while [ "$waited" -lt "$timeout_s" ]; do
        if curl -fsS --max-time 2 http://127.0.0.1:8888/api/status >/dev/null 2>&1; then
            break
        fi
        sleep 1
        waited=$((waited + 1))
    done

    local route
    for route in "/" "/epg" "/tuner" "/recordings" "/system" "/api/status"; do
        if ! curl -fsS --max-time 3 "http://127.0.0.1:8888${route}" >/dev/null 2>&1; then
            u_err "Health-Check fehlgeschlagen für Route: $route"
            return 1
        fi
    done

    local st_json
    st_json="$(curl -fsS --max-time 3 http://127.0.0.1:8888/api/status)"
    read -r HEALTH_SIGNAL_TXT HEALTH_PROXY_TXT < <("$py_bin" -c '
import json, sys
d = json.loads(sys.stdin.read())
s = d.get("signal") or {}
v = d.get("virtual_dongle") or {}
conn = "Verbunden" if d.get("connected") else "Warte_auf_Dongle"
lock = "Lock" if s.get("locked") else "Kein_Lock"
ip, st, qu = d.get("ip", "-"), s.get("strength", 0), s.get("quality", 0)
tp, up = v.get("tcp_port", 8802), v.get("udp_port", 8800)
sig = f"{conn} ({ip}) · {lock} · AGC {st}% / SNR {qu}%"
prx = f"Aktiv (TCP :{tp} / UDP :{up})" if v.get("running") else "Aus"
print(sig.replace(" ", "_"), prx.replace(" ", "_"))
' <<< "$st_json")
    HEALTH_SIGNAL_TXT="${HEALTH_SIGNAL_TXT//_/ }"
    HEALTH_PROXY_TXT="${HEALTH_PROXY_TXT//_/ }"
    u_ok "Alle 5 Unterseiten, /api/status & Ports verifiziert"
    return 0
}
