#!/usr/bin/env bash
# ==============================================================================
# offline_install.sh – Komplettes Offline-Setup & Update vom USB-Stick
# Installiert mitgeführte Debian-13-.deb-Pakete, lokale Python-3.13-Wheels,
# kopiert den sauberen Quellcode nach /root/wisi-or-s2d-server, prüft Tests
# und startet den 24/7 systemd-Dienst neu (0 Internetzugriff benötigt).
# ==============================================================================
set -euo pipefail

BUNDLE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_SRC="$BUNDLE_DIR/repo"
WHEELS_DIR="$BUNDLE_DIR/wheels"
DEBS_DIR="$BUNDLE_DIR/debs"
TARGET_DIR="${1:-}"

if [ -z "$TARGET_DIR" ]; then
    for cand in "/root/wisi-or-s2d-server" "$HOME/wisi-or-s2d-server" "$HOME/wisi-s2d-client"; do
        if [ -d "$cand" ]; then
            TARGET_DIR="$cand"
            break
        fi
    done
    [ -n "$TARGET_DIR" ] || TARGET_DIR="/root/wisi-or-s2d-server"
fi

if [ "$(id -u)" -ne 0 ]; then
    if command -v sudo >/dev/null 2>&1; then
        exec sudo bash "$0" "$TARGET_DIR"
    fi
    echo "[ERR] Bitte als root oder mit sudo ausführen." >&2
    exit 1
fi

[ -d "$REPO_SRC/src" ] || { echo "[ERR] $REPO_SRC/src nicht gefunden." >&2; exit 1; }

echo "=== [1/5] Prüfe & installiere fehlende Offline-.deb-Pakete ==="
if [ -d "$DEBS_DIR" ] && ls "$DEBS_DIR"/*.deb >/dev/null 2>&1; then
    REQUIRED_PKGS=(avahi-daemon ffmpeg vainfo i965-va-driver intel-media-va-driver python3-venv python3-pip git curl ca-certificates network-manager dnsmasq-base iproute2)
    MISSING_PKGS=()
    INSTALLED_DUMP="$(dpkg-query -W -f='${Package}\t${Status}\t${Version}\t${Provides}\n' 2>/dev/null || true)"
    for pkg in "${REQUIRED_PKGS[@]}"; do
        if ! printf '%s\n' "$INSTALLED_DUMP" | awk -F'\t' -v p="$pkg" '$1==p && $2=="install ok installed" {found=1} END{exit !found}'; then
            MISSING_PKGS+=("$pkg")
            echo "  Fehlendes Paket erkannt: $pkg"
        fi
    done

    if [ "${#MISSING_PKGS[@]}" -gt 0 ]; then
        mapfile -t INSTALL_LIST < <(
            python3 - "$DEBS_DIR" "${MISSING_PKGS[@]}" <<'PYEOF'
import glob, os, re, subprocess, sys

debs_dir = sys.argv[1]
roots = sys.argv[2:]

# 1) Aktuell installierte Pakete in einem einzigen dpkg-query-Aufruf einlesen
inst_dump = subprocess.check_output(
    ["dpkg-query", "-W", "-f=${Package}\t${Status}\t${Version}\t${Provides}\n"],
    text=True, stderr=subprocess.DEVNULL,
)
installed = {}   # pkg -> ver
provides = {}    # virt -> [real_pkg]
for line in inst_dump.splitlines():
    parts = line.split("\t")
    if len(parts) < 2 or parts[1] != "install ok installed":
        continue
    pkg = parts[0]
    ver = parts[2] if len(parts) > 2 else ""
    installed[pkg] = ver
    prov_raw = parts[3] if len(parts) > 3 else ""
    for p in prov_raw.split(","):
        pname = p.strip().split(" ", 1)[0].split(":", 1)[0]
        if pname:
            provides.setdefault(pname, []).append(pkg)

# 2) Lokale .deb-Metadaten einlesen (mit Fortschrittsanzeige)
deb_files = sorted(glob.glob(os.path.join(debs_dir, "*.deb")))
deb_map = {}       # pkg -> (ver, path, deps_str)
deb_provides = {}  # virt -> [pkg]
total = len(deb_files)
print(f"  Scanne {total} Offline-.deb-Pakete ...", file=sys.stderr, flush=True)
for idx, path in enumerate(deb_files, 1):
    if idx % 50 == 0 or idx == total:
        print(f"    [{idx}/{total}] gescannt", file=sys.stderr, flush=True)
    res = subprocess.run(
        ["dpkg-deb", "-W", "--showformat=${Package}\t${Version}\t${Provides}\t${Depends}\t${Pre-Depends}", path],
        capture_output=True, text=True,
    )
    if res.returncode != 0 or "\t" not in res.stdout:
        continue
    cols = res.stdout.split("\t")
    pkg = cols[0].strip()
    ver = cols[1].strip() if len(cols) > 1 else ""
    prov = cols[2].strip() if len(cols) > 2 else ""
    deps = ", ".join(x.strip() for x in cols[3:5] if x.strip())
    if pkg:
        deb_map[pkg] = (ver, path, deps)
        for p in prov.split(","):
            pname = p.strip().split(" ", 1)[0].split(":", 1)[0]
            if pname:
                deb_provides.setdefault(pname, []).append(pkg)

def cmp_ver(v1, op, v2):
    op_map = {"<<": "lt", "<=": "le", "=": "eq", ">=": "ge", ">>": "gt"}
    return subprocess.run(["dpkg", "--compare-versions", v1, op_map.get(op, "ge"), v2]).returncode == 0

def parse_clauses(deps_str):
    clauses = []
    for raw in deps_str.split(","):
        raw = raw.strip()
        if not raw:
            continue
        alts = []
        for alt in raw.split("|"):
            m = re.match(r"^\s*([a-z0-9+.\-]+)(?::[^\s(]+)?(?:\s*\(\s*(<<|<=|=|>=|>>)\s*([^)\s]+)\s*\))?", alt)
            if m:
                alts.append((m.group(1), m.group(2), m.group(3)))
        if alts:
            clauses.append(alts)
    return clauses

selected = {}
queue = list(roots)
seen = set()
while queue:
    pkg = queue.pop(0)
    if pkg in seen:
        continue
    seen.add(pkg)
    if pkg not in deb_map:
        for real in deb_provides.get(pkg, []):
            if real not in seen:
                queue.append(real)
        continue
    ver, path, deps_str = deb_map[pkg]
    if pkg in installed and pkg not in roots and not cmp_ver(ver, ">>", installed[pkg]):
        continue
    selected[pkg] = path
    for alts in parse_clauses(deps_str):
        satisfied = False
        for name, op, req_ver in alts:
            if name in selected:
                satisfied = True
                break
            if name in installed:
                if not op or cmp_ver(installed[name], op, req_ver):
                    satisfied = True
                    break
            if not op and any(r in installed or r in selected for r in provides.get(name, [])):
                satisfied = True
                break
        if not satisfied:
            for name, op, req_ver in alts:
                if name in deb_map:
                    queue.append(name)
                    break
                if any(r in deb_map for r in deb_provides.get(name, [])):
                    for r in deb_provides[name]:
                        if r in deb_map:
                            queue.append(r)
                            break
                    break

for pkg in sorted(selected):
    print(selected[pkg])
PYEOF
        )
        if [ "${#INSTALL_LIST[@]}" -gt 0 ]; then
            echo "  Installiere ${#INSTALL_LIST[@]} benötigte .deb-Pakete …"
            DEBIAN_FRONTEND=noninteractive dpkg -i --force-confdef --force-confold --force-depends "${INSTALL_LIST[@]}" || true
            DEBIAN_FRONTEND=noninteractive dpkg --configure -a || true
            apt-get check >/dev/null 2>&1 || DEBIAN_FRONTEND=noninteractive apt-get install -f -y --no-download >/dev/null 2>&1 || true
        fi
    else
        echo "  Alle benötigten Debian-Pakete sind bereits installiert."
    fi
fi

echo "=== [2/5] Synchronisiere Code sauber nach $TARGET_DIR ==="
mkdir -p "$TARGET_DIR"
BAK_TMP="$(mktemp -d)"
for rfile in "recordings/timers.json" "recordings/settings.json" "recordings/auto_timers.json" "recordings/favorites.json" "epg.json"; do
    if [ -f "$TARGET_DIR/$rfile" ]; then
        mkdir -p "$BAK_TMP/$(dirname "$rfile")"
        cp -a "$TARGET_DIR/$rfile" "$BAK_TMP/$rfile"
    fi
done
# Alte Code-Ordner gezielt ersetzen, damit keine veralteten Dateien (z. B. altes player.js) übrig bleiben
rm -rf "$TARGET_DIR/src" "$TARGET_DIR/setup" "$TARGET_DIR/scripts" "$TARGET_DIR/tests" "$TARGET_DIR/research" "$TARGET_DIR/ios" "$TARGET_DIR/.github"
cp -a "$REPO_SRC/." "$TARGET_DIR/"
for rfile in "recordings/timers.json" "recordings/settings.json" "recordings/auto_timers.json" "recordings/favorites.json" "epg.json"; do
    if [ -f "$BAK_TMP/$rfile" ]; then
        mkdir -p "$TARGET_DIR/$(dirname "$rfile")"
        cp -a "$BAK_TMP/$rfile" "$TARGET_DIR/$rfile"
    fi
done
rm -rf "$BAK_TMP"
cd "$TARGET_DIR"
sed -i 's/\r$//' *.sh setup/*.sh setup/lib/*.sh scripts/*.sh 2>/dev/null || true
chmod +x update.sh setup.sh setup/main.sh setup/lib/*.sh scripts/*.sh 2>/dev/null || true
if [ -d "$TARGET_DIR/.git" ] && [ -f "$TARGET_DIR/.wisi_build_info.json" ]; then
    BUILD_SHA="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("sha",""))' "$TARGET_DIR/.wisi_build_info.json" 2>/dev/null || true)"
    if [ -n "$BUILD_SHA" ]; then
        timeout 6 git -C "$TARGET_DIR" fetch --quiet origin main >/dev/null 2>&1 || true
        if git -C "$TARGET_DIR" cat-file -e "${BUILD_SHA}^{commit}" 2>/dev/null; then
            git -C "$TARGET_DIR" reset --mixed "$BUILD_SHA" >/dev/null 2>&1 || true
        fi
    fi
fi

echo "=== [3/5] Richte Python .venv offline über Wheels ein ==="
if [ ! -x "$TARGET_DIR/.venv/bin/python" ]; then
    python3 -m venv "$TARGET_DIR/.venv"
fi
VENV_PY="$TARGET_DIR/.venv/bin/python"
if [ -d "$WHEELS_DIR" ] && ls "$WHEELS_DIR"/*.whl >/dev/null 2>&1; then
    "$VENV_PY" -m pip install --no-index --find-links="$WHEELS_DIR" --upgrade pip setuptools wheel >/dev/null
    "$VENV_PY" -m pip install --no-index --find-links="$WHEELS_DIR" --no-build-isolation --upgrade cryptography starlette uvicorn >/dev/null
    "$VENV_PY" -m pip install --no-index --find-links="$WHEELS_DIR" --no-build-isolation --no-deps -e "$TARGET_DIR" >/dev/null
    echo "  Offline-Wheels installiert."
fi

echo "=== [4/5] Führe Test-Suite aus ==="
if [ "${SKIP_TESTS:-0}" = "1" ]; then
    echo "  Tests per SKIP_TESTS=1 übersprungen."
else
    "$VENV_PY" -m unittest discover -s tests -q
    echo "  Alle Tests bestanden!"
fi

echo "=== [5/5] Aktiviere Avahi (.local) & starte wisi-server ==="
if command -v systemctl >/dev/null 2>&1; then
    if systemctl list-unit-files | grep -q '^avahi-daemon\.service'; then
        systemctl enable --now avahi-daemon >/dev/null 2>&1 || true
    fi
    if [ ! -f /etc/systemd/system/wisi-server.service ]; then
        cat > /etc/systemd/system/wisi-server.service << EOF
[Unit]
Description=WISI OR S2D DVB-over-IP 24/7 Web Control Center
After=network-online.target NetworkManager.service
Wants=network-online.target

[Service]
Type=simple
User=root
WorkingDirectory=$TARGET_DIR
Environment=PYTHONUNBUFFERED=1
Environment=PYTHONPATH=$TARGET_DIR/src
ExecStart=$VENV_PY -m wisi_s2d.cli.ui --host 0.0.0.0 --port 8888 --no-browser --auto-connect
AmbientCapabilities=CAP_NET_BIND_SERVICE
CapabilityBoundingSet=CAP_NET_BIND_SERVICE
Restart=always
RestartSec=5
StandardOutput=journal
StandardError=journal

[Install]
WantedBy=multi-user.target
EOF
        systemctl daemon-reload
        systemctl enable wisi-server.service
    fi
    systemctl restart wisi-server.service
    if [ -x "$TARGET_DIR/setup/lib/power.sh" ]; then
        bash "$TARGET_DIR/setup/lib/power.sh" "$TARGET_DIR" "$VENV_PY" || true
    fi
    sleep 2
    systemctl --no-pager -l status wisi-server | head -n 12 || true
fi

HOME_IP="$(hostname -I 2>/dev/null | tr ' ' '\n' | grep -vE '^(10\.42\.0\.|127\.)' | head -n1 || echo localhost)"
MDNS_HOST="$(hostname 2>/dev/null || echo wisi-tv).local"
echo ""
echo "===================================================================="
echo "  Offline-Installation erfolgreich abgeschlossen!"
echo "  HTTP Dashboard:  http://${HOME_IP}:8888"
echo "  HTTPS Dashboard: https://${MDNS_HOST}:8443 (https://${HOME_IP}:8443)"
echo "  iOS App + CA:    http://${HOME_IP}:8888/wisi-s2d.mobileconfig?https=1"
echo "===================================================================="
curl -fsS --max-time 3 http://127.0.0.1:8888/api/status | head -c 350 || true
echo ""
