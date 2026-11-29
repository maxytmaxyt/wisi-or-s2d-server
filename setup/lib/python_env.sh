#!/usr/bin/env bash
# ==============================================================================
# setup/lib/python_env.sh – Python >= 3.10 prüfen, .venv erstellen & App installieren
# ==============================================================================

_find_python310() {
    local candidates=(python3 python3.13 python3.12 python3.11 python3.10)
    if [ "$OS_FAMILY" = "macos" ] && has_cmd brew; then
        local brew_prefix
        brew_prefix="$(brew --prefix 2>/dev/null || true)"
        if [ -n "$brew_prefix" ]; then
            candidates=("$brew_prefix/bin/python3" "${candidates[@]}")
        fi
    fi

    local cand
    for cand in "${candidates[@]}"; do
        if has_cmd "$cand"; then
            if "$cand" -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" 2>/dev/null; then
                command -v "$cand"
                return 0
            fi
        fi
    done
    return 1
}

install_python_app() {
    log_step "[2/4] Richte Python-Umgebung (.venv) & wisi-s2d-client ein"

    local python_bin
    python_bin="$(_find_python310)" || die "Python 3.10 oder neuer wird benötigt, wurde aber nicht gefunden."
    log_info "Verwende Python: $python_bin ($("$python_bin" --version 2>&1))"

    if [ ! -d "$VENV_DIR" ]; then
        "$python_bin" -m venv "$VENV_DIR"
    fi

    "$VENV_DIR/bin/python" -m pip install --no-cache-dir --upgrade pip
    "$VENV_DIR/bin/pip" install --no-cache-dir -e "$REPO_DIR"

    "$VENV_DIR/bin/python" -c "import wisi_s2d, cryptography, starlette, uvicorn" \
        || die "Python-Paketprüfung nach Installation fehlgeschlagen."

    log_ok "wisi-s2d-client ist in $VENV_DIR einsatzbereit."
}
